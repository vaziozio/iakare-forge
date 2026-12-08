"""Estimated cost of runs and judge calls from the dated price table (ADR-0022)

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-08
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("runs") as batch:
        batch.add_column(sa.Column("cost_usd", sa.Float(), nullable=True))
        batch.add_column(sa.Column("cost_note", sa.String(160), nullable=True))
    with op.batch_alter_table("eval_scores") as batch:
        batch.add_column(sa.Column("cost_usd", sa.Float(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("eval_scores") as batch:
        batch.drop_column("cost_usd")
    with op.batch_alter_table("runs") as batch:
        batch.drop_column("cost_note")
        batch.drop_column("cost_usd")
