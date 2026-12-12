"""Example orders MCP server for a FICTIONAL retailer, over Streamable HTTP (mcp 2.3.0).

The reference scenario for omnichannel retail support (examples/orders-mcp/README.md). It is an example, not part of
the platform: the platform only sees an MCP server with read tools and write tools, declared through the standard
annotations.

- Read tools: `my_orders`, `get_order`, `boleto_copy` (a second copy of an existing payment slip: nothing changes).
- Write tools: `create_exchange` and `cancel_order`. Each takes an `idempotency_key`: a repeated call with the same key
  returns the first result instead of acting twice. The platform runs them only after the user confirms (ADR-0017).
- Every tool takes `customer_id`. The agent's design binds it from the channel's session (`boundArguments`), so the
  model never chooses whose orders it reads. The server answers "no order X for this customer" for an order that does
  not exist and for one of another customer alike, so a caller cannot probe other people's orders.
- The server owns its rules, the same as the store's published policies: cancel only before shipping; exchange
  within 30 days of delivery, for an item of that order, once per item.

Storage is SQLite (stdlib): `ORDERS_DB` is a file path, or `:memory:` (the default) for a throwaway run. The seed
data (fictional customers and orders) is loaded on start and on `sandbox_reset`.

Sandbox mode (`ORDERS_SANDBOX=1`, for evaluation runs, ADR-0018) adds `sandbox_reset`: it restores the seed data and
can set the server's clock to a given instant (which then advances with real time). Never enable it on a server that
holds real data.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sqlite3
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

FICTIONAL_NOTICE = "Fictional demo store. No real business, person, order or price."
EXCHANGE_DAYS = 30
STORE_NAME = "Loja Exemplo"

Clock = Callable[[], datetime]
Status = Literal["awaiting_payment", "paid", "shipped", "delivered", "cancelled"]

# ---------------------------------------------------------------- seed data (fictional)

# (order id, customer id, status, created days before "now", delivered days before "now" or None, payment, items)
# items: (sku, name, quantity, unit price in BRL)
_SEED: list[tuple[str, str, Status, int, int | None, str, list[tuple[str, str, int, float]]]] = [
    ("P10001", "cli-ana", "delivered", 20, 12, "card", [("TV-50", "Smart TV 50 polegadas", 1, 2499.0)]),
    ("P10002", "cli-ana", "paid", 2, None, "pix", [("FONE-BT", "Fone Bluetooth", 1, 199.9), ("CABO-USB", "Cabo USB-C", 2, 29.9)]),
    ("P10003", "cli-ana", "awaiting_payment", 1, None, "boleto", [("CAFE-01", "Cafeteira elétrica", 1, 349.0)]),
    ("P10004", "cli-bruno", "shipped", 5, None, "card", [("NOTE-14", "Notebook 14 polegadas", 1, 3899.0)]),
    ("P10005", "cli-bruno", "delivered", 50, 45, "pix", [("CAD-GAM", "Cadeira gamer", 1, 1199.0)]),
    ("P10006", "cli-bruno", "awaiting_payment", 1, None, "boleto", [("LIV-PY", "Livro de Python", 1, 89.9)]),
    ("P10007", "cli-carla", "delivered", 10, 4, "card", [("TEN-38", "Tênis de corrida 38", 1, 399.0)]),
    ("P10008", "cli-carla", "paid", 1, None, "card", [("LIQ-01", "Liquidificador", 1, 259.0)]),
]

# ---------------------------------------------------------------- tool results


class Item(BaseModel):
    sku: str
    name: str
    quantity: int
    unit_price_brl: float


class Order(BaseModel):
    order_id: str
    status: Status
    created: str = Field(description="UTC date, YYYY-MM-DD")
    delivered: str | None = Field(default=None, description="UTC date, YYYY-MM-DD")
    payment: Literal["card", "pix", "boleto"]
    items: list[Item]
    total_brl: float
    exchanges: list[str] = Field(default_factory=list, description="SKUs with an open exchange")
    notice: str = FICTIONAL_NOTICE


class Orders(BaseModel):
    orders: list[Order]
    notice: str = FICTIONAL_NOTICE


class Boleto(BaseModel):
    order_id: str
    amount_brl: float
    due: str = Field(description="UTC date, YYYY-MM-DD")
    digitable_line: str = Field(description="Fictional, not payable")
    notice: str = FICTIONAL_NOTICE


class Exchange(BaseModel):
    exchange_id: str
    order_id: str
    sku: str
    reason: str
    status: Literal["opened"]
    notice: str = FICTIONAL_NOTICE


# ---------------------------------------------------------------- store

_SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
  id TEXT PRIMARY KEY,
  customer_id TEXT NOT NULL,
  status TEXT NOT NULL,
  created_utc TEXT NOT NULL,
  delivered_utc TEXT,
  payment TEXT NOT NULL,
  items TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS exchanges (
  id TEXT PRIMARY KEY,
  order_id TEXT NOT NULL,
  sku TEXT NOT NULL,
  reason TEXT NOT NULL,
  created_utc TEXT NOT NULL,
  UNIQUE (order_id, sku)
);
CREATE TABLE IF NOT EXISTS idempotency (
  key TEXT PRIMARY KEY,
  request_hash TEXT NOT NULL,
  result TEXT NOT NULL
);
"""


