"""A project's status: `active` or `inactive` (ADR-0036)

An inactive project is hidden from the project list and the review queue; nothing of it is deleted, and it can be
made active again. Existing projects are active.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-12
"""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A plain ADD COLUMN: a batch copy of `projects` on SQLite fails, every project being referenced by its stacks.
    op.add_column("projects", sa.Column("status", sa.String(16), nullable=False, server_default="active"))
    if op.get_bind().dialect.name == "postgresql":  # SQLite cannot add a constraint to an existing table
        op.create_check_constraint("ck_projects_status", "projects", "status IN ('active', 'inactive')")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.drop_constraint("ck_projects_status", "projects", type_="check")
    op.drop_column("projects", "status")  # SQLite 3.35+: a column without a constraint or index drops in place
