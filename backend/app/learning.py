"""
Learning loop for the shopping advisor (online learning-to-rank / contextual bandit).

What it learns
  Which kinds of products shoppers actually choose from a shortlist, as weights
  over interpretable ranking features (use-case fit, price vs budget, value, ...).

How
  * Every shortlist shown is logged as an *impression* with the exact feature
    vector of each item (so updates use what the shopper really saw).
  * Rewards: the shopper chooses an item (click / "I'll take the cheaper one"),
    buys it (stronger), gives thumbs up/down, or rejects the set ("cheaper").
  * Update: pairwise logistic regression - "the chosen item beat the others
    shown with it" - with L2 regularisation and clipped weights.
  * Exploration: per-SKU Beta posteriors (Thompson sampling) add a small,
    bounded bonus so new/rarely-shown products still get a chance.

Safety
  Learning only re-orders products that already passed every hard constraint
  (budget, stock, product type, avoids, spend cap live elsewhere). Influence is
  bounded, can be disabled (ADVISOR_LEARNING=0) and reset, and state is
  persisted atomically to a JSON file.
"""
from __future__ import annotations

import json
import math
import os
import random
import tempfile
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

FEATURE_NAMES = [
    "use_fit",        # listed features that suit the shopper's use case
    "priority_fit",   # listed features that match stated priorities
    "n_features",     # how many explainable features it lists
    "price_ratio",    # price / budget (or / pool median when no budget)
    "is_cheapest",    # cheapest item in the eligible pool
    "value",          # features per 1,000 rupees, normalised
    "low_stock",      # 3 or fewer left
]
DEFAULT_WEIGHTS = {name: 0.0 for name in FEATURE_NAMES}

SIGNAL_REWARD = {"choose": 1.0, "purchase": 2.0, "thumbs_up": 1.0}
NEGATIVE_SIGNALS = {"thumbs_down", "dismiss", "cheaper", "more_options"}

_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.getenv("ADVISOR_MODEL_FILE", os.path.join(_DIR, "ranking_model.json"))
LOG_FILE = os.getenv("ADVISOR_FEEDBACK_LOG", os.path.join(_DIR, "feedback_log.jsonl"))

LEARNING_RATE = 0.15
L2 = 0.01
WEIGHT_CLIP = 3.0
BLEND = float(os.getenv("ADVISOR_LEARNING_BLEND", "1.0"))      # how much learned scores count
EXPLORE_SCALE = float(os.getenv("ADVISOR_EXPLORATION", "0.4"))  # Thompson bonus size
MAX_IMPRESSIONS = 5000


def enabled() -> bool:
    return os.getenv("ADVISOR_LEARNING", "1") != "0"


