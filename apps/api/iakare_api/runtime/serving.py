"""Readiness and invocation of an immutable revision (spec 14). Runs store metadata only, never prompts or answers."""

from __future__ import annotations

import logging
import time
from contextlib import AsyncExitStack
from dataclasses import asdict, replace
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from iakare_api.db import release
from iakare_api.errors import ProblemError
from iakare_api.models import Document, Release, Run, Stack, StackRevision
from iakare_api.runtime import budgets, facts, knowledge, sessions, telemetry
from iakare_api.runtime.deps import RuntimeDeps
from iakare_api.runtime.secret_store import make_lookup, stored_refs
from iakare_api.services import audit
from iakare_core import pricing
from iakare_core.composition.flatten import flatten
from iakare_core.ir.models import StackSpec
from iakare_core.plugins.contracts import ErrorCode
from iakare_core.registry.loader import Registry
from iakare_runtime.actions import Decision
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.executor import (
    Clock,
    IngestionPlan,
    InvokeResult,
    NotRunnable,
    OnDelta,
    OnTool,
    ServingPlan,
    Tracer,
    compile_ingestion,
    compile_serving,
    invoke,
)
from iakare_runtime.factory import embedding_kind, model_kind

log = logging.getLogger("iakare.runtime")

PROBLEM_STATUS = {
    ErrorCode.invalid_input: 422,
    ErrorCode.unsupported: 422,
    ErrorCode.unauthenticated: 424,  # the provider rejected or lacks a credential; the caller itself is fine
    ErrorCode.forbidden: 424,
    ErrorCode.not_found: 424,
    ErrorCode.rate_limited: 429,
    ErrorCode.exhausted: 429,
    ErrorCode.unavailable: 503,
    ErrorCode.timeout: 504,
}


def failure_problem(exc: RuntimeFailure) -> ProblemError:
    return ProblemError(
        PROBLEM_STATUS.get(exc.code, 502),
        "Runtime error",
        exc.message,
        type_=f"https://iakare.dev/problems/runtime/{exc.code.value}",
        extra={
            "code": exc.code.value,
            "retryable": exc.retryable,
            "providerRequestId": exc.provider_request_id,
            "providerStatus": exc.provider_status,
            "providerCode": exc.provider_code,
            "providerMessage": exc.provider_message,
            "agentDeadline": exc.agent_deadline,
        },
    )


def _credential_refs(spec: StackSpec, registry: Registry) -> set[str]:
    """Credentials of every enabled executable component, even when the plan does not compile yet: the key is
    needed first to discover model IDs from the provider."""
    refs: set[str] = set()
    for fn in flatten(spec).nodes.values():
        manifest = registry.get(fn.node.componentRef)
        if fn.node.enabled and manifest is not None and manifest.executable:
            refs.update(v for v in fn.node.credentialRefs.values() if v)
    return refs


