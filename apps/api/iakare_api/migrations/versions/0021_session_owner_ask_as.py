"""Conversations bound to their owner, and *Ask as* recorded (ADR-0052)

`session_turns.owner` and `session_values.owner` ("<credential>|<end user>", like `pending_actions.owner`):
another credential or end user with the same session id reads nothing. Rows written before have no owner and are no
longer read (conversations restart). `runs.impersonated_by`: the studio user behind an *Ask as* request. Reversible.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-15
"""

import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("session_turns", "session_values"):
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("owner", sa.String(200), nullable=True))
    with op.batch_alter_table("runs") as batch:
        batch.add_column(sa.Column("impersonated_by", sa.String(120), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("runs") as batch:
        batch.drop_column("impersonated_by")
    for table in ("session_values", "session_turns"):
        with op.batch_alter_table(table) as batch:
            batch.drop_column("owner")
