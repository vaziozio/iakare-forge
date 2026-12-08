"""Judged scores of runs, online and offline, and the source of a run (ADR-0021, BACKLOG M4-1)

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-08
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    with op.batch_alter_table("runs") as batch:
        batch.add_column(sa.Column("source", sa.String(10), nullable=False, server_default="request"))
    op.create_table(
        "eval_scores",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("stack_id", sa.String(36), sa.ForeignKey("stacks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=False),
        sa.Column("run_id", sa.String(36), sa.ForeignKey("runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(10), nullable=False),
        sa.Column("eval_run_id", sa.String(36), nullable=True),
        sa.Column("metric", sa.String(40), nullable=False),
        sa.Column("metric_version", sa.String(40), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("label", sa.String(40), nullable=True),
        sa.Column("reason", sa.String(60), nullable=True),
        sa.Column("judge_component", sa.String(60), nullable=True),
        sa.Column("judge_model", sa.String(200), nullable=True),
        sa.Column("prompt_version", sa.String(20), nullable=False),
        sa.Column("inclusion_probability", sa.Float(), nullable=True),
        sa.Column("judge_calls", sa.Integer(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("scored_at", TS, nullable=True),
        sa.UniqueConstraint("run_id", "metric", "source", name="uq_eval_scores_run_metric"),
    )
    op.create_index("ix_eval_scores_run_id", "eval_scores", ["run_id"])
    op.create_index("ix_eval_scores_project_created", "eval_scores", ["project_id", "created_at"])
    op.create_index("ix_eval_scores_stack_revision", "eval_scores", ["stack_id", "revision", "source"])


def downgrade() -> None:
    op.drop_index("ix_eval_scores_stack_revision", table_name="eval_scores")
    op.drop_index("ix_eval_scores_project_created", table_name="eval_scores")
    op.drop_index("ix_eval_scores_run_id", table_name="eval_scores")
    op.drop_table("eval_scores")
    with op.batch_alter_table("runs") as batch:
        batch.drop_column("source")