def status(session: Session, stack: Stack, registry: Registry, deps: RuntimeDeps) -> dict[str, Any]:
    row = knowledge.latest_revision(session, stack)
    released = session.scalar(select(Release).where(Release.stack_id == stack.id, Release.environment == "local"))
    out: dict[str, Any] = {
        "revision": row.revision if row else None,
        # ADR-0028: requests that name no version go to the release; the Run panel names the latest explicitly.
        "release": {"revision": released.revision, "status": released.status} if released else None,
        "draftAhead": bool(row is None or row.semantic_hash != stack.draft_semantic_hash),
        "secretBackend": {"configured": deps.cipher is not None, "error": deps.cipher_error},
        "serving": {"runnable": False, "reasons": [{"node": "", "reason": "save a revision of the design first"}], "notExecuted": []},
        "ingestion": {"present": False, "runnable": False, "reasons": []},
        "credentials": [],
        "defaults": [],
        "knowledge": None,
    }
    if row is None:
        # Nothing runs yet, but the key can be stored now (it is needed to discover model IDs).
        try:
            draft_refs = _credential_refs(StackSpec.model_validate(stack.draft), registry)
        except ValueError:
            draft_refs = set()
        have = stored_refs(session, stack.tenant_id, draft_refs)
        out["credentials"] = [{"ref": r, "set": r in have} for r in sorted(draft_refs)]
        return out
    spec = knowledge.revision_spec(row)
    serving: ServingPlan | None = None
    ingestion: IngestionPlan | None = None
    try:
        serving = compile_serving(spec, registry)
        out["serving"] = {
            "runnable": True,
            "reasons": [],
            "notExecuted": serving.not_executed,
            "model": serving.model.config.get("modelId"),
            "retrieval": serving.retrieval is not None,
            "memory": serving.memory is not None,
            "toolkits": [t.qid for t in serving.toolkits],
            "guardrails": [g.qid for g in (serving.input_guard, serving.output_guard) if g],
            "evaluation": _evaluation_status(serving, deps),
        }
    except NotRunnable as exc:
        out["serving"] = {"runnable": False, "reasons": exc.reasons, "notExecuted": []}
    try:
        ingestion = compile_ingestion(spec, registry)
        out["ingestion"] = {"present": True, "runnable": True, "reasons": []}
    except NotRunnable as exc:
        absent = any("no ingestion pipeline" in r["reason"] for r in exc.reasons)
        out["ingestion"] = {"present": not absent, "runnable": False, "reasons": [] if absent else exc.reasons}
    seen: set[tuple[str, str]] = set()
    for d in (serving.defaults if serving else []) + (ingestion.defaults if ingestion else []):
        if (d["node"], d["key"]) not in seen:
            seen.add((d["node"], d["key"]))
            out["defaults"].append(d)
    refs = _credential_refs(spec, registry)
    have = stored_refs(session, stack.tenant_id, refs)
    out["credentials"] = [{"ref": r, "set": r in have} for r in sorted(refs)]
    vector_qid = ingestion.vector.qid if ingestion else (serving.vector.qid if serving and serving.vector else None)
    if vector_qid:
        kb = knowledge.get_kb(session, stack, vector_qid, create=False)
        version = knowledge.active_version(session, kb) if kb else None
        counts: dict[str, int] = {}
        if kb is not None:
            for st, n in session.execute(
                select(Document.status, func.count()).where(Document.kb_id == kb.id, Document.status != "deleted").group_by(Document.status)
            ):
                counts[st] = n
        out["knowledge"] = {
            "vectorNode": vector_qid,
            "activeVersion": version.version if version else None,
            "fingerprint": version.fingerprint if version else None,
            "chunks": version.chunk_count if version else 0,
            "documents": counts,
            # M2-F2: documents parsed or chunked differently from this revision; a reindex re-chunks them.
            "staleDocuments": knowledge.stale_documents(session, registry, stack, kb, ingestion) if kb and ingestion else 0,
            "reindexing": knowledge.reindex_pending(session, kb) if kb else False,
        }
    return out


def _evaluation_status(plan: ServingPlan, deps: RuntimeDeps) -> dict[str, Any] | None:
    ev = plan.evaluation
    if ev is None:
        return None
    return {
        "node": ev.evaluator.qid,
        "online": ev.online and deps.online is not None,
        "offReason": ev.off_reason or (None if deps.online is not None else "the online scorer is not running"),
        "sampleRate": ev.sample_rate,
        "judged": list(ev.judged),
        "everyRun": list(ev.every_run),
        "notMeasured": ev.not_measured,
        "judge": {
            "node": ev.judge.qid,
            "component": ev.judge.component,
            "model": ev.judge.config.get("modelId"),
            "selfJudged": ev.self_judged,  # ADR-0023: no judge set, the answering model judges its own answers
        }
        if ev.judge
        else None,
        "judgeProblem": ev.judge_problem,
        "dailyJudgeCalls": deps.settings.eval_daily_judge_calls,
    }


def preflight(
    session: Session, stack: Stack, registry: Registry, revision: int | None, default: Literal["release", "latest"] = "release"
) -> tuple[StackRevision, ServingPlan]:
    """Resolve the revision and compile it; raises a 409 problem before anything executes. With no revision named, a
    request is served by the environment's release (ADR-0028), or the latest saved version when there is none;
    evaluations and plans ask for the latest."""
    number = revision
    if number is None and default == "release":
        released = session.scalar(select(Release.revision).where(Release.stack_id == stack.id, Release.environment == "local"))
        number = released
    number = number or stack.latest_revision
    row = session.scalar(select(StackRevision).where(StackRevision.stack_id == stack.id, StackRevision.revision == number))
    if row is None:
        raise ProblemError(
            409, "No revision to run", "Save a revision of the design first; drafts are never executed.", extra={"reasons": []}
        )
    try:
        return row, compile_serving(knowledge.revision_spec(row), registry)
    except NotRunnable as exc:
        raise ProblemError(409, "This revision cannot run yet", str(exc)[:500], extra={"reasons": exc.reasons}) from exc


