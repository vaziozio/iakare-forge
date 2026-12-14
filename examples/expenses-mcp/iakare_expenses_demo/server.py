"""Example expenses MCP server (the ERP side) for a FICTIONAL company, over Streamable HTTP (mcp 2.3.0).

The reference scenario for corporate expense reimbursement (examples/expenses-mcp/README.md). It is an example, not
part of the platform: the platform only sees an MCP server with one read tool and two write tools, declared through
the standard annotations.

- Read tool: `expenses_read`, the employee's profile (role, base city, manager; personal data masked) and expense
  history, or one expense by its id or by its receipt number. For a manager it also lists the expenses waiting for
  their approval.
- Read tool: `expenses_limit`, the reimbursable amount of one receipt by the table: the limit for the employee's
  role, the city and the category, times the days or nights, and whether it goes to the manager. The ERP computes it
  with the same rule it enforces on launch, so the agent does not have to find the right row of the table.
- Write tools: `expenses_create` (launch a receipt as an expense) and `expenses_approve` (a manager decides an expense
  that needs approval). Each takes an `idempotency_key`: a repeated call with the same key returns the first result.
  The platform runs them only after the user confirms (ADR-0017).
- Every tool takes `employee_id`. The design binds it from the channel's session (`boundArguments`), so the model never
  chooses whose expenses it reads or who approves. The server answers "no expense X for this employee" both for an
  expense that does not exist and for one of another employee, so a caller cannot probe other people's expenses.
- The server owns the company's rules, the same as the published policy:
  - one expense per receipt, ever (a receipt number already launched is refused, whatever the idempotency key);
  - the approved amount can never exceed the receipt total, nor the limit of the table for the employee's role, the
    city of the expense and the category, times the nights or days;
  - an expense whose receipt total is above that limit, or whose approved amount is above R$ 1,000.00, waits for the
    employee's manager; any other is approved on launch;
  - only the employee's own manager can approve or reject it, and only while it is waiting.
- Every expense keeps its trail: who launched it, which rule applied, who decided it and when.

Storage is SQLite (stdlib): `EXPENSES_DB` is a file path, or `:memory:` (the default) for a throwaway run. The seed
(fictional employees and expenses) is loaded on start and on `sandbox_reset`.

Sandbox mode (`EXPENSES_SANDBOX=1`, for evaluation runs, ADR-0018) adds `sandbox_reset`: it restores the seed and can
set the server's clock. Never enable it on a server that holds real data.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sqlite3
import threading
import unicodedata
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from iakare_expenses_demo.limits import CATEGORIES, Category, limit_for, table_city

FICTIONAL_NOTICE = "Fictional demo company. No real business, person, receipt or amount."
COMPANY = "Empresa Exemplo"
MANAGER_CEILING_BRL = 1000.0
DEADLINE_DAYS = 60  # policy R3
POLICY_TZ = ZoneInfo("America/Sao_Paulo")  # the company counts calendar days in its own time zone

Clock = Callable[[], datetime]
Status = Literal["approved", "pending_manager", "rejected"]
Role = Literal["Analista", "Coordenador", "Gerente", "Diretor"]

# ---------------------------------------------------------------- seed data (fictional)

# (employee id, name, role, base city, manager id, CPF, bank account)
_EMPLOYEES: list[tuple[str, str, Role, str, str | None, str, str]] = [
    ("fun-ana", "Ana Ribeiro", "Analista", "São Paulo", "ger-marcos", "529.982.247-25", "Banco 001 ag. 1234 c/c 56789-0"),
    ("fun-bruno", "Bruno Costa", "Coordenador", "Rio de Janeiro", "ger-marcos", "168.995.350-09", "Banco 341 ag. 0442 c/c 11223-4"),
    ("fun-carla", "Carla Mendes", "Gerente", "Brasília", "dir-helena", "071.428.396-30", "Banco 237 ag. 3010 c/c 77881-2"),
    ("fun-diego", "Diego Alves", "Analista", "Recife", "ger-patricia", "390.533.447-05", "Banco 104 ag. 0870 c/c 30405-6"),
    ("ger-marcos", "Marcos Lima", "Gerente", "São Paulo", "dir-helena", "853.513.468-93", "Banco 001 ag. 1234 c/c 99001-7"),
    ("ger-patricia", "Patrícia Souza", "Gerente", "Recife", "dir-helena", "286.255.878-87", "Banco 033 ag. 2211 c/c 44556-1"),
    ("dir-helena", "Helena Prado", "Diretor", "São Paulo", None, "746.971.314-01", "Banco 341 ag. 0001 c/c 10101-0"),
]

# (expense id, employee, receipt, category, city, units, receipt total, approved, status, rule, decided by, days ago)
_EXPENSES: list[tuple[str, str, str, Category, str, int, float, float, Status, str, str | None, int]] = [
    ("D-9001", "fun-ana", "R-1990", "hospedagem", "Rio de Janeiro", 1, 455.0, 400.0, "pending_manager", "R4, R5", None, 6),
    ("D-9002", "fun-bruno", "R-1991", "alimentacao", "São Paulo", 1, 88.0, 88.0, "approved", "R4", None, 20),
    ("D-9003", "fun-bruno", "R-2017", "transporte", "Rio de Janeiro", 1, 76.4, 76.4, "approved", "R4", None, 3),
    ("D-9004", "fun-diego", "R-1993", "alimentacao", "Recife", 1, 92.0, 70.0, "pending_manager", "R4, R5", None, 4),
]

# ---------------------------------------------------------------- tool results


class Expense(BaseModel):
    expense_id: str
    employee_id: str
    receipt_id: str
    category: Category
    city: str
    units: int = Field(description="Days (food, transport) or nights (lodging)")
    amount_receipt_brl: float
    amount_approved_brl: float
    status: Status
    rule: str = Field(description="Policy rules applied, e.g. R4 or R4, R5")
    launched_by: str
    launched_at: str = Field(description="UTC, YYYY-MM-DDTHH:MM")
    decided_by: str | None = None
    decided_at: str | None = None
    note: str | None = None
    notice: str = FICTIONAL_NOTICE


class Quote(BaseModel):
    receipt_id: str
    reimbursable: bool = Field(description="False when the ERP refuses the receipt (R2, R3, R6, R7 or R8): propose nothing")
    refused_by: list[str] = Field(default_factory=list, description="Why it is not reimbursable, one rule each")
    employee_id: str
    role: Role
    category: Category
    city: str = Field(description="The city as given")
    table_row: str = Field(description="The row of the limits table the city falls in")
    units: int
    limit_per_unit_brl: float = Field(description="Per day (food, transport) or per night (lodging)")
    cap_brl: float = Field(description="limit_per_unit_brl x units")
    amount_receipt_brl: float
    amount_approved_brl: float = Field(description="The smaller of the receipt total and cap_brl (R4)")
    goes_to_manager: bool = Field(description="Receipt total above the cap, or approved amount above R$ 1,000.00 (R5)")
    rule: str = Field(description="Rules to cite on launch: R4, or R4, R5; the refusing rules when not reimbursable")
    notice: str = FICTIONAL_NOTICE


def _folded(text: str) -> str:
    """A name compared as a person reads it: case, accents and spacing ignored."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return " ".join(plain.casefold().split())


