"""Runtime endpoints: secrets (write-only), model and tool discovery, knowledge base, readiness, invocation, run history."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from iakare_api.auth import EndUser, SecretsManage, StackEdit, StackRead, StackRun, TenantDesign, TenantRead, asked_as
from iakare_api.config import Settings
from iakare_api.deps import get_registry, get_session, get_settings_dep
from iakare_api.errors import ProblemError
from iakare_api.idempotency import Idempotent, IdempotentRoute
from iakare_api.models import Document, EvalScore, Job, Run
from iakare_api.runtime import catalog, dashboard, facts, feedback, knowledge, scoring, serving, sessions
from iakare_api.runtime.deps import RuntimeDeps, get_runtime
from iakare_api.runtime.local_models import local_info
from iakare_api.runtime.secret_store import delete_secret, list_refs, make_lookup, put_secret
from iakare_api.runtime.telemetry import trace_id_of
from iakare_api.services import audit, get_stack
from iakare_core.registry.loader import Registry
from iakare_runtime.actions import Decision
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.executor import InvokeResult
from iakare_runtime.ingest.sniff import sniff
from iakare_runtime.secrets import validate_ref

SessionDep = Annotated[Session, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
RegistryDep = Annotated[Registry, Depends(get_registry)]
RuntimeDep = Annotated[RuntimeDeps, Depends(get_runtime)]

log = logging.getLogger("iakare.runtime")
# Who is asking, for document ACLs (spec 11): see auth.end_user.
PrincipalDep = EndUser

api = APIRouter(prefix="/api/v1", tags=["runtime"], route_class=IdempotentRoute)
runtime = APIRouter(prefix="/runtime/v1", tags=["runtime"], route_class=IdempotentRoute)


# ---------------------------------------------------------------- secrets


class SecretIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ref: str = Field(max_length=220)
    value: str = Field(min_length=1, max_length=8192)


def _cipher(deps: RuntimeDeps) -> Any:
    if deps.cipher is None:
        raise ProblemError(
            503, "Secret backend not configured", "Set IAKARE_SECRETS_MASTER_KEY (a Fernet key) on the API to store credentials."
        )
    return deps.cipher


@api.get("/secrets")
def secrets_list(auth: TenantDesign, session: SessionDep, deps: RuntimeDep) -> dict[str, Any]:
    rows = list_refs(session, auth.tenant)
    return {
        "configured": deps.cipher is not None,
        "items": [{"ref": r.ref, "updatedAt": r.updated_at.isoformat()} for r in rows],  # values are never returned
    }


@api.put("/secrets", status_code=status.HTTP_204_NO_CONTENT)
def secrets_put(auth: SecretsManage, body: SecretIn, session: SessionDep, deps: RuntimeDep) -> Response:
    try:
        validate_ref(body.ref)
    except ValueError as exc:
        raise ProblemError(422, "Invalid secret reference", str(exc)) from exc
    try:
        row, created = put_secret(session, auth.tenant, _cipher(deps), body.ref, body.value)
    except ValueError as exc:
        raise ProblemError(422, "Invalid secret value", "The value must be 1-8192 bytes.") from exc
    audit(session, auth.tenant, None, "secret.create" if created else "secret.replace", "secret", row.id, {"ref": body.ref})
    session.commit()
    return Response(status_code=204)


@api.delete("/secrets", status_code=status.HTTP_204_NO_CONTENT)
def secrets_delete(auth: SecretsManage, ref: Annotated[str, Query(max_length=220)], session: SessionDep) -> Response:
    row_id = delete_secret(session, auth.tenant, ref)
    if row_id is None:
        raise ProblemError(404, "Secret not found")
    audit(session, auth.tenant, None, "secret.delete", "secret", row_id, {"ref": ref})
    session.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------- model discovery


class DiscoverIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: Literal["gemini", "openai", "anthropic", "openai-compatible"]
    credentialRef: str | None = Field(default=None, max_length=220)
    baseUrl: str | None = Field(default=None, max_length=500)
    purpose: Literal["generate", "embed"] | None = None


@api.post("/connections/models")
async def discover_models(auth: TenantDesign, body: DiscoverIn, session: SessionDep, deps: RuntimeDep) -> dict[str, Any]:
    """List models the provider reports for this credential (probe, not catalog). Nothing is invented."""
    refs = {"api": body.credentialRef} if body.credentialRef else {}
    config = {"baseUrl": body.baseUrl} if body.baseUrl else {}
    try:
        provider = deps.provider_factory(body.provider, config, refs, make_lookup(session, auth.tenant, deps.cipher))
        models = await provider.list_models(timeout_s=15)
    except RuntimeFailure as exc:
        raise serving.failure_problem(exc) from exc
    items = [
        {"id": m.id, "displayName": m.display_name, "purposes": sorted(m.purposes)}
        for m in models
        if body.purpose is None or not m.purposes or body.purpose in m.purposes or "unknown" in m.purposes
    ]
    return {"provider": body.provider, "items": items, "source": "provider API"}


class ToolDiscoverIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    baseUrl: str = Field(max_length=500)
    credentialRef: str | None = Field(default=None, max_length=220)
    timeoutMs: int | None = Field(default=None, ge=100, le=60000)


@api.post("/connections/tools")
async def discover_tools(auth: TenantDesign, body: ToolDiscoverIn, session: SessionDep, deps: RuntimeDep) -> dict[str, Any]:
    """List the tools an MCP server reports (tools/list), with the effect the platform derives and a schema hash to pin.
    Discovery only: nothing is called. Resources and prompts are not used by this version."""
    refs = {"api": body.credentialRef} if body.credentialRef else {}
    config: dict[str, Any] = {"baseUrl": body.baseUrl, "timeoutMs": body.timeoutMs}
    try:
        toolkit = deps.toolkit_factory("discovery", config, refs, make_lookup(session, auth.tenant, deps.cipher))
        async with toolkit:
            tools = await toolkit.discover()
    except RuntimeFailure as exc:
        raise serving.failure_problem(exc) from exc
    items = [
        {
            "name": t.name,
            "title": t.title,
            "description": t.description,
            "effect": t.effect,
            "readOnlyHint": t.read_only_hint,
            "destructiveHint": t.destructive_hint,
            "schemaHash": t.schema_hash,
            "inputSchema": t.input_schema,
        }
        for t in tools
    ]
    return {
        "items": items,
        "source": "MCP tools/list",
        "policy": (
            "Read tools run when you allow them and the server declares them read-only. A write tool (or one with no "
            "declared effect) runs only when you also mark it 'confirm', and then only after the user confirms the exact call."
        ),
        "unsupported": ["resources", "prompts"],
    }


@api.get("/local-models")
async def local_models(auth: TenantRead, settings: SettingsDep, deps: RuntimeDep) -> dict[str, Any]:
    """Whether a local model server is configured and reachable (probe), and which configured models are missing."""
    return await local_info(settings, deps)


# ---------------------------------------------------------------- readiness + knowledge


@api.get("/stacks/{stack_id}/runtime/status")
async def runtime_status(auth: StackRead, stack_id: str, session: SessionDep, registry: RegistryDep, deps: RuntimeDep) -> dict[str, Any]:
    stack = get_stack(session, auth.tenant, stack_id)
    out = serving.status(session, stack, registry, deps)
    if out["ingestion"]["present"] or out["serving"].get("retrieval"):
        out["vectorStore"] = {"reachable": await deps.index.healthy()}  # real probe, not assumed
    return out


def _doc_out(d: Document) -> dict[str, Any]:
    return {
        "id": d.id,
        "filename": d.filename,
        "mime": d.mime,
        "sizeBytes": d.size_bytes,
        "status": d.status,
        "error": d.error,
        "warning": d.warning,
        "pages": d.pages,
        "chunks": d.chunk_count,
        "parser": d.parser_version,
        "visibility": knowledge.visibility_of(d.acl),
        "owner": d.created_by,
        "revision": d.revision,
        "createdAt": d.created_at.isoformat(),
    }


@api.get("/stacks/{stack_id}/knowledge")
def knowledge_list(auth: StackRead, stack_id: str, session: SessionDep, registry: RegistryDep, principal: PrincipalDep) -> dict[str, Any]:
    stack = get_stack(session, auth.tenant, stack_id)
    _, plan = knowledge.ingestion_plan(session, stack, registry)
    kb = knowledge.get_kb(session, stack, plan.vector.qid, create=False)
    docs = knowledge.list_documents(session, kb) if kb else []
    visible = [d for d in docs if "*" in d.acl or principal in d.acl]
    return {"vectorNode": plan.vector.qid, "items": [_doc_out(d) for d in visible], "hiddenByAcl": len(docs) - len(visible)}


async def _read_body(request: Request, limit: int) -> bytes:
    chunks: list[bytes] = []
    size = 0
    async for part in request.stream():
        size += len(part)
        if size > limit:
            raise ProblemError(413, "File too large", f"The limit is {limit} bytes.")
        chunks.append(part)
    return b"".join(chunks)


@api.post("/stacks/{stack_id}/knowledge/documents", status_code=status.HTTP_201_CREATED)
async def knowledge_upload(
    auth: StackEdit,
    stack_id: str,
    request: Request,
    response: Response,
    filename: Annotated[str, Query(min_length=1, max_length=255)],
    session: SessionDep,
    settings: SettingsDep,
    registry: RegistryDep,
    principal: PrincipalDep,
    visibility: Annotated[str, Query()] = "everyone",
) -> dict[str, Any]:
    """Raw file body (any Content-Type); the type is detected from content, never trusted from the client."""
    stack = get_stack(session, auth.tenant, stack_id)
    _, plan = knowledge.ingestion_plan(session, stack, registry)
    knowledge.ensure_not_reindexing(session, knowledge.get_kb(session, stack, plan.vector.qid, create=False))
    limit = min(settings.max_upload_bytes, int(plan.upload.config.get("maxFileBytes") or settings.max_upload_bytes))
    data = await _read_body(request, limit)
    name = filename.replace("\\", "/").rsplit("/", 1)[-1].strip() or "document"
    allowed = knowledge.accepted_types(plan)
    try:
        mime = sniff(data, name, allowed)
    except RuntimeFailure as exc:
        raise ProblemError(415 if "allowed" in exc.message or "binary" in exc.message else 422, "Unsupported file", exc.message) from exc
    doc, created = knowledge.add_document(
        session, stack, registry, data=data, filename=name, mime=mime, principal=principal, visibility=visibility
    )
    if created:
        audit(session, stack.tenant_id, stack.project_id, "document.upload", "document", doc.id, {"sizeBytes": len(data), "mime": mime})
    session.commit()
    if not created:
        response.status_code = status.HTTP_200_OK
    return _doc_out(doc)


class DocumentPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    visibility: Literal["everyone", "private"]


@api.patch("/stacks/{stack_id}/knowledge/documents/{document_id}")
async def knowledge_patch(
    auth: StackEdit,
    stack_id: str,
    document_id: str,
    body: DocumentPatch,
    session: SessionDep,
    deps: RuntimeDep,
    principal: PrincipalDep,
) -> dict[str, Any]:
    stack = get_stack(session, auth.tenant, stack_id)
    doc, kb = knowledge.get_document(session, stack, document_id)
    if principal != doc.created_by:
        raise ProblemError(403, "Only the uploader can change visibility")
    knowledge.ensure_not_reindexing(session, kb)
    try:
        await knowledge.set_visibility(session, deps, doc, kb, body.visibility)
    except RuntimeFailure as exc:
        raise serving.failure_problem(exc) from exc
    audit(session, stack.tenant_id, stack.project_id, "document.visibility", "document", doc.id, {"visibility": body.visibility})
    session.commit()
    return _doc_out(doc)


@api.delete("/stacks/{stack_id}/knowledge/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def knowledge_delete(
    auth: StackEdit, stack_id: str, document_id: str, session: SessionDep, deps: RuntimeDep, principal: PrincipalDep
) -> Response:
    stack = get_stack(session, auth.tenant, stack_id)
    doc, kb = knowledge.get_document(session, stack, document_id)
    if principal != doc.created_by and "*" not in doc.acl:
        raise ProblemError(404, "Document not found")  # private documents of others are not disclosed
    knowledge.ensure_not_reindexing(session, kb)
    try:
        await knowledge.delete_document(session, deps, doc, kb)
    except RuntimeFailure as exc:
        raise serving.failure_problem(exc) from exc
    audit(session, stack.tenant_id, stack.project_id, "document.delete", "document", doc.id, {})
    session.commit()
    return Response(status_code=204)


@api.post("/stacks/{stack_id}/knowledge/documents/{document_id}/retry", status_code=status.HTTP_202_ACCEPTED)
def knowledge_retry(
    auth: StackEdit, idem: Idempotent, stack_id: str, document_id: str, session: SessionDep, principal: PrincipalDep
) -> dict[str, Any]:
    stack = get_stack(session, auth.tenant, stack_id)
    doc, kb = knowledge.get_document(session, stack, document_id)
    if principal != doc.created_by and "*" not in doc.acl:
        raise ProblemError(404, "Document not found")
    knowledge.ensure_not_reindexing(session, kb)
    if doc.status != "failed":
        raise ProblemError(409, "Only failed documents can be retried", f"The document is {doc.status}.")
    knowledge.requeue(session, doc)
    audit(session, stack.tenant_id, stack.project_id, "document.retry", "document", doc.id, {})
    session.commit()
    return _doc_out(doc)


@api.post("/stacks/{stack_id}/knowledge/reindex", status_code=status.HTTP_202_ACCEPTED)
def knowledge_reindex(auth: StackEdit, idem: Idempotent, stack_id: str, session: SessionDep, registry: RegistryDep) -> dict[str, Any]:
    stack = get_stack(session, auth.tenant, stack_id)
    row, plan = knowledge.ingestion_plan(session, stack, registry)
    kb = knowledge.get_kb(session, stack, plan.vector.qid, create=True)
    assert kb is not None
    active = session.scalars(select(Job).where(Job.kind == "reindex", Job.status.in_(("queued", "running")))).all()
    pending = next((j for j in active if j.payload.get("kbId") == kb.id), None)
    if pending is not None:
        return {"jobId": pending.id, "status": pending.status}
    busy = session.scalar(
        select(func.count()).select_from(Document).where(Document.kb_id == kb.id, Document.status.in_(("queued", "processing")))
    )
    if busy:
        raise ProblemError(409, "Documents are being ingested", f"Reindex when the {busy} document(s) being ingested are done.")
    job = knowledge.enqueue(session, stack.tenant_id, "reindex", {"kbId": kb.id}, f"reindex:{kb.id}:{uuid.uuid4().hex}")
    audit(session, stack.tenant_id, stack.project_id, "knowledge.reindex", "knowledge_base", kb.id, {"revision": row.revision})
    session.commit()
    return {"jobId": job.id, "status": job.status}


# ---------------------------------------------------------------- invoke + runs


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    actionId: str = Field(pattern=r"^act_[A-Za-z0-9_-]{8,40}$")
    approve: bool


SessionKey = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_]{1,40}$")]
SessionText = Annotated[str, StringConstraints(min_length=1, max_length=200)]


class InvokeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=4000)
    revision: int | None = Field(default=None, ge=1)
    # Omitted: the server creates one and returns it. Given: at least 16 characters, so it is hard to guess.
    sessionId: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{16,64}$")
    # Values the channel knows for this conversation (e.g. the customer's phone), bound to tool arguments by
    # boundArguments; never sent to the model. Kept with the session until it is deleted or expires.
    sessionValues: dict[SessionKey, SessionText] | None = Field(default=None, max_length=20)
    # The user's decision on a pending action (a Confirm/Decline button); a reply of exactly "yes"/"no" also works
    # when the agent allows it.
    decision: DecisionIn | None = None

    def session(self) -> str:
        return self.sessionId or sessions.new_session_id()

    def to_decision(self) -> Decision | None:
        return Decision(self.decision.approve, self.decision.actionId) if self.decision else None


def _invoke_body(run_row: Run, result: InvokeResult, principal: str) -> dict[str, Any]:
    return {
        "runId": run_row.id,
        "traceId": trace_id_of(run_row.id),  # the OpenTelemetry trace of this run, when export is on (ADR-0019)
        "revision": run_row.revision,
        "answer": result.answer,
        "citations": result.citations,
        "invalidCitations": result.invalid_citations,
        "noEvidence": result.no_evidence,
        "model": result.model,
        "usage": {"inputTokens": result.input_tokens, "outputTokens": result.output_tokens, "source": "provider-reported"},
        "cost": serving.cost_out(run_row),  # estimated from the dated price table (ADR-0022)
        "latencyMs": run_row.latency_ms,
        "spans": run_row.spans,
        "principal": principal,
        "toolCalls": result.tool_calls,
        "stopReason": result.stop_reason,
        "guardrails": result.guardrails,
        "instructionsHash": result.instructions_hash,
        "pendingAction": result.pending_action,
        "action": result.action,
    }


@runtime.get("/apps")
def list_apps(auth: TenantRead, session: SessionDep, registry: RegistryDep) -> dict[str, Any]:
    """The released apps the caller may run (ADR-0047), with the session values each needs: a channel lists them and
    asks its user for exactly those. A design without a release is not listed."""
    out: dict[str, Any] = {"items": catalog.apps(session, auth, registry), "environment": catalog.ENV}
    if auth.app_key is not None:  # ADR-0051: what this key may do, so the caller knows whether to name its user
        out["credential"] = {"kind": "app-key", "assertPrincipal": auth.app_key.assert_principal}
    return out


@runtime.post("/apps/{stack_id}/invoke")
async def invoke_app(
    auth: StackRun,
    stack_id: str,
    body: InvokeIn,
    session: SessionDep,
    registry: RegistryDep,
    deps: RuntimeDep,
    principal: PrincipalDep,
) -> dict[str, Any]:
    stack = get_stack(session, auth.tenant, stack_id)
    session_id = body.session()
    run_row, result = await serving.run(
        session,
        stack,
        registry,
        deps,
        question=body.question,
        revision=body.revision,
        session_id=session_id,
        principal=principal,
        session_values=body.sessionValues,
        decision=body.to_decision(),
        credential=auth.user_id,
        app_key_id=auth.app_key.key_id if auth.app_key else None,
        impersonated_by=asked_as(auth, principal),
    )
    return _invoke_body(run_row, result, principal) | {"sessionId": session_id}


@runtime.put("/apps/{stack_id}/runs/{run_id}/feedback")
def vote_on_request(
    auth: StackRun, stack_id: str, run_id: str, body: feedback.RunVoteIn, session: SessionDep, principal: PrincipalDep
) -> dict[str, Any]:
    """Thumbs up or down on the answer of one request, by the same credential and end user that made it (ADR-0062).
    `vote: null` withdraws it. Earlier votes are kept; votes never change a gate."""
    return feedback.vote_on_run(
        session,
        get_stack(session, auth.tenant, stack_id),
        run_id,
        body,
        app_key_id=auth.app_key.key_id if auth.app_key else None,
        principal=principal,
        impersonated_by=asked_as(auth, principal),
    )


@runtime.delete("/apps/{stack_id}/sessions/{session_id}")
def delete_app_session(auth: StackRun, stack_id: str, session_id: str, session: SessionDep, principal: PrincipalDep) -> dict[str, Any]:
    """Delete a conversation: its memory, session values and actions (pending or decided). Only the caller's own
    (ADR-0052): the same credential and end user that wrote it."""
    stack = get_stack(session, auth.tenant, stack_id)
    owner = sessions.owner_of(auth.user_id, principal)
    return {"sessionId": session_id, "deleted": sessions.delete_session(session, stack, session_id, owner)}


CustomerId = Annotated[str, StringConstraints(min_length=1, max_length=200)]


def _fact_out(row: Any) -> dict[str, Any]:
    return {"id": row.id, "text": row.text, "createdAt": row.created_at.isoformat(), "expiresAt": row.expires_at.isoformat()}


@runtime.get("/apps/{stack_id}/customers/{customer_id}/facts")
def customer_facts(auth: StackRun, stack_id: str, customer_id: CustomerId, session: SessionDep, deps: RuntimeDep) -> dict[str, Any]:
    """What long-term memory holds about one customer (ADR-0041; the data subject's access right, LGPD art. 18 II)."""
    stack = get_stack(session, auth.tenant, stack_id)
    rows = facts.list_for(session, stack, deps.session_key, customer_id, deps.cipher)
    return {"items": [_fact_out(r) for r in rows]}


@runtime.delete("/apps/{stack_id}/customers/{customer_id}/facts")
def erase_customer_facts(auth: StackRun, stack_id: str, customer_id: CustomerId, session: SessionDep, deps: RuntimeDep) -> dict[str, Any]:
    """Erase every fact about one customer in this design (LGPD art. 18 VI). Audited without the customer id."""
    stack = get_stack(session, auth.tenant, stack_id)
    n = facts.erase(session, stack, deps.session_key, customer_id)
    subject = facts.subject_hash(deps.session_key, stack.id, customer_id)[:16]
    audit(session, stack.tenant_id, stack.project_id, "memory.erase", "customer_facts", subject, {"deleted": n})
    session.commit()
    return {"deleted": n}


@runtime.delete("/apps/{stack_id}/customers/{customer_id}/facts/{fact_id}")
def erase_customer_fact(
    auth: StackRun, stack_id: str, customer_id: CustomerId, fact_id: str, session: SessionDep, deps: RuntimeDep
) -> dict[str, Any]:
    """Erase one fact; it must belong to this customer."""
    stack = get_stack(session, auth.tenant, stack_id)
    if fact_id not in {r.id for r in facts.list_for(session, stack, deps.session_key, customer_id, deps.cipher)}:
        raise ProblemError(404, "Fact not found", "this customer has no such fact in this design")
    n = facts.erase_one(session, stack, fact_id)
    audit(session, stack.tenant_id, stack.project_id, "memory.erase", "customer_facts", fact_id, {"deleted": n})
    session.commit()
    return {"deleted": n}


STREAM_HEARTBEAT_S = 10.0


def _sse(event: str, data: dict[str, Any]) -> str:
    payload = json.dumps(data, separators=(",", ":"))
    return f"event: {event}\ndata: {payload}\n\n"


@runtime.post("/apps/{stack_id}/invoke/stream")
async def invoke_app_stream(
    auth: StackRun,
    stack_id: str,
    body: InvokeIn,
    request: Request,
    session: SessionDep,
    registry: RegistryDep,
    deps: RuntimeDep,
    principal: PrincipalDep,
) -> StreamingResponse:
    """Same as invoke, as server-sent events: `tool` {step, tool, status, ...}* and `delta` {text}*, then `done` (the
    invoke body) or `error` (a problem)."""
    stack = get_stack(session, auth.tenant, stack_id)
    serving.preflight(session, stack, registry, body.revision)  # 404/409 as plain problems, before the stream opens
    stack_pk = stack.id
    session_id = body.session()
    db = request.app.state.db
    queue: asyncio.Queue[tuple[str, dict[str, Any] | None]] = asyncio.Queue()

    async def produce() -> None:
        try:
            # The request-scoped session is closed once the response starts: the stream uses its own.
            with db.tenant(auth.tenant, auth.user_id, auth.via) as s:
                current = get_stack(s, auth.tenant, stack_pk)

                async def on_delta(text: str) -> None:
                    await queue.put(("delta", {"text": text}))

                async def on_tool(call: dict[str, Any]) -> None:
                    await queue.put(("tool", call))

                run_row, result = await serving.run(
                    s,
                    current,
                    registry,
                    deps,
                    question=body.question,
                    revision=body.revision,
                    session_id=session_id,
                    principal=principal,
                    on_delta=on_delta,
                    on_tool=on_tool,
                    session_values=body.sessionValues,
                    decision=body.to_decision(),
                    credential=auth.user_id,
                    app_key_id=auth.app_key.key_id if auth.app_key else None,
                    impersonated_by=asked_as(auth, principal),
                )
                await queue.put(("done", _invoke_body(run_row, result, principal) | {"sessionId": session_id}))
        except ProblemError as exc:
            await queue.put(("error", {"type": exc.type, "title": exc.title, "status": exc.status, "detail": exc.detail, **exc.extra}))
        except Exception:
            log.exception("streamed invoke failed")
            await queue.put(("error", {"type": "about:blank", "title": "Internal error", "status": 500, "detail": ""}))
        finally:
            await queue.put(("end", None))

    async def events() -> AsyncIterator[str]:
        task = asyncio.create_task(produce())
        try:
            while True:
                try:
                    kind, data = await asyncio.wait_for(queue.get(), STREAM_HEARTBEAT_S)
                except TimeoutError:
                    # An SSE comment while the run works (a model call can be silent for many seconds): the client
                    # treats a long silence as a dead connection, e.g. an API restart behind a proxy.
                    yield ": ping\n\n"
                    continue
                if kind == "end" or data is None:
                    break
                yield _sse(kind, data)
        finally:
            if not task.done():
                task.cancel()

    headers = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)