async def run(
    session: Session,
    stack: Stack,
    registry: Registry,
    deps: RuntimeDeps,
    *,
    question: str,
    revision: int | None,
    session_id: str | None,
    principal: str,
    on_delta: OnDelta | None = None,
    on_tool: OnTool | None = None,
    session_values: dict[str, str] | None = None,
    decision: Decision | None = None,
    clock: Clock | None = None,
    toolkit_urls: dict[str, str] | None = None,
    execute_writes: bool = True,
    source: str = "request",
    credential: str | None = None,
    app_key_id: str | None = None,
    impersonated_by: str | None = None,
) -> tuple[Run, InvokeResult]:
    """One request on a saved revision. `clock`, `toolkit_urls` (toolkit qid -> evaluation baseUrl) and
    `execute_writes` exist for evaluation runs (ADR-0018): they change where tools are reached and whether a confirmed
    write is sent, never which tools are allowed; the endpoint still passes the SSRF guard."""
    row, plan = preflight(session, stack, registry, revision)
    if toolkit_urls:
        unknown = sorted(set(toolkit_urls) - {t.qid for t in plan.toolkits})
        if unknown:
            raise ProblemError(422, "Unknown toolkit", f"revision {row.revision} has no toolkit {', '.join(unknown)}")
        swapped = tuple(
            replace(t, config=t.config | {"baseUrl": toolkit_urls[t.qid]}) if t.qid in toolkit_urls else t for t in plan.toolkits
        )
        plan = replace(plan, toolkits=swapped)
    # ADR-0045: a spent blocking monthly budget (design, project or tenant) refuses the run before any call.
    budgets.enforce(session, stack, budgets.models_of([plan.model, *plan.fallbacks]))
    # ADR-0051, ADR-0052: the conversation (memory, values, pending actions) belongs to the credential and end user
    # that started it; another one with the same session id sees none of it.
    owner = sessions.owner_of(credential or source, principal)
    values: dict[str, str] = {}
    if session_id:
        values = (
            sessions.save_values(session, stack, session_id, session_values, owner)
            if session_values
            else sessions.load_values(session, stack, session_id, owner)
        )
    actions = sessions.DbActions(session, stack, row.revision, owner) if session_id and (plan.toolkits or plan.longterm) else None

    tracer = Tracer()
    started = time.perf_counter()
    started_ns = time.time_ns()
    lookup = make_lookup(session, stack.tenant_id, deps.cipher)
    release(session)  # the reads above are done: no connection is held while the run waits on the network
    run_row = Run(
        tenant_id=stack.tenant_id,
        stack_id=stack.id,
        revision=row.revision,
        principal=principal,
        citations=0,
        no_evidence=False,
        source=source,
        app_key_id=app_key_id,
        impersonated_by=impersonated_by,
    )
    try:
        model_provider = deps.provider_factory(model_kind(plan.model.component), plan.model.config, plan.model.credential_refs, lookup)
        fallback_providers = [deps.provider_factory(model_kind(m.component), m.config, m.credential_refs, lookup) for m in plan.fallbacks]
        embed_provider = None
        if plan.embedder is not None:
            cfg = plan.embedder.config
            embed_provider = deps.provider_factory(embedding_kind(cfg), cfg, plan.embedder.credential_refs, lookup)
        reranker = None
        if plan.reranker is not None:
            reranker = deps.reranker_factory(plan.reranker.config, plan.reranker.credential_refs, lookup)
        async with AsyncExitStack() as stack_ctx:
            # One MCP session per toolkit for this request, closed when it ends (success or failure).
            toolkits = [
                await stack_ctx.enter_async_context(deps.toolkit_factory(t.qid, t.config, t.credential_refs, lookup)) for t in plan.toolkits
            ]
            result = await invoke(
                plan,
                question,
                principal=principal,
                session_id=session_id,
                model_provider=model_provider,
                embed_provider=embed_provider,
                retriever=deps.index if plan.retrieval else None,
                knowledge=knowledge.DbKnowledge(session, stack),
                memory=knowledge.DbMemory(session, stack, owner) if plan.memory else None,
                facts=facts.DbFacts(session, stack, deps.session_key, facts.EVAL if source == "eval" else facts.LIVE, cipher=deps.cipher)
                if plan.longterm
                else None,
                toolkits=list(toolkits),
                tracer=tracer,
                on_delta=on_delta,
                on_tool=on_tool,
                actions=actions,
                session_values=values,
                decision=decision,
                clock=clock,
                execute_writes=execute_writes,
                reranker=reranker,
                fallback_providers=fallback_providers,
            )
    except RuntimeFailure as exc:
        run_row.status, run_row.error_code = "failed", exc.code.value
        run_row.model = str(plan.model.config.get("modelId"))
        run_row.latency_ms = round((time.perf_counter() - started) * 1000, 1)
        run_row.spans = [asdict(s) for s in tracer.spans]
        _cost(run_row, plan)
        session.rollback()
        session.add(run_row)
        _audit_ask_as(session, stack, run_row)
        session.commit()
        _trace(deps, run_row, plan, started_ns, session_id, question, None)
        log.info(
            "invoke failed stack=%s revision=%d code=%s provider_status=%s provider_code=%s provider_request_id=%s provider_message=%r",
            stack.id,
            row.revision,
            exc.code.value,
            exc.provider_status,
            exc.provider_code,
            exc.provider_request_id,
            exc.provider_message,  # sanitized: no quoted values, tokens or personal data patterns
        )
        problem = failure_problem(exc)
        problem.extra["runId"] = run_row.id  # its steps: GET /api/v1/stacks/{id}/runs/{runId}
        raise problem from exc
    run_row.status = "succeeded"
    run_row.model = result.model
    run_row.latency_ms = round((time.perf_counter() - started) * 1000, 1)
    run_row.input_tokens, run_row.output_tokens = result.input_tokens, result.output_tokens
    run_row.citations, run_row.no_evidence = len(result.citations), result.no_evidence
    run_row.spans = [asdict(s) for s in result.spans]
    _cost(run_row, plan)
    session.add(run_row)
    _audit_ask_as(session, stack, run_row)
    session.commit()
    _trace(deps, run_row, plan, started_ns, session_id, question, result.answer)
    if source == "request" and plan.evaluation is not None and deps.online is not None:
        try:  # off the response path: a scoring problem never fails or changes the request
            deps.online.offer(session, stack, run_row, plan.evaluation, result)
        except Exception:
            session.rollback()
            log.exception("online evaluation offer failed run=%s", run_row.id)
    return run_row, result


