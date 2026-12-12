from __future__ import annotations

import copy
from pathlib import Path

from iakare_core.ir.canonical import semantic_hash
from iakare_core.ir.models import StackSpec
from iakare_core.ir.yaml_io import load_document
from iakare_core.registry.loader import REGISTERED_ADAPTERS

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = (ROOT / "examples/stack.yaml").read_text(encoding="utf-8")
LEGACY = (ROOT / "examples/stack-v1-legacy.yaml").read_text(encoding="utf-8")


def import_example(client, project, content=EXAMPLE):
    r = client.post("/api/v1/stacks/import", json={"projectId": project["id"], "content": content})
    assert r.status_code == 201, r.text
    return r.json()


def test_health(client):
    assert client.get("/health/live").json() == {"status": "ok"}
    r = client.get("/health/ready")
    assert r.status_code == 200
    assert r.json()["checks"] == {"database": "ok", "registry": "ok"}


def test_registry_endpoints(client):
    info = client.get("/api/v1/registry").json()
    assert info["statusCounts"]["implemented"] == 1  # model.gemini, verified live
    comps = client.get("/api/v1/registry/components").json()
    executable = {f"{c['id']}@{c['version']}" for c in comps if c["executable"]}
    assert executable == set(REGISTERED_ADAPTERS)  # only components with a runtime adapter (M2)
    assert {c["id"] for c in comps if c["status"] == "implemented"} == {"model.gemini"}
    assert all(c["status"] == "experimental" for c in comps if c["executable"] and c["id"] != "model.gemini")
    one = client.get("/api/v1/registry/components/model.gemini/0.1.0")
    assert one.status_code == 200 and one.json()["category"] == "model"
    assert client.get("/api/v1/registry/components/model.gemini/9.0.0").status_code == 404
    tpls = client.get("/api/v1/registry/templates").json()
    assert {t["id"] for t in tpls} == {"template.enterprise-rag", "template.agent-toolkit"}
    inst = client.post("/api/v1/registry/templates/template.enterprise-rag/0.1.0/instantiate", json={"instanceId": "rag"})
    assert inst.status_code == 200 and inst.json()["templateRef"] == "template.enterprise-rag@0.1.0"


def test_problem_details_have_correlation_id(client):
    r = client.get("/api/v1/stacks/does-not-exist", headers={"X-Request-ID": "abc-123"})
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.json()["correlationId"] == "abc-123"
    assert r.headers["X-Request-ID"] == "abc-123"


def test_create_empty_stack_and_etag(client, project):
    r = client.post("/api/v1/stacks", json={"projectId": project["id"], "name": "blank"})
    assert r.status_code == 201
    body = r.json()
    assert body["draft"]["metadata"]["name"] == "blank"
    assert r.headers["ETag"] == '"1"'
    assert client.get(f"/api/v1/projects/{project['id']}/stacks").json()[0]["id"] == body["id"]


def test_draft_optimistic_concurrency(client, project):
    stack = import_example(client, project)["stack"]
    url = f"/api/v1/stacks/{stack['id']}/draft"
    doc = copy.deepcopy(stack["draft"])
    doc["layout"] = {"agent": {"x": 10, "y": 20}}
    assert client.put(url, json={"document": doc}).status_code == 428
    ok = client.put(url, json={"document": doc}, headers={"If-Match": '"1"'})
    assert ok.status_code == 200 and ok.json()["draftVersion"] == 2
    assert ok.json()["semanticHash"] == stack["semanticHash"]  # layout-only edit
    stale = client.put(url, json={"document": doc}, headers={"If-Match": '"1"'})
    assert stale.status_code == 412
    assert stale.json()["currentDraftVersion"] == 2


def test_inline_secret_rejected_and_not_persisted(client, project):
    stack = import_example(client, project)["stack"]
    doc = copy.deepcopy(stack["draft"])
    secret = "sk-proj-abcdefghijklmnopqrstuvwxyz012345"
    next(n for n in doc["nodes"] if n["id"] == "model")["config"]["apiKey"] = secret
    r = client.put(f"/api/v1/stacks/{stack['id']}/draft", json={"document": doc}, headers={"If-Match": '"1"'})
    assert r.status_code == 422
    assert secret not in r.text
    assert "nodes.model.config.apiKey" in r.json()["paths"]
    assert secret not in client.get(f"/api/v1/stacks/{stack['id']}").text


