"""Test configuration: keep the learning loop deterministic and isolated.

Exploration noise is disabled and the ranking model / feedback log go to a
temp directory, so tests never depend on (or modify) the real learned model.
"""
import os
import tempfile

_tmp = tempfile.mkdtemp(prefix="advisor-test-")
os.environ.setdefault("ADVISOR_EXPLORATION", "0")
os.environ.setdefault("ADVISOR_MODEL_FILE", os.path.join(_tmp, "ranking_model.json"))
os.environ.setdefault("ADVISOR_FEEDBACK_LOG", os.path.join(_tmp, "feedback_log.jsonl"))
