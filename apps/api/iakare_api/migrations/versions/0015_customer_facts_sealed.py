"""Customer facts sealed at rest (ADR-0043): `wrapped_key` and `ciphertext`, `text` nullable

Facts written with a secrets master key are sealed like secrets (a data key per fact, wrapped by the master key).
Existing plain rows stay readable. Downgrade refuses while sealed rows exist: they would lose their text.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-12
"""

import sqlalchemy as sa
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("customer_facts") as batch:
        batch.add_column(sa.Column("wrapped_key", sa.LargeBinary(), nullable=True))
        batch.add_column(sa.Column("ciphertext", sa.LargeBinary(), nullable=True))
        batch.alter_column("text", existing_type=sa.String(300), nullable=True)


def downgrade() -> None:
    sealed = op.get_bind().execute(sa.text("SELECT count(*) FROM customer_facts WHERE text IS NULL")).scalar()
    if sealed:
        raise RuntimeError(f"{sealed} sealed customer fact(s) would lose their text: erase them before downgrading")
    with op.batch_alter_table("customer_facts") as batch:
        batch.alter_column("text", existing_type=sa.String(300), nullable=False)
        batch.drop_column("ciphertext")
        batch.drop_column("wrapped_key")
