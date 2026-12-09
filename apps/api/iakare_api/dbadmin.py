"""Database setup and checks (ADR-0032).

    python -m iakare_api.dbadmin setup    migrate as the owner; on PostgreSQL also create or update the application
                                          role and grant it data access (never ownership, never BYPASSRLS)
    python -m iakare_api.dbadmin doctor   check, as the API connects, that row-level security applies to it

Connections: `IAKARE_MIGRATION_DATABASE_URL` (owner; falls back to `IAKARE_DATABASE_URL`) for setup, and
`IAKARE_DATABASE_URL` (the API's) for doctor. The application role's password comes from `IAKARE_DB_APP_PASSWORD`
only, never from an argument, and is never printed.
"""

from __future__ import annotations

import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.engine import Connection

from iakare_api.config import Settings, get_settings
from iakare_api.db import make_engine
from iakare_api.tenancy import TENANT_TABLES

ROLE_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
MIGRATIONS = Path(__file__).resolve().parent / "migrations"  # package data: also there when installed


@dataclass
class Report:
    dialect: str
    user: str | None = None
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def migrate(url: str) -> None:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    cfg.attributes["database_url"] = url
    command.upgrade(cfg, "head")


def grant_app_role(conn: Connection, role: str, password: str | None) -> str:
    """Create the role if missing (a password is then required), else update its password when one is given.
    The role logs in, owns nothing, and cannot bypass row-level security."""
    if not ROLE_NAME.match(role):
        raise ValueError("IAKARE_DB_APP_ROLE must be a lower-case identifier")
    exists = conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).first() is not None
    if not exists and not password:
        raise ValueError(f"role {role} does not exist: set IAKARE_DB_APP_PASSWORD to create it")
    verb = "ALTER" if exists else "CREATE"
    attrs = "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS NOINHERIT"
    # DDL takes no bind parameters: PostgreSQL's format() quotes the name (%I) and the password (%L).
    with_password = " PASSWORD %L" if password else ""
    ddl = conn.execute(
        text(f"SELECT format('{verb} ROLE %I {attrs}{with_password}', CAST(:r AS text), CAST(:p AS text))"),
        {"r": role, "p": password or ""},
    ).scalar_one()
    conn.execute(text(str(ddl)))
    db = conn.execute(text("SELECT quote_ident(current_database())")).scalar_one()
    quoted = conn.execute(text("SELECT quote_ident(CAST(:r AS text))"), {"r": role}).scalar_one()
    for statement in (
        "GRANT CONNECT ON DATABASE {db} TO {role}",
        "GRANT USAGE ON SCHEMA public TO {role}",
        "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {role}",
        "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {role}",
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {role}",
        "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO {role}",
    ):
        conn.execute(text(statement.format(db=db, role=quoted)))
    return "updated" if exists else "created"


def setup(settings: Settings) -> str:
    url = settings.migration_database_url or settings.database_url
    migrate(url)
    if not url.startswith("postgresql"):
        return "migrated (SQLite: no row-level security; the application filter is the only barrier)"
    engine = make_engine(url)
    try:
        with engine.begin() as conn:
            pw = settings.db_app_password.get_secret_value() if settings.db_app_password else None
            done = grant_app_role(conn, settings.db_app_role, pw)
    finally:
        engine.dispose()
    return f"migrated; application role {settings.db_app_role} {done}"


def check(conn: Connection) -> Report:
    """What the API's connection can do: superuser, BYPASSRLS or table ownership defeat row-level security."""
    report = Report(dialect=conn.dialect.name)
    if conn.dialect.name != "postgresql":
        report.notes.append("SQLite: no row-level security; tenant isolation relies on the application filter")
        return report
    user, superuser, bypass = conn.execute(
        text("SELECT r.rolname, r.rolsuper, r.rolbypassrls FROM pg_roles r WHERE r.rolname = current_user")
    ).one()
    report.user = str(user)
    if superuser:
        report.problems.append(f"{user} is a superuser: row-level security does not apply to it")
    if bypass:
        report.problems.append(f"{user} has BYPASSRLS: row-level security does not apply to it")
    rows = conn.execute(
        text(
            "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity, pg_get_userbyid(c.relowner) "
            "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'public' AND c.relkind = 'r' AND c.relname = ANY(:names)"
        ),
        {"names": [*TENANT_TABLES, "tenants"]},
    ).all()
    found = {r[0] for r in rows}
    missing = sorted({*TENANT_TABLES, "tenants"} - found)
    if missing:
        report.problems.append(f"tables missing (run setup): {', '.join(missing)}")
    owned = sorted(r[0] for r in rows if r[3] == user)
    if owned:
        report.notes.append(f"{user} owns {len(owned)} tables: covered by FORCE ROW LEVEL SECURITY, but use a separate role")
    unprotected = sorted(r[0] for r in rows if not (r[1] and r[2]))
    if unprotected:
        report.problems.append(f"row-level security not enabled and forced on: {', '.join(unprotected)}")
    return report


def doctor(settings: Settings) -> Report:
    engine = make_engine(settings.database_url)
    try:
        with engine.connect() as conn:
            return check(conn)
    finally:
        engine.dispose()


def main(argv: list[str]) -> int:
    settings = get_settings()
    if argv[1:2] == ["setup"]:
        print(setup(settings))
        return 0
    if argv[1:2] == ["doctor"]:
        report = doctor(settings)
        print(json.dumps(asdict(report) | {"ok": report.ok}, indent=2))
        return 0 if report.ok else 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
