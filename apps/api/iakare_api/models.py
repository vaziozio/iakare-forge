"""ORM models. Every scoped row carries tenant_id; timestamps are UTC."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

JsonType = JSON().with_variant(JSONB(), "postgresql")


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class Tenant(Base):
    """A tenant (ADR-0032). Rows of every other table carry its id; PostgreSQL policies compare against it."""

    __tablename__ = "tenants"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class User(Base):
    """A person, as the pair (issuer, subject) of a verified OIDC token (ADR-0032). Email and name: display only."""

    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    issuer: Mapped[str] = mapped_column(String(255))
    subject: Mapped[str] = mapped_column(String(255))
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("issuer", "subject", name="uq_users_issuer_subject"),)


class Membership(Base):
    """A user's role in one project of a tenant, or in all of them (`project_id` None). The only source of roles."""

    __tablename__ = "memberships"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64), ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[str | None] = mapped_column(String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=True)
    role: Mapped[str] = mapped_column(String(16))
    created_by: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (
        CheckConstraint("role IN ('viewer', 'editor', 'operator', 'admin')", name="ck_memberships_role"),
        # one row per role and scope; null project = every project, one scope (NULLs are distinct in a constraint)
        Index("uq_memberships_scope_role", "tenant_id", "user_id", text("coalesce(project_id, '')"), "role", unique=True),
    )


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # ADR-0036: inactive projects are hidden from lists, never deleted
    status: Mapped[str] = mapped_column(String(16), default="active", server_default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # ADR-0046: the evaluation bar a version must pass to be released (iakare_core.deploy.ReleasePolicy); None: no bar
    release_policy: Mapped[dict[str, Any] | None] = mapped_column(JsonType, nullable=True)
    # ADR-0050: keep evaluation answers, sealed and redacted, for {"keepDays": N}; None: not kept (the default)
    eval_transcripts: Mapped[dict[str, Any] | None] = mapped_column(JsonType, nullable=True)
    __table_args__ = (
        UniqueConstraint("tenant_id", "name", name="uq_projects_tenant_name"),
        CheckConstraint("status IN ('active', 'inactive')", name="ck_projects_status"),
    )


class Stack(Base):
    __tablename__ = "stacks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    draft: Mapped[dict[str, Any]] = mapped_column(JsonType)
    draft_version: Mapped[int] = mapped_column(Integer, default=1)
    draft_semantic_hash: Mapped[str] = mapped_column(String(80))
    latest_revision: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class StackRevision(Base):
    __tablename__ = "stack_revisions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"))
    stack_id: Mapped[str] = mapped_column(ForeignKey("stacks.id", ondelete="CASCADE"))
    revision: Mapped[int] = mapped_column(Integer)
    content: Mapped[dict[str, Any]] = mapped_column(JsonType)
    semantic_hash: Mapped[str] = mapped_column(String(80))
    content_hash: Mapped[str] = mapped_column(String(80))
    registry_version: Mapped[str] = mapped_column(String(32))
    message: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (
        UniqueConstraint("stack_id", "revision", name="uq_stack_revisions_stack_rev"),
        Index("ix_stack_revisions_stack_created", "stack_id", "created_at"),
    )


class ValidationRun(Base):
    __tablename__ = "validation_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=True)
    stack_id: Mapped[str | None] = mapped_column(ForeignKey("stacks.id", ondelete="CASCADE"), nullable=True, index=True)
    revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    semantic_hash: Mapped[str | None] = mapped_column(String(80), nullable=True)
    status: Mapped[str] = mapped_column(String(32))
    report: Mapped[dict[str, Any]] = mapped_column(JsonType)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    project_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    actor: Mapped[str] = mapped_column(String(120))
    via: Mapped[str] = mapped_column(String(80), default="local", server_default="local")  # local | token (ADR-0032)
    action: Mapped[str] = mapped_column(String(80))
    target_type: Mapped[str] = mapped_column(String(40))
    target_id: Mapped[str] = mapped_column(String(36))
    detail: Mapped[dict[str, Any]] = mapped_column(JsonType, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (Index("ix_audit_events_tenant_created", "tenant_id", "created_at"),)


# ---------------------------------------------------------------- M2: secrets, knowledge, jobs, runs (migration 0002)


class SecretRow(Base):
    """Envelope-encrypted secret (ADR-0010). Values are never selected by API responses."""

    __tablename__ = "secrets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    ref: Mapped[str] = mapped_column(String(220))
    wrapped_key: Mapped[bytes] = mapped_column(LargeBinary)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    __table_args__ = (UniqueConstraint("tenant_id", "ref", name="uq_secrets_tenant_ref"),)


class KnowledgeBase(Base):
    __tablename__ = "knowledge_bases"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    stack_id: Mapped[str] = mapped_column(ForeignKey("stacks.id", ondelete="CASCADE"))
    vector_node: Mapped[str] = mapped_column(String(200))
    kb_key: Mapped[str] = mapped_column(String(32), unique=True)
    active_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("stack_id", "vector_node", name="uq_knowledge_bases_stack_node"),)


