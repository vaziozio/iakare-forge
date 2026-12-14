"""Dataset files (ADR-0030): JSON (array of cases), JSONL, CSV and Excel, one row per turn in the tabular formats.

Round-trip without loss: export then import gives the same dataset hash. Imports are validated like JSONL, with every
error reported by row (the spreadsheet's row number, header = row 1) and no partial result.
"""

from __future__ import annotations

import csv
import io
import json
import zipfile
from typing import Any, Literal

from pydantic import ValidationError

from iakare_core.evaluation.models import MAX_CASES, MAX_DATASET_BYTES, Case, LineError, _messages, parse_jsonl

Format = Literal["json", "jsonl", "csv", "xlsx"]
FORMATS: tuple[Format, ...] = ("json", "jsonl", "csv", "xlsx")
SEP = " | "
MAX_ROWS = 2000
MAX_XLSX_UNCOMPRESSED = 20 * 1024 * 1024
# reviewedBy/reviewedAt are exported to be read; on import they are ignored: the server decides who reviewed (ADR-0049).
CASE_COLUMNS = ["id", "tags", "principal", "now", "sessionValues", "generatedBy", "reviewed", "reviewedBy", "reviewedAt"]
TURN_COLUMNS = ["user", "decision", "expectedAnswer", "relevantDocuments", "answerContains", "stopReason", "minCitations", "rubric"]
COLUMNS = CASE_COLUMNS + TURN_COLUMNS + ["expectOther"]
_LISTS = ("relevantDocuments", "answerContains")
_FORMULA = ("=", "+", "-", "@")


def _rows(cases: list[Case]) -> list[dict[str, str]]:
    rows = []
    for case in cases:
        data = case.model_dump(mode="json", exclude_defaults=True)
        for i, turn in enumerate(data["turns"]):
            row = dict.fromkeys(COLUMNS, "")
            if i == 0:
                row["id"] = data["id"]
                row["tags"] = SEP.join(data.get("tags", []))
                row["principal"] = data.get("principal", "")
                row["now"] = data.get("now", "")
                row["sessionValues"] = json.dumps(data["sessionValues"], ensure_ascii=False) if data.get("sessionValues") else ""
                row["generatedBy"] = data.get("generatedBy", "")
                row["reviewed"] = "true" if data.get("reviewed") else ""
                row["reviewedBy"] = data.get("reviewedBy", "")
                row["reviewedAt"] = data.get("reviewedAt", "")
            row["user"] = turn["user"]
            row["decision"] = turn.get("decision", "")
            expect = dict(turn.get("expect", {}))
            for key in ("expectedAnswer", "stopReason", "rubric"):
                row[key] = str(expect.pop(key, ""))
            row["minCitations"] = str(expect.pop("minCitations", ""))
            for key in _LISTS:
                values = expect.pop(key, [])
                if any(SEP.strip() in v for v in values):  # cannot be split back: keep the whole list in JSON
                    expect[key] = values
                else:
                    row[key] = SEP.join(values)
            row["expectOther"] = json.dumps(expect, ensure_ascii=False, sort_keys=True) if expect else ""
            rows.append(row)
    return rows


def _safe(value: str) -> str:
    """A cell is never a formula in a spreadsheet: a leading =, +, - or @ is kept as text."""
    risky = value.startswith(_FORMULA) or (value.startswith("'") and value[1:2] in _FORMULA)
    return "'" + value if risky else value


def _unsafe(value: str) -> str:
    return value[1:] if value.startswith("'") and value[1:2] in _FORMULA else value


