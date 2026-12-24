"""Votes on real requests (ADR-0062)

`run_feedback`: append-only, one row per change of the caller's vote on one request; no text. Tenant-isolated by
row-level security on PostgreSQL like every tenant table (ADR-0032).

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-24
"""

import sqlalchemy as sa
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

TENANT_TABLES = ("run_feedback",)
TENANT = "current_setting('iakare.tenant_id', true)"


def upgrade() -> None:
    op.create_table(
        "run_feedback",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("vote", sa.String(10), nullable=False),
        sa.Column("reason", sa.String(20), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "run_id", "version", name="uq_run_feedback_version"),
    )
    op.create_index("ix_run_feedback_run_id", "run_feedback", ["run_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE run_feedback ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE run_feedback FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON run_feedback USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY tenant_isolation ON run_feedback")
    op.drop_index("ix_run_feedback_run_id", "run_feedback")
    op.drop_table("run_feedback")