class IndexVersion(Base):
    __tablename__ = "index_versions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)  # ADR-0032: every table carries its tenant
    kb_id: Mapped[str] = mapped_column(ForeignKey("knowledge_bases.id", ondelete="CASCADE"))
    version: Mapped[int] = mapped_column(Integer)
    collection: Mapped[str] = mapped_column(String(120))
    fingerprint: Mapped[str] = mapped_column(String(300))
    dimensions: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20))  # building | published | failed | superseded
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    __table_args__ = (UniqueConstraint("kb_id", "version", name="uq_index_versions_kb_version"),)


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    kb_id: Mapped[str] = mapped_column(ForeignKey("knowledge_bases.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    mime: Mapped[str] = mapped_column(String(80))
    size_bytes: Mapped[int] = mapped_column(Integer)
    content_hash: Mapped[str] = mapped_column(String(80))
    acl: Mapped[list[str]] = mapped_column(JsonType)
    status: Mapped[str] = mapped_column(String(20))  # queued | processing | indexed | failed | deleted
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    warning: Mapped[str | None] = mapped_column(String(500), nullable=True)  # indexed, but with a caveat (little text)
    pages: Mapped[int | None] = mapped_column(Integer, nullable=True)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    revision: Mapped[int] = mapped_column(Integer)
    parser_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_by: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    __table_args__ = (Index("ix_documents_kb_hash", "kb_id", "content_hash"),)


class DocumentBlob(Base):
    __tablename__ = "document_blobs"
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)  # ADR-0032: every table carries its tenant
    data: Mapped[bytes] = mapped_column(LargeBinary)


class ChunkRow(Base):
    __tablename__ = "chunks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)  # ADR-0032: every table carries its tenant
    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    kb_id: Mapped[str] = mapped_column(String(36), index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    page: Mapped[int] = mapped_column(Integer)
    start: Mapped[int] = mapped_column(Integer)
    end: Mapped[int] = mapped_column(Integer)
    text: Mapped[str] = mapped_column(Text)


class Job(Base):
    """Transactional outbox / queue row (ADR-0011)."""

    __tablename__ = "jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict[str, Any]] = mapped_column(JsonType)
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued | running | succeeded | failed
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    __table_args__ = (Index("ix_jobs_status_run_after", "status", "run_after"),)


class Run(Base):
    """Invocation metadata only: no question, answer or document text (payload capture is opt-in, spec 14)."""

    __tablename__ = "runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    stack_id: Mapped[str] = mapped_column(ForeignKey("stacks.id", ondelete="CASCADE"), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    principal: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(20))
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    latency_ms: Mapped[float] = mapped_column(Float)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    citations: Mapped[int] = mapped_column(Integer, default=0)
    no_evidence: Mapped[bool] = mapped_column(Boolean, default=False)
    spans: Mapped[list[dict[str, Any]]] = mapped_column(JsonType)
    # "request" (a real request) or "eval" (an offline evaluation turn): online figures count requests only.
    source: Mapped[str] = mapped_column(String(10), default="request", server_default="request")
    # ADR-0051: the application key that made this request; None for the studio, evaluations and local mode
    app_key_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # ADR-0052: *Ask as*: the studio user who ran this request as `principal` (another end user); None otherwise
    impersonated_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # Estimated from the dated price table when the run ended (ADR-0022); None with the reason in cost_note.
    cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_note: Mapped[str | None] = mapped_column(String(160), nullable=True)  # price table version, or why not
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (
        Index("ix_runs_stack_source_created", "stack_id", "source", "created_at"),
        Index("ix_runs_tenant_created", "tenant_id", "created_at"),  # monthly budgets (ADR-0045)
    )


class RunRollup(Base):
    """Runs view pre-aggregation (ADR-0042): the figures of one closed UTC day, per source, version and model, kept so
    the view reads a few rows per day instead of every run. Derived data: deleting rows only makes the next view
    recompute them from `runs`. Revision 0 with an empty model marks a day already materialized (even with no runs)."""

    __tablename__ = "run_rollups"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    stack_id: Mapped[str] = mapped_column(ForeignKey("stacks.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(String(10))
    day: Mapped[str] = mapped_column(String(10))  # UTC date, ISO
    revision: Mapped[int] = mapped_column(Integer)
    model: Mapped[str] = mapped_column(String(200))
    data: Mapped[dict[str, Any]] = mapped_column(JsonType)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("tenant_id", "stack_id", "source", "day", "revision", "model", name="uq_run_rollups_group"),)


class SessionTurn(Base):
    """Conversation memory for memory.session nodes (stored because the design includes memory)."""

    __tablename__ = "session_turns"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    stack_id: Mapped[str] = mapped_column(ForeignKey("stacks.id", ondelete="CASCADE"))
    session_id: Mapped[str] = mapped_column(String(64))
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    # ADR-0052: "<credential>|<end user>" that wrote it; another owner reading the same session id sees nothing
    owner: Mapped[str | None] = mapped_column(String(200), nullable=True)
    __table_args__ = (Index("ix_session_turns_session_created", "stack_id", "session_id", "created_at"),)


class SessionValue(Base):
    """Values the channel gives for one conversation (e.g. the customer's phone), bound to tool arguments without
    going through the model (BACKLOG M3-18). Deleted with the session or by the retention job."""

    __tablename__ = "session_values"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    stack_id: Mapped[str] = mapped_column(ForeignKey("stacks.id", ondelete="CASCADE"))
    session_id: Mapped[str] = mapped_column(String(64))
    key: Mapped[str] = mapped_column(String(40))
    value: Mapped[str] = mapped_column(String(200))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    owner: Mapped[str | None] = mapped_column(String(200), nullable=True)  # ADR-0052, as SessionTurn.owner
    __table_args__ = (UniqueConstraint("stack_id", "session_id", "key", name="uq_session_values_key"),)


class CustomerFact(Base):
    """A fact a customer confirmed, for long-term memory (ADR-0041). The customer is a keyed hash of the channel's
    session value, never the value itself; rows expire (`expires_at`) and are erased per customer on request.
    With a secrets master key the fact is sealed like a secret (ADR-0043: a data key per fact, wrapped by the master
    key) and `text` is empty; without one, `text` holds a fact that has no personal identifier."""

    __tablename__ = "customer_facts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    stack_id: Mapped[str] = mapped_column(ForeignKey("stacks.id", ondelete="CASCADE"))
    subject_hash: Mapped[str] = mapped_column(String(64))
    text: Mapped[str | None] = mapped_column(String(300), nullable=True)
    wrapped_key: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (Index("ix_customer_facts_subject", "stack_id", "subject_hash", "expires_at"),)


class PendingActionRow(Base):
    """A write proposed by the agent, waiting for the user's decision (ADR-0017). `arguments` are the model's
    arguments only; values bound by the platform are resolved again when the action runs."""

    __tablename__ = "pending_actions"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64))
    stack_id: Mapped[str] = mapped_column(ForeignKey("stacks.id", ondelete="CASCADE"))
    revision: Mapped[int] = mapped_column(Integer)
    session_id: Mapped[str] = mapped_column(String(64))
    toolkit: Mapped[str] = mapped_column(String(200))
    tool: Mapped[str] = mapped_column(String(200))
    arguments: Mapped[dict[str, Any]] = mapped_column(JsonType)
    arguments_hash: Mapped[str] = mapped_column(String(80))
    schema_hash: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # ADR-0051: the credential and end user that proposed it; only the same pair may confirm or decline it
    owner: Mapped[str | None] = mapped_column(String(200), nullable=True)
    __table_args__ = (Index("ix_pending_actions_session", "stack_id", "session_id", "status"),)


class EvalDataset(Base):
    """An immutable version of an evaluation dataset (ADR-0018). A new upload under the same name is version N+1."""

    __tablename__ = "eval_datasets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    stack_id: Mapped[str] = mapped_column(ForeignKey("stacks.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(80))
    version: Mapped[int] = mapped_column(Integer)
    content_hash: Mapped[str] = mapped_column(String(80))
    cases: Mapped[list[dict[str, Any]]] = mapped_column(JsonType)
    case_count: Mapped[int] = mapped_column(Integer)
    # active | inactive (ADR-0048): an inactive version is kept and readable, but no new evaluation runs on it and it
    # is not release evidence; versions are never deleted.
    status: Mapped[str] = mapped_column(String(16), default="active", server_default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("stack_id", "name", "version", name="uq_eval_datasets_version"),)


