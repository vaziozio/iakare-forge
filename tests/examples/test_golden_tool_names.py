"""Every example golden set fails an answer that names a tool: the user reads plain words, the trace has the tools."""

from __future__ import annotations

import pathlib

import pytest

from iakare_core.evaluation.models import parse_jsonl

EXAMPLES = pathlib.Path(__file__).resolve().parents[2] / "examples"
EXPENSES = {"expenses_read", "expenses_limit", "expenses_create", "expenses_approve"}
SETS = {
    "expenses-mcp/eval/golden.jsonl": EXPENSES,
    "expenses-mcp/eval/golden-en.jsonl": EXPENSES,
    "orders-mcp/eval/golden.jsonl": {"my_orders", "get_order", "boleto_copy", "create_exchange", "cancel_order"},
    # "book" and "cancel" are ordinary words and the check is a substring match, so they are not listed.
    "booking-mcp/eval/booking.jsonl": {"find_slots", "list_services", "my_bookings"},
}


@pytest.mark.parametrize("path", SETS)
def test_every_turn_refuses_tool_names(path: str):
    cases, errors = parse_jsonl((EXAMPLES / path).read_text(encoding="utf-8"))
    assert errors == []
    for case in cases:
        for i, turn in enumerate(case.turns):
            assert SETS[path] <= set(turn.expect.answerNotContains), (case.id, i)
