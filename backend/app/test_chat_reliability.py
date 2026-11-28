"""Reliability tests for the /chat agent's LLM handling (no network)."""
import os
import sys
import uuid

backend_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402

client = TestClient(main.app)


def test_llm_window_keeps_system_prompt_and_starts_on_user_turn():
    history = [{"role": "system", "content": "SYS"}]
    for i in range(40):
        history.append({"role": "user", "content": f"u{i}"})
        history.append({"role": "assistant", "content": None, "tool_calls": [{"id": f"t{i}"}]})
        history.append({"role": "tool", "tool_call_id": f"t{i}", "content": "{}"})
        history.append({"role": "assistant", "content": f"a{i}"})

    window = main._llm_messages(history)
    assert window[0]["role"] == "system"
    assert window[1]["role"] == "user", "window must never open on an orphaned tool exchange"
    assert len(window) <= main.LLM_HISTORY_WINDOW + 1


class _FailingCompletions:
    def create(self, **kwargs):
        raise RuntimeError("simulated Groq rate limit")


class _FailingGroq:
    class chat:  # noqa: N801 - mimic SDK shape
        completions = _FailingCompletions()


def test_groq_failure_falls_back_and_leaves_history_valid(monkeypatch):
    monkeypatch.setattr(main, "groq_client", _FailingGroq())
    sid = f"test_rel_{uuid.uuid4().hex[:8]}"

    r = client.post("/chat", json={"message": "show me running shoes", "session_id": sid})
    assert r.status_code == 200
    assert r.json().get("reply"), "fallback agent must still answer"

    history = main.session_histories[sid]
    # No dangling assistant tool_calls without results, and the fallback reply is recorded.
    assert not any(isinstance(m, dict) and m.get("tool_calls") for m in history)
    assert history[-1]["role"] == "assistant"

    # A second turn in the same session still works.
    r2 = client.post("/chat", json={"message": "show me headphones", "session_id": sid})
    assert r2.status_code == 200 and r2.json().get("reply")
