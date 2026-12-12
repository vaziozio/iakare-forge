"""Run traces exported as OpenTelemetry over OTLP/HTTP (ADR-0019, BACKLOG M4-3).

Built after a run ends from its recorded steps (`Run.spans`), so the trace has exactly the steps the Run panel shows.
The trace id is the run id. Attributes come from an allowlist of counts, names, statuses and codes: no question,
answer, prompt, tool argument or result, session id, principal or provider message is ever exported.

Langfuse (ADR-0040) gets the same trace plus its own attributes (observation types, model names, per-call cost), a
pseudonymous session id, and only when the operator opts in (`IAKARE_LANGFUSE_CONTENT=redacted`) the question and the
answer, PII-redacted and cut. Scores go to its Scores API, idempotently. Tool arguments and results, retrieved
passages and prompts are never exported.
"""

from __future__ import annotations

import contextvars
import hashlib
import hmac
import json
import logging
import time
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

import httpx
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.id_generator import RandomIdGenerator
from opentelemetry.semconv._incubating.attributes import gen_ai_attributes as gen_ai
from opentelemetry.trace import SpanKind, Status, StatusCode

from iakare_core import pricing
from iakare_runtime import guardrails
from iakare_runtime.tls import client_tls

log = logging.getLogger("iakare.telemetry")

# Set by the HTTP middleware: the X-Request-ID of the API log line of this request.
correlation_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("iakare_correlation_id", default=None)
_trace_id: contextvars.ContextVar[int | None] = contextvars.ContextVar("iakare_trace_id", default=None)
_span_id: contextvars.ContextVar[int | None] = contextvars.ContextVar("iakare_span_id", default=None)

# The evaluation event of the GenAI conventions (semantic-conventions-genai, status Development, checked 2026-12-08).
EVALUATION_EVENT = "gen_ai.evaluation.result"
EVALUATION_NAME = gen_ai.GEN_AI_EVALUATION_NAME
EVALUATION_SCORE_VALUE = gen_ai.GEN_AI_EVALUATION_SCORE_VALUE
EVALUATION_SCORE_LABEL = gen_ai.GEN_AI_EVALUATION_SCORE_LABEL

# OTel's gen_ai.provider.name values (semantic conventions 0.67b1). A compatible endpoint can be anything: no name.
PROVIDER_NAMES = {"gemini": "gcp.gemini", "openai": "openai", "anthropic": "anthropic"}

# Platform step -> (span name, operation, kind). Steps not listed keep their name under iakare.*.
_STEPS: dict[str, tuple[str, str | None, SpanKind]] = {
    "model.generate": ("chat", "chat", SpanKind.CLIENT),
    "tool.call": ("execute_tool", "execute_tool", SpanKind.CLIENT),
    "action.execute": ("execute_tool", "execute_tool", SpanKind.CLIENT),
    "retrieve": ("retrieval", "retrieval", SpanKind.CLIENT),
    "embed.query": ("embeddings", "embeddings", SpanKind.CLIENT),
}

