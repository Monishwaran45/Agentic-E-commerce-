"""Tests for the shopping advisor (need -> explained shortlist)."""
import json
import os
import sys
import uuid

import pytest

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from fastapi.testclient import TestClient  # noqa: E402

from app import advisor  # noqa: E402
from app import main  # noqa: E402

CATALOG = json.load(open(os.path.join(os.path.dirname(__file__), "catalog.json"), encoding="utf-8"))
client = TestClient(main.app)


def _sid():
    return f"test_adv_{uuid.uuid4().hex[:8]}"


# --- requirement parsing ----------------------------------------------------

@pytest.mark.parametrize("text,lo,hi", [
    ("earbuds under 3000", None, 3000),
    ("under ₹2,500 please", None, 2500),
    ("budget 3k", None, 3000),
    ("between 2000 and 4000", 2000, 4000),
    ("around 5000", 3500, 5750),
    ("2 pairs of socks", None, None),  # a quantity is not a budget
])
def test_budget_parsing(text, lo, hi):
    assert advisor.parse_budget(text) == (lo, hi)


def test_parses_type_use_case_and_priority():
    r = advisor.parse_requirements("comfortable headphones for office calls under 5000")
    assert r.product_type == "headphones"
    assert "office" in r.use_cases
    assert "comfort" in r.priorities
    assert r.budget_max == 5000


@pytest.mark.parametrize("msg,expected", [
    ("I need earbuds for my commute", True),
    ("suggest something for gym under 2000", True),
    ("I don't know what to buy", True),
    ("compare two shirts", False),          # compare flow
    ("buy SH001 quantity 1", False),         # explicit order
    ("buy the first one", False),            # order of an already-shown item
    ("hello", False),
])
def test_routing(msg, expected):
    assert advisor.is_recommendation_request(msg) is expected


# --- recommendations ----------------------------------------------------------

def test_specific_need_returns_explained_shortlist_within_budget():
    r = advisor.advise("I need earbuds for my daily metro commute under 3000", _sid(), CATALOG)
    assert r["type"] == "recommendation"
    assert 1 <= len(r["products"]) <= 3
    assert all(p["price"] <= 3000 and p["stock"] > 0 for p in r["products"])
    assert all("earbud" in p["name"].lower() for p in r["products"])
    roles = [x["role"] for x in r["recommendations"]]
    assert "Best match" in roles
    # Display order: the headline pick comes first, so "the first one" means the first card.
    assert r["recommendations"][0].get("recommended")
    assert [p["sku"] for p in r["products"]] == [x["sku"] for x in r["recommendations"]]
    # Each pick is explained, and exactly one is the headline recommendation.
    assert all(x["reasons"] and x["price_note"] for x in r["recommendations"])
    assert sum(1 for x in r["recommendations"] if x.get("recommended")) == 1
    assert "noise cancelling" in r["reply"].lower()  # the commute-relevant feature is called out
    assert r["guide"] and "commute" in r["guide"]["look_for"]


def test_shortlist_has_no_colour_duplicates_and_distinct_choices():
    r = advisor.advise("running shoes under 3000", _sid(), CATALOG)
    by_sku = {p["sku"]: p for p in CATALOG}
    bases = [advisor._base_name(by_sku[p["sku"]]) for p in r["products"]]
    assert len(bases) == len(set(bases))
    prices = [p["price"] for p in r["products"]]
    assert len(set(prices)) == len(prices)


def test_claims_only_come_from_product_name_or_tags():
    r = advisor.advise("smartwatch for running under 4000", _sid(), CATALOG)
    by_sku = {p["sku"]: p for p in CATALOG}
    for rec in r["recommendations"]:
        item = by_sku[rec["sku"]]
        text = (item["name"] + " " + " ".join(item.get("tags", []))).lower()
        for reason in rec["reasons"]:
            label = reason.split(":")[0].lower()
            feat = next((f for f in advisor.FEATURES if f["label"].lower() == label), None)
            if feat:
                assert any(m in text.replace("_", " ") for m in feat["match"]), (label, item["name"])
        assert "titanium" not in " ".join(rec["reasons"]).lower()


def test_vague_request_asks_one_question_then_recommends():
    sid = _sid()
    first = advisor.advise("I want headphones", sid, CATALOG)
    assert first["type"] == "text" and first["clarify"]["options"]
    second = advisor.advise("for office calls", sid, CATALOG)
    assert second["type"] == "recommendation"
    assert all("headphone" in p["name"].lower() for p in second["products"])


def test_use_case_only_asks_for_item_type_with_options():
    r = advisor.advise("suggest something for gym under 2000", _sid(), CATALOG)
    assert r["type"] == "text"
    labels = [o["label"].lower() for o in r["clarify"]["options"]]
    assert "earbuds" in labels
    # the option messages carry the budget forward
    assert all("2,000" in o["message"] for o in r["clarify"]["options"])


