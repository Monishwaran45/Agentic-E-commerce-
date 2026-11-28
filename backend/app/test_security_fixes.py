"""Regression tests for issues found in the code review and end-to-end run."""
import os
import sys
import uuid

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from fastapi.testclient import TestClient  # noqa: E402

from app import gnani_service as gs, main  # noqa: E402

client = TestClient(main.app)


def _order(sku=None, qty=1, session="sec_" + uuid.uuid4().hex[:6]):
    item = next(i for i in main.catalog if i["stock"] > 10 and i["price"] < 3000) if sku is None else \
        next(i for i in main.catalog if i["sku"] == sku)
    res = client.post("/api/create-order", json={
        "sku": item["sku"], "quantity": qty, "customer_name": "Sec Test", "customer_phone": "9876543210",
        "address_line1": "1 Test St", "city": "Pune", "state": "MH", "pin_code": "411001", "session_id": session,
    }).json()
    return res, item


def test_payment_cannot_be_replayed_against_another_order():
    a, _ = _order()
    b, _ = _order()
    r = client.post("/api/verify-payment", json={
        "order_id": b["order_id"], "razorpay_order_id": a["razorpay_order_id"],
        "razorpay_payment_id": "pay_x", "razorpay_signature": "x"})
    assert r.status_code == 400
    assert main.orders_cache[b["order_id"]]["status"] == "PENDING_PAYMENT"


def test_verifying_twice_takes_stock_only_once():
    o, item = _order(qty=2)
    before = item["stock"]
    body = {"order_id": o["order_id"], "razorpay_order_id": o["razorpay_order_id"],
            "razorpay_payment_id": "pay_demo", "razorpay_signature": "demo"}
    assert client.post("/api/verify-payment", json=body).json()["status"] == "PAID"
    again = client.post("/api/verify-payment", json=body).json()
    assert again.get("already_verified") is True
    assert item["stock"] == before - 2


def test_unsigned_payment_is_rejected_without_a_secret(monkeypatch):
    monkeypatch.setattr(main, "RAZORPAY_KEY_SECRET", "")
    assert main.verify_razorpay_signature("order_1", "pay_1", "anything") is False


def test_negative_quantities_are_rejected():
    assert client.post("/api/verify-stock", json={"sku": "SH001", "quantity": -3}).status_code == 422
    assert client.post("/api/agent/tools/check_stock", json={"sku": "SH001", "quantity": -1}).status_code == 422
    assert client.post("/api/agent/tools/quote_order", json={"sku": "SH001", "quantity": 0}).status_code == 422
    assert client.post("/api/agent/tools/search_products", json={"query": "shoes", "limit": 999}).status_code == 422


def test_hitl_request_needs_explicit_fields():
    assert client.post("/api/recovery/hitl-request", json={}).status_code == 422
    r = client.post("/api/recovery/hitl-request", json={
        "action": "SPEND_CAP_ELEVATION", "requested_amount_minor": 1500000,
        "customer_name": "Asha", "reason": "Laptop purchase above the cap"})
    assert r.status_code == 200 and r.json()["approval"]["id"].startswith("apr_")
    bad = client.post("/api/recovery/hitl-request", json={
        "action": "SPEND_CAP_ELEVATION", "requested_amount_minor": -5, "customer_name": "x", "reason": "abc"})
    assert bad.status_code == 422


def test_wrong_admin_key_is_rejected_even_locally():
    r = client.post("/api/disputes/PP-D-12345/redraft", json={}, headers={"X-Admin-Key": "wrong"})
    assert r.status_code == 401


def test_dispute_actions_need_admin_key_when_configured(monkeypatch):
    monkeypatch.setenv("ADMIN_API_KEY", "k1")
    assert client.post("/api/disputes/simulate-webhook", json={}).status_code == 401
    assert client.post("/api/disputes/PP-D-12345/approve", json={}).status_code == 401


def test_chat_sessions_only_lists_known_ids():
    assert client.get("/api/chat-sessions").json()["sessions"] == []


def test_voice_order_respects_session_budget_and_never_claims_payment(monkeypatch):
    monkeypatch.setattr(gs.GnaniVoiceService, "synthesize", lambda self, text, **kw: {"audio_base64": ""})
    sid = "sec_voice_" + uuid.uuid4().hex[:6]
    item = next(i for i in main.catalog if 4000 < i["price"] < 5000 and i["stock"] > 5)
    first = gs.gnani_service.process_turn(text="buy this", session_id=sid, active_sku=item["sku"])
    assert first["order"]["status"] == "AWAITING_PAYMENT"
    # An unpaid hand-off spends nothing, so it must not shrink the session budget.
    ctx = gs.context_manager.get_or_create(sid)
    assert ctx.remaining_spend_limit() == gs.SPEND_CAP
    # Money already spent this session does count.
    ctx.session_spend = gs.SPEND_CAP - 1000
    blocked = gs.gnani_service.process_turn(text="buy this", session_id=sid, active_sku=item["sku"])
    assert blocked["intent"] == "SPEND_CAP_BLOCKED" and not blocked.get("order")


def test_chat_history_is_saved_once_with_cards_and_only_after_consent(monkeypatch):
    import json as _json
    monkeypatch.setattr(main, "groq_client", None)
    sid = "sec_hist_" + uuid.uuid4().hex[:8]
    client.post("/chat", json={"message": "earbuds for my commute under 3000", "session_id": sid})
    # Not asked yet: nothing is stored.
    assert client.get(f"/api/chat-history/{sid}").json()["messages"] == []
    client.post("/api/chat-history/consent", json={"session_id": sid, "consent": True})
    msgs = client.get(f"/api/chat-history/{sid}").json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]  # one copy, no duplicates
    saved = _json.loads(msgs[1]["content"])
    assert saved["recommendations"] and saved["products"]  # cards survive a reload
    assert "Shortlist shown to the customer" not in saved["text"]  # no internal LLM notes
    client.post("/chat", json={"message": "why your pick?", "session_id": sid})
    assert len(client.get(f"/api/chat-history/{sid}").json()["messages"]) == 4
