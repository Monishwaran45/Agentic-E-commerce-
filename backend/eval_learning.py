"""
Offline evaluation of the advisor's learning loop with simulated shoppers.

Each simulated shopper has a HIDDEN preference the agent is never told:
  * "bargain"  - picks the cheapest item on the shortlist
  * "premium"  - picks the most expensive item on the shortlist
  * "features" - picks the item with the most listed features (ties -> cheaper)

Every episode: the shopper asks for something, the advisor shows a shortlist,
the shopper chooses (with 10% random noise), and that choice is fed back as a
reward. We measure how often the agent's headline pick was the item the shopper
chose ("pick acceptance") in the first vs. last window of episodes.

This uses an isolated, temporary model so the real learned state is untouched.

    python eval_learning.py            # all personas, 300 episodes each
    python eval_learning.py premium 500
"""
import os
import random
import sys
import tempfile
import uuid

_tmp = tempfile.mkdtemp(prefix="advisor-eval-")
os.environ["ADVISOR_MODEL_FILE"] = os.path.join(_tmp, "model.json")
os.environ["ADVISOR_FEEDBACK_LOG"] = os.path.join(_tmp, "log.jsonl")
os.environ.setdefault("ADVISOR_EXPLORATION", "0.4")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json  # noqa: E402

from app import advisor, learning  # noqa: E402

CATALOG = json.load(open(os.path.join(os.path.dirname(__file__), "app", "catalog.json"), encoding="utf-8"))
REQUESTS = [
    "earbuds for my commute under 3000", "headphones for office under 6000", "smartwatch for running under 5000",
    "running shoes under 4000", "backpack for college under 3000", "yoga mat for a beginner",
    "wallet as a gift under 2000", "water bottle for gym under 1500", "sunglasses for driving",
    "desk lamp for studying", "gaming controller under 5000", "jacket for rain",
]


def choose(persona, products, rng):
    if rng.random() < 0.10:
        return rng.choice(products)
    if persona == "bargain":
        return min(products, key=lambda p: p["price"])
    if persona == "premium":
        return max(products, key=lambda p: p["price"])
    by_sku = {i["sku"]: i for i in CATALOG}
    return max(products, key=lambda p: (len(advisor.features_of(by_sku[p["sku"]])), -p["price"]))


def run(persona, episodes=300, window=60, seed=7):
    learning.learner = learning.RankingLearner(os.environ["ADVISOR_MODEL_FILE"] + persona, os.environ["ADVISOR_FEEDBACK_LOG"])
    learning.learner._rng.seed(seed)
    rng = random.Random(seed)
    accepted = []
    for _ in range(episodes):
        sid = "eval_" + uuid.uuid4().hex[:8]
        res = advisor.advise(rng.choice(REQUESTS), sid, CATALOG)
        if res.get("type") == "text" and res.get("clarify"):
            res = advisor.advise(res["clarify"]["options"][0]["message"], sid, CATALOG)
        if res.get("type") != "recommendation" or len(res["products"]) < 2:
            continue
        pick = next(r["sku"] for r in res["recommendations"] if r.get("recommended"))
        chosen = choose(persona, res["products"], rng)
        accepted.append(1 if chosen["sku"] == pick else 0)
        learning.learner.feedback(res["rec_id"], "choose", chosen["sku"])
    first = sum(accepted[:window]) / max(1, len(accepted[:window]))
    last = sum(accepted[-window:]) / max(1, len(accepted[-window:]))
    w = {k: round(v, 2) for k, v in learning.learner.weights.items() if abs(v) >= 0.05}
    return first, last, len(accepted), w


if __name__ == "__main__":
    personas = [sys.argv[1]] if len(sys.argv) > 1 else ["bargain", "premium", "features"]
    episodes = int(sys.argv[2]) if len(sys.argv) > 2 else 300
    print(f"{'persona':10} {'episodes':>8} {'first-window':>13} {'last-window':>12}  learned weights")
    for p in personas:
        first, last, n, w = run(p, episodes)
        print(f"{p:10} {n:8d} {first:12.0%} {last:12.0%}   {w}")
