"""
MCP (Model Context Protocol) server for the commerce tools.

Any MCP-capable agent (Claude, Cursor, open-source agent frameworks) can use the
store's catalog through the same tools the in-app chat and voice agents use.

  * Mounted in the API at  /agent/mcp  (streamable HTTP, stateless JSON).
  * Standalone over stdio for desktop clients:
        cd backend && .venv/Scripts/python -m app.mcp_server
"""
from __future__ import annotations

import contextlib
from typing import Any, Dict, List, Optional

from mcp.server.mcpserver import MCPServer

try:
    from . import commerce_tools as ct
except ImportError:  # running as a top-level module
    import commerce_tools as ct

INSTRUCTIONS = (
    "Tools for an Indian online store (prices in INR, ₹10,000 spend cap per order). "
    "To help a shopper choose, call `recommend` with their own words and keep the returned "
    "session_id for follow-ups via `ask_about_shortlist`. Use `search_products` for exact "
    "lookups and `quote_order` to check an order against guardrails. These tools never "
    "place orders or take payment."
)


class ToolFailed(Exception):
    pass


def _run(name: str, **args: Any) -> Any:
    out = ct.call_tool(name, {k: v for k, v in args.items() if v is not None})
    if not out["ok"]:
        raise ToolFailed(out["error"])
    return out["result"]


# Typed wrappers: MCP derives each tool's input schema from these signatures.
def search_products(query: str, max_price: Optional[float] = None, category: Optional[str] = None,
                    in_stock_only: bool = True, limit: int = 8) -> Dict[str, Any]:
    return _run("search_products", query=query, max_price=max_price, category=category,
                in_stock_only=in_stock_only, limit=limit)


def get_product(sku: str) -> Dict[str, Any]:
    return _run("get_product", sku=sku)


def list_categories() -> Dict[str, Any]:
    return _run("list_categories")


def recommend(request: str, session_id: Optional[str] = None) -> Dict[str, Any]:
    return _run("recommend", request=request, session_id=session_id)


def ask_about_shortlist(message: str, session_id: str) -> Dict[str, Any]:
    return _run("ask_about_shortlist", message=message, session_id=session_id)


def compare_products(skus: List[str]) -> Dict[str, Any]:
    return _run("compare_products", skus=skus)


def check_stock(sku: str, quantity: int = 1) -> Dict[str, Any]:
    return _run("check_stock", sku=sku, quantity=quantity)


def quote_order(sku: str, quantity: int = 1) -> Dict[str, Any]:
    return _run("quote_order", sku=sku, quantity=quantity)


def get_session_context(session_id: str) -> Dict[str, Any]:
    return _run("get_session_context", session_id=session_id)


def build_server() -> MCPServer:
    server = MCPServer(name="agentic-commerce", instructions=INSTRUCTIONS, version="1.0.0")
    for fn in (search_products, get_product, list_categories, recommend, ask_about_shortlist,
               compare_products, check_stock, quote_order, get_session_context):
        server.add_tool(fn, name=fn.__name__, description=ct.TOOLS[fn.__name__]["description"])
    return server


def mount(app) -> None:
    """Serve MCP at /agent/mcp on the FastAPI app and run its session manager
    inside the app's lifespan."""
    server = build_server()
    kwargs: Dict[str, Any] = {"streamable_http_path": "/mcp", "stateless_http": True, "json_response": True}
    try:  # allow the deployed hostname (default protection only allows localhost)
        from mcp.server.transport_security import TransportSecuritySettings
        kwargs["transport_security"] = TransportSecuritySettings(enable_dns_rebinding_protection=False)
    except Exception:
        pass
    sub = server.streamable_http_app(**kwargs)
    app.mount("/agent", sub)

    previous = app.router.lifespan_context

    @contextlib.asynccontextmanager
    async def lifespan(a):
        async with server.session_manager.run():
            async with previous(a) as state:
                yield state

    app.router.lifespan_context = lifespan


if __name__ == "__main__":
    import sys
    # stdout carries the MCP protocol: send the backend's startup logs to stderr.
    with contextlib.redirect_stdout(sys.stderr):
        ct.catalog()
    build_server().run("stdio")