class EvalRun(Base):
    """One evaluation of a dataset on one or more saved revisions; `config` holds the resolved targets."""

    __tablename__ = "eval_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    stack_id: Mapped[str] = mapped_column(ForeignKey("stacks.id", ondelete="CASCADE"))
    dataset_id: Mapped[str] = mapped_column(ForeignKey("eval_datasets.id", ondelete="CASCADE"))
    config: Mapped[dict[str, Any]] = mapped_column(JsonType)
    status: Mapped[str] = mapped_column(String(16))  # queued | running | succeeded | failed | cancelling | cancelled
    total: Mapped[int] = mapped_column(Integer)
    done: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    __table_args__ = (Index("ix_eval_runs_stack_created", "stack_id", "created_at"),)


class BrowserSession(Base):
    """A studio session after sign-in in the browser (ADR-0054). The browser holds a random token in an HttpOnly
    cookie; only its SHA-256 is stored. No tenant, like `users`: roles are read from memberships on every request.
    No token from the identity provider is kept."""

    __tablename__ = "browser_sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AppKey(Base):
    """A credential for one released app (ADR-0051): `/runtime/v1` only, one design, shown once, stored as a hash,
    revoked rather than deleted."""

    __tablename__ = "app_keys"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    project_id: Mapped[str] = mapped_column(String(36))
    stack_id: Mapped[str] = mapped_column(ForeignKey("stacks.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    # Random, platform-generated: the lookup part of the key, safe to show (never the secret part)
    prefix: Mapped[str] = mapped_column(String(24), unique=True)
    key_hash: Mapped[str] = mapped_column(String(64))  # SHA-256 of the whole key, hex
    assert_principal: Mapped[bool] = mapped_column(Boolean, default=False)
    rate_per_minute: Mapped[int] = mapped_column(Integer, default=60)
    created_by: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AppKeyUsage(Base):
    """Requests of one application key in one UTC minute (ADR-0057): the rate limit every API replica shares.
    No tenant and no row-level security: it is read while the key is authenticated, before a tenant is known."""

    __tablename__ = "app_key_usage"
    key_id: Mapped[str] = mapped_column(ForeignKey("app_keys.id", ondelete="CASCADE"), primary_key=True)
    minute: Mapped[int] = mapped_column(Integer, primary_key=True)  # floor(Unix time / 60)
    count: Mapped[int] = mapped_column(Integer, default=0)


class IdempotencyKey(Base):
    """An `Idempotency-Key` of one caller (ADR-0059): reserved before the endpoint runs, then holding its response.
    No status: the request is running, or ended without a known result."""

    __tablename__ = "idempotency_keys"
    tenant_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    actor: Mapped[str] = mapped_column(String(120), primary_key=True)
    key_hash: Mapped[str] = mapped_column(String(64), primary_key=True)  # SHA-256 of the key
    fingerprint: Mapped[str] = mapped_column(String(64))  # SHA-256 of the request it belongs to
    response_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    response_etag: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (Index("ix_idempotency_keys_created", "tenant_id", "created_at"),)


class EvalTranscript(Base):
    """One evaluation turn as the agent answered it (ADR-0050), kept only where the project opted in: the question and
    the answer with personal identifiers redacted, sealed like a secret, deleted at `expires_at`. Never for real
    requests."""

    __tablename__ = "eval_transcripts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("eval_runs.id", ondelete="CASCADE"), index=True)
    target: Mapped[str] = mapped_column(String(40))
    case_id: Mapped[str] = mapped_column(String(80))
    repetition: Mapped[int] = mapped_column(Integer)
    turn: Mapped[int] = mapped_column(Integer)
    wrapped_key: Mapped[bytes] = mapped_column(LargeBinary)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class EvalFeedback(Base):
    """One version of a person's vote on one evaluation turn (ADR-0061): append-only, no text, never read by the gate."""

    __tablename__ = "eval_feedback"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[str] = mapped_column(ForeignKey("eval_runs.id", ondelete="CASCADE"), index=True)
    target: Mapped[str] = mapped_column(String(40))
    case_id: Mapped[str] = mapped_column(String(80))
    repetition: Mapped[int] = mapped_column(Integer)
    turn: Mapped[int] = mapped_column(Integer)
    actor: Mapped[str] = mapped_column(String(120))
    version: Mapped[int] = mapped_column(Integer)  # 1, 2, ...: the highest is the person's current vote
    vote: Mapped[str] = mapped_column(String(10))  # up | down | cleared
    reason: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "run_id", "target", "case_id", "repetition", "turn", "actor", "version", name="uq_eval_feedback_version"
        ),
    )


