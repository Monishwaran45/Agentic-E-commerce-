"""Context-engineering tests: shopper profile memory, reference resolution,
grounded follow-ups, LLM context brief and chat->voice context sharing."""
import os
import sys
import uuid

import pytest

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from fastapi.testclient import TestClient  # noqa: E402

from app import advisor, main  # noqa: E402
from app import gnani_service as gs  # noqa: E402


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(main, "groq_client", None)
    monkeypatch.setattr(gs.GnaniVoiceService, "synthesize", lambda self, text, **kw: {"audio_base64": ""})


client = TestClient(main.app)


def _say(sid, msg):
    r = client.post("/chat", json={"message": msg, "session_id": sid})
    assert r.status_code == 200
    return r.json()


def _sid():
    return f"test_ctx_{uuid.uuid4().hex[:8]}"


def _shortlist(sid, msg="I need earbuds for my daily metro commute under 3000"):
    d = _say(sid, msg)
    assert d["type"] == "recommendation"
    return d


# --- reference resolution ---------------------------------------------------------

def test_ordinal_reference_resolves_to_that_product():
    sid = _sid()
    shown = _shortlist(sid)["products"]
    d = _say(sid, "tell me more about the second one")
    assert d["products"][0]["sku"] == shown[1]["sku"]


def test_cheaper_one_and_your_pick_references():
    sid = _sid()
    d0 = _shortlist(sid)
    shown, recs = d0["products"], d0["recommendations"]
    cheapest = min(shown, key=lambda p: p["price"])["sku"]
    assert _say(sid, "I'll take the cheaper one")["selected_sku"] == cheapest
    pick = next(r["sku"] for r in recs if r.get("recommended"))
    assert _say(sid, "why your pick?")["products"][0]["sku"] == pick


def test_pronoun_follows_the_last_discussed_item_and_unknown_specs_are_admitted():
    sid = _sid()
    _shortlist(sid)
    d = _say(sid, "does it have good battery life?")
    assert d["type"] == "text"
    assert "doesn't give battery life" in d["reply"]  # honest instead of invented


def test_unmatched_reference_asks_which_one_and_learns_nothing():
    sid = _sid()
    _say(sid, "headphones for office under 5000")
    d = _say(sid, "tell me about the navy one")
    assert d["clarify"]["options"] and len(d["clarify"]["options"]) == 3
    assert not any("navy" in c for c in d["context"])


def test_selection_never_places_an_order():
    sid = _sid()
    _shortlist(sid)
    d = _say(sid, "buy the first one")
    assert d["type"] == "selection" and "order" not in d
    assert "checkout" in d["reply"].lower()


# --- grounded follow-ups ----------------------------------------------------------------

def test_suitability_answer_is_grounded_in_listed_features():
    sid = _sid()
    _shortlist(sid)
    d = _say(sid, "is the second one good for the gym?")
    assert d["reply"].startswith("Yes") or "doesn't list" in d["reply"]


def test_compare_explains_differences_and_gives_a_verdict():
    sid = _sid()
    _shortlist(sid)
    d = _say(sid, "compare the first two")
    assert len(d["products"]) == 2
    assert "My call:" in d["reply"]


# --- shopper profile memory -------------------------------------------------------------

def test_profile_survives_topic_switch_and_avoids_are_enforced():
    sid = _sid()
    _say(sid, "I want a gift for my dad, a wallet")
    d = _say(sid, "no leather please")
    assert all("leather" not in (p["name"] + " ".join(p.get("tags") or [])).lower() for p in d["products"])
    d = _say(sid, "now show me watches")
    assert d["type"] == "recommendation"
    assert "gift for dad" in d["context"] and "no leather" in d["context"]
    assert all("leather" not in (p["name"] + " ".join(p.get("tags") or [])).lower() for p in d["products"])


def test_colour_preference_refines_instead_of_being_treated_as_a_question():
    sid = _sid()
    _say(sid, "watch as a gift for my dad")
    d = _say(sid, "something in black")
    assert d["type"] == "recommendation"
    assert "prefers black" in d["context"]


def test_for_myself_overrides_remembered_gift():
    sid = _sid()
    _say(sid, "I want a gift for my dad, a wallet")
    d = _say(sid, "now earbuds for myself")
    assert "gift for dad" not in d["context"]


def test_start_over_clears_memory():
    sid = _sid()
    _say(sid, "I want a gift for my dad, a wallet")
    d = _say(sid, "start over")
    assert d["context"] == [] and not advisor.has_context(sid)


@pytest.mark.parametrize("text,expected", [
    ("no leather please", ["leather"]),
    ("not black, and without rgb", ["black", "rgb"]),
    ("I have no idea", []),
    ("no problem", []),
])
def test_avoid_parsing(text, expected):
    p = advisor.ShopperProfile()
    advisor.update_profile(p, text)
    assert p.avoid == expected


# --- LLM brief and voice sharing ------------------------------------------------------

def test_llm_context_brief_contains_profile_and_exact_shortlist():
    sid = _sid()
    _say(sid, "I want a gift for my dad, a wallet")
    d = _say(sid, "no leather please")
    brief = advisor.context_summary(sid)
    assert "gift for dad" in brief and "no leather" in brief
    for p in d["products"]:
        assert p["sku"] in brief
    msgs = main._with_context_brief([{"role": "system", "content": "SYS"}, {"role": "user", "content": "hi"}], sid)
    assert msgs[0]["content"] == "SYS" and msgs[1]["role"] == "system" and "CONVERSATION CONTEXT" in msgs[1]["content"]
    assert len(msgs) == 3


def test_voice_agent_shares_the_on_screen_shortlist():
    sid = _sid()
    shown = _shortlist(sid)["products"]
    res = gs.gnani_service.process_turn(text="buy the first one", language="en-IN", session_id=sid)
    assert res.get("order"), res["intent"]
    order_sku = (res["order"] or {}).get("sku") or res["products"][0]["sku"]
    assert order_sku == shown[0]["sku"]
