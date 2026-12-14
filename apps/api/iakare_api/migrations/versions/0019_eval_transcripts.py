"""Evaluation answers, kept only where a project opts in: sealed, redacted, expiring (ADR-0050)

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-14
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

TENANT_TABLES = ("eval_transcripts",)
TENANT = "current_setting('iakare.tenant_id', true)"


def upgrade() -> None:
    op.add_column("projects", sa.Column("eval_transcripts", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=True))
    op.create_table(
        "eval_transcripts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("eval_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("target", sa.String(40), nullable=False),
        sa.Column("case_id", sa.String(80), nullable=False),
        sa.Column("repetition", sa.Integer(), nullable=False),
        sa.Column("turn", sa.Integer(), nullable=False),
        sa.Column("wrapped_key", sa.LargeBinary(), nullable=False),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_eval_transcripts_tenant_id", "eval_transcripts", ["tenant_id"])
    op.create_index("ix_eval_transcripts_run_id", "eval_transcripts", ["run_id"])
    op.create_index("ix_eval_transcripts_expires_at", "eval_transcripts", ["expires_at"])
    if op.get_bind().dialect.name == "postgresql":
        for table in TENANT_TABLES:
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {table} USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        for table in TENANT_TABLES:
            op.execute(f"DROP POLICY tenant_isolation ON {table}")
    op.drop_index("ix_eval_transcripts_expires_at", "eval_transcripts")
    op.drop_index("ix_eval_transcripts_run_id", "eval_transcripts")
    op.drop_index("ix_eval_transcripts_tenant_id", "eval_transcripts")
    op.drop_table("eval_transcripts")
    op.drop_column("projects", "eval_transcripts")
