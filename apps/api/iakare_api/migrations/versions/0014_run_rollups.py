"""Runs view pre-aggregation: `run_rollups` and an index on runs by design, source and time (ADR-0042)

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-12
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

TENANT_TABLES = ("run_rollups",)
TENANT = "current_setting('iakare.tenant_id', true)"


def upgrade() -> None:
    op.create_index("ix_runs_stack_source_created", "runs", ["stack_id", "source", "created_at"])
    op.create_table(
        "run_rollups",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("stack_id", sa.String(36), sa.ForeignKey("stacks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source", sa.String(10), nullable=False),
        sa.Column("day", sa.String(10), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("data", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "stack_id", "source", "day", "revision", "model", name="uq_run_rollups_group"),
    )
    op.create_index("ix_run_rollups_tenant_id", "run_rollups", ["tenant_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE run_rollups ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE run_rollups FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON run_rollups USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY tenant_isolation ON run_rollups")
    op.drop_index("ix_run_rollups_tenant_id", "run_rollups")
    op.drop_table("run_rollups")
    op.drop_index("ix_runs_stack_source_created", "runs")