def _hash(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


class Store:
    def __init__(self, path: str, clock: Clock) -> None:
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(_SCHEMA)
        self.lock = threading.Lock()
        self.real_clock = clock
        self.clock = clock
        if self.db.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0:
            self._seed()

    def now(self) -> datetime:
        return self.clock().astimezone(UTC)

    def _seed(self) -> None:
        now = self.now()
        with self.lock:
            self.db.execute("DELETE FROM orders")
            self.db.execute("DELETE FROM exchanges")
            self.db.execute("DELETE FROM idempotency")
            for oid, cid, status, created, delivered, payment, items in _SEED:
                self.db.execute(
                    "INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        oid,
                        cid,
                        status,
                        (now - timedelta(days=created)).isoformat(),
                        (now - timedelta(days=delivered)).isoformat() if delivered is not None else None,
                        payment,
                        json.dumps(items),
                    ),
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
        return {"status": "reset", "now": self.now().strftime("%Y-%m-%dT%H:%M")}

    def _row(self, order_id: str, customer_id: str) -> sqlite3.Row:
        row: sqlite3.Row | None = self.db.execute("SELECT * FROM orders WHERE id = ?", (order_id.strip().upper(),)).fetchone()
        # The same message for "not found" and "not yours": a caller cannot probe other people's orders.
        if row is None or not hmac.compare_digest(row["customer_id"], customer_id):
            raise ToolError(f"No order {order_id} for this customer.")
        return row

    def order(self, row: sqlite3.Row) -> Order:
        items = [Item(sku=s, name=n, quantity=q, unit_price_brl=p) for s, n, q, p in json.loads(row["items"])]
        open_exchanges = [r["sku"] for r in self.db.execute("SELECT sku FROM exchanges WHERE order_id = ?", (row["id"],))]
        return Order(
            order_id=row["id"],
            status=row["status"],
            created=row["created_utc"][:10],
            delivered=row["delivered_utc"][:10] if row["delivered_utc"] else None,
            payment=row["payment"],
            items=items,
            total_brl=round(sum(i.quantity * i.unit_price_brl for i in items), 2),
            exchanges=open_exchanges,
        )

    # -- reads
    def mine(self, customer_id: str) -> Orders:
        rows = self.db.execute("SELECT * FROM orders WHERE customer_id = ? ORDER BY created_utc DESC", (customer_id,)).fetchall()
        return Orders(orders=[self.order(r) for r in rows])

    def get(self, order_id: str, customer_id: str) -> Order:
        return self.order(self._row(order_id, customer_id))

    def boleto(self, order_id: str, customer_id: str) -> Boleto:
        order = self.get(order_id, customer_id)
        if order.payment != "boleto" or order.status != "awaiting_payment":
            raise ToolError(f"Order {order.order_id} has no open boleto (payment {order.payment}, status {order.status}).")
        due = (self.now() + timedelta(days=3)).strftime("%Y-%m-%d")
        digits = int(hashlib.sha256(order.order_id.encode()).hexdigest(), 16) % 10**44
        return Boleto(order_id=order.order_id, amount_brl=order.total_brl, due=due, digitable_line=f"00000.{digits:044d}"[:54])

    # -- writes
    def _replay(self, key: str, request_hash: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT request_hash, result FROM idempotency WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        if row["request_hash"] != request_hash:
            raise ToolError("This idempotency_key was already used for a different request.")
        result: dict[str, Any] = json.loads(row["result"])
        return result

    def cancel(self, order_id: str, customer_id: str, key: str) -> Order:
        request_hash = _hash("cancel", order_id.strip().upper(), customer_id)
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                if (done := self._replay(key, request_hash)) is not None:
                    self.db.execute("COMMIT")
                    return Order.model_validate(done)
                row = self._row(order_id, customer_id)
                if row["status"] in ("shipped", "delivered"):
                    raise ToolError(
                        f"Order {row['id']} was already {row['status']}: it cannot be cancelled. An exchange or return may apply."
                    )
                if row["status"] != "cancelled":
                    self.db.execute("UPDATE orders SET status = 'cancelled' WHERE id = ?", (row["id"],))
                result = self.order(self.db.execute("SELECT * FROM orders WHERE id = ?", (row["id"],)).fetchone())
                self.db.execute("INSERT INTO idempotency VALUES (?, ?, ?)", (key, request_hash, result.model_dump_json()))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return result

    def exchange(self, order_id: str, sku: str, reason: str, customer_id: str, key: str) -> Exchange:
        sku = sku.strip().upper()
        request_hash = _hash("exchange", order_id.strip().upper(), sku, reason.strip(), customer_id)
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                if (done := self._replay(key, request_hash)) is not None:
                    self.db.execute("COMMIT")
                    return Exchange.model_validate(done)
                row = self._row(order_id, customer_id)
                if row["status"] != "delivered" or not row["delivered_utc"]:
                    raise ToolError(f"Order {row['id']} is {row['status']}: an exchange needs a delivered order.")
                if self.now() - datetime.fromisoformat(row["delivered_utc"]) > timedelta(days=EXCHANGE_DAYS):
                    raise ToolError(f"Order {row['id']} was delivered more than {EXCHANGE_DAYS} days ago: outside the exchange window.")
                if sku not in {s for s, *_ in json.loads(row["items"])}:
                    raise ToolError(f"Order {row['id']} has no item {sku}.")
                if self.db.execute("SELECT 1 FROM exchanges WHERE order_id = ? AND sku = ?", (row["id"], sku)).fetchone():
                    raise ToolError(f"An exchange for {sku} of order {row['id']} is already open.")
                result = Exchange(
                    exchange_id="T" + uuid.uuid4().hex[:8].upper(), order_id=row["id"], sku=sku, reason=reason.strip(), status="opened"
                )
                self.db.execute(
                    "INSERT INTO exchanges VALUES (?, ?, ?, ?, ?)",
                    (result.exchange_id, row["id"], sku, result.reason, self.now().isoformat()),
                )
                self.db.execute("INSERT INTO idempotency VALUES (?, ?, ?)", (key, request_hash, result.model_dump_json()))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return result


# ---------------------------------------------------------------- server

_READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
_EXCHANGE = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
_CANCEL = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False)


def _customer() -> Any:
    return Field(pattern=r"^cli-[a-z0-9-]{1,40}$", description="The customer of this conversation (set by the platform)")


def _order_id() -> Any:
    return Field(pattern=r"^[Pp]\d{5}$", description="Order id, e.g. P10001 (from my_orders)")


def _key() -> Any:
    return Field(min_length=8, max_length=80, description="Unique per intended action; a retry reuses it")


def build_server(*, db_path: str = ":memory:", clock: Clock | None = None, sandbox: bool = False) -> MCPServer:
    store = Store(db_path, clock or (lambda: datetime.now(UTC)))
    server = MCPServer(
        "iakare-demo-orders",
        version="0.1.0",
        instructions=f"Orders, payment slips, exchanges and cancellations at {STORE_NAME}. " + FICTIONAL_NOTICE,
    )

    @server.tool(title="My orders", description="The customer's orders, newest first, with status, items and total.", annotations=_READ)
    def my_orders(customer_id: str = _customer()) -> Orders:
        return store.mine(customer_id)

    @server.tool(title="Get order", description="One order of the customer by its id.", annotations=_READ)
    def get_order(order_id: str = _order_id(), customer_id: str = _customer()) -> Order:
        return store.get(order_id, customer_id)

    @server.tool(
        title="Second copy of a boleto",
        description="A second copy of the open payment slip (boleto) of an order awaiting payment. Changes nothing.",
        annotations=_READ,
    )
    def boleto_copy(order_id: str = _order_id(), customer_id: str = _customer()) -> Boleto:
        return store.boleto(order_id, customer_id)

    @server.tool(
        title="Open an exchange",
        description=f"Open an exchange for one item (sku) of a delivered order, within {EXCHANGE_DAYS} days of delivery.",
        annotations=_EXCHANGE,
    )
    def create_exchange(
        order_id: str = _order_id(),
        sku: str = Field(pattern=r"^[A-Za-z0-9-]{2,20}$", description="Item sku from the order"),
        reason: str = Field(min_length=3, max_length=200, description="Why the customer wants the exchange"),
        customer_id: str = _customer(),
        idempotency_key: str = _key(),
    ) -> Exchange:
        return store.exchange(order_id, sku, reason, customer_id, idempotency_key)

    @server.tool(title="Cancel order", description="Cancel an order that has not shipped yet.", annotations=_CANCEL)
    def cancel_order(order_id: str = _order_id(), customer_id: str = _customer(), idempotency_key: str = _key()) -> Order:
        return store.cancel(order_id, customer_id, idempotency_key)

    if sandbox:

        @server.tool(
            title="Reset the sandbox",
            description="Evaluation only: restore the seed orders and optionally set the clock (ISO 8601 with offset).",
            annotations=_CANCEL,
        )
        def sandbox_reset(now: str | None = Field(default=None, max_length=40)) -> dict[str, str]:
            return store.reset(now)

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


def build_app(*, allowed_hosts: list[str], token: str | None, db_path: str = ":memory:", sandbox: bool = False) -> ASGIApp:
    app = build_server(db_path=db_path, sandbox=sandbox).streamable_http_app(
        streamable_http_path="/mcp",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=allowed_hosts),
    )
    return BearerGuard(app, token) if token else app


def app_from_env() -> ASGIApp:
    hosts = os.environ.get("ORDERS_ALLOWED_HOSTS", "127.0.0.1:*,localhost:*")
    return build_app(
        allowed_hosts=[h.strip() for h in hosts.split(",") if h.strip()],
        token=os.environ.get("ORDERS_TOKEN") or None,
        db_path=os.environ.get("ORDERS_DB", ":memory:"),
        sandbox=os.environ.get("ORDERS_SANDBOX") == "1",
    )
