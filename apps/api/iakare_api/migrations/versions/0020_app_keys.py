"""Application keys for /runtime/v1 (ADR-0051, ADR-0032 phase A3)

`app_keys` under row-level security, readable by the auth scope (a key is looked up before its tenant is known).
`runs.app_key_id` records which key made a request; `pending_actions.owner` binds a confirmation to the credential
and end user that proposed it. Downgrade drops them (keys stop working; pending actions lose their binding).

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-15
"""

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

TENANT_TABLES = ("app_keys",)
TENANT = "current_setting('iakare.tenant_id', true)"
AUTH = "current_setting('iakare.scope', true) = 'auth'"


def upgrade() -> None:
    op.create_table(
        "app_keys",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("stack_id", sa.String(36), sa.ForeignKey("stacks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("prefix", sa.String(24), nullable=False),
        sa.Column("key_hash", sa.String(64), nullable=False),
        sa.Column("assert_principal", sa.Boolean(), nullable=False),
        sa.Column("rate_per_minute", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.String(120), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("prefix", name="uq_app_keys_prefix"),
    )
    op.create_index("ix_app_keys_tenant_id", "app_keys", ["tenant_id"])
    op.create_index("ix_app_keys_stack_id", "app_keys", ["stack_id"])
    with op.batch_alter_table("runs") as batch:
        batch.add_column(sa.Column("app_key_id", sa.String(36), nullable=True))
        batch.create_index("ix_runs_app_key_id", ["app_key_id"])
    with op.batch_alter_table("pending_actions") as batch:
        batch.add_column(sa.Column("owner", sa.String(200), nullable=True))
    if op.get_bind().dialect.name == "postgresql":
        for table in TENANT_TABLES:
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {table} USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})")
        op.execute(f"CREATE POLICY auth_lookup ON app_keys FOR SELECT USING ({AUTH})")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY auth_lookup ON app_keys")
        for table in TENANT_TABLES:
            op.execute(f"DROP POLICY tenant_isolation ON {table}")
    with op.batch_alter_table("pending_actions") as batch:
        batch.drop_column("owner")
    with op.batch_alter_table("runs") as batch:
        batch.drop_index("ix_runs_app_key_id")
        batch.drop_column("app_key_id")
    op.drop_index("ix_app_keys_stack_id", "app_keys")
    op.drop_index("ix_app_keys_tenant_id", "app_keys")
    op.drop_table("app_keys")