class RunFeedback(Base):
    """One version of the caller's vote on the answer of a real request (ADR-0062): append-only, no text. The run names
    its caller, who is the only one that votes on it."""

    __tablename__ = "run_feedback"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)  # 1, 2, ...: the highest is the current vote
    vote: Mapped[str] = mapped_column(String(10))  # up | down | cleared
    reason: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("tenant_id", "run_id", "version", name="uq_run_feedback_version"),)


class EvalResult(Base):
    """One case on one target, one repetition: assertion outcomes, run ids, latency, tokens. No answers or arguments."""

    __tablename__ = "eval_results"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)  # ADR-0032: every table carries its tenant
    run_id: Mapped[str] = mapped_column(ForeignKey("eval_runs.id", ondelete="CASCADE"))
    target: Mapped[str] = mapped_column(String(40))
    case_id: Mapped[str] = mapped_column(String(80))
    repetition: Mapped[int] = mapped_column(Integer)
    passed: Mapped[bool] = mapped_column(Boolean)
    error_code: Mapped[str | None] = mapped_column(String(40), nullable=True)
    data: Mapped[dict[str, Any]] = mapped_column(JsonType)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("run_id", "target", "case_id", "repetition", name="uq_eval_results_execution"),)


class EvalScore(Base):
    """A judged score of one run (ADR-0021): online (sampled) or offline (an evaluation run's turn). Score, label,
    status and provenance only: no question, answer, evidence or judge explanation."""

    __tablename__ = "eval_scores"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    stack_id: Mapped[str] = mapped_column(ForeignKey("stacks.id", ondelete="CASCADE"))
    project_id: Mapped[str] = mapped_column(String(36))
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(10))  # online | offline
    eval_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    metric: Mapped[str] = mapped_column(String(40))
    metric_version: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(12))  # queued | evaluated | skipped | failed
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    label: Mapped[str | None] = mapped_column(String(40), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(60), nullable=True)
    judge_component: Mapped[str | None] = mapped_column(String(60), nullable=True)
    judge_model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # ADR-0023: the answering model judged its own answer (no judge set); NULL on scores from before 0008.
    self_judged: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    prompt_version: Mapped[str] = mapped_column(String(20))
    inclusion_probability: Mapped[float | None] = mapped_column(Float, nullable=True)
    judge_calls: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)  # judge calls, estimated (ADR-0022)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    scored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    __table_args__ = (
        UniqueConstraint("run_id", "metric", "source", name="uq_eval_scores_run_metric"),
        Index("ix_eval_scores_project_created", "project_id", "created_at"),
        Index("ix_eval_scores_stack_revision", "stack_id", "revision", "source"),
    )