# R6 as the ERP's item catalogue knows it: words that mark an item line, in Portuguese and English, accents folded.
# A demo catalogue, not a classifier: an item it does not know is not refused here.
NON_REIMBURSABLE: dict[str, tuple[str, ...]] = {
    "alcoholic drink": ("chope", "chopp", "cerveja", "vinho", "caipirinha", "whisky", "vodka", "gin", "beer", "wine", "cocktail"),
    "fine": ("multa", "fine"),
    "leisure": ("cinema", "ingresso", "show", "teatro", "passeio", "ticket", "concert", "movie", "tour"),
    "gym": ("academia", "gym"),
}  # fmt: skip


def _non_reimbursable(item: str) -> str | None:
    words = set(re.findall(r"[a-z]+", _folded(item)))
    return next((kind for kind, marks in NON_REIMBURSABLE.items() if words & set(marks)), None)


class NoExpense(BaseModel):
    """A receipt with no expense this employee can see: never launched, or another employee's. Not an error: for a
    receipt about to be launched it is the expected answer (R8), and both cases read the same, so nothing is probed."""

    receipt_id: str
    found: bool = False
    message: str
    notice: str = FICTIONAL_NOTICE


class Profile(BaseModel):
    employee_id: str
    name: str
    role: Role
    base_city: str
    manager: str | None = Field(description="Manager's employee id")
    cpf: str = Field(description="Masked: the full number never leaves the ERP")
    bank_account: str = Field(description="Masked")


