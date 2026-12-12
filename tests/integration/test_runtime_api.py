"""End-to-end through the API with TEST-ONLY fakes for the model provider and an in-memory Qdrant.

Covers: write-only secrets, readiness, upload -> ingestion job -> index, invoke with citations, ACL between principals,
visibility change, delete, reindex with alias swap, run metadata without payloads.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from qdrant_client import AsyncQdrantClient

from iakare_api.config import Settings
from iakare_api.main import create_app
from iakare_api.runtime.worker import Worker
from iakare_runtime.vector import QdrantIndex
from tests.integration.loopback import LOOPBACK
from tests.runtime.fakes import FakeProvider, StreamingFake, stack_document
from tests.runtime.pdfgen import make_pdf

KEY_REF = "secret://app/gemini-api-key"
SECRET_VALUE = "gm-test-value-never-returned"


@pytest.fixture
def rt(db_url):
    app = create_app(Settings(database_url=db_url, secrets_master_key=Fernet.generate_key().decode(), worker_enabled=False))
    provider = FakeProvider()
    seen_keys: list[str] = []

    def factory(kind: str, config: dict[str, Any], refs: dict[str, str], secrets: Any) -> FakeProvider:
        seen_keys.append(secrets(refs["api"]))  # resolves through the real encrypted store
        return provider

    app.state.runtime.provider_factory = factory
    app.state.runtime.index_factory = lambda: QdrantIndex("", client=AsyncQdrantClient(location=":memory:"))
    client = TestClient(app, client=LOOPBACK)
    worker = Worker(app.state.db, app.state.runtime, app.state.registry)
    yield client, provider, seen_keys, lambda: asyncio.run(worker.run_until_idle())
    app.state.db.engine.dispose()


def _stack(client: TestClient, **kw: Any) -> str:
    project = client.post("/api/v1/projects", json={"name": "rt"}).json()
    stack = client.post("/api/v1/stacks", json={"projectId": project["id"], "name": "qa", "document": stack_document(**kw)})
    assert stack.status_code == 201, stack.text
    sid = stack.json()["id"]
    rev = client.post(f"/api/v1/stacks/{sid}/revisions", json={"message": "runnable"})
    assert rev.status_code in (200, 201), rev.text
    return str(sid)


def _upload(client: TestClient, sid: str, name: str, data: bytes, principal: str = "alice", visibility: str = "everyone") -> Any:
    return client.post(
        f"/api/v1/stacks/{sid}/knowledge/documents",
        params={"filename": name, "visibility": visibility},
        content=data,
        headers={"Content-Type": "application/octet-stream", "X-Iakare-Principal": principal},
    )


def _ask(client: TestClient, sid: str, q: str, principal: str = "alice") -> Any:
    return client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": q}, headers={"X-Iakare-Principal": principal})


def test_secrets_are_write_only(rt):
    client, *_ = rt
    assert client.put("/api/v1/secrets", json={"ref": "sk-not-a-ref", "value": "x"}).status_code == 422
    assert client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE}).status_code == 204
    listed = client.get("/api/v1/secrets")
    assert listed.json()["items"][0]["ref"] == KEY_REF and SECRET_VALUE not in listed.text
    assert client.delete("/api/v1/secrets", params={"ref": KEY_REF}).status_code == 204
    assert client.delete("/api/v1/secrets", params={"ref": KEY_REF}).status_code == 404


def test_secret_backend_missing_is_explicit(db_url):
    client = TestClient(create_app(Settings(database_url=db_url, worker_enabled=False)), client=LOOPBACK)
    r = client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": "v"})
    assert r.status_code == 503 and "IAKARE_SECRETS_MASTER_KEY" in r.json()["detail"]


def test_readiness_and_drafts_are_never_executed(rt):
    client, *_ = rt
    project = client.post("/api/v1/projects", json={"name": "p"}).json()
    sid = client.post("/api/v1/stacks", json={"projectId": project["id"], "document": stack_document()}).json()["id"]
    status = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()
    assert status["revision"] is None and status["serving"]["runnable"] is False
    # The key can be stored before the first version is saved (it is needed to discover models).
    assert status["credentials"] == [{"ref": KEY_REF, "set": False}]
    assert _ask(client, sid, "hi").status_code == 409
    client.post(f"/api/v1/stacks/{sid}/revisions", json={})
    status = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()
    assert status["serving"]["runnable"] and status["ingestion"]["runnable"] and status["draftAhead"] is False
    assert status["credentials"] == [{"ref": KEY_REF, "set": False}]
    assert status["vectorStore"] == {"reachable": True}
    r = _ask(client, sid, "hi")
    assert r.status_code == 503 or r.status_code == 424  # credential missing -> explicit error, nothing invented
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
    assert client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["credentials"] == [{"ref": KEY_REF, "set": True}]


def test_not_runnable_design_explains_why(rt):
    client, *_ = rt
    sid = _stack(client, use_case="support_agent")
    r = _ask(client, sid, "hi")
    assert r.status_code == 409 and any("allow at least one tool" in x["reason"] for x in r.json()["reasons"])


def test_upload_ingest_invoke_acl_delete(rt):
    client, provider, seen_keys, drain = rt
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
    sid = _stack(client)

    # No documents yet: honest "no evidence", model not called.
    r = _ask(client, sid, "How long do refunds take?")
    assert r.status_code == 200 and r.json()["noEvidence"] and not provider.requests

    bad = _upload(client, sid, "x.bin", b"\x00\x01\x02")
    assert bad.status_code in (415, 422)
    up = _upload(client, sid, "policy.pdf", make_pdf(["Refunds are processed within 5 business days.", "Shipping is free."]))
    assert up.status_code == 201 and up.json()["status"] == "queued"
    assert (
        _upload(client, sid, "copy.pdf", make_pdf(["Refunds are processed within 5 business days.", "Shipping is free."])).status_code
        == 200
    )
    priv = _upload(client, sid, "hr.txt", b"Salary bands for engineers are confidential.", principal="bob", visibility="private")
    assert priv.status_code == 201
    assert drain() == 2

    docs = client.get(f"/api/v1/stacks/{sid}/knowledge", headers={"X-Iakare-Principal": "alice"}).json()
    assert [d["status"] for d in docs["items"]] == ["indexed"] and docs["hiddenByAcl"] == 1
    assert docs["items"][0]["pages"] == 2 and docs["items"][0]["chunks"] == 2

    r = _ask(client, sid, "How long do refunds take?")
    body = r.json()
    assert r.status_code == 200, body
    assert body["citations"][0]["filename"] == "policy.pdf" and body["citations"][0]["page"] == 1
    assert body["usage"]["source"] == "provider-reported" and [s["name"] for s in body["spans"]][-1] == "model.generate"
    assert "Salary" not in provider.requests[-1].messages[-1].content
    assert SECRET_VALUE in seen_keys  # decrypted only for the adapter

    # bob sees his private document; alice cannot even delete or patch it.
    r_bob = _ask(client, sid, "salary bands for engineers", principal="bob")
    assert "Salary bands" in provider.requests[-1].messages[-1].content and r_bob.json()["citations"]
    hr_id = priv.json()["id"]
    assert client.delete(f"/api/v1/stacks/{sid}/knowledge/documents/{hr_id}", headers={"X-Iakare-Principal": "alice"}).status_code == 404
    patch = client.patch(
        f"/api/v1/stacks/{sid}/knowledge/documents/{hr_id}", json={"visibility": "everyone"}, headers={"X-Iakare-Principal": "alice"}
    )
    assert patch.status_code == 403
    patch = client.patch(
        f"/api/v1/stacks/{sid}/knowledge/documents/{hr_id}", json={"visibility": "everyone"}, headers={"X-Iakare-Principal": "bob"}
    )
    assert patch.status_code == 200 and patch.json()["visibility"] == "everyone"
    _ask(client, sid, "salary bands for engineers", principal="alice")
    assert "Salary bands" in provider.requests[-1].messages[-1].content

    # Delete removes vectors and text, and the index no longer counts its chunks.
    assert client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["knowledge"]["chunks"] == 3
    assert client.delete(f"/api/v1/stacks/{sid}/knowledge/documents/{hr_id}", headers={"X-Iakare-Principal": "bob"}).status_code == 204
    assert client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["knowledge"]["chunks"] == 2
    calls = len(provider.requests)
    _ask(client, sid, "salary bands for engineers", principal="bob")
    assert len(provider.requests) == calls or "Salary bands" not in provider.requests[-1].messages[-1].content

    # Runs keep metadata only.
    runs = client.get(f"/api/v1/stacks/{sid}/runs")
    assert runs.status_code == 200 and runs.json()["items"][0]["status"] == "succeeded"
    assert "refunds" not in runs.text.lower() and "salary" not in runs.text.lower()


def test_reindex_swaps_alias_and_fingerprint_guard(rt):
    client, _, _, drain = rt
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
    sid = _stack(client)
    _upload(client, sid, "policy.txt", b"Refunds are processed within 5 business days.")
    drain()
    assert client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["knowledge"]["activeVersion"] == 1

    # Change the embedding model in a new revision: serving refuses until reindexed.
    stack = client.get(f"/api/v1/stacks/{sid}")
    spec = stack.json()["draft"]
    next(n for n in spec["nodes"] if n["id"] == "embed")["config"]["modelId"] = "fake-embed-2"
    put = client.put(f"/api/v1/stacks/{sid}/draft", json={"document": spec}, headers={"If-Match": stack.headers["ETag"]})
    assert put.status_code == 200, put.text
    client.post(f"/api/v1/stacks/{sid}/revisions", json={})
    r = _ask(client, sid, "refunds")
    assert r.status_code == 422 and "reindex" in r.json()["detail"]

    job = client.post(f"/api/v1/stacks/{sid}/knowledge/reindex")
    assert job.status_code == 202
    assert client.post(f"/api/v1/stacks/{sid}/knowledge/reindex").json()["jobId"] == job.json()["jobId"]  # no duplicate
    drain()
    kb = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["knowledge"]
    assert kb["activeVersion"] == 2 and kb["fingerprint"].endswith("fake-embed-2:native") and kb["chunks"] == 1
    r = _ask(client, sid, "How long do refunds take?")
    assert r.status_code == 200 and r.json()["citations"]


def test_model_discovery_goes_through_provider(rt):
    client, *_ = rt
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
    r = client.post("/api/v1/connections/models", json={"provider": "gemini", "credentialRef": KEY_REF, "purpose": "embed"})
    assert r.status_code == 200 and [m["id"] for m in r.json()["items"]] == ["fake-embed"]


def test_upload_size_limit_and_principal_validation(rt):
    client, *_ = rt
    sid = _stack(client)
    assert _upload(client, sid, "a.txt", b"hello", principal="bad principal!").status_code == 422
    big = client.post(f"/api/v1/stacks/{sid}/knowledge/documents", params={"filename": "big.txt"}, content=b"a" * 21_000_000)
    assert big.status_code == 413


class FlakyProvider(FakeProvider):
    def __init__(self, failures: int) -> None:
        super().__init__()
        self.failures = failures

    async def embed(self, model: str, texts: list[str], *, dimensions: int | None, timeout_s: float) -> list[list[float]]:
        if self.failures > 0:
            self.failures -= 1
            from iakare_core.plugins.contracts import ErrorCode
            from iakare_runtime.errors import RuntimeFailure

            raise RuntimeFailure(ErrorCode.rate_limited, "fake: 429")
        return await super().embed(model, texts, dimensions=dimensions, timeout_s=timeout_s)


def _due_now(client: TestClient) -> None:
    from sqlalchemy import update

    from iakare_api.models import Job

    with client.app.state.db.tenant("local") as s:  # type: ignore[attr-defined]
        s.execute(update(Job).values(run_after=Job.created_at))
        s.commit()


@pytest.mark.parametrize(("failures", "final"), [(2, "indexed"), (5, "failed")])
def test_ingestion_retries_retryable_errors_then_gives_up(rt, failures, final):
    client, _, _, drain = rt
    flaky = FlakyProvider(failures)
    client.app.state.runtime.provider_factory = lambda kind, config, refs, secrets: flaky  # type: ignore[attr-defined]
    sid = _stack(client)
    doc = _upload(client, sid, "policy.txt", b"Refunds are processed within 5 business days.").json()
    for _ in range(4):
        drain()
        _due_now(client)
    items = client.get(f"/api/v1/stacks/{sid}/knowledge").json()["items"]
    assert items[0]["id"] == doc["id"] and items[0]["status"] == final
    if final == "failed":
        assert "rate_limited" in items[0]["error"]


def test_unparseable_document_fails_without_retry(rt):
    client, _, _, drain = rt
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
    sid = _stack(client)
    _upload(client, sid, "scan.pdf", make_pdf(["", ""]))
    assert drain() == 1
    item = client.get(f"/api/v1/stacks/{sid}/knowledge").json()["items"][0]
    assert item["status"] == "failed" and "OCR" in item["error"]


def test_mostly_image_pdf_is_indexed_with_a_warning(rt):
    client, _, _, drain = rt
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
    sid = _stack(client)
    _upload(client, sid, "brochure.pdf", make_pdf(["Offboarding guide", "", "", ""]))  # a title, then image-only pages
    body = " ".join(f"Refunds are processed within {i} business days for every order." for i in range(40))
    _upload(client, sid, "policy.pdf", make_pdf([body]))
    assert drain() == 2
    items = {d["filename"]: d for d in client.get(f"/api/v1/stacks/{sid}/knowledge").json()["items"]}
    brochure = items["brochure.pdf"]
    assert brochure["status"] == "indexed" and brochure["pages"] == 4 and brochure["chunks"] == 1
    assert "17 characters from 4 pages" in brochure["warning"] and "3 of 4 pages have no text" in brochure["warning"]
    assert items["policy.pdf"]["warning"] is None


def test_failed_document_can_be_retried_after_storing_the_key(rt):
    client, _, _, drain = rt
    sid = _stack(client)
    doc = _upload(client, sid, "policy.txt", b"Refunds are processed within 5 business days.").json()
    drain()
    item = client.get(f"/api/v1/stacks/{sid}/knowledge").json()["items"][0]
    assert item["status"] == "failed" and "not set" in item["error"]
    retry_url = f"/api/v1/stacks/{sid}/knowledge/documents/{doc['id']}/retry"
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
    assert client.post(retry_url).status_code == 202
    drain()
    assert client.get(f"/api/v1/stacks/{sid}/knowledge").json()["items"][0]["status"] == "indexed"
    assert client.post(retry_url).status_code == 409
    # Re-uploading the same bytes of a failed document requeues it as well.
    client.delete("/api/v1/secrets", params={"ref": KEY_REF})
    data = b"Shipping is free above 50 euros."
    _upload(client, sid, "ship.txt", data)
    drain()
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
    again = _upload(client, sid, "ship.txt", data)
    assert again.status_code == 200 and again.json()["status"] == "queued"
    drain()
    statuses = {d["filename"]: d["status"] for d in client.get(f"/api/v1/stacks/{sid}/knowledge").json()["items"]}
    assert statuses == {"policy.txt": "indexed", "ship.txt": "indexed"}


def test_empty_model_ids_run_with_announced_defaults(rt):
    client, *_ = rt
    doc = stack_document()
    for n in doc["nodes"]:
        if n["id"] in ("model", "embed"):
            n["config"]["modelId"] = None
    project = client.post("/api/v1/projects", json={"name": "d"}).json()
    sid = client.post("/api/v1/stacks", json={"projectId": project["id"], "document": doc}).json()["id"]
    client.post(f"/api/v1/stacks/{sid}/revisions", json={})
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
    status = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()
    assert status["serving"]["runnable"] is True
    defaults = {d["node"]: d["value"] for d in status["defaults"]}
    assert set(defaults) == {"model", "embed"}
    r = _ask(client, sid, "hi")
    assert r.status_code == 200, r.text
    assert r.json()["model"] == defaults["model"]  # no documents yet: answered without evidence, model recorded
    assert any(run["model"] == defaults["model"] for run in client.get(f"/api/v1/stacks/{sid}/runs").json()["items"])


def _events(text: str) -> list[tuple[str, dict[str, Any]]]:
    out = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        out.append((lines["event"], json.loads(lines["data"])))
    return out


@pytest.mark.parametrize("streaming", [True, False])
def test_invoke_stream_sends_deltas_then_the_full_result(rt, streaming):
    client, *_rest, process = rt
    if streaming:
        client.app.state.runtime.provider_factory = lambda kind, config, refs, secrets: StreamingFake()  # type: ignore[attr-defined]
    sid = _stack(client)
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
    assert _upload(client, sid, "policy.txt", b"Hotel nights are capped at 180 EUR per night.").status_code == 201
    process()
    r = client.post(f"/runtime/v1/apps/{sid}/invoke/stream", json={"question": "hotel cap?"}, headers={"X-Iakare-Principal": "alice"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = _events(r.text)
    deltas = [d["text"] for kind, d in events if kind == "delta"]
    kind, done = events[-1]
    assert kind == "done" and "".join(deltas) == done["answer"] == "Per the documents: see [1]."
    assert len(deltas) == (5 if streaming else 1)
    assert done["citations"][0]["filename"] == "policy.txt"
    span = next(s for s in done["spans"] if s["name"] == "model.generate")
    assert span["attributes"]["streamed"] is streaming
    runs = client.get(f"/api/v1/stacks/{sid}/runs").json()["items"]
    assert runs[0]["id"] == done["runId"] and runs[0]["status"] == "succeeded"


def test_invoke_stream_errors(rt):
    client, *_ = rt
    assert client.post("/runtime/v1/apps/nope/invoke/stream", json={"question": "x"}).status_code == 404
    project = client.post("/api/v1/projects", json={"name": "s"}).json()
    sid = client.post("/api/v1/stacks", json={"projectId": project["id"], "document": stack_document()}).json()["id"]
    assert client.post(f"/runtime/v1/apps/{sid}/invoke/stream", json={"question": "x"}).status_code == 409  # no revision
    client.post(f"/api/v1/stacks/{sid}/revisions", json={})
    r = client.post(f"/runtime/v1/apps/{sid}/invoke/stream", json={"question": "x"})  # key missing: error event
    kind, problem = _events(r.text)[-1]
    assert kind == "error" and problem["status"] in (424, 503) and SECRET_VALUE not in r.text


def test_label_based_retrieval_metrics_through_an_evaluation(rt):
    """ADR-0029: relevance labels and an expected answer in the dataset; the report carries recall@k, MRR, nDCG@k and
    exact match per turn (counts and ranks only) and in the summary, and a policy can gate on them."""
    client, _, _, drain = rt
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
    sid = _stack(client)
    _upload(client, sid, "policy.pdf", make_pdf(["Refunds are processed within 5 business days."]))
    _upload(client, sid, "shipping.txt", b"Shipping is free for orders over 50 euros.")
    assert drain() == 2
    cases = [
        {"id": "refunds", "turns": [{"user": "How long do refunds take?", "expect": {"relevantDocuments": ["Policy.pdf"]}}]},
        {
            "id": "nothing",
            "turns": [{"user": "Refund timing?", "expect": {"relevantDocuments": ["missing.pdf"], "expectedAnswer": "5 days"}}],
        },
    ]
    text = "\n".join(json.dumps(c) for c in cases)
    ds = client.post(f"/api/v1/stacks/{sid}/eval/datasets", params={"name": "labels"}, content=text.encode())
    assert ds.status_code == 201, ds.text
    body = {"datasetId": ds.json()["id"], "targets": [{}], "policies": [{"metric": "recallAtK", "op": ">=", "value": 0.5, "minCases": 2}]}
    started = client.post(f"/api/v1/stacks/{sid}/eval/runs", json=body)
    assert started.status_code == 202, started.text
    drain()
    run = client.get(f"/api/v1/stacks/{sid}/eval/runs/{started.json()['id']}").json()
    assert run["status"] == "succeeded", run
    turns = {r["caseId"]: r["turns"][0] for r in run["report"]["results"]}
    hit, miss = turns["refunds"]["retrieval"], turns["nothing"]["retrieval"]
    assert hit["status"] == "evaluated" and hit["firstRank"] == 1 and hit["recallAtK"] == 1.0
    assert miss["recallAtK"] == 0.0 and miss["mrr"] == 0.0 and turns["nothing"]["exactMatch"] is False
    assert "policy.pdf" not in json.dumps(run["report"]["results"]).lower()  # no file names in stored results
    summary = next(iter(run["report"]["targets"].values()))
    assert summary["recallAtK"] == {"value": 0.5, "measured": 2} and summary["exactMatch"] == {"value": 0.0, "measured": 1}
    assert run["report"]["gate"]["status"] == "pass"


class _PoolWatch(FakeProvider):
    """TEST-ONLY: records how many database connections the API holds while a model or embedding call is in flight."""

    def __init__(self, pool: Any) -> None:
        super().__init__()
        self.pool = pool
        self.held: list[int] = []

    async def generate(self, request: Any) -> Any:
        self.held.append(self.pool.checkedout())
        return await super().generate(request)

    async def embed(self, model: str, texts: list[str], *, dimensions: int | None, timeout_s: float) -> list[list[float]]:
        self.held.append(self.pool.checkedout())
        return await super().embed(model, texts, dimensions=dimensions, timeout_s=timeout_s)


def test_no_database_connection_is_held_during_a_model_call(rt):
    """A run used to keep the request's connection for its whole length, model calls included: with the pool's 15
    connections, the 16th simultaneous conversation waited 30 s and failed. Network calls now hold none."""
    client, _, _, drain = rt
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
    sid = _stack(client, memory=True)
    assert _upload(client, sid, "policy.txt", b"Refunds are processed within 5 business days.").status_code == 201
    drain()
    watch = _PoolWatch(client.app.state.db.engine.pool)  # type: ignore[attr-defined]
    client.app.state.runtime.provider_factory = lambda kind, config, refs, secrets: watch  # type: ignore[attr-defined]
    for _ in range(2):  # the second turn reads the conversation's memory
        r = client.post(
            f"/runtime/v1/apps/{sid}/invoke",
            json={"question": "How long do refunds take?", "sessionId": "conversation-0001"},
            headers={"X-Iakare-Principal": "alice"},
        )
        assert r.status_code == 200, r.text
    assert watch.held and set(watch.held) == {0}, watch.held
