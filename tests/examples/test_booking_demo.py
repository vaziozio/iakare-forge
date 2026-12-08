"""The example booking MCP server (BACKLOG M3-14): its own rules, independent of the platform. Fixed clock:
Tuesday 2026-12-08 12:00 UTC = 09:00 in America/Sao_Paulo."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from mcp import Client
from mcp.server.mcpserver import MCPServer

from iakare_booking_demo.server import build_server

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
PHONE = "+55 11 90000-0001"


def server(now: datetime = NOW) -> MCPServer:
    return build_server(clock=lambda: now)


async def call(srv: MCPServer, name: str, **args: Any) -> tuple[bool, Any]:
    async with Client(srv) as client:
        result = await client.call_tool(name, args)
    if result.is_error:
        return False, result.content[0].text  # type: ignore[union-attr]
    return True, result.structured_content


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def book(srv: MCPServer, start: str = "2026-12-09T10:00", key: str = "key-0001", **over: Any) -> tuple[bool, Any]:
    args = {
        "service_id": "manicure",
        "staff_id": "ana",
        "start": start,
        "customer_name": "Test Customer",
        "customer_phone": PHONE,
        "idempotency_key": key,
    } | over
    return run(call(srv, "book", **args))


def test_annotations_declare_reads_and_writes():
    async def go() -> dict[str, Any]:
        async with Client(server()) as client:
            return {t.name: t.annotations for t in (await client.list_tools()).tools}

    tools = run(go())
    assert {n for n, a in tools.items() if a.read_only_hint} == {"list_services", "find_slots", "my_bookings"}
    assert tools["book"].read_only_hint is False and tools["book"].destructive_hint is False
    assert tools["cancel"].destructive_hint is True


def test_slots_respect_opening_hours_the_clock_and_bookings():
    srv = server()
    ok, today = run(call(srv, "find_slots", date="2026-12-08", service_id="manicure", staff_id="ana"))
    assert ok and today["slots"][0]["start"] == "2026-12-08T09:30"  # 09:00 is now, not in the future
    ok, sunday = run(call(srv, "find_slots", date="2026-12-13", service_id="manicure"))
    assert sunday["slots"] == [] and "closed" in sunday["note"]
    ok, saturday = run(call(srv, "find_slots", date="2026-12-12", service_id="gel", staff_id="bia"))
    assert saturday["slots"][-1]["start"] == "2026-12-12T12:30"  # 90 min must end by 14:00
    assert book(srv)[0]
    ok, wed = run(call(srv, "find_slots", date="2026-12-09", service_id="manicure", staff_id="ana"))
    starts = {s["start"] for s in wed["slots"]}
    assert "2026-12-09T10:00" not in starts and "2026-12-09T09:30" not in starts  # 45 min would overlap 10:00
    assert "2026-12-09T09:00" in starts and "2026-12-09T11:00" in starts


def test_booking_is_idempotent_and_never_double_books():
    srv = server()
    ok, first = book(srv)
    assert ok and first["status"] == "booked" and first["start"] == "2026-12-09T10:00"
    ok, again = book(srv)
    assert ok and again["booking_id"] == first["booking_id"]  # same key, same request: same booking
    ok, err = book(srv, key="key-0002")
    assert not ok and "no longer free" in err
    ok, err = book(srv, key="key-0001", start="2026-12-09T11:00")
    assert not ok and "different request" in err
    ok, mine = run(call(srv, "my_bookings", customer_phone="5511900000001"))
    assert [b["booking_id"] for b in mine["bookings"]] == [first["booking_id"]]


def test_booking_rules():
    srv = server()
    assert "past" in book(srv, start="2026-12-08T08:00")[1]
    assert "opening hours" in book(srv, start="2026-12-09T17:30")[1]  # 45 min past 18:00
    assert "opening hours" in book(srv, start="2026-12-09T10:15")[1]
    assert "Unknown service" in book(srv, service_id="massage")[1]
    assert "Unknown staff" in book(srv, staff_id="zoe")[1]


def test_cancel_needs_the_same_phone_and_is_idempotent():
    srv = server()
    _, booking = book(srv)
    bid = booking["booking_id"]
    ok, err = run(call(srv, "cancel", booking_id=bid, customer_phone="+55 11 90000-9999", idempotency_key="cancel-001"))
    assert not ok and "No booking" in err
    ok, done = run(call(srv, "cancel", booking_id=bid, customer_phone=PHONE, idempotency_key="cancel-002"))
    assert ok and done["status"] == "cancelled"
    ok, again = run(call(srv, "cancel", booking_id=bid, customer_phone=PHONE, idempotency_key="cancel-002"))
    assert ok and again["status"] == "cancelled"
    assert book(srv, key="key-0003")[0]  # the time is free again


def test_sandbox_reset_exists_only_in_sandbox_mode_and_resets_data_and_clock():
    async def names(srv: MCPServer) -> set[str]:
        async with Client(srv) as client:
            return {t.name for t in (await client.list_tools()).tools}

    assert "sandbox_reset" not in run(names(server()))
    srv = build_server(clock=lambda: NOW, sandbox=True)
    assert book(srv)[0]
    ok, out = run(call(srv, "sandbox_reset", now="2026-12-10T08:00:00-03:00"))
    assert ok and out["now"] == "2026-12-10T08:00"
    assert run(call(srv, "my_bookings", customer_phone=PHONE))[1]["bookings"] == []
    assert not book(srv, key="key-0002")[0]  # 2026-12-09 is in the past on the new clock
    assert not run(call(srv, "sandbox_reset", now="2026-12-10T08:00"))[0]  # an offset is required
