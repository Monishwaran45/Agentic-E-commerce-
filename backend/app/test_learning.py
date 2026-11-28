"""Tests for the advisor's loops: verify->repair, grounding, and the learning loop."""
import copy
import json
import os
import sys
import uuid

import pytest

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from fastapi.testclient import TestClient  # noqa: E402

from app import advisor, learning, main  # noqa: E402

CATALOG = json.load(open(os.path.join(os.path.dirname(__file__), "catalog.json"), encoding="utf-8"))
client = TestClient(main.app)


@pytest.fixture
def fresh_learner(monkeypatch, tmp_path):
    lr = learning.RankingLearner(str(tmp_path / "model.json"), str(tmp_path / "log.jsonl"))
    monkeypatch.setattr(learning, "learner", lr)
    monkeypatch.setattr(main, "groq_client", None)
    return lr


def _sid():
    return f"test_learn_{uuid.uuid4().hex[:8]}"


# --- learner unit behaviour ---------------------------------------------------------

def _items(cheap_first=True):
    a = {"sku": "A", "role": "Best match", "recommended": True,
         "features": {"price_ratio": 0.9, "is_cheapest": 0.0, "n_features": 0.5}}
    b = {"sku": "B", "role": "Best value", "recommended": False,
         "features": {"price_ratio": 0.4, "is_cheapest": 1.0, "n_features": 0.5}}
    return [a, b]


def test_choosing_the_cheaper_item_teaches_a_cheapness_preference(fresh_learner):
    for _ in range(20):
        rid = fresh_learner.log_impression("s", {}, _items())
        fresh_learner.feedback(rid, "choose", "B")
    w = fresh_learner.weights
    assert w["is_cheapest"] > 0.5 and w["price_ratio"] < 0
    # And the learned score now prefers the cheap item.
    assert fresh_learner.learned_score(_items()[1]["features"]) > fresh_learner.learned_score(_items()[0]["features"])


def test_weights_are_clipped(fresh_learner):
    for _ in range(500):
        rid = fresh_learner.log_impression("s", {}, _items())
        fresh_learner.feedback(rid, "purchase", "B")
    assert all(abs(v) <= learning.WEIGHT_CLIP for v in fresh_learner.weights.values())


def test_a_shortlist_trains_the_model_only_once(fresh_learner):
    rid = fresh_learner.log_impression("s", {}, _items())
    fresh_learner.feedback(rid, "choose", "B")
    before = dict(fresh_learner.weights)
    fresh_learner.feedback(rid, "choose", "B")  # repeated click on the same shortlist
    assert fresh_learner.counters["choices"] == 1
    assert fresh_learner.weights["is_cheapest"] >= before["is_cheapest"]


def test_state_persists_and_corrupt_file_does_not_crash(tmp_path):
    f = tmp_path / "m.json"
    lr = learning.RankingLearner(str(f), str(tmp_path / "l.jsonl"))
    rid = lr.log_impression("s", {}, _items())
    lr.feedback(rid, "choose", "B")
    reloaded = learning.RankingLearner(str(f), str(tmp_path / "l.jsonl"))
    assert reloaded.weights == pytest.approx(lr.weights)
    f.write_text("{not json")
    broken = learning.RankingLearner(str(f), str(tmp_path / "l.jsonl"))
    assert broken.weights == learning.DEFAULT_WEIGHTS


def test_learning_can_be_disabled(fresh_learner, monkeypatch):
    fresh_learner.weights["is_cheapest"] = 2.0
    monkeypatch.setenv("ADVISOR_LEARNING", "0")
    assert fresh_learner.learned_score({"is_cheapest": 1.0}) == 0.0


# --- feedback endpoint and implicit rewards --------------------------------------------

def test_feedback_endpoint_requires_matching_session_and_product(fresh_learner):
    sid = _sid()
    rec = client.post("/chat", json={"message": "earbuds for my commute under 3000", "session_id": sid}).json()
    sku = rec["products"][0]["sku"]
    other = client.post("/feedback", json={"session_id": "someone_else", "signal": "choose", "sku": sku, "rec_id": rec["rec_id"]}).json()
    assert other["ok"] is False
    wrong = client.post("/feedback", json={"session_id": sid, "signal": "choose", "sku": "SH00001X", "rec_id": rec["rec_id"]}).json()
    assert wrong["ok"] is False
    good = client.post("/feedback", json={"session_id": sid, "signal": "choose", "sku": sku, "rec_id": rec["rec_id"]}).json()
    assert good["ok"] is True
    assert fresh_learner.counters["choices"] == 1


