"""Wizard files through the API (ADR-0031): a local profile, the rule-based chunking suggestion, and the suggestion
applied as a checked template adjustment. Nothing is stored and no model is called."""

from __future__ import annotations

from sqlalchemy import func, select

from iakare_api.models import AuditEvent
from iakare_runtime.ingest.profile import MAX_FILE_BYTES
from tests.runtime.test_file_profile import FAQ


def test_profile_suggest_and_apply_as_an_adjustment(client):
    db = client.app.state.db
    with db.session_factory() as s:
        before = s.scalar(select(func.count()).select_from(AuditEvent))
    r = client.post("/api/v1/wizard/files", params={"filename": "faq.md"}, content=FAQ.encode())
    assert r.status_code == 200, r.text
    profile = r.json()
    assert profile["kind"] == "markdown" and profile["units"]["count"] == 6 and profile["extract"].startswith("## How do I book")

    s = client.post("/api/v1/wizard/chunking", json={"files": [profile]})
    assert s.status_code == 422  # the profile is not echoed back whole: only its shape is accepted
    shape = {k: profile[k] for k in ("kind", "units", "headings", "headingsMethod", "tables")}
    s = client.post("/api/v1/wizard/chunking", json={"files": [shape]})
    assert s.status_code == 200, s.text
    sug = s.json()
    assert (sug["chunkSize"], sug["overlap"], sug["measured"]) == (256, 32, False)

    settings = [{"node": "chunk", "key": k, "value": sug[k], "why": sug["reasons"][k]} for k in ("chunkSize", "overlap")]
    body = {
        "useCase": "docs_qa",
        "adjustments": {t: {"settings": settings} for t in ("lean", "balanced", "robust")},
        "adjustedBy": "document profile (rules)",
    }
    rec = client.post("/api/v1/wizard/recommendations", json=body).json()
    for c in rec["candidates"]:
        chunk = next(n for n in c["stack"]["nodes"] if n["id"] == "chunk")
        assert (chunk["config"]["chunkSize"], chunk["config"]["overlap"]) == (256, 32)
        assert c["adjustments"]["by"] == "document profile (rules)"
        assert [(a["key"], a["before"], a["after"]) for a in c["adjustments"]["applied"]] == [("chunkSize", 512, 256), ("overlap", 64, 32)]
    with db.session_factory() as s:
        assert s.scalar(select(func.count()).select_from(AuditEvent)) == before  # nothing stored


def test_refusals(client):
    r = client.post("/api/v1/wizard/files", params={"filename": "macro.docm"}, content=b"PK\x03\x04")
    assert r.status_code == 415 and "only PDF" in r.json()["detail"]
    r = client.post("/api/v1/wizard/files", params={"filename": "fake.pdf"}, content=b"hello")
    assert r.status_code == 422 and "does not match" in r.json()["detail"]
    r = client.post("/api/v1/wizard/files", params={"filename": "big.txt"}, content=b"a" * (MAX_FILE_BYTES + 1))
    assert r.status_code == 413
    assert client.post("/api/v1/wizard/files", content=b"x").status_code == 422  # filename is required
    shape = {"kind": "text", "units": {"unit": "paragraph", "count": 0, "medianTokens": 0, "p90Tokens": 0, "maxTokens": 0}}
    r = client.post("/api/v1/wizard/chunking", json={"files": [shape | {"headings": 0, "headingsMethod": "none", "tables": 0}]})
    assert r.status_code == 422 and "no text units" in r.json()["detail"]
