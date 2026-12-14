"""The example expenses MCP server (examples/expenses-mcp): its own rules, independent of the platform. Fixed clock."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from mcp import Client
from mcp.server.mcpserver import MCPServer

from iakare_expenses_demo.server import build_server

NOW = datetime(2026, 12, 10, 15, 0, tzinfo=UTC)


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


def create(srv: MCPServer, **over: Any) -> tuple[bool, Any]:
    args: dict[str, Any] = {
        "receipt_id": "R-2001", "category": "alimentacao", "city": "São Paulo", "units": 1, "amount_receipt_brl": 72.5,
        "amount_approved_brl": 72.5, "rule": "R4", "description": "Almoço com cliente", "employee_id": "fun-ana",
        "idempotency_key": "key-launch-1",
    }  # fmt: skip
    return run(srv, "expenses_create", **(args | over))


NAMES = {"fun-ana": "Ana Ribeiro", "fun-bruno": "Bruno Costa"}


def quote(srv: MCPServer, receipt_id: str = "R-2001", receipt_date: str = "2026-11-18", **args: Any) -> tuple[bool, Any]:
    """expenses_limit for a receipt in the employee's own name, dated within the deadline unless told otherwise."""
    receipt = {"name_on_receipt": NAMES[args["employee_id"]], "issuer_cnpj": "11.222.333/0001-81", "items": ["Almoço"]}
    return run(srv, "expenses_limit", receipt_id=receipt_id, receipt_date=receipt_date, **(receipt | args))


def test_annotations_declare_reads_and_writes():
    async def go() -> dict[str, Any]:
        async with Client(server()) as client:
            return {t.name: t.annotations for t in (await client.list_tools()).tools}

    tools = asyncio.run(go())
    assert {n for n, a in tools.items() if a.read_only_hint} == {"expenses_read", "expenses_limit"}
    assert {n for n, a in tools.items() if not a.read_only_hint} == {"expenses_create", "expenses_approve"}


def test_limit_is_the_rule_the_erp_enforces():
    srv = server()
    # Within the limit: São Paulo food for an Analista is R$ 90.00 a day.
    ok, q = quote(srv, category="alimentacao", city="São Paulo/SP", units=1, amount_receipt_brl=72.5, employee_id="fun-ana")
    assert ok and q["table_row"] == "São Paulo" and q["limit_per_unit_brl"] == 90.0
    assert q["amount_approved_brl"] == 72.5 and q["goes_to_manager"] is False and q["rule"] == "R4"
    # Above the limit: capped, and the manager decides.
    ok, q = quote(srv, category="transporte", city="São Paulo", units=1, amount_receipt_brl=145.3, employee_id="fun-ana")
    assert ok and q["amount_approved_brl"] == 120.0 and q["goes_to_manager"] is True and q["rule"] == "R4, R5"
    # The role comes from the ERP: the same receipt for a Coordenador in Rio.
    ok, q = quote(
        srv, receipt_id="R-2099", category="alimentacao", city="Rio de Janeiro", units=1, amount_receipt_brl=98.4, employee_id="fun-bruno"
    )
    assert ok and q["role"] == "Coordenador" and q["limit_per_unit_brl"] == 110.0 and q["amount_approved_brl"] == 98.4
    # A city outside the listed capitals falls in "Demais cidades".
    ok, q = quote(srv, category="hospedagem", city="Curitiba", units=2, amount_receipt_brl=600.0, employee_id="fun-ana")
    assert ok and q["table_row"] == "Demais cidades" and q["cap_brl"] == 500.0 and q["amount_approved_brl"] == 500.0
    assert q["reimbursable"] is True and q["refused_by"] == []
    # Launching what the quote says is accepted.
    ok, done = create(srv, receipt_id="R-2003", category="transporte", amount_receipt_brl=145.3, amount_approved_brl=120.0, rule="R4, R5")
    assert ok and done["status"] == "pending_manager"