class RankingLearner:
    def __init__(self, state_file: str = STATE_FILE, log_file: str = LOG_FILE):
        self.state_file = state_file
        self.log_file = log_file
        self.lock = threading.Lock()
        self.weights: Dict[str, float] = dict(DEFAULT_WEIGHTS)
        self.sku_stats: Dict[str, List[float]] = {}   # sku -> [alpha, beta]
        self.impressions: Dict[str, Dict[str, Any]] = {}
        self.counters = {"impressions": 0, "updates": 0, "choices": 0, "pick_accepted": 0,
                         "purchases": 0, "negative": 0}
        self._rng = random.Random()
        self._load()

    # ------------------------------------------------------------- features
    @staticmethod
    def vector(raw: Dict[str, float]) -> List[float]:
        return [float(raw.get(n, 0.0)) for n in FEATURE_NAMES]

    def learned_score(self, raw: Dict[str, float]) -> float:
        if not enabled():
            return 0.0
        return BLEND * sum(self.weights[n] * float(raw.get(n, 0.0)) for n in FEATURE_NAMES)

    def exploration_bonus(self, sku: str) -> float:
        """Thompson sample around the SKU's acceptance rate, centred on its mean so
        well-known items aren't pushed around; unknown items get the widest spread."""
        if not enabled() or EXPLORE_SCALE <= 0:
            return 0.0
        a, b = self.sku_stats.get(sku, [1.0, 1.0])
        sample = self._rng.betavariate(a, b)
        return EXPLORE_SCALE * (sample - a / (a + b))

    # ----------------------------------------------------------- logging
    def log_impression(self, session_id: str, context: Dict[str, Any], items: List[Dict[str, Any]]) -> str:
        """items: [{sku, role, recommended, features:{name: value}}] in display order."""
        rec_id = uuid.uuid4().hex[:12]
        entry = {"rec_id": rec_id, "session_id": session_id, "ts": time.time(), "context": context,
                 "items": items, "resolved": False}
        with self.lock:
            self.impressions[rec_id] = entry
            self.counters["impressions"] += 1
            if len(self.impressions) > MAX_IMPRESSIONS:
                for old in sorted(self.impressions, key=lambda k: self.impressions[k]["ts"])[: len(self.impressions) - MAX_IMPRESSIONS]:
                    self.impressions.pop(old, None)
        self._append_log({"event": "impression", **entry})
        return rec_id

    def find_impression(self, session_id: str, sku: Optional[str] = None) -> Optional[str]:
        """Most recent impression in this session (containing the SKU, if given)."""
        with self.lock:
            cands = [e for e in self.impressions.values() if e["session_id"] == session_id
                     and (sku is None or any(i["sku"] == sku for i in e["items"]))]
        if not cands:
            return None
        return max(cands, key=lambda e: e["ts"])["rec_id"]

    # ----------------------------------------------------------- learning
    def feedback(self, rec_id: str, signal: str, sku: Optional[str] = None) -> Dict[str, Any]:
        with self.lock:
            imp = self.impressions.get(rec_id)
        if not imp:
            return {"ok": False, "reason": "unknown recommendation"}
        self._append_log({"event": "feedback", "rec_id": rec_id, "signal": signal, "sku": sku, "ts": time.time()})
        items = imp["items"]
        chosen = next((i for i in items if i["sku"] == sku), None) if sku else None
        with self.lock:
            if signal in SIGNAL_REWARD and chosen:
                reward = SIGNAL_REWARD[signal]
                # Bandit statistics: chosen item succeeds, the others shown with it fail softly.
                st = self.sku_stats.setdefault(chosen["sku"], [1.0, 1.0])
                st[0] += reward
                for other in items:
                    if other is not chosen:
                        self.sku_stats.setdefault(other["sku"], [1.0, 1.0])[1] += 0.5
                # Pairwise preference updates: chosen beat each other item.
                if not (signal == "purchase" and imp.get("resolved")):
                    x_c = self.vector(chosen["features"])
                    for other in items:
                        if other is chosen:
                            continue
                        diff = [a - b for a, b in zip(x_c, self.vector(other["features"]))]
                        margin = sum(self.weights[n] * d for n, d in zip(FEATURE_NAMES, diff))
                        p = 1.0 / (1.0 + math.exp(-max(-30.0, min(30.0, margin))))
                        for n, d in zip(FEATURE_NAMES, diff):
                            g = reward * (1.0 - p) * d - L2 * self.weights[n]
                            self.weights[n] = max(-WEIGHT_CLIP, min(WEIGHT_CLIP, self.weights[n] + LEARNING_RATE * g))
                    self.counters["updates"] += 1
                if signal in ("choose", "thumbs_up") and not imp.get("resolved"):
                    self.counters["choices"] += 1
                    if chosen.get("recommended"):
                        self.counters["pick_accepted"] += 1
                if signal == "purchase":
                    self.counters["purchases"] += 1
                imp["resolved"] = True
            elif signal in NEGATIVE_SIGNALS:
                self.counters["negative"] += 1
                targets = [chosen] if chosen else [i for i in items if i.get("recommended")]
                for t in targets:
                    self.sku_stats.setdefault(t["sku"], [1.0, 1.0])[1] += 1.0
                if signal == "cheaper":
                    # The set was too expensive: nudge the price preference down, gently.
                    self.weights["price_ratio"] = max(-WEIGHT_CLIP, self.weights["price_ratio"] - LEARNING_RATE * 0.5)
            else:
                return {"ok": False, "reason": f"unsupported signal '{signal}' or missing sku"}
        self._save()
        return {"ok": True, "weights": dict(self.weights)}

    # ----------------------------------------------------------- reporting
    def stats(self) -> Dict[str, Any]:
        with self.lock:
            c = dict(self.counters)
            w = dict(self.weights)
            top = sorted(((s, v[0] / (v[0] + v[1]), v[0] + v[1] - 2) for s, v in self.sku_stats.items()),
                         key=lambda x: -x[2])[:10]
        c["pick_acceptance_rate"] = round(c["pick_accepted"] / c["choices"], 3) if c["choices"] else None
        return {"enabled": enabled(), "counters": c, "weights": {k: round(v, 3) for k, v in w.items()},
                "most_observed_skus": [{"sku": s, "acceptance": round(m, 3), "observations": round(n, 1)} for s, m, n in top]}

    def reset(self) -> None:
        with self.lock:
            self.weights = dict(DEFAULT_WEIGHTS)
            self.sku_stats = {}
            self.impressions = {}
            self.counters = {k: 0 for k in self.counters}
        self._save()

    # ----------------------------------------------------------- persistence
    def _load(self) -> None:
        try:
            with open(self.state_file, encoding="utf-8") as f:
                data = json.load(f)
            self.weights.update({k: float(v) for k, v in data.get("weights", {}).items() if k in self.weights})
            self.sku_stats = {k: [float(a), float(b)] for k, (a, b) in data.get("sku_stats", {}).items()}
            self.counters.update(data.get("counters", {}))
        except FileNotFoundError:
            pass
        except Exception as e:  # corrupt file -> start fresh, never crash the app
            print(f"[learning] could not load model state ({e}); starting fresh")

    def _save(self) -> None:
        with self.lock:
            data = {"weights": self.weights, "sku_stats": self.sku_stats, "counters": self.counters,
                    "saved_at": time.time(), "features": FEATURE_NAMES}
        try:
            d = os.path.dirname(self.state_file) or "."
            fd, tmp = tempfile.mkstemp(dir=d, prefix=".ranking_model.", suffix=".tmp")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(tmp, self.state_file)  # atomic: never leaves a half-written model
        except Exception as e:
            print(f"[learning] could not save model state: {e}")

    def _append_log(self, record: Dict[str, Any]) -> None:
        if not self.log_file:
            return
        try:
            line = json.dumps(record, default=str)
            with self.lock:
                with open(self.log_file, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
        except Exception as e:
            print(f"[learning] feedback log write failed: {e}")


learner = RankingLearner()