def test_import_rejects_secret_in_credential_ref_without_echo(client, project):
    secret = "AIzaSyA-this-looks-like-a-google-key-12345"
    content = EXAMPLE.replace("secret://demo/model", secret)
    r = client.post("/api/v1/stacks/import", json={"projectId": project["id"], "content": content})
    assert r.status_code == 422
    assert secret not in r.text


def test_revisions_immutable_and_idempotent(client, project):
    stack = import_example(client, project)["stack"]
    sid = stack["id"]
    r1 = client.post(f"/api/v1/stacks/{sid}/revisions", json={"message": "first"})
    assert r1.status_code == 201 and r1.json()["revision"] == 1
    again = client.post(f"/api/v1/stacks/{sid}/revisions", json={})
    assert again.status_code == 200 and again.json()["created"] is False and again.json()["revision"] == 1
    doc = client.get(f"/api/v1/stacks/{sid}").json()["draft"]
    next(n for n in doc["nodes"] if n["id"] == "retrieve")["config"]["topK"] = 9
    etag = client.get(f"/api/v1/stacks/{sid}").headers["ETag"]
    assert client.put(f"/api/v1/stacks/{sid}/draft", json={"document": doc}, headers={"If-Match": etag}).status_code == 200
    r2 = client.post(f"/api/v1/stacks/{sid}/revisions", json={})
    assert r2.status_code == 201 and r2.json()["revision"] == 2
    assert r2.json()["semanticHash"] != r1.json()["semanticHash"]
    rev1 = client.get(f"/api/v1/stacks/{sid}/revisions/1").json()
    assert next(n for n in rev1["content"]["nodes"] if n["id"] == "retrieve")["config"]["topK"] == 5
    assert rev1["content"]["metadata"]["revision"] == 1
    assert [r["revision"] for r in client.get(f"/api/v1/stacks/{sid}/revisions").json()] == [2, 1]
    assert client.get(f"/api/v1/stacks/{sid}/revisions/7").status_code == 404


def test_diff_between_revisions_and_draft(client, project):
    sid = import_example(client, project)["stack"]["id"]
    assert client.get(f"/api/v1/stacks/{sid}/diff").status_code == 404  # nothing saved yet
    assert client.post(f"/api/v1/stacks/{sid}/revisions", json={"message": "first"}).status_code == 201

    same = client.get(f"/api/v1/stacks/{sid}/diff").json()
    assert same["identical"] is True and same["changes"] == []
    assert (same["fromRevision"], same["toRevision"]) == (1, None)

    doc = client.get(f"/api/v1/stacks/{sid}").json()["draft"]
    next(n for n in doc["nodes"] if n["id"] == "retrieve")["config"]["topK"] = 9
    doc["layout"] = {"retrieve": {"x": 1234, "y": 5}}
    etag = client.get(f"/api/v1/stacks/{sid}").headers["ETag"]
    assert client.put(f"/api/v1/stacks/{sid}/draft", json={"document": doc}, headers={"If-Match": etag}).status_code == 200

    draft = client.get(f"/api/v1/stacks/{sid}/diff", params={"from": 1, "to": "draft"}).json()
    assert draft["identical"] is False and draft["layoutChanged"] is True
    assert draft["changes"] == [
        {
            "kind": "node",
            "op": "changed",
            "id": "retrieve",
            "path": [],
            "summary": next(n for n in doc["nodes"] if n["id"] == "retrieve")["componentRef"],
            "fields": [{"field": "config.topK", "op": "changed", "before": 5, "after": 9}],
        }
    ]
    assert client.post(f"/api/v1/stacks/{sid}/revisions", json={}).status_code == 201
    between = client.get(f"/api/v1/stacks/{sid}/diff", params={"from": 1, "to": 2}).json()
    assert between["changes"] == draft["changes"] and between["toRevision"] == 2
    assert between["afterHash"] == client.get(f"/api/v1/stacks/{sid}/revisions/2").json()["semanticHash"]
    backwards = client.get(f"/api/v1/stacks/{sid}/diff", params={"from": 2, "to": 1}).json()
    assert backwards["changes"][0]["fields"][0]["before"] == 9

    assert client.get(f"/api/v1/stacks/{sid}/diff", params={"from": 7}).status_code == 404
    assert client.get(f"/api/v1/stacks/{sid}/diff", params={"to": "latest"}).status_code == 422


