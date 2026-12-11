"""Local mode (BACKLOG M25-2): a self-hosted OpenAI-compatible server configured by the operator.

The probe uses a TEST-ONLY fake provider; the real server is exercised by the Compose smoke and the Playwright flow.
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi.testclient import TestClient
from qdrant_client import AsyncQdrantClient

from iakare_api.config import Settings
from iakare_api.main import create_app
from iakare_api.runtime.worker import Worker
from iakare_core.ir.models import StackSpec
from iakare_core.planner.wizard import LocalEndpoint, WizardInput, build_stack
from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.executor import NotRunnable, compile_ingestion
from iakare_runtime.providers.base import ModelInfo
from iakare_runtime.vector import QdrantIndex
from tests.integration.loopback import LOOPBACK
from tests.runtime.fakes import FakeProvider

LOCAL_URL = "http://127.0.0.1:11434/v1"
WIZARD = {"name": "local-demo", "useCase": "docs_qa", "modelProvider": "self_hosted", "priority": "cost"}


class LocalFake(FakeProvider):
    def __init__(self, models: list[str]) -> None:
        super().__init__()
        self.models = models

    async def list_models(self, *, timeout_s: float) -> list[ModelInfo]:
        return [ModelInfo(m, None, ["unknown"]) for m in self.models]


def _app(db_url: str, provider: Any, **settings: Any) -> TestClient:
    app = create_app(Settings(database_url=db_url, worker_enabled=False, **settings))
    seen: list[tuple[str, dict[str, Any], dict[str, str]]] = []

    def factory(kind: str, config: dict[str, Any], refs: dict[str, str], secrets: Any) -> Any:
        seen.append((kind, dict(config), dict(refs)))
        if isinstance(provider, Exception):
            raise provider
        return provider

    app.state.runtime.provider_factory = factory
    app.state.runtime.index_factory = lambda: QdrantIndex("", client=AsyncQdrantClient(location=":memory:"))
    app.state.seen = seen
    return TestClient(app, client=LOOPBACK)


def test_local_mode_off_by_default(db_url):
    client = _app(db_url, LocalFake([]))
    assert client.get("/api/v1/local-models").json() == {"configured": False}
    lean = client.post("/api/v1/wizard/recommendations", json=WIZARD).json()["candidates"][0]
    model = next(n for n in lean["stack"]["nodes"] if n["id"] == "model")
    assert model["config"]["baseUrl"] is None and model["config"]["modelId"] is None  # never guessed


def test_probe_reports_missing_models(db_url):
    client = _app(db_url, LocalFake(["qwen3:1.7b"]), local_model_url=LOCAL_URL)
    info = client.get("/api/v1/local-models").json()
    assert info == {
        "configured": True,
        "chatModel": "qwen3:1.7b",
        "embedModel": "all-minilm:22m",
        "reachable": True,
        "missing": ["all-minilm:22m"],
        "error": None,
    }
    down = _app(db_url, RuntimeFailure(ErrorCode.unavailable, "connection refused"), local_model_url=LOCAL_URL)
    assert down.get("/api/v1/local-models").json()["reachable"] is False


def test_wizard_fills_the_configured_local_server_and_it_runs_without_a_key(db_url):
    provider = LocalFake(["qwen3:1.7b", "all-minilm:22m"])
    client = _app(db_url, provider, local_model_url=LOCAL_URL)
    rec = client.post("/api/v1/wizard/recommendations", json=WIZARD).json()
    lean = rec["candidates"][0]
    assert lean["execution"] == {"canRun": True, "needsConfig": [], "blockers": []}
    assert lean["dataLeavesNetwork"] is False
    assert any("local model server" in a for a in lean["assumptions"])
    nodes = {n["id"]: n for n in lean["stack"]["nodes"]}
    assert {"baseUrl": LOCAL_URL, "modelId": "qwen3:1.7b"}.items() <= nodes["model"]["config"].items()
    expected_embed = {"provider": "openai-compatible", "baseUrl": LOCAL_URL, "modelId": "all-minilm:22m"}
    assert expected_embed.items() <= nodes["embed"]["config"].items()
    assert not nodes["model"].get("credentialRefs") and not nodes["embed"].get("credentialRefs")
    assert nodes["chunk"]["config"]["chunkSize"] == 204 and nodes["chunk"]["config"]["overlap"] <= 34  # fits 256 tokens

    project = client.post("/api/v1/projects", json={"name": "local"}).json()
    sid = client.post("/api/v1/stacks", json={"projectId": project["id"], "document": lean["stack"]}).json()["id"]
    client.post(f"/api/v1/stacks/{sid}/revisions", json={})
    status = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()
    assert status["serving"]["runnable"] and status["credentials"] == [] and status["defaults"] == []

    up = client.post(
        f"/api/v1/stacks/{sid}/knowledge/documents",
        params={"filename": "policy.txt"},
        content=b"Hotel nights are capped at 180 EUR per night.",
        headers={"Content-Type": "application/octet-stream"},
    )
    assert up.status_code == 201, up.text
    worker = Worker(client.app.state.db, client.app.state.runtime, client.app.state.registry)  # type: ignore[attr-defined]
    asyncio.run(worker.run_until_idle())
    r = client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": "What is the hotel cap per night?"})
    assert r.status_code == 200, r.text
    assert r.json()["model"] == "qwen3:1.7b" and r.json()["citations"]
    # Every provider was built for the local endpoint with no credential reference.
    seen = client.app.state.seen  # type: ignore[attr-defined]
    assert seen and all(kind == "openai-compatible" and cfg.get("baseUrl") == LOCAL_URL and not refs for kind, cfg, refs in seen)


def test_compatible_embedder_needs_a_base_url():
    from iakare_core.registry.loader import load_builtin_registry

    stack, _, _ = build_stack(WizardInput(**WIZARD), "lean", LocalEndpoint(baseUrl=LOCAL_URL, chatModel="c", embedModel="e"))
    doc = stack.model_dump(mode="json")
    next(n for n in doc["nodes"] if n["id"] == "embed")["config"]["baseUrl"] = None
    try:
        compile_ingestion(StackSpec.model_validate(doc), load_builtin_registry())
    except NotRunnable as exc:
        assert any("'baseUrl' is not set" in r["reason"] for r in exc.reasons)
    else:
        raise AssertionError("an OpenAI-compatible embedder without baseUrl must not compile")


def test_only_the_configured_local_port_is_added_to_the_ssrf_allowlist():
    import pytest

    from iakare_api.runtime.deps import build_runtime

    deps = build_runtime(Settings(local_model_url="http://127.0.0.1:11435/v1"))
    deps.provider_factory("openai-compatible", {"baseUrl": "http://127.0.0.1:11435/v1"}, {}, lambda r: "")
    with pytest.raises(RuntimeFailure) as exc:
        deps.provider_factory("openai-compatible", {"baseUrl": "http://127.0.0.1:9999/v1"}, {}, lambda r: "")
    assert exc.value.code == ErrorCode.forbidden
    with pytest.raises(RuntimeFailure):  # metadata stays blocked even on the trusted port
        deps.provider_factory("openai-compatible", {"baseUrl": "http://169.254.169.254:11435/v1"}, {}, lambda r: "")
