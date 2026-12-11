"""A pipeline whose parser is a service (ADR-0033): upload a CSV, the worker sends it to the example IMDb parser
service (run in process through an ASGI transport), and the answer cites its sections. TEST-ONLY fakes for the model
and an in-memory Qdrant, as in test_runtime_api.py."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from qdrant_client import AsyncQdrantClient

from iakare_api.config import Settings
from iakare_api.main import create_app
from iakare_api.runtime.worker import Worker
from iakare_imdb_parser.app import create_app as parser_app
from iakare_imdb_parser.report import report
from iakare_runtime.ingest.chunk import chunk_pages
from iakare_runtime.ingest.parse import Page, normalize
from iakare_runtime.ingest.remote import HttpParser, parser_settings
from iakare_runtime.vector import QdrantIndex
from tests.examples.test_imdb_parser import FILMS, _csv
from tests.integration.loopback import LOOPBACK
from tests.runtime.fakes import FakeProvider, runnable_stack
from tests.runtime.pdfgen import make_pdf

KEY_REF = "secret://app/gemini-api-key"


def _design(chunker: str | None = None, chunk_config: dict[str, Any] | None = None) -> dict[str, Any]:
    spec = runnable_stack()
    for node in spec.nodes:
        if node.componentRef.startswith("parser."):
            node.componentRef = "parser.http@0.1.0"
            node.config = {"baseUrl": "http://parser.example", "mimeTypes": ["text/csv"]}
        if node.componentRef.startswith("source.upload"):
            node.config["allowedMimeTypes"] = ["text/csv", "application/pdf"]
        if chunker and node.componentRef.startswith("chunker."):
            node.componentRef, node.config = chunker, dict(chunk_config or {})
    return spec.model_dump(mode="json", exclude_none=True)


@pytest.fixture
def rt(db_url):
    app = create_app(Settings(database_url=db_url, secrets_master_key=Fernet.generate_key().decode(), worker_enabled=False))
    provider = FakeProvider()
    app.state.runtime.provider_factory = lambda kind, config, refs, secrets: provider
    app.state.runtime.index_factory = lambda: QdrantIndex("", client=AsyncQdrantClient(location=":memory:"))
    service = parser_app()
    calls: list[dict[str, Any]] = []

    def parsers(config: dict[str, Any], refs: dict[str, str], secrets: Any) -> HttpParser:
        calls.append(config)
        return HttpParser(
            str(config["baseUrl"]),
            resolver=lambda host, port: ["93.184.216.34"],
            allowed_ports=frozenset({80}),
            transport=httpx.ASGITransport(app=service),
            **parser_settings(config),
        )

    app.state.runtime.parser_factory = parsers
    client = TestClient(app, client=LOOPBACK)
    worker = Worker(app.state.db, app.state.runtime, app.state.registry)
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": "gm-test-value"})
    yield client, provider, calls, lambda: asyncio.run(worker.run_until_idle())
    app.state.db.engine.dispose()


def _stack(client: TestClient, document: dict[str, Any], name: str = "imdb") -> str:
    project = client.post("/api/v1/projects", json={"name": name}).json()
    created = client.post("/api/v1/stacks", json={"projectId": project["id"], "name": "imdb", "document": document})
    assert created.status_code == 201, created.text
    sid = str(created.json()["id"])
    assert client.post(f"/api/v1/stacks/{sid}/revisions", json={"message": "v1"}).status_code in (200, 201)
    return sid


def _upload(client: TestClient, sid: str, name: str, data: bytes) -> Any:
    return client.post(f"/api/v1/stacks/{sid}/knowledge/documents", params={"filename": name}, content=data)


def test_a_csv_goes_through_the_parser_service_and_answers_cite_its_sections(rt):
    client, provider, calls, drain = rt
    sid = _stack(client, _design())

    # The upload source allows PDFs, but this pipeline's parser does not read them: refused at upload, not in the worker.
    assert _upload(client, sid, "policy.pdf", make_pdf(["Refunds take 5 days."])).status_code == 415
    up = _upload(client, sid, "imdb-movies-2011.csv", _csv(FILMS))
    assert up.status_code == 201 and up.json()["mime"] == "text/csv"
    drain()

    doc = client.get(f"/api/v1/stacks/{sid}/knowledge").json()["items"][0]
    assert doc["status"] == "indexed", doc
    assert doc["parser"] == "http:imdb-year@1" and doc["pages"] == 6 and doc["chunks"] >= 6
    assert calls and calls[0]["mimeTypes"] == ["text/csv"]

    r = client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": "Which 2011 film had the most votes?"})
    assert r.status_code == 200, r.text
    citations = r.json()["citations"]
    assert citations and all(c["filename"] == "imdb-movies-2011.csv" and 1 <= c["page"] <= 6 for c in citations)
    # The model saw the service's text, with the year in every section.
    sent = " ".join(m.content for m in provider.requests[-1].messages)
    assert "IMDb ratings of 2011" in sent


def test_a_service_rejection_fails_the_document_with_its_reason(rt):
    client, _, _, drain = rt
    sid = _stack(client, _design())
    two_years = _csv([FILMS[0], {**FILMS[1], "release_date": "2012-01-01"}])
    assert _upload(client, sid, "mixed.csv", two_years).status_code == 201
    drain()
    doc = client.get(f"/api/v1/stacks/{sid}/knowledge").json()["items"][0]
    assert doc["status"] == "failed" and "HTTP 422" in doc["error"] and "one release year" in doc["error"]


def test_planned_chunkers_are_listed_but_never_run(rt):
    client, *_ = rt
    sid = _stack(client, _design(chunker="chunker.semantic@0.1.0"))
    status = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()
    assert status["ingestion"]["runnable"] is False
    assert any("no runtime adapter" in r["reason"] for r in status["ingestion"]["reasons"])
    assert _upload(client, sid, "imdb-movies-2011.csv", _csv(FILMS)).status_code == 409


def test_each_recursive_chunker_version_keeps_its_own_behaviour(rt):
    # chunker.recursive@0.1.0 chunks as it always did (a heading can be a chunk of its own); @0.2.0 keeps a Markdown
    # heading with the text after it (ADR-0033 amendment). Saved designs on 0.1.0 do not change when re-ingested.
    client, _, _, drain = rt
    pages = [Page(s.number, normalize(s.text)) for s in report(_csv(FILMS))]
    expected = {}
    for version, keep in (("0.1.0", False), ("0.2.0", True)):
        chunks = chunk_pages(pages, chunk_size=128, overlap=0, namespace="x", keep_headings=keep)
        alone = [c for c in chunks if all(line.startswith("#") for line in c.text.splitlines() if line.strip())]
        expected[version] = (len(chunks), len(alone))
    assert expected["0.1.0"][1] > 0 and expected["0.2.0"][1] == 0 and expected["0.2.0"][0] < expected["0.1.0"][0]

    for version, (count, _) in expected.items():
        sid = _stack(client, _design(f"chunker.recursive@{version}", {"chunkSize": 128, "overlap": 0}), f"imdb {version}")
        assert _upload(client, sid, "imdb-movies-2011.csv", _csv(FILMS)).status_code == 201
        drain()
        doc = client.get(f"/api/v1/stacks/{sid}/knowledge").json()["items"][0]
        assert doc["status"] == "indexed" and doc["chunks"] == count, (version, doc)


def test_ingestion_holds_no_write_lock_while_it_calls_the_network(rt, db_url):
    """Regression: the worker embedded and wrote vectors with chunk rows already flushed, so on SQLite an upload
    arriving meanwhile waited for the lock and failed with 'database is locked' (seen live with 40 uploads, when a
    vector-store call took 33 s)."""
    if not db_url.startswith("sqlite"):
        pytest.skip("SQLite locking")
    import sqlite3

    client, provider, _, drain = rt
    path = db_url.removeprefix("sqlite:///")
    writable: dict[str, bool] = {}

    def probe(step: str) -> None:
        other = sqlite3.connect(path, timeout=0.2)
        try:
            other.execute("BEGIN IMMEDIATE")  # fails at once if the worker's transaction holds the write lock
            other.rollback()
            writable[step] = True
        except sqlite3.OperationalError:
            writable[step] = False
        finally:
            other.close()

    def wrap(obj: Any, name: str) -> None:
        real = getattr(obj, name)

        async def call(*args: Any, **kw: Any) -> Any:
            probe(name)
            return await real(*args, **kw)

        setattr(obj, name, call)

    wrap(provider, "embed")
    index = client.app.state.runtime.index  # type: ignore[attr-defined]
    for name in ("ensure_collection", "upsert", "publish"):
        wrap(index, name)
    sid = _stack(client, _design())
    assert _upload(client, sid, "imdb-movies-2011.csv", _csv(FILMS)).status_code == 201
    drain()
    assert writable == {"embed": True, "ensure_collection": True, "upsert": True, "publish": True}
    assert client.get(f"/api/v1/stacks/{sid}/knowledge").json()["items"][0]["status"] == "indexed"


def _revise(client: TestClient, sid: str, change: Any) -> None:
    """Save a new revision with `change(spec)` applied to the draft."""
    stack = client.get(f"/api/v1/stacks/{sid}")
    spec = stack.json()["draft"]
    change(spec)
    put = client.put(f"/api/v1/stacks/{sid}/draft", json={"document": spec}, headers={"If-Match": stack.headers["ETag"]})
    assert put.status_code == 200, put.text
    assert client.post(f"/api/v1/stacks/{sid}/revisions", json={"message": "changed"}).status_code in (200, 201)


def _set_node(spec: dict[str, Any], prefix: str, **fields: Any) -> None:
    node = next(n for n in spec["nodes"] if n["componentRef"].startswith(prefix))
    node.update(fields)


def test_reindex_rechunks_from_the_stored_originals(rt):
    # M2-F2: a new revision with another chunker version (or size) applies to documents already indexed, through a
    # reindex that parses and chunks the stored originals again; before, it only re-embedded the stored chunks.
    client, _, calls, drain = rt
    sid = _stack(client, _design("chunker.recursive@0.1.0", {"chunkSize": 128, "overlap": 0}))
    assert _upload(client, sid, "imdb-movies-2011.csv", _csv(FILMS)).status_code == 201
    drain()
    pages = [Page(s.number, normalize(s.text)) for s in report(_csv(FILMS))]
    before = len(chunk_pages(pages, chunk_size=128, overlap=0, namespace="x"))
    after = len(chunk_pages(pages, chunk_size=128, overlap=0, namespace="x", keep_headings=True))
    assert after < before
    status = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["knowledge"]
    assert status["chunks"] == before and status["staleDocuments"] == 0 and status["reindexing"] is False

    _revise(client, sid, lambda s: _set_node(s, "chunker.", componentRef="chunker.recursive@0.2.0"))
    assert client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["knowledge"]["staleDocuments"] == 1
    parsed_before = len(calls)
    job = client.post(f"/api/v1/stacks/{sid}/knowledge/reindex")
    assert job.status_code == 202
    # Documents must not change under a reindex.
    assert _upload(client, sid, "imdb-movies-2012.csv", _csv(FILMS)).status_code == 409
    doc_id = client.get(f"/api/v1/stacks/{sid}/knowledge").json()["items"][0]["id"]
    assert client.delete(f"/api/v1/stacks/{sid}/knowledge/documents/{doc_id}").status_code == 409
    drain()

    status = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["knowledge"]
    assert status["activeVersion"] == 2 and status["chunks"] == after and status["staleDocuments"] == 0
    doc = client.get(f"/api/v1/stacks/{sid}/knowledge").json()["items"][0]
    assert doc["chunks"] == after and doc["parser"] == "http:imdb-year@1"
    assert len(calls) == parsed_before + 1  # the original went through the parser service again
    r = client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": "Which 2011 film had the most votes?"})
    assert r.status_code == 200 and r.json()["citations"]


def test_a_failed_reindex_leaves_the_published_index_as_it_was(rt):
    client, _, _, drain = rt
    sid = _stack(client, _design())
    assert _upload(client, sid, "imdb-movies-2011.csv", _csv(FILMS)).status_code == 201
    drain()
    before = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["knowledge"]

    # The new revision's parser no longer reads CSV: parsing the stored original fails during the reindex.
    _revise(client, sid, lambda s: _set_node(s, "parser.", config={"baseUrl": "http://parser.example", "mimeTypes": ["text/plain"]}))
    assert client.post(f"/api/v1/stacks/{sid}/knowledge/reindex").status_code == 202
    drain()

    after = client.get(f"/api/v1/stacks/{sid}/runtime/status").json()["knowledge"]
    assert after["activeVersion"] == before["activeVersion"] and after["chunks"] == before["chunks"]
    assert after["reindexing"] is False and after["staleDocuments"] == 1
    assert client.get(f"/api/v1/stacks/{sid}/knowledge").json()["items"][0]["chunks"] == before["chunks"]
    r = client.post(f"/runtime/v1/apps/{sid}/invoke", json={"question": "Which 2011 film had the most votes?"})
    assert r.status_code == 200 and r.json()["citations"]


def test_reindex_waits_for_documents_being_ingested(rt):
    client, _, _, drain = rt
    sid = _stack(client, _design())
    assert _upload(client, sid, "imdb-movies-2011.csv", _csv(FILMS)).status_code == 201
    drain()
    assert _upload(client, sid, "imdb-movies-2012.csv", _csv([{**f, "release_date": "2012-05-01"} for f in FILMS])).status_code == 201
    r = client.post(f"/api/v1/stacks/{sid}/knowledge/reindex")
    assert r.status_code == 409 and "being ingested" in r.json()["title"]
    drain()
    assert client.post(f"/api/v1/stacks/{sid}/knowledge/reindex").status_code == 202