# Allowlist: step attribute -> exported attribute. Anything else in a step is dropped (e.g. `reason`, which can quote a
# schema error with a value, and `providerMessage`, which stays in the API log).
_ATTRIBUTES: dict[str, str] = {
    "model": gen_ai.GEN_AI_REQUEST_MODEL,
    "inputTokens": gen_ai.GEN_AI_USAGE_INPUT_TOKENS,
    "outputTokens": gen_ai.GEN_AI_USAGE_OUTPUT_TOKENS,
    "tool": gen_ai.GEN_AI_TOOL_NAME,
    "agent": gen_ai.GEN_AI_AGENT_ID,
    "step": "iakare.step",
    "streamed": "iakare.streamed",
    "toolsOffered": "iakare.tools.offered",
    "toolCalls": "iakare.tool_calls",
    "instructionsHash": "iakare.instructions_hash",
    "attempts": "iakare.attempts",
    "retried": "iakare.retried_after",
    "result": "iakare.result",
    "outputBytes": "iakare.output_bytes",
    "truncated": "iakare.truncated",
    "expiresInS": "iakare.action.expires_in_s",
    "topK": "iakare.retrieval.top_k",
    "hits": "iakare.retrieval.hits",
    "verified": "iakare.retrieval.verified",
    "used": "iakare.retrieval.used",
    "offered": "iakare.tools.offered_names",
    "collisions": "iakare.tools.collisions",
    "outcome": "iakare.guardrail.outcome",
    "chars": "iakare.guardrail.chars",
    "signals": "iakare.guardrail.signals",
    "validCitations": "iakare.citations.valid",
    "errorCode": "error.type",
    "providerStatus": "iakare.provider.status",
    "providerCode": "iakare.provider.code",
    "providerRequestId": "iakare.provider.request_id",
}
_COUNTS = {"redactions"}  # {kind: count} -> iakare.redactions.<kind>
_SAFE_KEY = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_")


# Platform step -> Langfuse observation type (langfuse.observation.type, checked 2026-12-12 against
# https://langfuse.com/integrations/native/opentelemetry). The root is the agent.
LANGFUSE_TYPES = {
    "model.generate": "generation",
    "tool.call": "tool",
    "action.execute": "tool",
    "retrieve": "retriever",
    "rerank": "retriever",
    "embed.query": "embedding",
    "guardrail.input": "guardrail",
    "guardrail.output": "guardrail",
}
CONTENT_MAX_CHARS = 4000
_NOT_ERRORS = ("pending", "blocked", "withheld", "simulated")


@dataclass(frozen=True)
class RunContent:
    """What a Langfuse trace may show of a run when the operator opted in: built by `redacted_content`."""

    question: str
    answer: str | None


def redacted_content(question: str, answer: str | None) -> RunContent:
    """PII-redacted (e-mail, phone, CPF, card… as the output guardrail detects them) and cut, whatever the design's
    own guardrails do: an observability backend is a third party for the run's content."""

    def clean(text: str) -> str:
        return guardrails.redact_pii(text)[0][:CONTENT_MAX_CHARS]

    return RunContent(clean(question), clean(answer) if answer is not None else None)


def session_pseudonym(key: bytes, stack_id: str, session_id: str) -> str:
    """Groups a conversation's runs without exporting its id: a channel may use a phone number as the session id, so a
    plain hash could be reversed. HMAC with a key the backend never sees."""
    return hmac.new(key, f"langfuse-session:{stack_id}:{session_id}".encode(), hashlib.sha256).hexdigest()[:32]


class RunIdGenerator(RandomIdGenerator):
    """The trace id of a run's root span is the run id (a UUID4: 128 random bits), and the root's span id is derived
    from it, so scores computed later can be children of the root (ADR-0021). Other span ids stay random."""

    def generate_trace_id(self) -> int:
        forced = _trace_id.get()
        return forced if forced is not None else super().generate_trace_id()

    def generate_span_id(self) -> int:
        forced = _span_id.get()
        if forced is not None:
            _span_id.set(None)  # once: only the root span
            return forced
        return super().generate_span_id()


def trace_id_of(run_id: str) -> str:
    return uuid.UUID(run_id).hex


def root_span_id(run_id: str) -> int:
    """64 bits derived from the run id, never 0 (an invalid span id in OTel)."""
    value = int(hashlib.sha256(f"iakare-root:{run_id}".encode()).hexdigest()[:16], 16)
    return value or 1


def _value(value: Any) -> Any:
    if isinstance(value, bool | int | float | str):
        return value[:200] if isinstance(value, str) else value
    if isinstance(value, list | tuple) and all(isinstance(v, str) for v in value):
        return [v[:64] for v in value[:50]]
    return None