def test_export_import_roundtrip_yaml_and_json(client, project):
    stack = import_example(client, project)["stack"]
    for fmt in ("yaml", "json"):
        exp = client.get(f"/api/v1/stacks/{stack['id']}/export", params={"format": fmt})
        assert exp.status_code == 200
        assert "attachment" in exp.headers["content-disposition"]
        assert "secret://" in exp.text  # references only
        again = client.post("/api/v1/stacks/import", json={"projectId": project["id"], "content": exp.text, "format": fmt})
        assert again.status_code == 201
        assert again.json()["stack"]["semanticHash"] == stack["semanticHash"]
        a = StackSpec.model_validate(load_document(exp.text))
        b = StackSpec.model_validate(again.json()["stack"]["draft"])
        assert a.model_dump(exclude={"metadata"}) == b.model_dump(exclude={"metadata"})


def test_export_preserves_layout(client, project):
    stack = import_example(client, project)["stack"]
    doc = copy.deepcopy(stack["draft"])
    doc["layout"] = {"agent": {"x": 123.5, "y": -40.0, "collapsed": None}}
    client.put(f"/api/v1/stacks/{stack['id']}/draft", json={"document": doc}, headers={"If-Match": '"1"'})
    exp = client.get(f"/api/v1/stacks/{stack['id']}/export").text
    assert load_document(exp)["layout"]["agent"]["x"] == 123.5


def test_import_legacy_reports_migration(client, project):
    res = import_example(client, project, LEGACY)
    assert res["stack"]["draft"]["apiVersion"] == "iakare-forge/v2alpha1"
    assert any("e1" in n for n in res["migrationNotes"])
    assert res["validation"]["counts"]["blocker"] == 0


def test_import_rejects_unsafe_yaml(client, project):
    r = client.post("/api/v1/stacks/import", json={"projectId": project["id"], "content": "a: !!python/object/apply:os.system ['id']"})
    assert r.status_code == 422


def test_validation_inline_and_persisted(client, project):
    doc = load_document(EXAMPLE)
    inline = client.post("/api/v1/validations", json={"document": doc}).json()
    assert inline["id"] is None
    assert inline["report"]["semanticHash"] == semantic_hash(StackSpec.model_validate(doc))
    stack = import_example(client, project)["stack"]
    persisted = client.post("/api/v1/validations", json={"stackId": stack["id"]}).json()
    assert persisted["id"]
    fetched = client.get(f"/api/v1/validations/{persisted['id']}").json()
    assert fetched["report"]["status"] == persisted["report"]["status"] == "passed_with_warnings"
    assert client.post("/api/v1/validations", json={}).status_code == 422


def test_invalid_edge_detected_by_server(client, project):
    doc = load_document(EXAMPLE)
    next(e for e in doc["edges"] if e["id"] == "e17")["target"]["port"] = "toolkit"
    rep = client.post("/api/v1/validations", json={"document": doc}).json()["report"]
    assert rep["status"] == "blocked"
    assert any(d["ruleId"] == "edge.type_mismatch" for d in rep["diagnostics"])


def test_payload_too_large(client):
    r = client.post("/api/v1/validations", content=b"x" * 2_000_100, headers={"Content-Type": "application/json"})
    assert r.status_code == 413


def test_tenant_isolation(make_client):
    a = make_client("tenant-a")
    b = make_client("tenant-b")
    proj = a.post("/api/v1/projects", json={"name": "p"}).json()
    stack = a.post("/api/v1/stacks/import", json={"projectId": proj["id"], "content": EXAMPLE}).json()["stack"]
    assert b.get(f"/api/v1/stacks/{stack['id']}").status_code == 404
    assert b.get(f"/api/v1/projects/{proj['id']}/stacks").status_code == 404
    assert b.get(f"/api/v1/stacks/{stack['id']}/export").status_code == 404
    assert b.get(f"/api/v1/stacks/{stack['id']}/diff").status_code == 404
    assert b.post("/api/v1/validations", json={"stackId": stack["id"]}).status_code == 404
    assert b.get("/api/v1/projects").json() == []
    v = a.post("/api/v1/validations", json={"stackId": stack["id"]}).json()
    assert b.get(f"/api/v1/validations/{v['id']}").status_code == 404


