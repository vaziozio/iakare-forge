"""Example booking MCP server for a FICTIONAL nail salon, over Streamable HTTP (mcp 2.3.0).

The reference scenario for an agent with actions (BACKLOG M3-14). It is an example, not part of the platform: the
platform only sees an MCP server with read tools and write tools, declared through the standard annotations.

- Read tools: `list_services`, `find_slots`, `my_bookings`.
- Write tools: `book` and `cancel`. Each takes an `idempotency_key`: a repeated call with the same key returns the
  first result instead of acting twice. The platform runs them only after the user confirms (ADR-0017).
- The server owns its rules: opening hours, no bookings in the past, no overlapping bookings for one person, and a
  booking can only be cancelled with the phone number it was made with.

Times are local to the salon (`SALON_TZ`, default America/Sao_Paulo) on the wire and stored in UTC.
Storage is SQLite (stdlib): `BOOKING_DB` is a file path, or `:memory:` (the default) for a throwaway run.

Sandbox mode (`BOOKING_SANDBOX=1`, for evaluation runs, ADR-0018) adds `sandbox_reset`: it deletes every booking and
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
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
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

FICTIONAL_NOTICE = "Fictional demo salon. No real business, person or price."
SLOT_MINUTES = 30
MAX_DAYS_AHEAD = 60

Clock = Callable[[], datetime]


@dataclass(frozen=True)
class Service:
    id: str
    name: str
    minutes: int
    price_brl: int


@dataclass(frozen=True)
class Salon:
    name: str
    timezone: str
    services: tuple[Service, ...]
    staff: tuple[tuple[str, str], ...]  # (id, name)
    opening: dict[int, tuple[time, time]]  # weekday (Mon=0) -> open, close; missing = closed


DEMO_SALON = Salon(
    name="Example Nail Studio",
    timezone="America/Sao_Paulo",
    services=(
        Service("manicure", "Manicure", 45, 40),
        Service("pedicure", "Pedicure", 60, 50),
        Service("gel", "Gel nails", 90, 120),
    ),
    staff=(("ana", "Ana"), ("bia", "Bia")),
    opening={d: (time(9), time(18)) for d in (1, 2, 3, 4)} | {5: (time(9), time(14))},  # Tue-Fri 9-18, Sat 9-14
)


# ---------------------------------------------------------------- tool results


class ServiceOut(BaseModel):
    id: str
    name: str
    minutes: int
    price_brl: int


class Catalogue(BaseModel):
    salon: str
    timezone: str
    services: list[ServiceOut]
    staff: list[dict[str, str]]
    opening_hours: dict[str, str]
    notice: str = FICTIONAL_NOTICE


class Slot(BaseModel):
    staff_id: str
    staff: str
    start: str = Field(description="Local time, YYYY-MM-DDTHH:MM")


class Slots(BaseModel):
    date: str
    service_id: str
    timezone: str
    slots: list[Slot]
    note: str | None = None
    notice: str = FICTIONAL_NOTICE


class Booking(BaseModel):
    booking_id: str
    status: Literal["booked", "cancelled"]
    service: str
    staff: str
    start: str = Field(description="Local time, YYYY-MM-DDTHH:MM")
    end: str
    timezone: str
    customer_name: str
    notice: str = FICTIONAL_NOTICE


class Bookings(BaseModel):
    bookings: list[Booking]
    notice: str = FICTIONAL_NOTICE


# ---------------------------------------------------------------- store

_SCHEMA = """
CREATE TABLE IF NOT EXISTS bookings (
  id TEXT PRIMARY KEY,
  service_id TEXT NOT NULL,
  staff_id TEXT NOT NULL,
  start_utc TEXT NOT NULL,
  end_utc TEXT NOT NULL,
  customer_name TEXT NOT NULL,
  customer_phone TEXT NOT NULL,
  status TEXT NOT NULL,
  created_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_bookings_staff ON bookings (staff_id, start_utc);
CREATE TABLE IF NOT EXISTS idempotency (
  key TEXT PRIMARY KEY,
  request_hash TEXT NOT NULL,
  booking_id TEXT NOT NULL
);
"""


def _digits(phone: str) -> str:
    return "".join(ch for ch in phone if ch.isdigit())


class Store:
    """All writes go through one lock and one transaction, so two requests can never book the same time."""

    def __init__(self, path: str, salon: Salon, clock: Clock) -> None:
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(_SCHEMA)
        self.lock = threading.Lock()
        self.salon = salon
        self.tz = ZoneInfo(salon.timezone)
        self.clock = clock
        self.real_clock = clock
        self.services = {s.id: s for s in salon.services}
        self.staff = dict(salon.staff)

    # -- time helpers
    def local(self, utc_iso: str) -> datetime:
        return datetime.fromisoformat(utc_iso).astimezone(self.tz)

    def parse_local(self, text: str) -> datetime:
        try:
            naive = datetime.strptime(text, "%Y-%m-%dT%H:%M")
        except ValueError:
            raise ToolError("start must be local time as YYYY-MM-DDTHH:MM, for example 2026-12-11T15:00") from None
        return naive.replace(tzinfo=self.tz)

    def now(self) -> datetime:
        return self.clock().astimezone(self.tz)

    def service(self, service_id: str) -> Service:
        if service_id not in self.services:
            raise ToolError(f"Unknown service '{service_id}'. Call list_services for the valid ids.")
        return self.services[service_id]

    def check_staff(self, staff_id: str) -> None:
        if staff_id not in self.staff:
            raise ToolError(f"Unknown staff '{staff_id}'. Call list_services for the valid ids.")

    def open_window(self, day: date) -> tuple[datetime, datetime] | None:
        hours = self.salon.opening.get(day.weekday())
        if hours is None:
            return None
        return datetime.combine(day, hours[0], self.tz), datetime.combine(day, hours[1], self.tz)

    def busy(self, staff_id: str, start: datetime, end: datetime, exclude: str | None = None) -> bool:
        row = self.db.execute(
            "SELECT 1 FROM bookings WHERE staff_id = ? AND status = 'booked' AND start_utc < ? AND end_utc > ? AND id != ?",
            (staff_id, end.astimezone(UTC).isoformat(), start.astimezone(UTC).isoformat(), exclude or ""),
        ).fetchone()
        return row is not None

    def booking(self, row: sqlite3.Row) -> Booking:
        start, end = self.local(row["start_utc"]), self.local(row["end_utc"])
        return Booking(
            booking_id=row["id"],
            status=row["status"],
            service=self.services[row["service_id"]].name,
            staff=self.staff[row["staff_id"]],
            start=start.strftime("%Y-%m-%dT%H:%M"),
            end=end.strftime("%Y-%m-%dT%H:%M"),
            timezone=self.salon.timezone,
            customer_name=row["customer_name"],
        )

    # -- reads
    def catalogue(self) -> Catalogue:
        days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        hours = {days[d]: f"{o:%H:%M}-{c:%H:%M}" for d, (o, c) in sorted(self.salon.opening.items())}
        return Catalogue(
            salon=self.salon.name,
            timezone=self.salon.timezone,
            services=[ServiceOut(id=s.id, name=s.name, minutes=s.minutes, price_brl=s.price_brl) for s in self.salon.services],
            staff=[{"id": i, "name": n} for i, n in self.salon.staff],
            opening_hours=hours,
        )

    def slots(self, day_text: str, service_id: str, staff_id: str | None) -> Slots:
        service = self.service(service_id)
        if staff_id:
            self.check_staff(staff_id)
        try:
            day = date.fromisoformat(day_text)
        except ValueError:
            raise ToolError("date must be YYYY-MM-DD") from None
        today = self.now().date()
        out = Slots(date=day.isoformat(), service_id=service_id, timezone=self.salon.timezone, slots=[])
        if day < today or day > today + timedelta(days=MAX_DAYS_AHEAD):
            out.note = f"Bookings are possible from today ({today.isoformat()}) up to {MAX_DAYS_AHEAD} days ahead."
            return out
        window = self.open_window(day)
        if window is None:
            out.note = "The salon is closed on this day."
            return out
        length = timedelta(minutes=service.minutes)
        staff = [staff_id] if staff_id else list(self.staff)
        start = window[0]
        while start + length <= window[1]:
            if start > self.now():
                for sid in staff:
                    if not self.busy(sid, start, start + length):
                        out.slots.append(Slot(staff_id=sid, staff=self.staff[sid], start=start.strftime("%Y-%m-%dT%H:%M")))
            start += timedelta(minutes=SLOT_MINUTES)
        if not out.slots:
            out.note = "No free time on this day for this service."
        return out

    def mine(self, phone: str) -> Bookings:
        rows = self.db.execute(
            "SELECT * FROM bookings WHERE customer_phone = ? AND status = 'booked' AND end_utc > ? ORDER BY start_utc",
            (_digits(phone), self.now().astimezone(UTC).isoformat()),
        ).fetchall()
        return Bookings(bookings=[self.booking(r) for r in rows])

    # -- sandbox
    def reset(self, now_text: str | None) -> dict[str, str]:
        if now_text:
            try:
                fixed = datetime.fromisoformat(now_text)
            except ValueError:
                raise ToolError("now must be ISO 8601 with an offset, for example 2026-12-08T10:00:00-03:00") from None
            if fixed.tzinfo is None:
                raise ToolError("now needs a time zone offset")
            offset = fixed - datetime.now(UTC)
            self.clock = lambda: datetime.now(UTC) + offset
        else:
            self.clock = self.real_clock
        with self.lock:
            self.db.execute("DELETE FROM bookings")
            self.db.execute("DELETE FROM idempotency")
        return {"status": "reset", "now": self.now().strftime("%Y-%m-%dT%H:%M"), "timezone": self.salon.timezone}

    # -- writes
    def _replay(self, key: str, request_hash: str) -> Booking | None:
        row = self.db.execute("SELECT request_hash, booking_id FROM idempotency WHERE key = ?", (key,)).fetchone()
        if row is None:
            return None
        if row["request_hash"] != request_hash:
            raise ToolError("This idempotency_key was already used for a different request.")
        found = self.db.execute("SELECT * FROM bookings WHERE id = ?", (row["booking_id"],)).fetchone()
        return self.booking(found)

    def book(self, service_id: str, staff_id: str, start_text: str, name: str, phone: str, key: str) -> Booking:
        service = self.service(service_id)
        self.check_staff(staff_id)
        if not name.strip() or len(_digits(phone)) < 8:
            raise ToolError("A customer name and a phone number are needed to book.")
        start = self.parse_local(start_text)
        end = start + timedelta(minutes=service.minutes)
        request_hash = _hash("book", service_id, staff_id, start_text, name.strip(), _digits(phone))
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                if (done := self._replay(key, request_hash)) is not None:
                    self.db.execute("COMMIT")
                    return done
                window = self.open_window(start.date())
                if start <= self.now():
                    raise ToolError("This time is in the past.")
                if window is None or start < window[0] or end > window[1] or start.minute % SLOT_MINUTES:
                    raise ToolError("This time is outside the opening hours or not on a slot boundary. Call find_slots.")
                if self.busy(staff_id, start, end):
                    raise ToolError("This time is no longer free. Call find_slots again.")
                booking_id = "B" + uuid.uuid4().hex[:8].upper()
                self.db.execute(
                    "INSERT INTO bookings VALUES (?, ?, ?, ?, ?, ?, ?, 'booked', ?)",
                    (
                        booking_id,
                        service_id,
                        staff_id,
                        start.astimezone(UTC).isoformat(),
                        end.astimezone(UTC).isoformat(),
                        name.strip(),
                        _digits(phone),
                        self.clock().astimezone(UTC).isoformat(),
                    ),
                )
                self.db.execute("INSERT INTO idempotency VALUES (?, ?, ?)", (key, request_hash, booking_id))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return self.booking(self.db.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone())

    def cancel(self, booking_id: str, phone: str, key: str) -> Booking:
        request_hash = _hash("cancel", booking_id, _digits(phone))
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                if (done := self._replay(key, request_hash)) is not None:
                    self.db.execute("COMMIT")
                    return done
                row = self.db.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
                # The same message for "not found" and "not yours": a caller cannot probe other people's bookings.
                if row is None or not hmac.compare_digest(row["customer_phone"], _digits(phone)):
                    raise ToolError(f"No booking {booking_id} for this customer.")
                if row["status"] == "booked":
                    if self.local(row["start_utc"]) <= self.now():
                        raise ToolError("This booking has already started and cannot be cancelled here.")
                    self.db.execute("UPDATE bookings SET status = 'cancelled' WHERE id = ?", (booking_id,))
                self.db.execute("INSERT INTO idempotency VALUES (?, ?, ?)", (key, request_hash, booking_id))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise
        return self.booking(self.db.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone())


def _hash(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


# ---------------------------------------------------------------- server

_READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
_BOOK = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False)
_CANCEL = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False)


def _phone() -> Any:
    return Field(min_length=8, max_length=32, description="Customer phone number")


def _key() -> Any:
    return Field(min_length=8, max_length=80, description="Unique per intended action; a retry reuses it")


def build_server(*, db_path: str = ":memory:", salon: Salon = DEMO_SALON, clock: Clock | None = None, sandbox: bool = False) -> MCPServer:
    store = Store(db_path, salon, clock or (lambda: datetime.now(UTC)))
    server = MCPServer(
        "iakare-demo-booking",
        version="0.1.0",
        instructions=f"Book and cancel appointments at {salon.name}. " + FICTIONAL_NOTICE,
    )

    @server.tool(
        title="List services",
        description="Services (id, duration, price in BRL), staff and opening hours of the salon.",
        annotations=_READ,
    )
    def list_services() -> Catalogue:
        return store.catalogue()

    @server.tool(
        title="Find free times",
        description="Free start times on one day for one service, optionally for one staff member. Times are local.",
        annotations=_READ,
    )
    def find_slots(
        date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$", description="Day, YYYY-MM-DD"),
        service_id: str = Field(max_length=40, description="From list_services"),
        staff_id: str | None = Field(default=None, max_length=40, description="Optional, from list_services"),
    ) -> Slots:
        return store.slots(date, service_id, staff_id)

    @server.tool(
        title="My bookings",
        description="Upcoming bookings of the customer.",
        annotations=_READ,
    )
    def my_bookings(customer_phone: str = _phone()) -> Bookings:
        return store.mine(customer_phone)

    @server.tool(
        title="Book",
        description="Book a service with one staff member at a free start time returned by find_slots.",
        annotations=_BOOK,
    )
    def book(
        service_id: str = Field(max_length=40, description="From list_services"),
        staff_id: str = Field(max_length=40, description="From find_slots"),
        start: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$", description="Local time from find_slots, YYYY-MM-DDTHH:MM"),
        customer_name: str = Field(min_length=1, max_length=80),
        customer_phone: str = _phone(),
        idempotency_key: str = _key(),
    ) -> Booking:
        return store.book(service_id, staff_id, start, customer_name, customer_phone, idempotency_key)

    @server.tool(
        title="Cancel booking",
        description="Cancel one of the customer's bookings by its id (from my_bookings).",
        annotations=_CANCEL,
    )
    def cancel(
        booking_id: str = Field(pattern=r"^B[0-9A-F]{8}$", description="From my_bookings"),
        customer_phone: str = _phone(),
        idempotency_key: str = _key(),
    ) -> Booking:
        return store.cancel(booking_id, customer_phone, idempotency_key)

    if sandbox:

        @server.tool(
            title="Reset the sandbox",
            description="Evaluation only: delete every booking and optionally set the clock (ISO 8601 with offset).",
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
    hosts = os.environ.get("BOOKING_ALLOWED_HOSTS", "127.0.0.1:*,localhost:*")
    return build_app(
        allowed_hosts=[h.strip() for h in hosts.split(",") if h.strip()],
        token=os.environ.get("BOOKING_TOKEN") or None,
        db_path=os.environ.get("BOOKING_DB", ":memory:"),
        sandbox=os.environ.get("BOOKING_SANDBOX") == "1",
    )
