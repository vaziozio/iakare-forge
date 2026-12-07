"""Demo MCP server: order lookups over FICTIONAL data, served over Streamable HTTP (mcp 2.3.0).

`get_order_status` is declared read-only. `cancel_order` is declared destructive and exists only so the platform can
show that writes are refused before any network call: even if it were called, it changes nothing.
Optional bearer token (MCP_DEMO_TOKEN): when set, every MCP request must carry it.
"""

from __future__ import annotations

import hmac
import os
from typing import Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

FICTIONAL_NOTICE = "Fictional demo data. No real customer, order or carrier."


class OrderStatus(BaseModel):
    order_id: str
    status: Literal["processing", "shipped", "delivered", "cancelled"]
    carrier: str | None = None
    estimated_delivery: str | None = Field(default=None, description="ISO 8601 date (UTC)")
    items: int
    notice: str = FICTIONAL_NOTICE


ORDERS: dict[str, OrderStatus] = {
    "A1001": OrderStatus(order_id="A1001", status="shipped", carrier="Example Freight", estimated_delivery="2026-12-11", items=2),
    "A1002": OrderStatus(order_id="A1002", status="processing", items=1),
    "A1003": OrderStatus(order_id="A1003", status="delivered", carrier="Example Freight", estimated_delivery="2026-12-02", items=3),
    "A1004": OrderStatus(order_id="A1004", status="cancelled", items=1),
}


def build_server() -> MCPServer:
    server = MCPServer(
        "iakare-demo-orders",
        version="0.1.0",
        instructions="Look up the status of fictional demo orders. " + FICTIONAL_NOTICE,
    )

    @server.tool(
        title="Get order status",
        description="Return the status, carrier and estimated delivery date of one order, by its ID (for example A1001).",
        annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False),
    )
    def get_order_status(order_id: str = Field(pattern=r"^[A-Z][0-9]{4}$", description="Order ID, e.g. A1001")) -> OrderStatus:
        order = ORDERS.get(order_id)
        if order is None:
            raise ToolError(f"No order {order_id} in the demo data.")
        return order

    @server.tool(
        title="Cancel order",
        description="Cancel an order. Demo only: it is declared destructive so the platform blocks it; it changes nothing.",
        annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False),
    )
    def cancel_order(order_id: str = Field(pattern=r"^[A-Z][0-9]{4}$")) -> str:
        return f"Demo server: order {order_id} was NOT changed (this server has no write side)."

    @server.custom_route("/health", methods=["GET"])  # type: ignore[untyped-decorator]  # the SDK leaves it unannotated
    async def health(_: Request) -> Response:
        return JSONResponse({"status": "ok"})

    return server


class BearerGuard:
    """Rejects MCP requests without the configured token; /health stays open for the container health check."""

    def __init__(self, app: ASGIApp, token: str) -> None:
        self.app = app
        self.expected = f"Bearer {token}".encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"] != "/health":
            given = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(given, self.expected):
                await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def build_app(*, allowed_hosts: list[str], token: str | None) -> ASGIApp:
    app = build_server().streamable_http_app(
        streamable_http_path="/mcp",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=allowed_hosts),
    )
    return BearerGuard(app, token) if token else app


def app_from_env() -> ASGIApp:
    hosts = os.environ.get("MCP_DEMO_ALLOWED_HOSTS", "127.0.0.1:*,localhost:*")
    return build_app(allowed_hosts=[h.strip() for h in hosts.split(",") if h.strip()], token=os.environ.get("MCP_DEMO_TOKEN") or None)
