"""Long-term memory per customer: `customer_facts` (ADR-0041)

Facts a customer confirmed, keyed by a hash of the channel's customer id, with an expiry. Tenant-isolated by row-level
security on PostgreSQL like every tenant table (ADR-0031).

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-12
"""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None

TENANT_TABLES = ("customer_facts",)
TENANT = "current_setting('iakare.tenant_id', true)"


def upgrade() -> None:
    op.create_table(
        "customer_facts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("stack_id", sa.String(36), sa.ForeignKey("stacks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("subject_hash", sa.String(64), nullable=False),
        sa.Column("text", sa.String(300), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_customer_facts_subject", "customer_facts", ["stack_id", "subject_hash", "expires_at"])
    op.create_index("ix_customer_facts_tenant_id", "customer_facts", ["tenant_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE customer_facts ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE customer_facts FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON customer_facts USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY tenant_isolation ON customer_facts")
    op.drop_index("ix_customer_facts_tenant_id", "customer_facts")
    op.drop_index("ix_customer_facts_subject", "customer_facts")
    op.drop_table("customer_facts")