def test_feedback_rejects_unknown_signals():
    r = client.post("/feedback", json={"session_id": _sid(), "signal": "hack_the_weights"})
    assert r.status_code == 422


def test_chat_selection_is_an_implicit_reward(fresh_learner):
    sid = _sid()
    client.post("/chat", json={"message": "earbuds for my commute under 3000", "session_id": sid})
    d = client.post("/chat", json={"message": "I'll take the cheaper one", "session_id": sid}).json()
    assert d["type"] == "selection"
    assert fresh_learner.counters["choices"] == 1


def test_purchase_is_attributed_to_the_shortlist_it_came_from(fresh_learner):
    sid = _sid()
    rec = client.post("/chat", json={"message": "yoga mat for a beginner", "session_id": sid}).json()
    sku = rec["products"][-1]["sku"]
    r = client.post("/feedback", json={"session_id": sid, "signal": "purchase", "sku": sku}).json()
    assert r["ok"] and r["rec_id"] == rec["rec_id"]
    assert fresh_learner.counters["purchases"] == 1


def test_reset_requires_admin():
    assert client.post("/api/learning/reset").status_code == 401


def test_stats_endpoint_reports_learning_state():
    s = client.get("/api/learning/stats").json()
    assert set(s["weights"]) == set(learning.FEATURE_NAMES)
    assert "pick_acceptance_rate" in s["counters"]


# --- loop engineering: verify -> repair, grounding --------------------------------------

def test_verifier_repairs_a_pick_that_went_out_of_stock():
    req = advisor.parse_requirements("earbuds for my commute under 3000")
    pool = advisor.candidates(CATALOG, req)
    picks = advisor.build_shortlist(CATALOG, req, pool=pool)
    victim = picks[0][1]["sku"]
    live = copy.deepcopy(CATALOG)
    for item in live:
        if item["sku"] == victim:
            item["stock"] = 0
    repaired, report = advisor.verify_and_repair(picks, req, advisor.ShopperProfile(), live, pool)
    assert victim not in [i["sku"] for _, i in repaired]
    assert report["removed"] and report["removed"][0]["problems"] == ["out of stock"]
    assert repaired, "the loop should refill the shortlist"


def test_every_recommendation_reports_a_clean_verification():
    r = advisor.advise("headphones for office under 5000", _sid(), CATALOG)
    if r["type"] == "text":
        r = advisor.advise(r["clarify"]["options"][0]["message"], _sid(), CATALOG)
    assert r["verification"]["checks"] >= len(r["products"])
    assert r["verification"]["ok"]


def test_ungrounded_claims_are_removed():
    item = next(i for i in CATALOG if "earbud" in i["name"].lower() and "anc" in i["name"].lower())
    reasons = ["Noise cancelling: blocks noise.", "Waterproof: keeps water out.", "Nice colour."]
    kept = advisor.grounded_reasons(item, reasons)
    if "waterproof" not in (item["name"] + " ".join(item.get("tags", []))).lower():
        assert "Waterproof: keeps water out." not in kept
    assert "Noise cancelling: blocks noise." in kept and "Nice colour." in kept


# --- the whole loop learns -------------------------------------------------------------

def test_simulated_premium_shoppers_raise_pick_acceptance(fresh_learner, monkeypatch):
    import random
    rng = random.Random(3)
    accepted = []
    reqs = ["earbuds for my commute under 3000", "headphones for office under 6000", "running shoes under 4000",
            "smartwatch for running under 5000", "backpack for college under 3000"]
    for _ in range(150):
        sid = _sid()
        r = advisor.advise(rng.choice(reqs), sid, CATALOG)
        if r["type"] != "recommendation" or len(r["products"]) < 2:
            continue
        pick = next(x["sku"] for x in r["recommendations"] if x.get("recommended"))
        chosen = max(r["products"], key=lambda p: p["price"])
        accepted.append(chosen["sku"] == pick)
        fresh_learner.feedback(r["rec_id"], "choose", chosen["sku"])
    first, last = sum(accepted[:40]) / 40, sum(accepted[-40:]) / 40
    assert last > first
    assert fresh_learner.weights["price_ratio"] > 0
