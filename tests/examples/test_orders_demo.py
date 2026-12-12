"""The example orders MCP server (examples/orders-mcp): its own rules, independent of the platform. Fixed clock."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from mcp import Client
from mcp.server.mcpserver import MCPServer

from iakare_orders_demo.server import build_server

NOW = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)


def server(sandbox: bool = False) -> MCPServer:
    return build_server(clock=lambda: NOW, sandbox=sandbox)


async def call(srv: MCPServer, name: str, **args: Any) -> tuple[bool, Any]:
    async with Client(srv) as client:
        result = await client.call_tool(name, args)
    if result.is_error:
        return False, result.content[0].text  # type: ignore[union-attr]
    return True, result.structured_content


def run(srv: MCPServer, name: str, **args: Any) -> tuple[bool, Any]:
    return asyncio.run(call(srv, name, **args))


def test_annotations_declare_reads_and_writes():
    async def go() -> dict[str, Any]:
        async with Client(server()) as client:
            return {t.name: t.annotations for t in (await client.list_tools()).tools}

    tools = asyncio.run(go())
    assert {n for n, a in tools.items() if a.read_only_hint} == {"my_orders", "get_order", "boleto_copy"}
    assert tools["cancel_order"].destructive_hint is True
    assert tools["create_exchange"].read_only_hint is False
    assert "sandbox_reset" not in tools


def test_customers_see_only_their_orders():
    srv = server()
    ok, mine = run(srv, "my_orders", customer_id="cli-ana")
    assert ok and {o["order_id"] for o in mine["orders"]} == {"P10001", "P10002", "P10003"}
    ok, other = run(srv, "get_order", order_id="P10004", customer_id="cli-ana")
    ok_missing, missing = run(srv, "get_order", order_id="P99999", customer_id="cli-ana")
    assert not ok and not ok_missing
    # Not found and not yours read the same.
    assert other.replace("P10004", "X") == missing.replace("P99999", "X")


def test_boleto_only_for_an_open_boleto():
    srv = server()
    ok, slip = run(srv, "boleto_copy", order_id="P10003", customer_id="cli-ana")
    assert ok and slip["amount_brl"] == 349.0
    ok, msg = run(srv, "boleto_copy", order_id="P10002", customer_id="cli-ana")
    assert not ok and "no open boleto" in msg


def test_cancel_rules_and_idempotency():
    srv = server()
    ok, first = run(srv, "cancel_order", order_id="P10002", customer_id="cli-ana", idempotency_key="key-cancel-1")
    assert ok and first["status"] == "cancelled"
    ok, again = run(srv, "cancel_order", order_id="P10002", customer_id="cli-ana", idempotency_key="key-cancel-1")
    assert ok and again == first
    ok, msg = run(srv, "cancel_order", order_id="P10003", customer_id="cli-ana", idempotency_key="key-cancel-1")
    assert not ok and "different request" in msg
    ok, msg = run(srv, "cancel_order", order_id="P10004", customer_id="cli-bruno", idempotency_key="key-cancel-2")
    assert not ok and "shipped" in msg
    ok, msg = run(srv, "cancel_order", order_id="P10004", customer_id="cli-ana", idempotency_key="key-cancel-3")
    assert not ok and "No order" in msg


def test_exchange_rules():
    srv = server()
    args = {"order_id": "P10001", "sku": "TV-50", "reason": "tela com defeito", "customer_id": "cli-ana"}
    ok, ex = run(srv, "create_exchange", **args, idempotency_key="key-ex-0001")
    assert ok and ex["status"] == "opened"
    ok, again = run(srv, "create_exchange", **args, idempotency_key="key-ex-0001")
    assert ok and again["exchange_id"] == ex["exchange_id"]
    ok, msg = run(srv, "create_exchange", **args, idempotency_key="key-ex-0002")
    assert not ok and "already open" in msg
    ok, msg = run(
        srv, "create_exchange", order_id="P10005", sku="CAD-GAM", reason="quebrou", customer_id="cli-bruno", idempotency_key="key-ex-3"
    )
    assert not ok and "30 days" in msg
    ok, msg = run(
        srv, "create_exchange", order_id="P10002", sku="FONE-BT", reason="nao gostei", customer_id="cli-ana", idempotency_key="key-ex-4"
    )
    assert not ok and "delivered order" in msg
    ok, msg = run(
        srv, "create_exchange", order_id="P10007", sku="TV-50", reason="errado", customer_id="cli-carla", idempotency_key="key-ex-5"
    )
    assert not ok and "no item" in msg


def test_sandbox_reset_restores_the_seed():
    srv = server(sandbox=True)
    assert run(srv, "cancel_order", order_id="P10002", customer_id="cli-ana", idempotency_key="key-cancel-1")[0]
    ok, _ = run(srv, "sandbox_reset")
    assert ok
    ok, order = run(srv, "get_order", order_id="P10002", customer_id="cli-ana")
    assert ok and order["status"] == "paid"