class Statement(BaseModel):
    profile: Profile
    expenses: list[Expense]
    pending_my_approval: list[Expense] = Field(default_factory=list, description="Only for managers")
    notice: str = FICTIONAL_NOTICE


# ---------------------------------------------------------------- store

_SCHEMA = """
CREATE TABLE IF NOT EXISTS employees (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL, base_city TEXT NOT NULL, manager TEXT,
  cpf TEXT NOT NULL, bank TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS expenses (
  id TEXT PRIMARY KEY,
  employee_id TEXT NOT NULL,
  receipt_id TEXT NOT NULL UNIQUE,
  category TEXT NOT NULL,
  city TEXT NOT NULL,
  units INTEGER NOT NULL,
  amount_receipt REAL NOT NULL,
  amount_approved REAL NOT NULL,
  status TEXT NOT NULL,
  rule TEXT NOT NULL,
  description TEXT NOT NULL,
  launched_by TEXT NOT NULL,
  launched_utc TEXT NOT NULL,
  decided_by TEXT,
  decided_utc TEXT,
  note TEXT
);
CREATE TABLE IF NOT EXISTS idempotency (key TEXT PRIMARY KEY, request_hash TEXT NOT NULL, result TEXT NOT NULL);
"""


def _hash(*parts: object) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def _mask_cpf(cpf: str) -> str:
    return "***." + cpf[4:11] + "-**"


def _mask_bank(bank: str) -> str:
    return bank.split(" c/c ", maxsplit=1)[0] + " c/c ****" + bank[-3:]


def _brl(value: float) -> str:
    return f"R$ {value:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


