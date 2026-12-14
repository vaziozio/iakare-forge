"""A project's release policy: the evaluation bar a version must pass to be released (ADR-0046)

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-14
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A column of projects, which already has row-level security (0010): no new policy needed.
    op.add_column("projects", sa.Column("release_policy", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=True))


def downgrade() -> None:
    op.drop_column("projects", "release_policy")
