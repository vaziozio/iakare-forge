"""Run traces exported as OpenTelemetry over OTLP/HTTP (ADR-0019, BACKLOG M4-3).

Built after a run ends from its recorded steps (`Run.spans`), so the trace has exactly the steps the Run panel shows.
The trace id is the run id. Attributes come from an allowlist of counts, names, statuses and codes: no question,
answer, prompt, tool argument or result, session id, principal or provider message is ever exported.
"""

from __future__ import annotations

import contextvars
import hashlib
import logging
import uuid
from collections.abc import Mapping
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.sdk.trace.id_generator import RandomIdGenerator
from opentelemetry.semconv._incubating.attributes import gen_ai_attributes as gen_ai
from opentelemetry.trace import SpanKind, Status, StatusCode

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

    def __init__(self, processor: SpanProcessor, service_name: str = "iakare-runtime") -> None:
        self.provider = TracerProvider(resource=Resource.create({"service.name": service_name}), id_generator=RunIdGenerator())
        self.provider.add_span_processor(processor)
        self.tracer = self.provider.get_tracer("iakare.runtime", "0.2.0")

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
    ) -> str:
        """Emit one trace for a finished run; returns its trace id (hex). Never raises. `provider` is the chat model's
        vendor and `embed_provider` the embedding model's (they can differ)."""
        token = _trace_id.set(uuid.UUID(run.id).int)
        try:
            return self._export(run, steps, started_ns, provider, agent, correlation, embed_provider)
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
        `gen_ai.evaluation.result` (no explanation: it could quote the run's content). Never raises."""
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


def parse_headers(text: str | None) -> dict[str, str]:
    """`Authorization=Basic abc,x-langfuse-ingestion-version=4` (the OTEL_EXPORTER_OTLP_HEADERS format)."""
    out: dict[str, str] = {}
    for part in (text or "").split(","):
        if "=" in part:
            key, value = part.split("=", 1)
            if key.strip():
                out[key.strip()] = value.strip()
    return out