@api.get("/stacks/{stack_id}/runs/{run_id}")
def run_detail(auth: StackRead, stack_id: str, run_id: str, session: SessionDep) -> dict[str, Any]:
    """One run with its steps (spans): names, status, timings, counts and sanitized provider error details. Runs store
    no question, answer, prompt, tool argument or tool result."""
    stack = get_stack(session, auth.tenant, stack_id)
    row = session.scalars(select(Run).where(Run.stack_id == stack.id, Run.id == run_id)).first()
    if row is None:
        raise ProblemError(404, "Run not found")
    return {
        "id": row.id,
        "traceId": trace_id_of(row.id),
        "revision": row.revision,
        "status": row.status,
        "errorCode": row.error_code,
        "model": row.model,
        "latencyMs": row.latency_ms,
        "cost": serving.cost_out(row),
        "createdAt": row.created_at.isoformat(),
        "spans": row.spans or [],
        "source": row.source,
        "principal": row.principal,
        "impersonatedBy": row.impersonated_by,  # ADR-0052: Ask as
        "appKeyId": row.app_key_id,  # ADR-0051
        "scores": scoring.scores_of(session, row.id),  # judged scores, online or offline (ADR-0021)
        "votes": feedback.votes_of(session, [row.id]).get(row.id, []),  # the caller's vote, oldest first (ADR-0062)
    }


