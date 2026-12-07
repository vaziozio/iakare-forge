"""initial schema: projects, stacks, stack_revisions, validation_runs, audit_events

Revision ID: 0001
Revises:
Create Date: 2026-12-07
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

JSONT = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "projects",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.UniqueConstraint("tenant_id", "name", name="uq_projects_tenant_name"),
    )
    op.create_index("ix_projects_tenant_id", "projects", ["tenant_id"])
    op.create_table(
        "stacks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("draft", JSONT, nullable=False),
        sa.Column("draft_version", sa.Integer(), nullable=False),
        sa.Column("draft_semantic_hash", sa.String(80), nullable=False),
        sa.Column("latest_revision", sa.Integer(), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, nullable=False),
    )
    op.create_index("ix_stacks_tenant_id", "stacks", ["tenant_id"])
    op.create_index("ix_stacks_project_id", "stacks", ["project_id"])
    op.create_table(
        "stack_revisions",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("stack_id", sa.String(36), sa.ForeignKey("stacks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("content", JSONT, nullable=False),
        sa.Column("semantic_hash", sa.String(80), nullable=False),
        sa.Column("content_hash", sa.String(80), nullable=False),
        sa.Column("registry_version", sa.String(32), nullable=False),
        sa.Column("message", sa.String(500), nullable=True),
        sa.Column("created_at", TS, nullable=False),
        sa.UniqueConstraint("stack_id", "revision", name="uq_stack_revisions_stack_rev"),
    )
    op.create_index("ix_stack_revisions_stack_created", "stack_revisions", ["stack_id", "created_at"])
    op.create_table(
        "validation_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("project_id", sa.String(36), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=True),
        sa.Column("stack_id", sa.String(36), sa.ForeignKey("stacks.id", ondelete="CASCADE"), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=True),
        sa.Column("semantic_hash", sa.String(80), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("report", JSONT, nullable=False),
        sa.Column("created_at", TS, nullable=False),
    )
    op.create_index("ix_validation_runs_stack_id", "validation_runs", ["stack_id"])
    op.create_table(
        "audit_events",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("tenant_id", sa.String(64), nullable=False),
        sa.Column("project_id", sa.String(36), nullable=True),
        sa.Column("actor", sa.String(120), nullable=False),
        sa.Column("action", sa.String(80), nullable=False),
        sa.Column("target_type", sa.String(40), nullable=False),
        sa.Column("target_id", sa.String(36), nullable=False),
        sa.Column("detail", JSONT, nullable=False),
        sa.Column("created_at", TS, nullable=False),
    )
    op.create_index("ix_audit_events_tenant_created", "audit_events", ["tenant_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_audit_events_tenant_created", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_index("ix_validation_runs_stack_id", table_name="validation_runs")
    op.drop_table("validation_runs")
    op.drop_index("ix_stack_revisions_stack_created", table_name="stack_revisions")
    op.drop_table("stack_revisions")
    op.drop_index("ix_stacks_project_id", table_name="stacks")
    op.drop_index("ix_stacks_tenant_id", table_name="stacks")
    op.drop_table("stacks")
    op.drop_index("ix_projects_tenant_id", table_name="projects")
    op.drop_table("projects")
