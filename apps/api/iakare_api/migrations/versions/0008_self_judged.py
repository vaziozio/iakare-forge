"""Whether a judged score came from the answering model judging itself (ADR-0023)

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-08
"""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # NULL on older scores: before ADR-0023 a judge could be the answering model without being recorded as such.
    with op.batch_alter_table("eval_scores") as batch:
        batch.add_column(sa.Column("self_judged", sa.Boolean(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("eval_scores") as batch:
        batch.drop_column("self_judged")