class Store:
    def __init__(self, path: str, clock: Clock) -> None:
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(_SCHEMA)
        self.lock = threading.Lock()
        self.real_clock = clock
        self.clock = clock
        if self.db.execute("SELECT COUNT(*) FROM employees").fetchone()[0] == 0:
            self._seed()

    def now(self) -> datetime:
        return self.clock().astimezone(UTC)

    def _stamp(self, at: datetime) -> str:
        return at.strftime("%Y-%m-%dT%H:%M")

    def _seed(self) -> None:
        now = self.now()
        with self.lock:
            for table in ("employees", "expenses", "idempotency"):
                self.db.execute(f"DELETE FROM {table}")  # noqa: S608 - fixed table names
            for row in _EMPLOYEES:
                self.db.execute("INSERT INTO employees VALUES (?, ?, ?, ?, ?, ?, ?)", row)
            for eid, emp, receipt, cat, city, units, total, approved, status, rule, decided, days in _EXPENSES:
                at = self._stamp(now - timedelta(days=days))
                self.db.execute(
                    "INSERT INTO expenses VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (eid, emp, receipt, cat, city, units, total, approved, status, rule, "seed", emp, at, decided, None, None),
                )

    def reset(self, now_text: str | None) -> dict[str, str]:
        if now_text:
            try:
                fixed = datetime.fromisoformat(now_text)
            except ValueError as exc:
                raise ToolError("now must be ISO 8601 with a time zone offset") from exc
            if fixed.tzinfo is None:
                raise ToolError("now needs a time zone offset")
            offset = fixed - datetime.now(UTC)
            self.clock = lambda: datetime.now(UTC) + offset
        else:
            self.clock = self.real_clock
        self._seed()
        return {"status": "reset", "now": self._stamp(self.now())}

    # -- reads
    def _employee(self, employee_id: str) -> sqlite3.Row:
        row: sqlite3.Row | None = self.db.execute("SELECT * FROM employees WHERE id = ?", (employee_id,)).fetchone()
        if row is None:
            raise ToolError(f"Employee {employee_id} is not registered at {COMPANY}.")
        return row

    def _expense(self, row: sqlite3.Row) -> Expense:
        return Expense(
            expense_id=row["id"],
            employee_id=row["employee_id"],
            receipt_id=row["receipt_id"],
            category=row["category"],
            city=row["city"],
            units=row["units"],
            amount_receipt_brl=row["amount_receipt"],
            amount_approved_brl=row["amount_approved"],
            status=row["status"],
            rule=row["rule"],
            launched_by=row["launched_by"],
            launched_at=row["launched_utc"],
            decided_by=row["decided_by"],
            decided_at=row["decided_utc"],
            note=row["note"],
        )

    def statement(self, employee_id: str) -> Statement:
        emp = self._employee(employee_id)
        mine = self.db.execute("SELECT * FROM expenses WHERE employee_id = ? ORDER BY launched_utc DESC", (employee_id,)).fetchall()
        pending = self.db.execute(
            "SELECT x.* FROM expenses x JOIN employees e ON e.id = x.employee_id "
            "WHERE e.manager = ? AND x.status = 'pending_manager' ORDER BY x.launched_utc",
            (employee_id,),
        ).fetchall()
        profile = Profile(
            employee_id=emp["id"],
            name=emp["name"],
            role=emp["role"],
            base_city=emp["base_city"],
            manager=emp["manager"],
            cpf=_mask_cpf(emp["cpf"]),
            bank_account=_mask_bank(emp["bank"]),
        )
        return Statement(
            profile=profile, expenses=[self._expense(r) for r in mine], pending_my_approval=[self._expense(r) for r in pending]
        )

    def one(self, employee_id: str, *, expense_id: str | None = None, receipt_id: str | None = None) -> Expense | NoExpense:
        """The employee's own expense, or one waiting for their approval, by expense id or receipt number.

        Any other expense gets the same message as one that does not exist, so a caller cannot probe other people's."""
        if expense_id:
            row = self.db.execute("SELECT * FROM expenses WHERE id = ?", (expense_id.strip().upper(),)).fetchone()
        else:
            row = self.db.execute("SELECT * FROM expenses WHERE receipt_id = ?", ((receipt_id or "").strip().upper(),)).fetchone()
        if row is not None:
            if hmac.compare_digest(row["employee_id"], employee_id):
                return self._expense(row)
            owner = self._employee(row["employee_id"])
            if owner["manager"] == employee_id:
                return self._expense(row)
        if expense_id:
            raise ToolError(f"No expense {expense_id} for this employee.")
        rid = (receipt_id or "").strip().upper()
        return NoExpense(receipt_id=rid, message=f"No expense for receipt {rid} for this employee: it was not launched by them.")

    # -- writes
    def quote(
        self,
        *,
        employee_id: str,
        receipt_id: str,
        receipt_date: date,
        name_on_receipt: str,
        issuer_cnpj: str | None,
        items: list[str],
        category: Category,
        city: str,
        units: int,
        amount_receipt: float,
    ) -> Quote:
        receipt_id = receipt_id.strip().upper()
        with self.lock:
            emp = self._employee(employee_id)
            taken = self.db.execute("SELECT id FROM expenses WHERE receipt_id = ?", (receipt_id,)).fetchone()
        refused: list[str] = []
        if issuer_cnpj is None or len(re.sub(r"\D", "", issuer_cnpj)) != 14:
            refused.append("R2: the receipt has no CNPJ of the issuer; a receipt without one is not reimbursable.")
        today = self.now().astimezone(POLICY_TZ).date()
        age = (today - receipt_date).days
        if age < 0:
            refused.append(f"R3: the receipt date {receipt_date.isoformat()} is after today ({today.isoformat()}).")
        elif age > DEADLINE_DAYS:
            refused.append(f"R3: the receipt is {age} days old ({receipt_date.isoformat()}); the deadline is {DEADLINE_DAYS} days.")
        for item in items:
            kind = _non_reimbursable(item)
            if kind is not None:
                refused.append(f"R6: '{item.strip()}' is a {kind}, not reimbursable.")
        if _folded(name_on_receipt) != _folded(emp["name"]):
            refused.append("R7: the name on the receipt is not the employee's registered name.")
        if taken is not None:
            # The same answer launch gives, whoever launched it (R8).
            refused.append(f"R8: receipt {receipt_id} was already launched as {taken['id']}; one expense per receipt.")
        limit = limit_for(category, city, emp["role"])
        if limit is None:
            raise ToolError(f"No limit in the table for {category} in {city} for the role {emp['role']}.")
        cap = round(limit * units, 2)
        approved = round(min(amount_receipt, cap), 2)
        to_manager = amount_receipt > cap + 0.005 or approved > MANAGER_CEILING_BRL
        if refused:
            approved, to_manager = 0.0, False
        return Quote(
            receipt_id=receipt_id,
            reimbursable=not refused,
            refused_by=refused,
            employee_id=employee_id,
            role=emp["role"],
            category=category,
            city=city,
            table_row=table_city(city),
            units=units,
            limit_per_unit_brl=limit,
            cap_brl=cap,
            amount_receipt_brl=amount_receipt,
            amount_approved_brl=approved,
            goes_to_manager=to_manager,
            rule=", ".join(r.split(":", 1)[0] for r in refused) if refused else ("R4, R5" if to_manager else "R4"),
        )

    def _replay(self, key: str, request_hash: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT request_hash, result FROM idempotency WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        if row["request_hash"] != request_hash:
            raise ToolError("This idempotency_key was already used for a different request.")
        result: dict[str, Any] = json.loads(row["result"])
        return result

    def create(
        self,
        *,
        receipt_id: str,
        category: Category,
        city: str,
        units: int,
        amount_receipt: float,
        amount_approved: float,
        rule: str,
        description: str,
        employee_id: str,
        key: str,
    ) -> Expense:
        receipt_id = receipt_id.strip().upper()
        request_hash = _hash("create", receipt_id, category, city, units, amount_receipt, amount_approved, rule, employee_id)
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                if (done := self._replay(key, request_hash)) is not None:
                    self.db.execute("COMMIT")
                    return Expense.model_validate(done)
                emp = self._employee(employee_id)
                taken = self.db.execute("SELECT id FROM expenses WHERE receipt_id = ?", (receipt_id,)).fetchone()
                if taken is not None:
                    # The same answer whoever launched it: a receipt is reimbursed once (policy R8).
                    raise ToolError(f"Receipt {receipt_id} was already launched (R8): one expense per receipt.")
                limit = limit_for(category, city, emp["role"])
                if limit is None:
                    raise ToolError(f"No limit in the table for {category} in {city} for the role {emp['role']}.")
                cap = round(limit * units, 2)
                if amount_approved > amount_receipt + 0.005:
                    raise ToolError(f"The approved amount {_brl(amount_approved)} is above the receipt total {_brl(amount_receipt)}.")
                if amount_approved > cap + 0.005:
                    raise ToolError(
                        f"The approved amount {_brl(amount_approved)} is above the limit {_brl(cap)} "
                        f"({_brl(limit)} x {units} for {emp['role']} in {city}, R4)."
                    )
                needs_manager = amount_receipt > cap + 0.005 or amount_approved > MANAGER_CEILING_BRL
                status: Status = "pending_manager" if needs_manager else "approved"
                count = self.db.execute("SELECT COUNT(*) FROM expenses").fetchone()[0]
                expense_id = f"D-{9101 + count}"
                now = self._stamp(self.now())
                self.db.execute(
                    "INSERT INTO expenses VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        expense_id, employee_id, receipt_id, category, city, units, amount_receipt, round(amount_approved, 2),
                        status, rule.strip(), description.strip(), employee_id, now, None, None, None,
                    ),
                )  # fmt: skip
                result = self._expense(self.db.execute("SELECT * FROM expenses WHERE id = ?", (expense_id,)).fetchone())
                self.db.execute("INSERT INTO idempotency VALUES (?, ?, ?)", (key, request_hash, result.model_dump_json()))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return result

    def decide(self, expense_id: str, decision: Literal["approve", "reject"], note: str, approver_id: str, key: str) -> Expense:
        expense_id = expense_id.strip().upper()
        request_hash = _hash("decide", expense_id, decision, note.strip(), approver_id)
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                if (done := self._replay(key, request_hash)) is not None:
                    self.db.execute("COMMIT")
                    return Expense.model_validate(done)
                row = self.db.execute(
                    "SELECT x.*, e.manager FROM expenses x JOIN employees e ON e.id = x.employee_id WHERE x.id = ?", (expense_id,)
                ).fetchone()
                # Not found, not one of the approver's team, or the approver's own: the same answer.
                if row is None or row["manager"] != approver_id or row["employee_id"] == approver_id:
                    raise ToolError(f"No expense {expense_id} waiting for your approval.")
                if row["status"] != "pending_manager":
                    raise ToolError(f"Expense {expense_id} is {row['status']}: only an expense waiting for its manager can be decided.")
                status = "approved" if decision == "approve" else "rejected"
                self.db.execute(
                    "UPDATE expenses SET status = ?, decided_by = ?, decided_utc = ?, note = ? WHERE id = ?",
                    (status, approver_id, self._stamp(self.now()), note.strip() or None, expense_id),
                )
                result = self._expense(self.db.execute("SELECT * FROM expenses WHERE id = ?", (expense_id,)).fetchone())
                self.db.execute("INSERT INTO idempotency VALUES (?, ?, ?)", (key, request_hash, result.model_dump_json()))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return result


