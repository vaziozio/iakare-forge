"""Application-key rate limit shared by every API replica (ADR-0057)

`app_key_usage`: one row per key and UTC minute (`minute` = floor(Unix time / 60)) with the number of requests
counted. No tenant and no row-level security, like `browser_sessions`: it is read while a key is authenticated,
before its tenant is known. Rows older than the previous minute are deleted by the worker.

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-15
"""

import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "app_key_usage",
        sa.Column("key_id", sa.String(36), sa.ForeignKey("app_keys.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("minute", sa.Integer, primary_key=True),
        sa.Column("count", sa.Integer, nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_table("app_key_usage")
