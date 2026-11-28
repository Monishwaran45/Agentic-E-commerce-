"""
One commerce tool layer for every agent.

The chat agent, the Vyora voice agent, external agents over REST and MCP clients
all call these same functions on the same in-memory catalog, so there is one
behaviour to test and one source of truth.

Design rules (agents first, humans second):
  * Every tool has a JSON Schema and returns compact, predictable JSON.
  * Errors are returned as data ({"ok": false, "error": ...}), never raised.
  * Tools are read-only or quote-only. Nothing here spends money: placing an
    order still goes through the guarded checkout (spend cap, stock lock,
    payment verification), which needs a human to pay.
"""
from __future__ import annotations

import sys
import uuid
from typing import Any, Callable, Dict, List, Optional


def _mod(name: str):
    """The live module (the running app's copy, so state like stock is shared)."""
    for key in (f"app.{name}", name):
        if key in sys.modules:
            return sys.modules[key]
    try:
        from importlib import import_module
        return import_module(f"app.{name}")
    except ImportError:
        from importlib import import_module
        return import_module(name)


def catalog() -> List[Dict[str, Any]]:
    return _mod("main").catalog


def _spend_cap() -> float:
    return float(getattr(_mod("main"), "SPEND_CAP", 10000))


PRODUCT_FIELDS = ("sku", "name", "category", "price", "stock", "tags")


def product_card(item: Dict[str, Any]) -> Dict[str, Any]:
    """Compact product record for agents (no UI-only fields)."""
    return {k: item.get(k) for k in PRODUCT_FIELDS}


def _find(sku: str) -> Optional[Dict[str, Any]]:
    sku = (sku or "").strip().upper()
    return next((i for i in catalog() if i.get("sku", "").upper() == sku), None)


# --------------------------------------------------------------------------------------
# Tools
# --------------------------------------------------------------------------------------

def search_products(query: str, max_price: Optional[float] = None, category: Optional[str] = None,
                    in_stock_only: bool = True, limit: int = 8) -> Dict[str, Any]:
    items = _mod("main").search_catalog_items(query, max_price)
    if category:
        c = category.strip().lower()
        items = [i for i in items if i.get("category", "").lower() == c]
    if in_stock_only:
        items = [i for i in items if i.get("stock", 0) > 0]
    limit = max(1, min(int(limit or 8), 50))
    return {"query": query, "total_matches": len(items), "products": [product_card(i) for i in items[:limit]]}


def get_product(sku: str) -> Dict[str, Any]:
    item = _find(sku)
    if not item:
        raise ToolError(f"No product with SKU {sku!r}.")
    out = product_card(item)
    adv = _mod("advisor")
    out["features"] = [{"feature": f["label"], "benefit": f["benefit"]} for f in adv.features_of(item)]
    return out


def list_categories() -> Dict[str, Any]:
    counts: Dict[str, int] = {}
    for i in catalog():
        c = i.get("category") or "uncategorised"
        counts[c] = counts.get(c, 0) + 1
    return {"categories": [{"name": k, "products": v} for k, v in sorted(counts.items(), key=lambda kv: -kv[1])],
            "total_products": len(catalog())}


def _shortlist_payload(res: Dict[str, Any], session_id: str) -> Dict[str, Any]:
    by_sku = {p["sku"]: p for p in res.get("products", [])}
    out: Dict[str, Any] = {"session_id": session_id, "type": res.get("type"), "reply": res.get("reply", "")}
    if res.get("recommendations"):
        out["shortlist"] = [{
            **product_card(by_sku.get(r["sku"], {"sku": r["sku"]})),
            "role": r.get("role"),
            "recommended": bool(r.get("recommended")),
            "reasons": r.get("reasons", []),
            "tradeoff": r.get("tradeoff"),
        } for r in res["recommendations"]]
        out["rec_id"] = res.get("rec_id")
    elif res.get("products"):
        out["products"] = [product_card(p) for p in res["products"]]
    if res.get("clarify"):
        out["clarifying_question"] = {
            "question": res["clarify"].get("question"),
            "options": [o.get("message") for o in res["clarify"].get("options", [])],
        }
    if res.get("guide"):
        out["buying_guide"] = res["guide"]
    if res.get("selected_sku"):
        out["selected_sku"] = res["selected_sku"]
    return out