def test_impossible_budget_is_explained_not_silently_ignored():
    r = advisor.advise("smartwatch under 500", _sid(), CATALOG)
    assert r["type"] == "recommendation"
    assert "couldn't find" in r["reply"].lower() and "₹500" in r["reply"]


def test_cheaper_follow_up_lowers_prices():
    sid = _sid()
    first = advisor.advise("earbuds for the gym under 3000", sid, CATALOG)
    cheapest = min(p["price"] for p in first["products"])
    second = advisor.advise("show me cheaper options", sid, CATALOG)
    assert second["type"] == "recommendation"
    assert all(p["price"] < cheapest for p in second["products"])


def test_no_budget_prefers_mid_priced_over_most_expensive():
    r = advisor.advise("headphones for studying", _sid(), CATALOG)
    pool = [p["price"] for p in advisor.candidates(CATALOG, advisor.parse_requirements("headphones for studying"))]
    best_price = r["products"][0]["price"]
    assert best_price < max(pool)


# --- endpoint integration -------------------------------------------------------

def test_chat_endpoint_returns_recommendation_and_records_skus_for_follow_up():
    sid = _sid()
    res = client.post("/chat", json={"message": "earbuds for my commute under 3000", "session_id": sid})
    assert res.status_code == 200
    data = res.json()
    assert data["type"] == "recommendation" and data["recommendations"]
    note = main.session_histories[sid][-1]["content"]
    assert data["recommendations"][0]["sku"] in note  # LLM can resolve "buy the first one"


# --- reliability regressions ------------------------------------------------------

@pytest.mark.parametrize("msg,expected_type", [
    ("earbudz under 3000", "earbuds"),
    ("ear buds for running", "earbuds"),
    ("hedphones for office", "headphones"),
    ("smartwatchs for running", "smartwatch"),
    ("back pack for college", "backpack"),
])
def test_typos_and_spacing_variants_are_understood(msg, expected_type):
    assert advisor.parse_requirements(msg).product_type == expected_type


def test_common_words_are_not_autocorrected_into_products():
    for msg in ["please suggest something under budget", "actually show me better options"]:
        t = advisor.normalise_text(msg)
        assert t.strip() == " ".join(msg.lower().split())


def test_plural_topic_switch_replaces_previous_product():
    sid = _sid()
    advisor.advise("earbuds for gym under 2000", sid, CATALOG)
    r = advisor.advise("actually show me backpacks for college", sid, CATALOG)
    if r["type"] == "text":  # one clarifying question allowed
        r = advisor.advise(r["clarify"]["options"][0]["message"], sid, CATALOG)
    assert r["type"] == "recommendation"
    assert all("backpack" in p["name"].lower() or "bag" in p["name"].lower() for p in r["products"])


def test_unrelated_question_after_shortlist_is_not_answered_with_stale_shortlist():
    sid = _sid()
    advisor.advise("running shoes under 3000", sid, CATALOG)
    assert advisor.is_recommendation_request("what is your refund policy", advisor.has_context(sid)) is False


def test_recommendation_is_fast_once_warm():
    import time
    advisor.warm_up(CATALOG)
    t = time.time()
    for m in ["earbuds for gym under 2000", "headphones for office", "yoga mat for a beginner"]:
        advisor.advise(m, _sid(), CATALOG)
    assert (time.time() - t) / 3 < 0.25


def test_concurrent_requests_in_one_session_do_not_crash_or_corrupt_state():
    import concurrent.futures as cf
    sid = _sid()
    msgs = ["earbuds under 3000", "cheaper", "more options", "for gym"] * 8
    with cf.ThreadPoolExecutor(max_workers=12) as ex:
        results = list(ex.map(lambda m: advisor.advise(m, sid, CATALOG), msgs))
    assert all(r["type"] in ("recommendation", "text") and r["reply"] for r in results)
    final = advisor.advise("earbuds for gym under 2000", sid, CATALOG)
    assert final["type"] == "recommendation"
    assert all(p["price"] <= 2000 for p in final["products"])


def test_garbage_inputs_never_raise():
    for msg in ["🙂🙂", "under", "under ₹", "earbuds under -500", "earbuds under 0",
                "earbuds under 99999999999999999999", "<script>x</script> earbuds", "a" * 1999,
                "मुझे 2000 के अंदर ईयरबड्स चाहिए"]:
        r = advisor.advise(msg, _sid(), CATALOG)
        assert isinstance(r.get("reply"), str) and r["reply"]


def test_session_memory_is_bounded(monkeypatch):
    monkeypatch.setattr(advisor, "_STATE_MAX_SESSIONS", 50)
    for _ in range(120):
        advisor._state(_sid())
    assert len(advisor._STATE) <= 51