def test_duplicate_project_name_conflict(client, project):
    assert client.post("/api/v1/projects", json={"name": "demo"}).status_code == 409


def test_security_headers(client):
    r = client.get("/api/v1/registry")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert "default-src 'none'" in r.headers["Content-Security-Policy"]


def test_wizard_recommendations(client):
    r = client.post("/api/v1/wizard/recommendations", json={"name": "demo", "useCase": "support_agent", "priority": "balanced"})
    assert r.status_code == 200
    body = r.json()
    assert body["planner"] == "deterministic-rules@1"
    assert "No LLM" in body["notice"]
    rec = next(c for c in body["candidates"] if c["recommended"])
    assert rec["id"] == "balanced"
    assert client.post("/api/v1/wizard/recommendations", json={"useCase": "nope"}).status_code == 422


def test_wizard_recommendations_apply_planner_adjustments(client):
    body = {
        "useCase": "docs_qa",
        "evaluation": True,
        "adjustments": {
            "robust": {
                "settings": [
                    {"node": "parser", "key": "maxPages", "value": 80, "why": "policy PDFs are 40-80 pages"},
                    {"node": "model", "key": "modelId", "value": "anything", "why": "not allowed"},
                ]
            }
        },
        "adjustedBy": "gemini-test",
    }
    r = client.post("/api/v1/wizard/recommendations", json=body)
    assert r.status_code == 200
    robust = next(c for c in r.json()["candidates"] if c["id"] == "robust")
    report = robust["adjustments"]
    assert report["by"] == "gemini-test"
    assert [(a["key"], a["before"], a["after"]) for a in report["applied"]] == [("maxPages", 500, 80)]
    assert [x["target"] for x in report["rejected"]] == ["model.modelId"]
    parser = next(n for n in robust["stack"]["nodes"] if n["id"] == "parser")
    assert parser["config"]["maxPages"] == 80
    # Unknown fields in an adjustment are refused by the closed contract.
    bad = body | {"adjustments": {"robust": {"settings": [], "run": "rm -rf"}}}
    assert client.post("/api/v1/wizard/recommendations", json=bad).status_code == 422


def test_an_inactive_project_is_hidden_and_nothing_is_deleted(client, project):
    """ADR-0036: inactive hides a project from the list and the review queue; its designs stay readable."""
    pid = project["id"]
    stack = client.post("/api/v1/stacks", json={"projectId": pid, "name": "kept"}).json()
    case = {"id": "c1", "turns": [{"user": "Hello?", "expect": {"answerContains": ["hi"]}}], "generatedBy": "script:test@1"}
    saved = client.post(f"/api/v1/stacks/{stack['id']}/eval/datasets", params={"name": "g", "format": "json"}, json=[case])
    assert saved.status_code in (200, 201), saved.text
    assert [i["projectId"] for i in client.get("/api/v1/review/queue").json()["items"]] == [pid]
    assert project["status"] == "active"

    off = client.patch(f"/api/v1/projects/{pid}", json={"status": "inactive"})
    assert off.status_code == 200 and off.json()["status"] == "inactive"
    assert pid not in [p["id"] for p in client.get("/api/v1/projects").json()]
    listed = client.get("/api/v1/projects", params={"includeInactive": "true"}).json()
    assert [p["status"] for p in listed if p["id"] == pid] == ["inactive"]
    assert client.get("/api/v1/review/queue").json()["items"] == []
    assert client.get(f"/api/v1/stacks/{stack['id']}").status_code == 200  # nothing deleted
    assert [s["id"] for s in client.get(f"/api/v1/projects/{pid}/stacks").json()] == [stack["id"]]

    assert client.patch(f"/api/v1/projects/{pid}", json={"status": "deleted"}).status_code == 422
    on = client.patch(f"/api/v1/projects/{pid}", json={"status": "active"})
    assert on.json()["status"] == "active" and pid in [p["id"] for p in client.get("/api/v1/projects").json()]
    assert client.patch(f"/api/v1/projects/{'0' * 8}", json={"status": "inactive"}).status_code == 404