class DeploymentPlan(Base):
    """A plan to make a saved version the release of an environment (ADR-0028); its hash binds the approval."""

    __tablename__ = "deployment_plans"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64))
    stack_id: Mapped[str] = mapped_column(ForeignKey("stacks.id", ondelete="CASCADE"))
    environment: Mapped[str] = mapped_column(String(20))
    revision: Mapped[int] = mapped_column(Integer)
    hash: Mapped[str] = mapped_column(String(80))
    body: Mapped[dict[str, Any]] = mapped_column(JsonType)
    # planned | approved | applied | failed | invalidated | expired
    status: Mapped[str] = mapped_column(String(20), default="planned")
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_by: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    approved_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    __table_args__ = (Index("ix_deployment_plans_stack_created", "stack_id", "created_at"),)


class DeploymentOperation(Base):
    """The apply of one approved plan: each step with its outcome (ADR-0028). One per plan (idempotent apply)."""

    __tablename__ = "deployment_operations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)  # ADR-0032: every table carries its tenant
    plan_id: Mapped[str] = mapped_column(ForeignKey("deployment_plans.id", ondelete="CASCADE"), unique=True)
    stack_id: Mapped[str] = mapped_column(ForeignKey("stacks.id", ondelete="CASCADE"))
    environment: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))  # applying | verifying | applied | degraded | failed
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JsonType)
    before_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    after_revision: Mapped[int] = mapped_column(Integer)
    started_by: Mapped[str] = mapped_column(String(120))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    __table_args__ = (Index("ix_deployment_operations_stack", "stack_id", "started_at"),)