def _audit_ask_as(session: Session, stack: Stack, run_row: Run) -> None:
    """ADR-0052: a studio user who ran a request as another end user is on record: on the run and in the audit log."""
    if run_row.impersonated_by:
        session.flush()  # the run id is the audit target
        detail = {"principal": run_row.principal, "revision": run_row.revision, "status": run_row.status}
        audit(session, stack.tenant_id, stack.project_id, "run.ask_as", "run", run_row.id, detail)


def _cost(run_row: Run, plan: ServingPlan) -> None:
    """Estimated cost of the run's model calls from the dated price table (ADR-0022), kept with its version."""
    try:
        kind: str | None = model_kind(plan.model.component)
    except RuntimeFailure:
        kind = None
    estimate = pricing.run_cost(kind, list(run_row.spans))
    run_row.cost_usd, run_row.cost_note = estimate.usd, estimate.note[:160]


def cost_out(run_row: Run) -> dict[str, Any]:
    return pricing.Estimate(run_row.cost_usd, run_row.cost_note or "not estimated").out()


def _trace(
    deps: RuntimeDeps, run_row: Run, plan: ServingPlan, started_ns: int, session_id: str | None, question: str, answer: str | None
) -> None:
    """Export the finished run as an OpenTelemetry trace when the operator configured an endpoint (ADR-0019). A
    Langfuse exporter also gets a session pseudonym and, if the operator opted in, the redacted content (ADR-0040)."""
    if deps.traces is None:
        return
    pseudonym = telemetry.session_pseudonym(deps.session_key, run_row.stack_id, session_id) if deps.session_key and session_id else None
    content = telemetry.redacted_content(question, answer) if deps.settings.langfuse_content == "redacted" else None
    try:
        kind: str | None = model_kind(plan.model.component)
    except RuntimeFailure:
        kind = None
    embed = (str(plan.embedder.config.get("provider") or "") or None) if plan.embedder is not None else None
    deps.traces.export(
        run_row,
        list(run_row.spans),
        started_ns=started_ns,
        provider=kind,
        agent=plan.agent.qid,
        correlation=telemetry.correlation_id.get(),
        embed_provider=embed,
        session=pseudonym,
        content=content,
    )