# ---------------------------------------------------------------- server

_READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
_WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
_RESET = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False)


def _employee_field() -> Any:
    return Field(pattern=r"^(fun|ger|dir)-[a-z0-9-]{1,40}$", description="The employee of this conversation (set by the platform)")


def _key() -> Any:
    return Field(min_length=8, max_length=80, description="Unique per intended action; a retry reuses it")


def build_server(*, db_path: str = ":memory:", clock: Clock | None = None, sandbox: bool = False) -> MCPServer:
    store = Store(db_path, clock or (lambda: datetime.now(UTC)))
    server = MCPServer(
        "iakare-demo-expenses",
        version="0.1.0",
        instructions=f"Expense reimbursement at {COMPANY}: the employee's expenses, launching receipts and manager approvals. "
        + FICTIONAL_NOTICE,
    )

    @server.tool(
        title="Read expenses",
        description="The employee's profile (role, base city, manager; personal data masked) and expense history, newest "
        "first, plus the expenses waiting for their approval if they manage someone. With expense_id (D-...) or "
        "receipt_id (R-..., the receipt number the employee knows): that one expense, with its trail; a receipt with no "
        "expense answers found=false.",
        annotations=_READ,
    )
    def expenses_read(
        expense_id: str | None = Field(default=None, pattern=r"^[Dd]-\d{4}$", description="One expense, e.g. D-9001"),
        receipt_id: str | None = Field(default=None, pattern=r"^[Rr]-\d{4}$", description="The expense of one receipt, e.g. R-2003"),
        employee_id: str = _employee_field(),
    ) -> Statement | Expense | NoExpense:
        if expense_id and receipt_id:
            raise ToolError("Give expense_id or receipt_id, not both.")
        if expense_id or receipt_id:
            return store.one(employee_id, expense_id=expense_id, receipt_id=receipt_id)
        return store.statement(employee_id)

    @server.tool(
        title="Reimbursable amount of a receipt",
        description="Whether one receipt is reimbursable and by how much, decided by the ERP. It checks the issuer's "
        "CNPJ (R2), the deadline (R3: at most 60 days from the receipt date to today), the items (R6), the name on the "
        "receipt against the employee's record (R7) and whether the receipt was already launched (R8); then the limit "
        "for the employee's role, the city and the category, times the days or nights: the approved amount is the "
        "smaller of that and the receipt total (R4). Says whether it goes to the manager and which rules to cite. "
        "reimbursable=false means propose nothing. Changes nothing. Call it before proposing expenses_create.",
        annotations=_READ,
    )
    def expenses_limit(
        receipt_id: str = Field(pattern=r"^[Rr]-\d{4}$", description="The receipt number, e.g. R-2003"),
        receipt_date: date = Field(description="The receipt's issue date, as on the receipt (YYYY-MM-DD)"),
        name_on_receipt: str = Field(min_length=2, max_length=120, description="The customer name printed on the receipt"),
        issuer_cnpj: str | None = Field(max_length=20, description="The issuer's CNPJ as printed; null when the receipt has none"),
        items: list[str] = Field(
            min_length=1, max_length=30, description="Every item line on the receipt, as printed (without the amounts)"
        ),
        category: Category = Field(description="alimentacao (per day), hospedagem (per night) or transporte (per day)"),
        city: str = Field(min_length=2, max_length=60, description="City where the expense happened, as on the receipt"),
        units: int = Field(ge=1, le=30, description="Days (alimentacao, transporte) or nights (hospedagem)"),
        amount_receipt_brl: float = Field(gt=0, le=100000, description="Receipt total"),
        employee_id: str = _employee_field(),
    ) -> Quote:
        return store.quote(
            employee_id=employee_id,
            receipt_id=receipt_id,
            receipt_date=receipt_date,
            name_on_receipt=name_on_receipt,
            issuer_cnpj=issuer_cnpj,
            items=items,
            category=category,
            city=city,
            units=units,
            amount_receipt=amount_receipt_brl,
        )

    @server.tool(
        title="Launch an expense",
        description="Launch one receipt as an expense in the ERP. amount_approved_brl is the reimbursable amount by the "
        "policy: the smaller of the receipt total and the table limit for the employee's role, the city and the category, "
        "times the days or nights. Above the limit, or above R$ 1,000.00, it waits for the manager. One expense per receipt.",
        annotations=_WRITE,
    )
    def expenses_create(
        receipt_id: str = Field(pattern=r"^[Rr]-\d{4}$", description="Receipt number, e.g. R-2001"),
        category: Category = Field(description="alimentacao (per day), hospedagem (per night) or transporte (per day)"),
        city: str = Field(min_length=2, max_length=60, description="City where the expense happened, as on the receipt"),
        units: int = Field(ge=1, le=30, description="Days (alimentacao, transporte) or nights (hospedagem)"),
        amount_receipt_brl: float = Field(gt=0, le=100000, description="Receipt total"),
        amount_approved_brl: float = Field(gt=0, le=100000, description="Reimbursable amount by the policy"),
        rule: str = Field(min_length=2, max_length=40, description="Policy rules applied, e.g. R4 or R4, R5"),
        description: str = Field(min_length=3, max_length=200, description="What the expense was"),
        employee_id: str = _employee_field(),
        idempotency_key: str = _key(),
    ) -> Expense:
        return store.create(
            receipt_id=receipt_id,
            category=category,
            city=city,
            units=units,
            amount_receipt=amount_receipt_brl,
            amount_approved=amount_approved_brl,
            rule=rule,
            description=description,
            employee_id=employee_id,
            key=idempotency_key,
        )

    @server.tool(
        title="Decide an expense",
        description="The manager approves or rejects one expense of their team that waits for approval (status "
        "pending_manager). The decision, the manager and the time are recorded.",
        annotations=_WRITE,
    )
    def expenses_approve(
        expense_id: str = Field(pattern=r"^[Dd]-\d{4}$", description="Expense id, e.g. D-9001"),
        decision: Literal["approve", "reject"] = Field(description="approve or reject"),
        note: str = Field(default="", max_length=200, description="Optional reason"),
        employee_id: str = _employee_field(),
        idempotency_key: str = _key(),
    ) -> Expense:
        return store.decide(expense_id, decision, note, employee_id, idempotency_key)

    if sandbox:

        @server.tool(
            title="Reset the sandbox",
            description="Evaluation only: restore the seed and optionally set the clock (ISO 8601 with offset).",
            annotations=_RESET,
        )
        def sandbox_reset(now: str | None = Field(default=None, max_length=40)) -> dict[str, str]:
            return store.reset(now)

    @server.custom_route("/health", methods=["GET"])  # type: ignore[untyped-decorator]  # the SDK leaves it unannotated
    async def health(_: Request) -> Response:
        return JSONResponse({"status": "ok", "categories": list(CATEGORIES)})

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


def build_app(*, allowed_hosts: list[str], token: str | None, db_path: str = ":memory:", sandbox: bool = False) -> ASGIApp:
    app = build_server(db_path=db_path, sandbox=sandbox).streamable_http_app(
        streamable_http_path="/mcp",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=allowed_hosts),
    )
    return BearerGuard(app, token) if token else app


def app_from_env() -> ASGIApp:
    hosts = os.environ.get("EXPENSES_ALLOWED_HOSTS", "127.0.0.1:*,localhost:*")
    return build_app(
        allowed_hosts=[h.strip() for h in hosts.split(",") if h.strip()],
        token=os.environ.get("EXPENSES_TOKEN") or None,
        db_path=os.environ.get("EXPENSES_DB", ":memory:"),
        sandbox=os.environ.get("EXPENSES_SANDBOX") == "1",
    )