def recommend(request: str, session_id: Optional[str] = None) -> Dict[str, Any]:
    """Needs-based shortlist (best match / best value / step-up) with reasons."""
    sid = session_id or f"agent_{uuid.uuid4().hex[:12]}"
    res = _mod("advisor").advise(request, sid, catalog())
    return _shortlist_payload(res, sid)


def ask_about_shortlist(message: str, session_id: str) -> Dict[str, Any]:
    """Follow-up about the session's current shortlist: 'why the first one?', 'compare them'."""
    adv = _mod("advisor")
    res = adv.handle_followup(message, session_id) if adv.is_followup(message, session_id) else None
    if res is None:
        res = adv.advise(message, session_id, catalog())
    return _shortlist_payload(res, session_id)


def compare_products(skus: List[str]) -> Dict[str, Any]:
    items = [i for i in (_find(s) for s in skus) if i]
    if len(items) < 2:
        raise ToolError("Give at least two valid SKUs to compare.")
    adv = _mod("advisor")
    return {"products": [{**product_card(i), "features": [f["label"] for f in adv.features_of(i)]} for i in items],
            "cheapest_sku": min(items, key=lambda i: i["price"])["sku"]}


def check_stock(sku: str, quantity: int = 1) -> Dict[str, Any]:
    item = _find(sku)
    if not item:
        raise ToolError(f"No product with SKU {sku!r}.")
    stock = int(item.get("stock", 0))
    return {"sku": item["sku"], "requested": quantity, "available": stock, "in_stock": stock >= max(1, quantity)}


def quote_order(sku: str, quantity: int = 1) -> Dict[str, Any]:
    """Price an order and check every guardrail, with no side effects."""
    item = _find(sku)
    if not item:
        raise ToolError(f"No product with SKU {sku!r}.")
    total = float(item["price"]) * quantity
    cap = _spend_cap()
    problems = []
    if total > cap:
        problems.append(f"total ₹{total:,.0f} exceeds the ₹{cap:,.0f} spend cap")
    if int(item.get("stock", 0)) < quantity:
        problems.append(f"only {item.get('stock', 0)} in stock")
    return {"sku": item["sku"], "name": item["name"], "unit_price": item["price"], "quantity": quantity,
            "total": total, "spend_cap": cap, "can_order": not problems, "problems": problems,
            "next_step": "Checkout requires the shopper to confirm and pay in the storefront."}


def get_session_context(session_id: str) -> Dict[str, Any]:
    """What the agents remember for a session: profile, current search, shortlist."""
    adv = _mod("advisor")
    items, pick = adv.shortlist_for_voice(session_id)
    return {"session_id": session_id, "summary": adv.context_summary(session_id),
            "shortlist": [product_card(i) for i in items], "recommended_sku": pick["sku"] if pick else None}


# --------------------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------------------

class ToolError(Exception):
    pass


S = {"type": "string"}
N = {"type": "number"}
I = {"type": "integer", "minimum": 1, "maximum": 100}