class Release(Base):
    """The saved version that serves requests naming no version, per stack and environment (ADR-0028)."""

    __tablename__ = "releases"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)  # ADR-0032: every table carries its tenant
    stack_id: Mapped[str] = mapped_column(ForeignKey("stacks.id", ondelete="CASCADE"))
    environment: Mapped[str] = mapped_column(String(20))
    revision: Mapped[int] = mapped_column(Integer)
    plan_id: Mapped[str] = mapped_column(String(36))
    operation_id: Mapped[str] = mapped_column(String(36))
    status: Mapped[str] = mapped_column(String(20))  # applied | degraded
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("stack_id", "environment", name="uq_releases_stack_env"),)


class CostBudget(Base):
    """A monthly money budget (ADR-0045) on a tenant, a project or one design (stack). Budgets nest: a project's
    limit is at most its tenant's, a design's at most its project's. Spend is the estimated cost of runs of every
    source plus judge calls (ADR-0022), counted in the budget's calendar month in its time zone."""

    __tablename__ = "cost_budgets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)  # ADR-0032: every table carries its tenant
    scope: Mapped[str] = mapped_column(String(10))  # tenant | project | stack
    scope_id: Mapped[str] = mapped_column(String(64))
    monthly_usd: Mapped[float] = mapped_column(Float)
    on_reach: Mapped[str] = mapped_column(String(10))  # block | alert
    thresholds: Mapped[list[float]] = mapped_column(JsonType)  # fractions of the limit that raise an alert
    timezone: Mapped[str] = mapped_column(String(64))  # IANA; the month starts at midnight there
    updated_by: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    __table_args__ = (UniqueConstraint("tenant_id", "scope", "scope_id", name="uq_cost_budgets_scope"),)


class BudgetAlert(Base):
    """An alert raised once per budget, month and kind (ADR-0045): a threshold crossed, or a forecast that the month
    will end above the limit. Figures only; no run content."""

    __tablename__ = "budget_alerts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    budget_id: Mapped[str] = mapped_column(ForeignKey("cost_budgets.id", ondelete="CASCADE"), index=True)
    period: Mapped[str] = mapped_column(String(7))  # YYYY-MM in the budget's time zone
    kind: Mapped[str] = mapped_column(String(10))  # threshold | forecast
    threshold: Mapped[float] = mapped_column(Float)  # the fraction crossed; for a forecast, the projected fraction
    spent_usd: Mapped[float] = mapped_column(Float)
    limit_usd: Mapped[float] = mapped_column(Float)
    projected_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    __table_args__ = (UniqueConstraint("tenant_id", "budget_id", "period", "kind", "threshold", name="uq_budget_alerts_once"),)
