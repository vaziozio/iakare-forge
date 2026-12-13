"""Monthly cost budgets per tenant, project and design, and their alerts (ADR-0045)

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-12
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

TENANT_TABLES = ("cost_budgets", "budget_alerts")
TENANT = "current_setting('iakare.tenant_id', true)"


def upgrade() -> None:
    op.create_table(
        "cost_budgets",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("scope", sa.String(10), nullable=False),
        sa.Column("scope_id", sa.String(64), nullable=False),
        sa.Column("monthly_usd", sa.Float(), nullable=False),
        sa.Column("on_reach", sa.String(10), nullable=False),
        sa.Column("thresholds", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=False),
        sa.Column("timezone", sa.String(64), nullable=False),
        sa.Column("updated_by", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "scope", "scope_id", name="uq_cost_budgets_scope"),
    )
    op.create_index("ix_cost_budgets_tenant_id", "cost_budgets", ["tenant_id"])
    op.create_table(
        "budget_alerts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("budget_id", sa.String(36), sa.ForeignKey("cost_budgets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("period", sa.String(7), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("threshold", sa.Float(), nullable=False),
        sa.Column("spent_usd", sa.Float(), nullable=False),
        sa.Column("limit_usd", sa.Float(), nullable=False),
        sa.Column("projected_usd", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "budget_id", "period", "kind", "threshold", name="uq_budget_alerts_once"),
    )
    op.create_index("ix_budget_alerts_tenant_id", "budget_alerts", ["tenant_id"])
    op.create_index("ix_budget_alerts_budget_id", "budget_alerts", ["budget_id"])
    # Monthly spend reads runs of a tenant by time; the existing index covers one design at a time.
    op.create_index("ix_runs_tenant_created", "runs", ["tenant_id", "created_at"])
    if op.get_bind().dialect.name == "postgresql":
        for table in TENANT_TABLES:
            op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON {table} USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        for table in TENANT_TABLES:
            op.execute(f"DROP POLICY tenant_isolation ON {table}")
    op.drop_index("ix_runs_tenant_created", "runs")
    op.drop_index("ix_budget_alerts_budget_id", "budget_alerts")
    op.drop_index("ix_budget_alerts_tenant_id", "budget_alerts")
    op.drop_table("budget_alerts")
    op.drop_index("ix_cost_budgets_tenant_id", "cost_budgets")
    op.drop_table("cost_budgets")