TOOLS: Dict[str, Dict[str, Any]] = {
    "search_products": {
        "fn": search_products,
        "description": "Keyword search over the catalog (name, category, tags, synonyms). Use for exact lookups; use recommend for 'what should I buy'.",
        "input_schema": {"type": "object", "properties": {
            "query": {**S, "description": "e.g. 'wireless earbuds', 'yoga mat'"},
            "max_price": {**N, "minimum": 0, "description": "Maximum price in INR"},
            "category": {**S, "description": "Exact category name from list_categories"},
            "in_stock_only": {"type": "boolean", "default": True},
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 8},
        }, "required": ["query"]},
    },
    "get_product": {
        "fn": get_product,
        "description": "Full record for one SKU, including the features the catalog lists and what they mean.",
        "input_schema": {"type": "object", "properties": {"sku": S}, "required": ["sku"]},
    },
    "list_categories": {
        "fn": list_categories,
        "description": "All catalog categories with product counts.",
        "input_schema": {"type": "object", "properties": {}},
    },
    "recommend": {
        "fn": recommend,
        "description": ("Needs-based recommendation for a shopper who may know nothing about the product: "
                        "reads use case, budget and preferences from plain language and returns a 2-3 item "
                        "shortlist (best match, best value, step-up) with grounded reasons, or one clarifying "
                        "question. Pass the returned session_id on later calls to keep context."),
        "input_schema": {"type": "object", "properties": {
            "request": {**S, "description": "The shopper's words, e.g. 'earbuds for my commute under 3000'"},
            "session_id": {**S, "description": "Optional; reuse to continue a conversation"},
        }, "required": ["request"]},
    },
    "ask_about_shortlist": {
        "fn": ask_about_shortlist,
        "description": "Follow-up on the session's shortlist: 'why your pick?', 'compare the first two', 'something cheaper', 'not leather'.",
        "input_schema": {"type": "object", "properties": {"message": S, "session_id": S}, "required": ["message", "session_id"]},
    },
    "compare_products": {
        "fn": compare_products,
        "description": "Side-by-side comparison of two or more SKUs with their listed features.",
        "input_schema": {"type": "object", "properties": {"skus": {"type": "array", "items": S, "minItems": 2}}, "required": ["skus"]},
    },
    "check_stock": {
        "fn": check_stock,
        "description": "Live stock for a SKU.",
        "input_schema": {"type": "object", "properties": {"sku": S, "quantity": I}, "required": ["sku"]},
    },
    "quote_order": {
        "fn": quote_order,
        "description": "Price an order and run every guardrail (spend cap, stock) without placing it.",
        "input_schema": {"type": "object", "properties": {"sku": S, "quantity": I}, "required": ["sku"]},
    },
    "get_session_context": {
        "fn": get_session_context,
        "description": "What the agents remember for a session (shared by chat and voice): profile, current search, shortlist.",
        "input_schema": {"type": "object", "properties": {"session_id": S}, "required": ["session_id"]},
    },
}

_TYPES: Dict[str, Callable[[Any], bool]] = {
    "string": lambda v: isinstance(v, str),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
}


def manifest() -> List[Dict[str, Any]]:
    return [{"name": n, "description": t["description"], "input_schema": t["input_schema"]} for n, t in TOOLS.items()]


def call_tool(name: str, args: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Validate and run a tool. Always returns {"ok": bool, "result"|"error": ...}."""
    tool = TOOLS.get(name)
    if not tool:
        return {"ok": False, "error": f"Unknown tool {name!r}. Available: {', '.join(TOOLS)}"}
    args = dict(args or {})
    schema = tool["input_schema"]
    props = schema.get("properties", {})
    unknown = [k for k in args if k not in props]
    if unknown:
        return {"ok": False, "error": f"Unknown argument(s): {', '.join(unknown)}"}
    missing = [k for k in schema.get("required", []) if args.get(k) in (None, "")]
    if missing:
        return {"ok": False, "error": f"Missing required argument(s): {', '.join(missing)}"}
    for k, v in args.items():
        t = props[k].get("type")
        if v is not None and t in _TYPES and not _TYPES[t](v):
            return {"ok": False, "error": f"Argument {k!r} must be of type {t}"}
        if t == "string" and isinstance(v, str) and len(v) > 2000:
            return {"ok": False, "error": f"Argument {k!r} is too long"}
        if t in ("number", "integer") and v is not None:
            lo, hi = props[k].get("minimum"), props[k].get("maximum")
            if (lo is not None and v < lo) or (hi is not None and v > hi):
                return {"ok": False, "error": f"Argument {k!r} must be between {lo if lo is not None else '-inf'} and {hi if hi is not None else 'inf'}"}
        if t == "array" and v is not None and len(v) < props[k].get("minItems", 0):
            return {"ok": False, "error": f"Argument {k!r} needs at least {props[k]['minItems']} items"}
    try:
        return {"ok": True, "result": tool["fn"](**args)}
    except ToolError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:  # tools must never crash the calling agent
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