def attributes(step: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, raw in (step.get("attributes") or {}).items():
        if key in _COUNTS and isinstance(raw, dict):
            for kind, n in raw.items():
                if isinstance(n, int) and set(str(kind)) <= _SAFE_KEY:
                    out[f"iakare.redactions.{kind}"] = n
            continue
        if key == "firstFailure" and isinstance(raw, dict):
            for sub in ("errorCode", "providerStatus"):
                if raw.get(sub) is not None:
                    out[f"iakare.first_failure.{_ATTRIBUTES[sub].split('.')[-1]}"] = raw[sub]
            continue
        name = _ATTRIBUTES.get(key)
        value = _value(raw)
        if name is not None and value is not None:
            out[name] = value
    return out


class RunTraces:
    """Exports finished runs. One provider per API process; export runs in a background thread (batch processor)."""

    def __init__(
        self,
        processor: SpanProcessor,
        service_name: str = "iakare-runtime",
        *,
        langfuse: bool = False,
        scores: LangfuseScores | None = None,
    ) -> None:
        self.provider = TracerProvider(resource=Resource.create({"service.name": service_name}), id_generator=RunIdGenerator())
        self.provider.add_span_processor(processor)
        self.tracer = self.provider.get_tracer("iakare.runtime", "0.2.0")
        self.langfuse = langfuse  # adds Langfuse's attributes, and the content when it is given
        self.scores = scores  # scores go to Langfuse's Scores API instead of OTel spans

    @classmethod
    def langfuse_otlp(cls, base_url: str, public_key: str, secret_key: str, service_name: str) -> RunTraces:
        """Langfuse's OTLP endpoint (HTTP/protobuf; gRPC is not supported) with its project key pair."""
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        headers = {"Authorization": basic_auth(public_key, secret_key), "x-langfuse-ingestion-version": "4"}
        exporter = OTLPSpanExporter(endpoint=base_url.rstrip("/") + "/api/public/otel/v1/traces", headers=headers, timeout=10)
        return cls(BatchSpanProcessor(exporter), service_name, langfuse=True, scores=LangfuseScores(base_url, public_key, secret_key))

    @classmethod
    def otlp(cls, endpoint: str, headers: str | None, service_name: str) -> RunTraces:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        exporter: SpanExporter = OTLPSpanExporter(endpoint=endpoint.rstrip("/") + "/v1/traces", headers=parse_headers(headers), timeout=10)
        return cls(BatchSpanProcessor(exporter), service_name)

    def export(
        self,
        run: Any,
        steps: list[dict[str, Any]],
        *,
        started_ns: int,
        provider: str | None,
        agent: str | None,
        correlation: str | None = None,
        embed_provider: str | None = None,
        session: str | None = None,
        content: RunContent | None = None,
    ) -> str:
        """Emit one trace for a finished run; returns its trace id (hex). Never raises. `provider` is the chat model's
        vendor and `embed_provider` the embedding model's (they can differ). `session` (a pseudonym) and `content`
        are used by a Langfuse exporter only."""
        token = _trace_id.set(uuid.UUID(run.id).int)
        try:
            return self._export(run, steps, started_ns, provider, agent, correlation, embed_provider, session, content)
        except Exception:
            log.exception("trace export failed run=%s", run.id)
            return trace_id_of(run.id)
        finally:
            _trace_id.reset(token)

    def _export(
        self,
        run: Any,
        steps: list[dict[str, Any]],
        started_ns: int,
        provider: str | None,
        agent: str | None,
        correlation: str | None,
        embed_provider: str | None = None,
        session: str | None = None,
        content: RunContent | None = None,
    ) -> str:
        end_ns = started_ns + int(float(run.latency_ms or 0) * 1_000_000)
        root_attrs: dict[str, Any] = {
            gen_ai.GEN_AI_OPERATION_NAME: "invoke_agent",
            "iakare.run.id": run.id,
            "iakare.stack.id": run.stack_id,
            "iakare.revision": int(run.revision),
            "iakare.run.status": run.status,
            "iakare.citations": int(run.citations or 0),
        }
        if agent:
            root_attrs[gen_ai.GEN_AI_AGENT_ID] = agent
        if run.model:
            root_attrs[gen_ai.GEN_AI_REQUEST_MODEL] = run.model
        if provider in PROVIDER_NAMES:
            root_attrs[gen_ai.GEN_AI_PROVIDER_NAME] = PROVIDER_NAMES[provider]
        if run.input_tokens is not None:
            root_attrs[gen_ai.GEN_AI_USAGE_INPUT_TOKENS] = int(run.input_tokens)
        if run.output_tokens is not None:
            root_attrs[gen_ai.GEN_AI_USAGE_OUTPUT_TOKENS] = int(run.output_tokens)
        if correlation:
            root_attrs["iakare.correlation_id"] = correlation
        if run.error_code:
            root_attrs["error.type"] = run.error_code
        if self.langfuse:
            root_attrs |= _langfuse_root(run, agent, session, content)
        _span_id.set(root_span_id(run.id))
        try:
            root = self.tracer.start_span(
                f"invoke_agent {agent}" if agent else "invoke_agent", kind=SpanKind.INTERNAL, start_time=started_ns, attributes=root_attrs
            )
        finally:
            _span_id.set(None)
        if run.status != "succeeded":
            root.set_status(Status(StatusCode.ERROR))
        ctx = trace.set_span_in_context(root)
        for step in steps:
            name = str(step.get("name") or "step")
            span_name, operation, kind = _STEPS.get(name, (f"iakare.{name}", None, SpanKind.INTERNAL))
            attrs = attributes(step)
            attrs["iakare.step.name"] = name
            if step.get("node"):
                attrs["iakare.node"] = str(step["node"])[:200]
            if operation:
                attrs[gen_ai.GEN_AI_OPERATION_NAME] = operation
                vendor = embed_provider if operation == "embeddings" else provider if operation == "chat" else None
                if vendor in PROVIDER_NAMES:
                    attrs[gen_ai.GEN_AI_PROVIDER_NAME] = PROVIDER_NAMES[vendor]
            if self.langfuse:
                attrs |= _langfuse_step(step, provider)
            suffix = attrs.get(gen_ai.GEN_AI_REQUEST_MODEL) if operation == "chat" else attrs.get(gen_ai.GEN_AI_TOOL_NAME)
            start = started_ns + int(float(step.get("start_ms") or 0) * 1_000_000)
            span = self.tracer.start_span(
                f"{span_name} {suffix}" if suffix and operation in ("chat", "execute_tool") else span_name,
                context=ctx,
                kind=kind,
                start_time=start,
                attributes=attrs,
            )
            status = str(step.get("status") or "ok")
            if status != "ok":
                span.set_attribute("iakare.status", status)
                if status not in ("pending", "blocked", "withheld", "simulated"):
                    span.set_status(Status(StatusCode.ERROR))
                    if "error.type" not in attrs:
                        span.set_attribute("error.type", status)
            span.end(end_time=start + int(float(step.get("duration_ms") or 0) * 1_000_000))
        root.end(end_time=max(end_ns, started_ns))
        return trace_id_of(run.id)

    def export_scores(self, run_id: str, scores: list[dict[str, Any]]) -> None:
        """One span `evaluation {metric}` per score, a child of the run's root span, carrying the GenAI event
        `gen_ai.evaluation.result` (no explanation: it could quote the run's content). Never raises. A Langfuse exporter
        sends them to its Scores API instead (ADR-0040)."""
        if self.scores is not None:
            self.scores.submit(run_id, scores)
            return
        try:
            parent = trace.NonRecordingSpan(
                trace.SpanContext(uuid.UUID(run_id).int, root_span_id(run_id), is_remote=True, trace_flags=trace.TraceFlags(1))
            )
            ctx = trace.set_span_in_context(parent)
            for s in scores:
                attrs: dict[str, Any] = {
                    "iakare.run.id": run_id,
                    "iakare.evaluation.source": s["source"],
                    "iakare.evaluation.status": s["status"],
                    "iakare.evaluation.metric_version": s["metricVersion"],
                    "iakare.evaluation.prompt_version": s["promptVersion"],
                }
                for key, name in (
                    ("judgeModel", "iakare.evaluation.judge_model"),
                    ("judgeComponent", "iakare.evaluation.judge_component"),
                    ("inclusionProbability", "iakare.evaluation.inclusion_probability"),
                    ("reason", "iakare.evaluation.reason"),
                ):
                    if s.get(key) is not None:
                        attrs[name] = s[key]
                event: dict[str, Any] = {EVALUATION_NAME: s["metric"]}
                if s.get("score") is not None:
                    event[EVALUATION_SCORE_VALUE] = float(s["score"])
                if s.get("label"):
                    event[EVALUATION_SCORE_LABEL] = str(s["label"])
                if s["status"] == "failed":
                    event["error.type"] = str(s.get("reason") or "failed")
                span = self.tracer.start_span(f"evaluation {s['metric']}", context=ctx, kind=SpanKind.INTERNAL, attributes=attrs)
                span.add_event(EVALUATION_EVENT, attributes=event)
                if s["status"] == "failed":
                    span.set_status(Status(StatusCode.ERROR))
                span.end()
        except Exception:
            log.exception("score export failed run=%s", run_id)

    def shutdown(self) -> None:
        self.provider.shutdown()
        if self.scores is not None:
            self.scores.shutdown()


class TraceSinks:
    """Several exporters (e.g. Jaeger and Langfuse) behind the one interface the runtime calls."""

    def __init__(self, sinks: list[RunTraces]) -> None:
        self.sinks = sinks

    def export(self, run: Any, steps: list[dict[str, Any]], **kw: Any) -> str:
        ids = [sink.export(run, steps, **kw) for sink in self.sinks]
        return ids[0]

    def export_scores(self, run_id: str, scores: list[dict[str, Any]]) -> None:
        for sink in self.sinks:
            sink.export_scores(run_id, scores)

    def shutdown(self) -> None:
        for sink in self.sinks:
            sink.shutdown()


def _langfuse_root(run: Any, agent: str | None, session: str | None, content: RunContent | None) -> dict[str, Any]:
    out: dict[str, Any] = {
        "langfuse.observation.type": "agent",
        "langfuse.trace.name": f"invoke_agent {agent}" if agent else "invoke_agent",
        "langfuse.trace.tags": [f"stack:{run.stack_id}", f"revision:{int(run.revision)}", f"source:{run.source}"],
        "langfuse.trace.metadata.stack_id": run.stack_id,
        "langfuse.trace.metadata.revision": int(run.revision),
        "langfuse.trace.metadata.status": run.status,
    }
    if session:
        out["langfuse.session.id"] = session
    if run.status != "succeeded":
        out["langfuse.observation.level"] = "ERROR"
    if content is not None:
        out["langfuse.observation.input"] = json.dumps(content.question, ensure_ascii=False)
        if content.answer is not None:
            out["langfuse.observation.output"] = json.dumps(content.answer, ensure_ascii=False)
    return out


def _langfuse_step(step: Mapping[str, Any], provider: str | None) -> dict[str, Any]:
    name = str(step.get("name") or "")
    raw = step.get("attributes") or {}
    out: dict[str, Any] = {"langfuse.observation.type": LANGFUSE_TYPES.get(name, "span")}
    status = str(step.get("status") or "ok")
    if status != "ok":
        out["langfuse.observation.level"] = "WARNING" if status in _NOT_ERRORS else "ERROR"
        out["langfuse.observation.status_message"] = status[:40]
    if name == "model.generate" and raw.get("model"):
        out["langfuse.observation.model.name"] = str(raw["model"])[:200]
        vendor = raw.get("provider") or provider  # a fallback call names its own provider (ADR-0039)
        cost = pricing.call_cost(vendor, str(raw["model"]), raw.get("inputTokens"), raw.get("outputTokens"))
        if cost.usd is not None:
            out["langfuse.observation.cost_details"] = json.dumps({"total": cost.usd})
    return out


def basic_auth(public_key: str, secret_key: str) -> str:
    import base64

    return "Basic " + base64.b64encode(f"{public_key}:{secret_key}".encode()).decode()


SCORE_NAMESPACE = uuid.UUID("5d7c3f0e-4a4b-4f43-9c55-8f6e0b7a2c11")


class LangfuseScores:
    """Writes evaluation scores back to Langfuse (`POST /api/public/scores`), on the run's trace and root observation.
    Off the request path (one background thread), bounded retries on 429/5xx/connection errors, never raises. The
    score id is derived from run, metric, source and evaluation run, so a resend overwrites instead of duplicating."""

    ATTEMPTS = 3

    def __init__(self, base_url: str, public_key: str, secret_key: str, *, client: httpx.Client | None = None) -> None:
        self._client = client or httpx.Client(base_url=base_url.rstrip("/"), timeout=10, verify=client_tls())
        self._headers = {"Authorization": basic_auth(public_key, secret_key)}
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="langfuse-scores")

    def __repr__(self) -> str:
        return "LangfuseScores(<keys redacted>)"

    @staticmethod
    def bodies(run_id: str, scores: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Only scored metrics: a skipped or failed score has no value (its reason stays in the platform)."""
        out = []
        for s in scores:
            if s.get("status") != "evaluated" or s.get("score") is None:
                continue
            key = f"{run_id}:{s['metric']}:{s['source']}:{s.get('evalRunId') or ''}"
            note = [s["source"], f"judge {s['judgeModel']}" if s.get("judgeModel") else None, s.get("promptVersion"), s.get("label")]
            out.append(
                {
                    "id": str(uuid.uuid5(SCORE_NAMESPACE, key)),
                    "traceId": trace_id_of(run_id),
                    "observationId": format(root_span_id(run_id), "016x"),
                    "name": str(s["metric"]),
                    "value": float(s["score"]),
                    "dataType": "NUMERIC",
                    "comment": "; ".join(str(n) for n in note if n)[:500],
                }
            )
        return out

    def submit(self, run_id: str, scores: list[dict[str, Any]]) -> None:
        try:
            for body in self.bodies(run_id, scores):
                self._pool.submit(self._post, body)
        except Exception:
            log.exception("langfuse score export failed run=%s", run_id)

    def _post(self, body: dict[str, Any]) -> bool:
        for attempt in range(self.ATTEMPTS):
            try:
                resp = self._client.post("/api/public/scores", json=body, headers=self._headers)
            except Exception as exc:  # noqa: BLE001 - a background write never takes anything down; logged below
                status, reason = None, type(exc).__name__
            else:
                if resp.status_code < 300:
                    return True
                status, reason = resp.status_code, "http"
                if status != 429 and status < 500:
                    break
            if attempt < self.ATTEMPTS - 1:
                time.sleep(2**attempt)
        log.warning("langfuse score not written score=%s name=%s status=%s reason=%s", body["id"], body["name"], status, reason)
        return False

    def shutdown(self) -> None:
        self._pool.shutdown(wait=True)
        self._client.close()


def parse_headers(text: str | None) -> dict[str, str]:
    """`Authorization=Basic abc,x-langfuse-ingestion-version=4` (the OTEL_EXPORTER_OTLP_HEADERS format)."""
    out: dict[str, str] = {}
    for part in (text or "").split(","):
        if "=" in part:
            key, value = part.split("=", 1)
            if key.strip():
                out[key.strip()] = value.strip()
    return out