def export(cases: list[Case], fmt: Format) -> bytes:
    if fmt == "jsonl":
        from iakare_core.evaluation.models import dump_jsonl

        return dump_jsonl(cases).encode("utf-8")
    if fmt == "json":
        body = [c.model_dump(mode="json", exclude_defaults=True) for c in cases]
        return (json.dumps(body, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    rows = _rows(cases)
    if fmt == "csv":
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows({k: _safe(v) for k, v in r.items()} for r in rows)
        return ("﻿" + out.getvalue()).encode("utf-8")  # BOM: Excel opens UTF-8 CSV correctly
    openpyxl = _openpyxl()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "cases"
    ws.append(COLUMNS)
    for r in rows:
        ws.append([_safe(r[c]) for c in COLUMNS])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _openpyxl() -> Any:
    import openpyxl

    if not openpyxl.DEFUSEDXML:  # protection against XML entity expansion in untrusted files (openpyxl docs)
        raise RuntimeError("Excel files need defusedxml installed and OPENPYXL_DEFUSEDXML not set to False")
    return openpyxl


def _cell(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return "true" if v else ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return _unsafe(str(v))


def _table_csv(data: bytes) -> tuple[list[str], list[list[str]]]:
    text = data.decode("utf-8-sig")
    reader = list(csv.reader(io.StringIO(text)))
    if not reader:
        return [], []
    return reader[0], [[_unsafe(c) for c in r] for r in reader[1:]]


def _table_xlsx(data: bytes) -> tuple[list[str], list[list[str]]]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_XLSX_UNCOMPRESSED:
                raise ValueError(f"the workbook expands to more than {MAX_XLSX_UNCOMPRESSED // (1024 * 1024)} MB")
    except zipfile.BadZipFile:
        raise ValueError("not an Excel .xlsx file") from None
    wb = _openpyxl().load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        ws = wb.worksheets[0]
        rows: list[list[str]] = []
        for r in ws.iter_rows(values_only=True):
            if len(rows) > MAX_ROWS + 1:
                raise ValueError(f"more than {MAX_ROWS} rows")
            rows.append([_cell(v) for v in r])
    finally:
        wb.close()
    if not rows:
        return [], []
    return [c.strip() for c in rows[0]], rows[1:]


class _CellError(ValueError):
    """A cell that cannot be read, with its spreadsheet row and column, in words a spreadsheet user follows."""

    def __init__(self, row: int, column: str, message: str) -> None:
        super().__init__(f"column {column}: {message}")
        self.row = row


def _int_cell(row: int, column: str, value: str) -> int:
    try:
        return int(value)
    except ValueError:
        raise _CellError(row, column, f"{value[:40]!r} is not a whole number (for example 1)") from None


def _json_cell(row: int, column: str, value: str) -> Any:
    try:
        return json.loads(value)
    except json.JSONDecodeError as exc:
        raise _CellError(row, column, f"not valid JSON ({exc.msg} at character {exc.pos + 1})") from None


def _case_from_rows(rows: list[tuple[int, dict[str, str]]]) -> dict[str, Any]:
    n0, first = rows[0]
    case: dict[str, Any] = {"id": first["id"], "turns": []}
    if first.get("tags"):
        case["tags"] = [t.strip() for t in first["tags"].split(SEP.strip()) if t.strip()]
    for key in ("principal", "now", "generatedBy"):
        if first.get(key):
            case[key] = first[key]
    if first.get("sessionValues"):
        case["sessionValues"] = _json_cell(n0, "sessionValues", first["sessionValues"])
    if first.get("reviewed", "").strip().lower() in ("true", "1", "yes"):
        case["reviewed"] = True
    for n, row in rows:
        expect: dict[str, Any] = _json_cell(n, "expectOther", row["expectOther"]) if row.get("expectOther") else {}
        if not isinstance(expect, dict):
            raise _CellError(n, "expectOther", 'must be a JSON object, for example {"documentsNotRetrieved": ["a.pdf"]}')
        for key in ("expectedAnswer", "stopReason", "rubric"):
            if row.get(key):
                expect[key] = row[key]
        if row.get("minCitations"):
            expect["minCitations"] = _int_cell(n, "minCitations", row["minCitations"])
        for key in _LISTS:
            if row.get(key):
                expect[key] = [v.strip() for v in row[key].split(SEP.strip()) if v.strip()]
        turn: dict[str, Any] = {"user": row.get("user", "")}
        if row.get("decision"):
            turn["decision"] = row["decision"]
        if expect:
            turn["expect"] = expect
        case["turns"].append(turn)
    return case


def parse(data: bytes, fmt: Format) -> tuple[list[Case], list[LineError]]:
    """All cases, or the errors by row (tabular), line (JSONL) or item (JSON, 1-based)."""
    if len(data) > MAX_DATASET_BYTES:
        return [], [LineError(line=0, message=f"the file is larger than {MAX_DATASET_BYTES} bytes")]
    if fmt == "jsonl":
        try:
            return parse_jsonl(data.decode("utf-8-sig"))
        except UnicodeDecodeError:
            return [], [LineError(line=0, message="the file must be UTF-8 text")]
    if fmt == "json":
        try:
            items = json.loads(data.decode("utf-8-sig"))
        except UnicodeDecodeError:
            return [], [LineError(line=0, message="the file must be UTF-8 text")]
        except json.JSONDecodeError as exc:
            return [], [LineError(line=exc.lineno, message=f"not valid JSON: {exc.msg}")]
        if not isinstance(items, list):
            return [], [LineError(line=0, message="the JSON must be an array of cases")]
        return _validate([(i, item) for i, item in enumerate(items, start=1)])
    try:
        header, body = _table_csv(data) if fmt == "csv" else _table_xlsx(data)
    except (UnicodeDecodeError, ValueError) as exc:
        return [], [LineError(line=0, message=str(exc) if isinstance(exc, ValueError) else "the CSV must be UTF-8 text")]
    missing = [c for c in ("id", "user") if c not in header]
    if missing:
        return [], [LineError(line=1, message=f"missing column(s): {', '.join(missing)}")]
    unknown = [c for c in header if c and c not in COLUMNS]
    if unknown:
        return [], [LineError(line=1, message=f"unknown column(s): {', '.join(unknown)}; allowed: {', '.join(COLUMNS)}")]
    if len(body) > MAX_ROWS:
        return [], [LineError(line=0, message=f"more than {MAX_ROWS} rows")]
    groups: list[tuple[int, list[tuple[int, dict[str, str]]]]] = []
    errors: list[LineError] = []
    for n, values in enumerate(body, start=2):
        row = {h: (values[i].strip() if i < len(values) and values[i] is not None else "") for i, h in enumerate(header) if h}
        if not any(row.values()):
            continue
        if row.get("id"):
            groups.append((n, [(n, row)]))
        elif groups:
            groups[-1][1].append((n, row))  # a further turn of the case above
        else:
            errors.append(LineError(line=n, message="a row without id must follow the first row of its case"))
    built: list[tuple[int, Any]] = []
    for n, rows in groups:
        try:
            built.append((n, _case_from_rows(rows)))
        except _CellError as exc:
            errors.append(LineError(line=exc.row, message=str(exc)[:300]))
    cases, more = _validate(built, by_column=True) if built or not errors else ([], [])  # no extra 'no cases' line
    errors += more
    return (cases if not errors else []), sorted(errors, key=lambda e: e.line)


def _column_messages(exc: ValidationError) -> str:
    """Validation errors named by spreadsheet column (and turn, past the first), not by the JSON path."""
    parts = []
    for err in exc.errors()[:3]:
        loc = [str(p) for p in err["loc"]]
        column = next((p for p in reversed(loc) if p in COLUMNS), None)
        turn = int(loc[1]) + 1 if len(loc) > 1 and loc[0] == "turns" and loc[1].isdigit() else 1
        where = f"column {column}" if column else ".".join(loc)
        where += f" (turn {turn})" if turn > 1 else ""
        parts.append(f"{where}: {err['msg']}" if where else str(err["msg"]))
    return "; ".join(parts)[:300]


def _validate(items: list[tuple[int, Any]], *, by_column: bool = False) -> tuple[list[Case], list[LineError]]:
    cases: list[Case] = []
    errors: list[LineError] = []
    seen: dict[str, int] = {}
    for n, item in items:
        try:
            case = Case.model_validate(item)
        except ValidationError as exc:
            errors.append(LineError(line=n, message=_column_messages(exc) if by_column else _messages(exc)))
            continue
        if case.id in seen:
            errors.append(LineError(line=n, message=f"duplicate case id '{case.id}' (first at {seen[case.id]})"))
            continue
        seen[case.id] = n
        cases.append(case)
    if not cases and not errors:
        errors.append(LineError(line=0, message="the dataset has no cases"))
    if len(cases) > MAX_CASES:
        errors.append(LineError(line=0, message=f"at most {MAX_CASES} cases per dataset"))
    return (cases if not errors else []), errors
