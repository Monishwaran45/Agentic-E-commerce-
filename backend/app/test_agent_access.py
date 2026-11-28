"""Agent access layer (REST + MCP) and voice-agent context regressions."""
import os
import sys
import uuid

import pytest

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from fastapi.testclient import TestClient  # noqa: E402

from app import commerce_tools, gnani_service as gs, main  # noqa: E402

client = TestClient(main.app)


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(gs.GnaniVoiceService, "synthesize", lambda self, text, **kw: {"audio_base64": ""})
    monkeypatch.setattr(main, "groq_client", None)


def _sid():
    return f"test_agent_{uuid.uuid4().hex[:8]}"


def _voice(sid, text, **kw):
    return gs.gnani_service.process_turn(text=text, session_id=sid, **kw)


# --- one catalog for every agent ----------------------------------------------------

def test_voice_and_chat_share_one_catalog_object():
    assert gs.get_catalog() is main.catalog is commerce_tools.catalog()


# --- REST tool access -----------------------------------------------------------------

def test_manifest_lists_every_tool_with_a_schema():
    tools = client.get("/api/agent/tools").json()["tools"]
    names = {t["name"] for t in tools}
    assert {"search_products", "recommend", "ask_about_shortlist", "quote_order", "get_product"} <= names
    assert all(t["input_schema"]["type"] == "object" for t in tools)


def test_recommend_then_follow_up_keeps_context():
    r = client.post("/api/agent/tools/recommend", json={"request": "earbuds for my commute under 3000"}).json()
    assert r["ok"]
    res = r["result"]
    sid = res["session_id"]
    if res.get("clarifying_question"):
        res = client.post("/api/agent/tools/ask_about_shortlist",
                          json={"message": res["clarifying_question"]["options"][0], "session_id": sid}).json()["result"]
    assert res["shortlist"] and sum(1 for p in res["shortlist"] if p["recommended"]) == 1
    assert all(p["price"] <= 3000 for p in res["shortlist"])
    f = client.post("/api/agent/tools/ask_about_shortlist", json={"message": "compare them", "session_id": sid}).json()
    assert f["ok"] and len(f["result"]["products"]) >= 2


def test_quote_order_enforces_spend_cap_without_side_effects():
    item = next(i for i in main.catalog if 2000 < i["price"] < 9000 and i["stock"] > 5)
    before = item["stock"]
    q = client.post("/api/agent/tools/quote_order", json={"sku": item["sku"], "quantity": 5}).json()["result"]
    assert q["can_order"] is False and "spend cap" in q["problems"][0]
    assert item["stock"] == before


def test_bad_calls_return_errors_as_data():
    assert client.post("/api/agent/tools/drop_tables", json={}).status_code == 404
    r = client.post("/api/agent/tools/get_product", json={})
    assert r.status_code == 422 and r.json()["ok"] is False
    r = client.post("/api/agent/tools/check_stock", json={"sku": "SH001", "quantity": "lots"})
    assert r.status_code == 422
    r = client.post("/api/agent/tools/get_product", json={"sku": "NOPE"})
    assert r.json()["ok"] is False


def test_llms_txt_describes_access():
    t = client.get("/llms.txt").text
    assert "/agent/mcp" in t and "recommend" in t


def test_mcp_endpoint_lists_and_calls_tools():
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    with TestClient(main.app) as c:  # runs the lifespan, which starts the MCP session manager
        init = c.post("/agent/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                       "clientInfo": {"name": "test", "version": "1"}}})
        assert init.status_code == 200, init.text
        listed = c.post("/agent/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = {t["name"] for t in listed.json()["result"]["tools"]}
        assert "recommend" in names and "quote_order" in names
        called = c.post("/agent/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "check_stock", "arguments": {"sku": "SH001"}}})
        assert "SH001" in called.text


# --- voice agent: context understanding (each was a real failure) ----------------------

def test_voice_never_orders_a_product_the_shopper_did_not_mean():
    sid = _sid()
    first = _voice(sid, "find running shoes under 4000")
    second = _voice(sid, "the second one")
    assert second["products"][0]["sku"] == first["products"][1]["sku"]
    _voice(sid, "make it 2")
    done = _voice(sid, "yes")
    assert done["order"]["sku"] == first["products"][1]["sku"]


def test_voice_uses_the_shortlist_built_in_chat():
    sid = _sid()
    chat = client.post("/chat", json={"message": "earbuds for my commute under 3000", "session_id": sid}).json()
    value_sku = next(r["sku"] for r in chat["recommendations"] if r["role"] == "Best value")
    res = _voice(sid, "order the best value one")
    assert res["order"] and res["order"]["sku"] == value_sku


def test_which_one_is_not_a_greeting_and_budget_is_not_a_limit_question():
    sid = _sid()
    _voice(sid, "show me headphones")
    assert _voice(sid, "which one is best for calls")["intent"] != "GREETING"
    r = _voice(_sid(), "I want a smartwatch but I don't know anything about them, budget 5000")
    assert r["intent"] == "PRODUCT_DISCOVERY"
    assert all(p["price"] <= 5000 for p in r["products"])


def test_refinements_keep_the_topic():
    sid = _sid()
    _voice(sid, "show me backpacks")
    r = _voice(sid, "not leather")
    assert r["products"] and all("leather" not in p["name"].lower() for p in r["products"])
    assert all("backpack" in p["name"].lower() for p in r["products"])
    c = _voice(sid, "something cheaper")
    assert c["intent"] == "PRODUCT_DISCOVERY"
    assert max(p["price"] for p in c["products"]) < max(p["price"] for p in r["products"])


def test_first_one_means_the_card_shown_first():
    sid = _sid()
    r = _voice(sid, "earbuds under 3000")
    first = _voice(sid, "tell me about the first one")
    assert first["products"][0]["sku"] == r["products"][0]["sku"]


def test_unidentifiable_order_asks_instead_of_guessing():
    r = _voice(_sid(), "order it")
    assert not r.get("order")
    assert r["intent"] == "ORDER_FAILED_NO_ITEM"


def test_weak_keyword_match_needs_confirmation():
    sid = _sid()
    r = _voice(sid, "buy shoes")
    assert not r.get("order")
    assert r["intent"] == "ORDER_NEEDS_CONFIRMATION"
    assert _voice(sid, "yes")["order"]


def test_what_should_i_look_for_explains():
    sid = _sid()
    _voice(sid, "I want a smartwatch, budget 5000")
    r = _voice(sid, "what should I look for")
    assert "matters" in r["text"].lower() and not r.get("order")