def test_the_erp_refuses_late_foreign_and_duplicate_receipts_before_any_proposal():
    """R3, R7 and R8 are decided by the ERP from what the receipt says, not by the model (fixed clock: 2026-12-10)."""
    srv = server()
    base = {"category": "alimentacao", "city": "São Paulo", "units": 1, "amount_receipt_brl": 72.5, "employee_id": "fun-ana"}
    ok, q = quote(srv, receipt_date="2026-10-11", **base)  # 60 days: still within the deadline
    assert ok and q["reimbursable"] is True and q["amount_approved_brl"] == 72.5
    ok, q = quote(srv, receipt_date="2026-10-10", **base)  # 61 days
    assert ok and q["reimbursable"] is False and q["rule"] == "R3" and q["amount_approved_brl"] == 0.0
    assert "61 days" in q["refused_by"][0]
    ok, q = quote(srv, name_on_receipt="  ANA ribeiro ", **base)  # case and spacing do not matter
    assert ok and q["reimbursable"] is True
    ok, q = quote(srv, name_on_receipt="Rafael Torres", **base)
    assert ok and q["reimbursable"] is False and q["rule"] == "R7"
    ok, _ = create(srv)  # R-2001 launched
    ok, q = quote(srv, **base)
    assert ok and q["reimbursable"] is False and q["rule"] == "R8" and "D-" in q["refused_by"][0]
    ok, q = quote(srv, receipt_date="2026-01-02", name_on_receipt="Rafael Torres", **base)
    assert q["rule"] == "R3, R7, R8" and len(q["refused_by"]) == 3


def test_the_erp_refuses_receipts_without_cnpj_or_with_non_reimbursable_items():
    """R2 and R6: the agent copies the CNPJ and item lines; the ERP decides, in either language."""
    srv = server()
    base = {"category": "alimentacao", "city": "São Paulo", "units": 1, "amount_receipt_brl": 84.0, "employee_id": "fun-ana"}
    ok, q = quote(srv, issuer_cnpj=None, **base)
    assert ok and q["reimbursable"] is False and q["rule"] == "R2"
    ok, q = quote(srv, issuer_cnpj="sem CNPJ", **base)
    assert q["rule"] == "R2"
    for items, kind in [
        (["6 x Chope 300 ml"], "alcoholic drink"),
        (["6 x Draft beer 300 ml"], "alcoholic drink"),
        (["2 x Ingresso de cinema"], "leisure"),
        (["Traffic fine (speeding) with a rental car"], "fine"),
        (["Almoço", "Caipirinha"], "alcoholic drink"),
    ]:
        ok, q = quote(srv, items=items, **base)
        assert ok and q["reimbursable"] is False and q["rule"] == "R6" and kind in q["refused_by"][0], items
    for items in (["Almoço", "Sobremesa e café"], ["Dessert and coffee"], ["Ride airport → downtown"], ["Corridas do dia 05/12"]):
        ok, q = quote(srv, items=items, **base)
        assert ok and q["reimbursable"] is True, items


def test_launch_rules_and_idempotency():
    srv = server()
    ok, first = create(srv)
    assert ok and first["status"] == "approved"
    ok, again = create(srv)
    assert ok and again == first
    ok, msg = create(srv, idempotency_key="key-launch-2")
    assert not ok and "already launched (R8)" in msg
    ok, msg = create(srv, receipt_id="R-2002", amount_receipt_brl=72.5, amount_approved_brl=80.0, idempotency_key="key-launch-3")
    assert not ok and "above the receipt total" in msg
    ok, msg = create(srv, receipt_id="R-2005", category="hospedagem", city="Brasília", amount_receipt_brl=410.0,
                     amount_approved_brl=410.0, idempotency_key="key-launch-4")  # fmt: skip
    assert not ok and "above the limit" in msg


