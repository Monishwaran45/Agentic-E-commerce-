"""Regression tests for the Vyora voice agent's multi-turn logic.

TTS is stubbed so these run offline and fast; they exercise the context /
confirmation state machine in GnaniVoiceService.process_turn directly.
"""
import os
import sys
import uuid

import pytest

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from app import gnani_service as gs  # noqa: E402


@pytest.fixture(autouse=True)
def _offline_tts(monkeypatch):
    monkeypatch.setattr(
        gs.GnaniVoiceService,
        "synthesize",
        lambda self, text, **kw: {"audio_base64": "", "provider": "stub"},
    )


def _turn(sid, text, lang="en-IN", active_sku=None):
    return gs.gnani_service.process_turn(text=text, language=lang, session_id=sid, active_sku=active_sku)


def _sid():
    return f"test_voice_{uuid.uuid4().hex[:8]}"


def _order_sku(res):
    order = res.get("order") or {}
    return order.get("sku") or (res.get("products") or [{}])[0].get("sku")


def test_yes_confirms_the_offered_top_pick():
    sid = _sid()
    first = _turn(sid, "show me wireless earbuds")
    assert first["intent"] == "PRODUCT_DISCOVERY"
    offered = first["products"][0]["sku"]

    res = _turn(sid, "yes")
    assert res.get("order"), res["intent"]
    assert _order_sku(res) == offered


def test_this_refers_to_product_open_in_ui_not_stale_context():
    sid = _sid()
    _turn(sid, "जूते दिखाओ", lang="hi-IN")  # context now holds running shoes
    res = _turn(sid, "buy this", active_sku="SH002")  # UI shows Wireless Earbuds
    assert res.get("order"), res["intent"]
    assert _order_sku(res) == "SH002"


def test_bare_yes_without_pending_offer_does_not_search_or_order():
    res = _turn(_sid(), "yes")
    assert res["intent"] == "NO_PENDING_ACTION"
    assert not res.get("order")


def test_ok_inside_a_new_request_is_not_a_confirmation():
    sid = _sid()
    _turn(sid, "show me wireless earbuds")
    res = _turn(sid, "ok show me smartwatches")
    assert not res.get("order"), "a new search must not confirm the earlier offer"
    assert res["intent"] == "PRODUCT_DISCOVERY"
    assert any("watch" in p["name"].lower() for p in res["products"])


def test_no_cancels_pending_offer():
    sid = _sid()
    _turn(sid, "show me wireless earbuds")
    assert _turn(sid, "no")["intent"] == "PENDING_ORDER_CANCELLED"
    res = _turn(sid, "yes")
    assert not res.get("order")


def test_stale_offer_expires(monkeypatch):
    sid = _sid()
    _turn(sid, "show me wireless earbuds")
    ctx = gs.context_manager.get_or_create(sid) if hasattr(gs.context_manager, "get_or_create") else gs.context_manager._sessions[sid]
    ctx.pending_confirmation["timestamp"] -= 3600
    res = _turn(sid, "yes")
    assert not res.get("order")


@pytest.mark.parametrize(
    "text,lang,expect",
    [
        ("ஹெட்ஃபோன் காட்டு", "ta-IN", "headphone"),
        ("मुझे हेडफोन दिखाओ", "hi-IN", "headphone"),
        ("show me smartwatches", "en-IN", "watch"),
    ],
)
def test_multilingual_and_plural_search(text, lang, expect):
    res = _turn(_sid(), text, lang=lang)
    assert res["intent"] == "PRODUCT_DISCOVERY", res["text"]
    assert any(expect in p["name"].lower() for p in res["products"])


def test_spend_cap_blocks_voice_order():
    res = _turn(_sid(), "order 5 smart watch series x")
    assert res["intent"] == "SPEND_CAP_BLOCKED"
    assert not res.get("order")
