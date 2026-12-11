"""Database setup and checks (ADR-0032).

    python -m iakare_api.dbadmin setup    migrate as the owner; on PostgreSQL also create or update the application
                                          role and grant it data access (never ownership, never BYPASSRLS)
    python -m iakare_api.dbadmin doctor   check, as the API connects, that row-level security applies to it
    python -m iakare_api.dbadmin grant --issuer URL --sub SUBJECT --role ROLE [--project ID] [--tenant ID]
                                          give a user a role (OIDC mode); without --project, in every project
    python -m iakare_api.dbadmin revoke --issuer URL --sub SUBJECT [--role ROLE] [--project ID] [--tenant ID]
    python -m iakare_api.dbadmin members [--tenant ID]

Roles are granted here, on the server, and nowhere else: there is no HTTP route that makes the first admin, and token
claims never grant a role (ADR-0032). Grants and revocations are audited with the actor `dbadmin`.

Connections: `IAKARE_MIGRATION_DATABASE_URL` (owner; falls back to `IAKARE_DATABASE_URL`) for setup, and
`IAKARE_DATABASE_URL` (the API's) for doctor. The application role's password comes from `IAKARE_DB_APP_PASSWORD`
only, never from an argument, and is never printed.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import delete, select, text
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from iakare_api.config import Settings, get_settings
from iakare_api.db import Database, make_engine
from iakare_api.models import Membership, Project, User
from iakare_api.services import audit, ensure_tenant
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


ROLES = ("viewer", "editor", "operator", "admin")


def _membership_scope(session: Session, tenant: str, project: str | None) -> None:
    if project is not None:
        row = session.get(Project, project)
        if row is None or row.tenant_id != tenant:
            raise ValueError(f"project {project} not found in tenant {tenant}")


def grant(settings: Settings, issuer: str, subject: str, role: str, project: str | None = None, tenant: str | None = None) -> str:
    """Give the user (issuer, subject) a role; the user row is created if they never signed in. Idempotent."""
    if role not in ROLES:
        raise ValueError(f"role must be one of {', '.join(ROLES)}")
    tenant = tenant or settings.tenant_id
    db = Database(settings.database_url)
    try:
        with db.auth() as s:
            user = s.scalar(select(User).where(User.issuer == issuer, User.subject == subject))
            if user is None:
                user = User(issuer=issuer, subject=subject)
                s.add(user)
                s.commit()
            user_id = user.id
        with db.tenant(tenant, actor="dbadmin", via="cli") as s:
            ensure_tenant(s, tenant)
            _membership_scope(s, tenant, project)
            existing = s.scalar(
                select(Membership).where(
                    Membership.tenant_id == tenant,
                    Membership.user_id == user_id,
                    Membership.project_id.is_(None) if project is None else Membership.project_id == project,
                    Membership.role == role,
                )
            )
            if existing is not None:
                return f"unchanged: {role} in {project or 'every project'} of {tenant}"
            s.add(Membership(tenant_id=tenant, user_id=user_id, project_id=project, role=role, created_by="dbadmin"))
            audit(s, tenant, project, "membership.grant", "user", user_id, {"role": role, "scope": project or "*"})
            s.commit()
        return f"granted: {role} in {project or 'every project'} of {tenant} to user {user_id}"
    finally:
        db.engine.dispose()


def revoke(
    settings: Settings, issuer: str, subject: str, role: str | None = None, project: str | None = None, tenant: str | None = None
) -> int:
    """Remove the user's roles in that scope (all of them without --role). Returns how many were removed."""
    tenant = tenant or settings.tenant_id
    db = Database(settings.database_url)
    try:
        with db.auth() as s:
            user = s.scalar(select(User).where(User.issuer == issuer, User.subject == subject))
            if user is None:
                return 0
            user_id = user.id
        with db.tenant(tenant, actor="dbadmin", via="cli") as s:
            where = [Membership.tenant_id == tenant, Membership.user_id == user_id]
            where.append(Membership.project_id.is_(None) if project is None else Membership.project_id == project)
            if role:
                where.append(Membership.role == role)
            removed = getattr(s.execute(delete(Membership).where(*where)), "rowcount", 0)
            if removed:
                audit(s, tenant, project, "membership.revoke", "user", user_id, {"role": role or "*", "scope": project or "*"})
            s.commit()
            return int(removed or 0)
    finally:
        db.engine.dispose()


def members(settings: Settings, tenant: str | None = None) -> list[dict[str, str | None]]:
    tenant = tenant or settings.tenant_id
    db = Database(settings.database_url)
    try:
        with db.tenant(tenant) as s:
            rows = s.execute(select(Membership, User).join(User, User.id == Membership.user_id).where(Membership.tenant_id == tenant)).all()
            return [
                {"user": u.id, "issuer": u.issuer, "subject": u.subject, "email": u.email, "role": m.role, "project": m.project_id}
                for m, u in rows
            ]
    finally:
        db.engine.dispose()


def main(argv: list[str]) -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(prog="python -m iakare_api.dbadmin", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("setup")
    sub.add_parser("doctor")
    for name in ("grant", "revoke"):
        p = sub.add_parser(name)
        p.add_argument("--issuer", required=True)
        p.add_argument("--sub", required=True, dest="subject")
        p.add_argument("--role", required=name == "grant", choices=ROLES)
        p.add_argument("--project")
        p.add_argument("--tenant")
    sub.add_parser("members").add_argument("--tenant")
    args = parser.parse_args(argv[1:])
    if args.command == "setup":
        print(setup(settings))
        return 0
    if args.command == "doctor":
        report = doctor(settings)
        print(json.dumps(asdict(report) | {"ok": report.ok}, indent=2))
        return 0 if report.ok else 1
    try:
        if args.command == "grant":
            print(grant(settings, args.issuer, args.subject, args.role, args.project, args.tenant))
        elif args.command == "revoke":
            print(f"revoked: {revoke(settings, args.issuer, args.subject, args.role, args.project, args.tenant)}")
        else:
            print(json.dumps(members(settings, args.tenant), indent=2))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
