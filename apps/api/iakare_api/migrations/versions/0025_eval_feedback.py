"""People's votes on evaluation answers (ADR-0061)

`eval_feedback`: append-only, one row per change of a person's vote on one turn; no text. Tenant-isolated by row-level
security on PostgreSQL like every tenant table (ADR-0032).

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-23
"""

import sqlalchemy as sa
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None

TENANT_TABLES = ("eval_feedback",)
TENANT = "current_setting('iakare.tenant_id', true)"


def upgrade() -> None:
    op.create_table(
        "eval_feedback",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("eval_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target", sa.String(40), nullable=False),
        sa.Column("case_id", sa.String(80), nullable=False),
        sa.Column("repetition", sa.Integer(), nullable=False),
        sa.Column("turn", sa.Integer(), nullable=False),
        sa.Column("actor", sa.String(120), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("vote", sa.String(10), nullable=False),
        sa.Column("reason", sa.String(20), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "tenant_id", "run_id", "target", "case_id", "repetition", "turn", "actor", "version", name="uq_eval_feedback_version"
        ),
    )
    op.create_index("ix_eval_feedback_run_id", "eval_feedback", ["run_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE eval_feedback ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE eval_feedback FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON eval_feedback USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY tenant_isolation ON eval_feedback")
    op.drop_index("ix_eval_feedback_run_id", "eval_feedback")
    op.drop_table("eval_feedback")
