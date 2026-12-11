"""Users, memberships and the audit `via` (ADR-0032, phase A2)

- `users`: one row per (issuer, subject) of a verified OIDC token. Email and name are for display only. No tenant:
  the same person can belong to several tenants, so the table has no row-level security.
- `memberships`: a user's role in one project of a tenant, or in every project of it (`project_id` null). Roles come
  only from here, never from token claims.
- `audit_events.via`: how the actor was authenticated (`local` or `token`). Existing rows were all local.
- PostgreSQL only: `memberships` gets the tenant policy of every tenant table, plus a read-only policy for the `auth`
  scope, where a request looks up the memberships of its user before it knows its tenant.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-11
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

TENANT_TABLES = ("memberships",)
TENANT = "current_setting('iakare.tenant_id', true)"
AUTH = "current_setting('iakare.scope', true) = 'auth'"


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("issuer", sa.String(255), nullable=False),
        sa.Column("subject", sa.String(255), nullable=False),
        sa.Column("email", sa.String(320), nullable=True),
        sa.Column("name", sa.String(200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("issuer", "subject", name="uq_users_issuer_subject"),
    )
    op.create_table(
        "memberships",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), sa.ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("created_by", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("role IN ('viewer', 'editor', 'operator', 'admin')", name="ck_memberships_role"),
    )
    op.create_index("ix_memberships_user_id", "memberships", ["user_id"])
    op.create_index("ix_memberships_tenant_id", "memberships", ["tenant_id"])
    # One row per role and scope; a null project (every project) is one scope, which a plain unique constraint would
    # not enforce (NULLs are distinct).
    op.create_index(
        "uq_memberships_scope_role",
        "memberships",
        ["tenant_id", "user_id", sa.text("coalesce(project_id, '')"), "role"],
        unique=True,
    )
    with op.batch_alter_table("audit_events") as batch:
        batch.add_column(sa.Column("via", sa.String(80), nullable=False, server_default="local"))

    if op.get_bind().dialect.name != "postgresql":
        return
    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})")
    op.execute(f"CREATE POLICY auth_lookup ON memberships FOR SELECT USING ({AUTH})")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY auth_lookup ON memberships")
        for table in TENANT_TABLES:
            op.execute(f"DROP POLICY tenant_isolation ON {table}")
    with op.batch_alter_table("audit_events") as batch:
        batch.drop_column("via")
    op.drop_index("uq_memberships_scope_role", table_name="memberships")
    op.drop_index("ix_memberships_tenant_id", table_name="memberships")
    op.drop_index("ix_memberships_user_id", table_name="memberships")
    op.drop_table("memberships")
    op.drop_table("users")