@api.get("/stacks/{stack_id}/dashboard")
def runs_dashboard(
    auth: StackRead,
    stack_id: str,
    session: SessionDep,
    settings: SettingsDep,
    days: Annotated[int, Query(ge=1, le=dashboard.MAX_DAYS)] = 7,
    source: Literal["request", "eval"] = "request",
) -> dict[str, Any]:
    """Runs view aggregates (ADR-0027): per UTC day and per version and model; stored numbers only, no content."""
    stack = get_stack(session, auth.tenant, stack_id)
    return dashboard.build(session, stack, days, source) | {"traceUiUrl": settings.trace_ui_url}


@api.get("/stacks/{stack_id}/runs")
def runs_list(
    auth: StackRead,
    stack_id: str,
    session: SessionDep,
    settings: SettingsDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 20,
    source: Literal["request", "eval"] | None = None,
    status_: Annotated[Literal["succeeded", "failed"] | None, Query(alias="status")] = None,
    revision: Annotated[int | None, Query(ge=1)] = None,
    error_code: Annotated[str | None, Query(alias="errorCode", max_length=40)] = None,
    before: datetime | None = None,
) -> dict[str, Any]:
    """Newest first; filters and a `before` cursor (the createdAt of the last row) for paging (ADR-0027)."""
    stack = get_stack(session, auth.tenant, stack_id)
    q = select(Run).where(Run.stack_id == stack.id)
    if source is not None:
        q = q.where(Run.source == source)
    if status_ is not None:
        q = q.where(Run.status == status_)
    if revision is not None:
        q = q.where(Run.revision == revision)
    if error_code is not None:
        q = q.where(Run.error_code == error_code)
    if before is not None:
        q = q.where(Run.created_at < before)
    rows = session.scalars(q.order_by(Run.created_at.desc()).limit(limit)).all()
    scores: dict[str, list[dict[str, Any]]] = {}
    if rows:
        for s in session.scalars(select(EvalScore).where(EvalScore.run_id.in_([r.id for r in rows])).order_by(EvalScore.metric)):
            scores.setdefault(s.run_id, []).append(
                {"metric": s.metric, "source": s.source, "status": s.status, "score": s.score, "reason": s.reason}
            )
    votes = feedback.votes_of(session, [r.id for r in rows])
    return {
        "nextBefore": rows[-1].created_at.isoformat() if len(rows) == limit else None,
        "traceUiUrl": settings.trace_ui_url,
        "items": [
            {
                "id": r.id,
                "traceId": trace_id_of(r.id),
                "source": r.source,
                "scores": scores.get(r.id, []),
                "vote": feedback.current(votes.get(r.id)),
                "revision": r.revision,
                "principal": r.principal,
                "impersonatedBy": r.impersonated_by,
                "appKeyId": r.app_key_id,
                "status": r.status,
                "errorCode": r.error_code,
                "model": r.model,
                "latencyMs": r.latency_ms,
                "inputTokens": r.input_tokens,
                "outputTokens": r.output_tokens,
                "costUsd": r.cost_usd,
                "costNote": r.cost_note,
                "citations": r.citations,
                "noEvidence": r.no_evidence,
                "createdAt": r.created_at.isoformat(),
            }
            for r in rows
        ],
    }
