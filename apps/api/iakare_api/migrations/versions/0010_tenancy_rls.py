"""Tenants, a tenant column on every table and PostgreSQL row-level security (ADR-0032, phase A1)

- `tenants`, seeded from the tenant ids already in use.
- `tenant_id` on the six tables that were reached only through a parent, backfilled from that parent.
- PostgreSQL only: RLS enabled and forced on every tenant table, with a policy comparing `tenant_id` to the
  transaction's `iakare.tenant_id` setting; `jobs` and `tenants` are also readable in the worker scope.
  SQLite has no RLS: the application filter is the only barrier there.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-09
"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

# table -> (parent table, column in the table, parent's key) for the backfill
BACKFILL = {
    "index_versions": ("knowledge_bases", "kb_id", "id"),
    "document_blobs": ("documents", "document_id", "id"),
    "chunks": ("documents", "document_id", "id"),
    "eval_results": ("eval_runs", "run_id", "id"),
    "deployment_operations": ("stacks", "stack_id", "id"),
    "releases": ("stacks", "stack_id", "id"),
}
# Every table with a tenant_id after this revision (tenants itself has its own policies).
TENANT_TABLES = (
    "audit_events",
    "chunks",
    "deployment_operations",
    "deployment_plans",
    "document_blobs",
    "documents",
    "eval_datasets",
    "eval_results",
    "eval_runs",
    "eval_scores",
    "index_versions",
    "jobs",
    "knowledge_bases",
    "pending_actions",
    "projects",
    "releases",
    "runs",
    "secrets",
    "session_turns",
    "session_values",
    "stack_revisions",
    "stacks",
    "validation_runs",
)
TENANT = "current_setting('iakare.tenant_id', true)"
WORKER = "current_setting('iakare.scope', true) = 'worker'"


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    ids = " UNION ".join(f"SELECT tenant_id FROM {t}" for t in ("projects", "stacks", "secrets", "jobs", "audit_events"))  # noqa: S608 - names are constants of this file
    op.execute(f"INSERT INTO tenants (id, name, created_at) SELECT DISTINCT tenant_id, tenant_id, CURRENT_TIMESTAMP FROM ({ids}) AS t")  # noqa: S608 - names are constants of this file

    for table, (parent, column, key) in BACKFILL.items():
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("tenant_id", sa.String(64), nullable=True))
        op.execute(f"UPDATE {table} SET tenant_id = (SELECT p.tenant_id FROM {parent} p WHERE p.{key} = {table}.{column})")  # noqa: S608 - names are constants of this file
        with op.batch_alter_table(table) as batch:
            batch.alter_column("tenant_id", existing_type=sa.String(64), nullable=False)
            batch.create_index(f"ix_{table}_tenant_id", ["tenant_id"])

    if op.get_bind().dialect.name != "postgresql":
        return
    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY tenant_isolation ON {table} USING (tenant_id = {TENANT}) WITH CHECK (tenant_id = {TENANT})")
    # The worker claims jobs before it knows their tenant: read and update only, in its own scope.
    op.execute(f"CREATE POLICY worker_claim_read ON jobs FOR SELECT USING ({WORKER})")
    op.execute(f"CREATE POLICY worker_claim_update ON jobs FOR UPDATE USING ({WORKER}) WITH CHECK ({WORKER})")
    op.execute("ALTER TABLE tenants ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE tenants FORCE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY tenant_self ON tenants USING (id = {TENANT}) WITH CHECK (id = {TENANT})")
    op.execute(f"CREATE POLICY worker_list ON tenants FOR SELECT USING ({WORKER})")


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP POLICY worker_list ON tenants")
        op.execute("DROP POLICY tenant_self ON tenants")
        op.execute("DROP POLICY worker_claim_update ON jobs")
        op.execute("DROP POLICY worker_claim_read ON jobs")
        for table in TENANT_TABLES:
            op.execute(f"DROP POLICY tenant_isolation ON {table}")
            op.execute(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    for table in BACKFILL:
        with op.batch_alter_table(table) as batch:
            batch.drop_index(f"ix_{table}_tenant_id")
            batch.drop_column("tenant_id")
    op.drop_table("tenants")
