from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from iakare_api.auth import TenantDesign
from iakare_api.config import Settings
from iakare_api.db import TENANT_KEY
from iakare_api.deps import get_registry, get_session, get_settings_dep
from iakare_api.errors import ProblemError
from iakare_api.idempotency import IdempotentRoute
from iakare_api.runtime.deps import RuntimeDeps, get_runtime
from iakare_api.runtime.secret_store import make_lookup
from iakare_core.ir.models import StackSpec
from iakare_core.planner import assist
from iakare_core.planner.wizard import (
    ExecutionSummary,
    LocalEndpoint,
    Recommendation,
    TemplateAdjustment,
    Tier,
    ToolServer,
    WizardInput,
    recommend,
)
from iakare_core.registry.loader import Registry
from iakare_runtime import planner
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.executor import NotRunnable, compile_ingestion, compile_serving
from iakare_runtime.guardrails import injection_signals
from iakare_runtime.ingest.profile import MAX_FILE_BYTES, ChunkingSuggestion, FileProfile, FileShape, profile_file, suggest_chunking
from iakare_runtime.providers.base import Provider

router = APIRouter(prefix="/api/v1/wizard", tags=["wizard"], route_class=IdempotentRoute)
RegistryDep = Annotated[Registry, Depends(get_registry)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
SessionDep = Annotated[Session, Depends(get_session)]
RuntimeDep = Annotated[RuntimeDeps, Depends(get_runtime)]


def execution_summary(stack: StackSpec, registry: Registry) -> ExecutionSummary:
    """Ask the real runtime compiler whether this design could run in this version (no call is made)."""
    reasons: list[str] = []
    try:
        compile_serving(stack, registry)
    except NotRunnable as exc:
        reasons += [r["reason"] for r in exc.reasons]
    try:
        compile_ingestion(stack, registry)
    except NotRunnable as exc:
        reasons += [r["reason"] for r in exc.reasons if "no ingestion pipeline" not in r["reason"]]
    unique = list(dict.fromkeys(reasons))
    needs = [r for r in unique if r.endswith("is not set") or "allow at least one tool" in r]
    blockers = [r for r in unique if r not in needs]
    return ExecutionSummary(canRun=not blockers, needsConfig=needs, blockers=blockers)


class RecommendIn(WizardInput):
    """Wizard answers, plus optional planner adjustments per template (from /interpret), each checked again here."""

    adjustments: dict[Tier, TemplateAdjustment] | None = None
    adjustedBy: str | None = Field(default=None, max_length=120)


@router.post("/recommendations")
def recommendations(auth: TenantDesign, body: RecommendIn, registry: RegistryDep, settings: SettingsDep) -> Recommendation:
    """Return validated candidate architectures for the answers. Composed by deterministic rules; planner adjustments,
    when given, are applied only where allowed and reported per candidate. Nothing is persisted."""
    local = (
        LocalEndpoint(
            baseUrl=settings.local_model_url,
            chatModel=settings.local_chat_model,
            embedModel=settings.local_embed_model,
            embedMaxTokens=settings.local_embed_max_tokens,
        )
        if settings.local_model_url
        else None
    )
    tool_server = (
        ToolServer(baseUrl=settings.demo_mcp_url, readTools=["get_order_status"], description="demo server, fictional order data")
        if settings.demo_mcp_url
        else None
    )
    answers = WizardInput.model_validate(body.model_dump(exclude={"adjustments", "adjustedBy"}))
    rec = recommend(answers, registry, local, tool_server, body.adjustments, body.adjustedBy or "planner")
    for c in rec.candidates:
        c.execution = execution_summary(StackSpec.model_validate(c.stack), registry)
    return rec


# ---------------------------------------------------------------- files given to the wizard (ADR-0031)

PDF_MAX_PAGES = 500  # parser.pdf-text's default


@router.post("/files")
async def profile(auth: TenantDesign, request: Request, filename: Annotated[str, Query(min_length=1, max_length=200)]) -> FileProfile:
    """Profile one file locally: metadata, unit lengths, structure, language guess, PII counts and the text extract
    (for the browser that sent it). Nothing is stored, logged or sent to any model."""
    chunks: list[bytes] = []
    size = 0
    async for part in request.stream():
        size += len(part)
        if size > MAX_FILE_BYTES:
            raise ProblemError(413, "File too large", f"The limit is {MAX_FILE_BYTES // 1_000_000} MB per file.")
        chunks.append(part)
    try:
        return profile_file(b"".join(chunks), filename, max_pages=PDF_MAX_PAGES)
    except RuntimeFailure as exc:
        status = 415 if exc.code.value == "unsupported" and "accepted" in exc.message else 422
        raise ProblemError(status, "Cannot read this file", exc.message) from exc


class ChunkingIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    files: list[FileShape] = Field(min_length=1, max_length=20)
    modelProvider: Literal["gemini", "openai", "anthropic", "self_hosted"] = "gemini"


@router.post("/chunking")
def chunking(auth: TenantDesign, body: ChunkingIn, settings: SettingsDep) -> ChunkingSuggestion:
    """chunkSize and overlap from the files' unit lengths, by fixed rules (chunking-rules@1). Not measured: the studio
    applies it as a checked template adjustment, and a labelled dataset compares chunkings (ADR-0029)."""
    local = body.modelProvider == "self_hosted" and bool(settings.local_model_url)
    try:
        return suggest_chunking(body.files, embed_max_tokens=settings.local_embed_max_tokens if local else None)
    except RuntimeFailure as exc:
        raise ProblemError(422, "No suggestion", exc.message) from exc


# ---------------------------------------------------------------- LLM-assisted interpretation (ADR-0014)

PlannerProvider = Literal["gemini", "openai", "anthropic", "openai-compatible", "local"]


class PlannerIn(BaseModel):
    """The model that interprets the description: chosen separately from the application's own model (spec 04)."""

    model_config = ConfigDict(extra="forbid")
    provider: PlannerProvider = "gemini"
    modelId: str | None = Field(default=None, max_length=200)
    baseUrl: str | None = Field(default=None, max_length=500)  # openai-compatible only
    credentialRef: str | None = Field(default=None, max_length=220)
    samples: int | None = Field(default=None, ge=1, le=5)  # None: installation default (ADR-0016)


class InterpretIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    description: str = Field(min_length=1, max_length=assist.MAX_DESCRIPTION_CHARS)
    planner: PlannerIn | None = None  # None: keyword rules only, nothing is sent anywhere
    consent: bool = False  # required when the description would leave this installation
    answers: WizardInput | None = None  # answers already given in the form; interpreted values override them
    refresh: bool = False  # ask the planner again instead of reusing the cached interpretation


def _planner(
    body: InterpretIn, settings: Settings, registry: Registry, session: Session, deps: RuntimeDeps
) -> tuple[Provider | None, str | None, dict[str, Any]]:
    return planner_access(body.planner, body.consent, "The description", settings, registry, session, deps)


def planner_access(
    p: PlannerIn | None, consent: bool, what: str, settings: Settings, registry: Registry, session: Session, deps: RuntimeDeps
) -> tuple[Provider | None, str | None, dict[str, Any]]:
    """The planner model a request chose (ADR-0014): the local model server, or a hosted provider only with consent
    for what would be sent. A missing key or blocked endpoint returns no provider, with the reason."""
    if p is None:
        return None, None, {"provider": None, "egress": "none", "kind": None}
    model: str | None
    if p.provider == "local":
        if not settings.local_model_url:
            raise ProblemError(409, "No local model server", "IAKARE_LOCAL_MODEL_URL is not configured on this installation.")
        kind, config, refs = "openai-compatible", {"baseUrl": settings.local_model_url}, {}
        model = p.modelId or settings.local_chat_model
        egress = "local"
    else:
        kind = p.provider
        config = {"baseUrl": p.baseUrl} if p.baseUrl else {}
        ref = p.credentialRef or (f"secret://app/{kind}-api-key" if kind != "openai-compatible" else None)
        refs = {"api": ref} if ref else {}
        manifest = registry.get(f"model.{kind}@0.1.0")
        fallback = manifest.constraints.fallback_for("modelId", {}) if manifest else None
        model = p.modelId or (str(fallback.value) if fallback else None)
        if not model:
            raise ProblemError(422, "Choose a planner model", f"{kind} has no documented default model: set modelId.")
        egress = "external"
        if not consent:
            raise ProblemError(
                422,
                "Consent required",
                f"{what} would be sent to {kind}. Confirm that this is allowed (consent: true) or use the local model.",
            )
    try:
        provider = deps.provider_factory(kind, config, refs, make_lookup(session, session.info[TENANT_KEY], deps.cipher))
    except RuntimeFailure as exc:
        # A missing key or a blocked endpoint is reported, and the rules still interpret the description.
        return None, model, {"provider": p.provider, "egress": "none", "kind": kind, "unavailable": f"{exc.code.value}: {exc.message}"}
    return provider, model, {"provider": p.provider, "egress": egress, "kind": kind, "baseUrl": config.get("baseUrl")}


@router.post("/interpret")
async def interpret(
    auth: TenantDesign, body: InterpretIn, registry: RegistryDep, settings: SettingsDep, session: SessionDep, deps: RuntimeDep
) -> dict[str, Any]:
    """Interpret a free-text description into wizard answers. The planner model only returns validated JSON (one
    repair at most); keyword rules take over when it is unavailable or invalid. Nothing is stored; candidates are
    then generated by POST /recommendations from the reviewed answers."""
    provider, model, sent = _planner(body, settings, registry, session, deps)
    p = body.planner
    samples = (p.samples if p and p.samples else None) or (1 if sent.get("egress") == "local" else settings.planner_samples)
    temperature, temperature_note = planner.planner_temperature(sent["kind"] or "", model or "")
    how, gate = "none", deps.planner_gate
    if provider is None or not model:
        run = await planner.interpret(None, model, body.description)
    else:
        key = planner.cache_key(
            assist.system_prompt(registry),
            assist.user_prompt(body.description),
            sent["kind"],
            model,
            sent.get("baseUrl"),
            samples,
            temperature,
        )
        refusal = None if (not body.refresh and gate.cached(key)) else gate.refusal()
        if refusal:
            run = await planner.interpret(None, model, body.description)
            run.fallback_reason = refusal
            sent = sent | {"egress": "none"}
        else:
            run, how = await gate.run(
                key,
                lambda: planner.interpret(provider, model, body.description, registry=registry, samples=samples, temperature=temperature),
                refresh=body.refresh,
            )
    if sent.get("unavailable"):
        run.fallback_reason = f"planner unavailable ({sent['unavailable']})"
    return {
        "source": run.source,
        "planner": {"provider": sent["provider"], "model": model, "promptVersion": assist.PROMPT_VERSION} if sent["provider"] else None,
        "rulesVersion": assist.RULES_ID,
        "fallbackReason": run.fallback_reason,
        "repairs": run.repairs,
        "validationErrors": run.errors if run.source == "rules" else [],
        "proposal": run.proposal.model_dump(mode="json", exclude_none=True),
        "answers": run.proposal.answers(body.answers).model_dump(mode="json"),
        "disagreements": assist.disagreements(run.proposal, assist.interpret_rules(body.description)) if run.source == "llm" else [],
        "promptInjectionSignals": list(injection_signals(body.description)),
        "dataSent": {"to": sent["provider"] if sent["egress"] != "none" else None, "egress": sent["egress"]},
        "usage": {"inputTokens": run.input_tokens, "outputTokens": run.output_tokens, "source": "provider-reported"},
        "latencyMs": run.latency_ms,
        "sampling": {
            "requested": run.samples_requested,
            "valid": run.samples_valid,
            "failures": run.sample_failures,
            "retries": run.retries,
            "temperature": temperature if run.samples_requested else None,
            "temperatureNote": temperature_note if run.samples_requested else None,
        },
        "consensus": run.consensus.model_dump(mode="json") if run.consensus else None,
        # "cache": reused, no call and no cost; "shared": joined an identical call in progress; "call": new call.
        "served": how,
        "limits": gate.usage() | {"callsPerMinute": gate.calls_per_minute, "dailyTokens": gate.daily_tokens},
    }
