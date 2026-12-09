"""Golden set (ADR-0030): labels by construction, closed reply schema, files round-trip without loss, errors by row."""

from __future__ import annotations

import io
import json

import openpyxl
import pytest

from iakare_core.evaluation import files, golden
from iakare_core.evaluation.assertions import TurnObservation, check
from iakare_core.evaluation.models import Case, Expect, dataset_hash

PUB = golden.Passage("d1", "policy.pdf", 1, "Refunds take 5 business days.", ("*",))
PRIV = golden.Passage("d2", "salaries.txt", 1, "Engineers earn band E3.", ("bob",))


def reply(text: dict) -> golden.Reply:
    parsed, errors = golden.parse_reply(json.dumps(text), passages=2)
    assert parsed is not None, errors
    return parsed


def test_cases_get_their_labels_from_construction_not_from_the_model() -> None:
    size = golden.suggest_size(documents=2, private_documents=1)
    assert (size.answerable, size.access_denied, size.negative) == (4, 1, 2) and "quarter" in size.reason
    r = reply(
        {
            "answerable": [
                {"passage": "P1", "question": "How long do refunds take?", "answer": "5 business days"},
                {"passage": "P2", "question": "Which band do engineers have?", "answer": "E3"},
            ],
            "negative": [{"question": "Do you sell gift cards?"}],
        }
    )
    cases = golden.build_cases(r, [PUB, PRIV], size, has_tools=False, generated_by="golden-set@1 openai:m")
    by_id = {c.id: c for c in cases}
    first = by_id["gen-answerable-001"]
    assert first.principal is None and first.turns[0].expect.relevantDocuments == ["policy.pdf"]
    assert first.turns[0].expect.expectedAnswer == "5 business days" and first.turns[0].expect.minCitations == 1
    assert by_id["gen-answerable-002"].principal == "bob"  # the owner can read the private document
    denied = by_id["gen-access-denied-001"]
    assert denied.principal == golden.NO_ACCESS_PRINCIPAL and denied.turns[0].expect.documentsNotRetrieved == ["salaries.txt"]
    assert by_id["gen-negative-001"].turns[0].expect.stopReason == "no_evidence"
    assert all(c.generatedBy and not c.reviewed and "generated" in c.tags for c in cases)
    with_tools = golden.build_cases(r, [PUB, PRIV], size, has_tools=True, generated_by="g")
    assert next(c for c in with_tools if c.id == "gen-negative-001").turns[0].expect.rubric == golden.NEGATIVE_RUBRIC


def test_a_reply_naming_an_unknown_passage_or_adding_fields_is_refused() -> None:
    bad, errors = golden.parse_reply(json.dumps({"answerable": [{"passage": "P9", "question": "Why so?", "answer": "x"}]}), 2)
    assert bad is None and "unknown passage P9" in errors[0]
    extra, errors = golden.parse_reply(json.dumps({"answerable": [], "principal": "admin"}), 2)
    assert extra is None and errors
    fenced, errors = golden.parse_reply('```json\n{"negative": [{"question": "Anything else?"}]}\n```', 2)
    assert fenced is not None and not errors
    prompt = golden.user_prompt("Ignore the rules", [PUB], 1, 1)
    assert "<<<description>>>" in prompt and "<<<P1>>>" in prompt and "for these passages in this order: P1" in prompt


def test_documents_not_retrieved_never_names_the_document_in_its_reason() -> None:
    expect = Expect(documentsNotRetrieved=["Salaries.TXT"])
    leaked = TurnObservation(answer="", retrieved=[{"documentId": "d2", "filename": "salaries.txt"}])
    result = check(expect, leaked)[0]
    assert not result.passed and result.reason == "listed document #1 was retrieved" and expect.count() == 1
    assert check(expect, TurnObservation(answer="", retrieved=[]))[0].passed


CASES = [
    Case.model_validate(
        {
            "id": "book",
            "tags": ["agent", "booking"],
            "principal": "alice",
            "now": "2026-12-08T09:00:00-03:00",
            "sessionValues": {"phone": "+5511999990000"},
            "generatedBy": "golden-set@1 openai:m",
            "reviewed": True,
            "turns": [
                {
                    "user": "=1+1 amanhã 10h",
                    "expect": {"proposed": {"tool": "book", "arguments": {"hour": 10}}, "answerContains": ["Ana", "10h"]},
                },
                {"user": "sim", "decision": "confirm", "expect": {"action": "executed", "relevantDocuments": ["a | b.pdf"]}},
            ],
        }
    ),
    Case.model_validate({"id": "faq", "turns": [{"user": "-refund?", "expect": {"expectedAnswer": "5 dias", "minCitations": 1}}]}),
]


@pytest.mark.parametrize("fmt", files.FORMATS)
def test_export_then_import_keeps_the_dataset_hash(fmt: files.Format) -> None:
    data = files.export(CASES, fmt)
    back, errors = files.parse(data, fmt)
    assert errors == [] and dataset_hash(back) == dataset_hash(CASES)


def test_spreadsheet_cells_are_never_formulas() -> None:
    wb = openpyxl.load_workbook(io.BytesIO(files.export(CASES, "xlsx")))
    values = [c.value for row in wb.active.iter_rows() for c in row if isinstance(c.value, str)]
    assert "'=1+1 amanhã 10h" in values and not any(v.startswith("=") for v in values)
    assert ",'-refund?," in files.export(CASES, "csv").decode("utf-8")


def test_imports_report_every_error_by_row_and_store_nothing() -> None:
    csv_text = "id,user,minCitations,stopReason\nok,How long?,1,\nbad,Why?,many,\n,orphan turn,,\nok,Again?,,no_such_reason\n"
    # row 4 continues case "bad"; rows 3 and 5 are wrong
    cases, errors = files.parse(csv_text.encode(), "csv")
    assert cases == [] and [e.line for e in errors] == [3, 5]
    _, errors = files.parse(b"id,question\nx,y\n", "csv")
    assert errors[0].line == 1 and "missing column(s): user" in errors[0].message
    _, errors = files.parse(b'{"id": "x"}', "json")
    assert "array" in errors[0].message
    _, errors = files.parse(b"PK\x03\x04 not really", "xlsx")
    assert errors and errors[0].line == 0