def test_employees_see_only_their_expenses_and_managers_decide():
    srv = server()
    ok, other = run(srv, "expenses_read", expense_id="D-9002", employee_id="fun-ana")
    ok_missing, missing = run(srv, "expenses_read", expense_id="D-9999", employee_id="fun-ana")
    assert not ok and not ok_missing
    assert other.replace("D-9002", "X") == missing.replace("D-9999", "X")
    ok, me = run(srv, "expenses_read", employee_id="fun-ana")
    assert ok and "529.982.247-25" not in str(me)
    ok, msg = run(
        srv, "expenses_approve", expense_id="D-9001", decision="approve", employee_id="ger-patricia", idempotency_key="key-decide-1"
    )
    assert not ok and "waiting for your approval" in msg
    ok, done = run(
        srv, "expenses_approve", expense_id="D-9001", decision="approve", employee_id="ger-marcos", idempotency_key="key-decide-2"
    )
    assert ok and done["status"] == "approved" and done["decided_by"] == "ger-marcos"


def test_sandbox_reset_only_in_sandbox():
    async def names(srv: MCPServer) -> set[str]:
        async with Client(srv) as client:
            return {t.name for t in (await client.list_tools()).tools}

    assert "sandbox_reset" not in asyncio.run(names(server()))
    srv = server(sandbox=True)
    assert "sandbox_reset" in asyncio.run(names(srv))
    create(srv)
    ok, _ = run(srv, "sandbox_reset")
    ok2, again = create(srv, idempotency_key="key-launch-9")
    assert ok and ok2 and again["receipt_id"] == "R-2001"


def test_one_expense_by_its_receipt_number_with_its_trail():
    srv = server()
    ok, out = run(srv, "expenses_read", receipt_id="r-1990", employee_id="fun-ana")
    mine = out.get("result", out)  # the tool returns a statement or one expense: the union comes wrapped
    assert ok and mine["expense_id"] == "D-9001" and mine["status"] == "pending_manager" and mine["rule"] == "R4, R5"
    ok, out = run(srv, "expenses_read", receipt_id="R-1990", employee_id="ger-marcos")
    assert ok and out.get("result", out)["expense_id"] == "D-9001"
    # Another employee's receipt and a receipt never launched get the same answer, and it is not an error: before a
    # launch, "not launched" is the expected answer (R8). Nothing to probe either way.
    ok_other, other = run(srv, "expenses_read", receipt_id="R-2017", employee_id="fun-ana")
    ok_missing, missing = run(srv, "expenses_read", receipt_id="R-9999", employee_id="fun-ana")
    assert ok_other and ok_missing
    other, missing = other.get("result", other), missing.get("result", missing)
    assert other["found"] is False and missing["found"] is False
    assert other["message"].replace("R-2017", "X") == missing["message"].replace("R-9999", "X")
    ok, both = run(srv, "expenses_read", receipt_id="R-1990", expense_id="D-9001", employee_id="fun-ana")
    assert not ok and "not both" in both


def test_the_limits_table_in_both_editions_is_the_table_the_erp_enforces():
    from iakare_expenses_demo.limits import csv_text, limit_for, table_city
    from iakare_expenses_demo.parser import ParseError, limits_pages

    pt, en = limits_pages(csv_text().encode()), limits_pages(csv_text("en").encode())
    assert len(pt) == len(en) == 15
    assert "- Hospedagem em Brasília para o cargo Analista: limite de R$ 350,00 por noite." in pt[7]
    assert "- Lodging in Brasília for the role Analista: limit of R$ 350.00 per night." in en[7]
    assert limit_for("hospedagem", "Brasília/DF", "Analista") == 350.0
    assert "Applies to any city outside Brasília, Recife, Rio de Janeiro, São Paulo" in en[4]
    assert table_city("Other cities") == table_city("Curitiba") == "Demais cidades"
    try:
        limits_pages(b"cat,unit,city,role,limit\nx,y,z,w,1\n")
    except ParseError as exc:
        assert "category,unit,city,role,limit_brl" in str(exc)
    else:
        raise AssertionError("another layout must be refused")
