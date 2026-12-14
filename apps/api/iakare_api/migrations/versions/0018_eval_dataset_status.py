"""Golden-set versions can be marked inactive instead of deleted (ADR-0048)

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-14
"""

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A column of eval_datasets, which already has row-level security (0010): no new policy needed.
    op.add_column("eval_datasets", sa.Column("status", sa.String(16), nullable=False, server_default="active"))


def downgrade() -> None:
    op.drop_column("eval_datasets", "status")
