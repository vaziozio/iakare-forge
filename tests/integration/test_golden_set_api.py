"""Golden set through the API (ADR-0030): consent, passages sent only from selected documents, one repair, labels by
construction, nothing stored until saved, files round-trip, and an access-denied case checked against the real ACL."""

from __future__ import annotations

import asyncio
import json

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from qdrant_client import AsyncQdrantClient

from iakare_api.config import Settings
from iakare_api.main import create_app
from iakare_api.runtime.worker import Worker
from iakare_runtime.providers.base import ChatRequest, Completion
from iakare_runtime.vector import QdrantIndex
from tests.integration.loopback import LOOPBACK
from tests.integration.test_runtime_api import KEY_REF, SECRET_VALUE, _stack, _upload
from tests.runtime.fakes import FakeProvider
from tests.runtime.pdfgen import make_pdf

PLANNER = {"provider": "gemini", "modelId": "fake-chat"}


class PlannerFake(FakeProvider):
    """TEST-ONLY: the first JSON request gets a reply naming an unknown passage, the repair a valid one. Other
    requests (the stack's own model during the evaluation) get the FakeProvider answer."""

    def __init__(self) -> None:
        super().__init__()
        self.planner_requests: list[ChatRequest] = []

    async def generate(self, request: ChatRequest) -> Completion:
        if not request.json_output:
            return await super().generate(request)
        self.planner_requests.append(request)
        if len(self.planner_requests) == 1:
            return Completion('{"answerable": [{"passage": "P9", "question": "x?", "answer": "y"}]}', 10, 5)
        prompt = request.messages[0].content
        items = [
            {"passage": f"P{i}", "question": f"What does passage {i} say about refunds and salaries?", "answer": "5 business days"}
            for i in range(1, prompt.count("<<<end P") + 1)
        ]
        return Completion(json.dumps({"answerable": items, "negative": [{"question": "Do you sell gift cards?"}]}), 100, 50)


@pytest.fixture
def gs(db_url):
    app = create_app(Settings(database_url=db_url, secrets_master_key=Fernet.generate_key().decode(), worker_enabled=False))
    provider = PlannerFake()
    app.state.runtime.provider_factory = lambda kind, config, refs, secrets: provider
    app.state.runtime.index_factory = lambda: QdrantIndex("", client=AsyncQdrantClient(location=":memory:"))
    client = TestClient(app, client=LOOPBACK)
    worker = Worker(app.state.db, app.state.runtime, app.state.registry)
    yield client, provider, lambda: asyncio.run(worker.run_until_idle())
    app.state.db.engine.dispose()


def test_generate_review_save_and_run_a_golden_set(gs):
    client, provider, drain = gs
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
    sid = _stack(client)
    pub = _upload(client, sid, "policy.pdf", make_pdf(["Refunds are processed within 5 business days."])).json()["id"]
    priv = _upload(client, sid, "hr.txt", b"Salary bands for engineers are confidential.", principal="bob", visibility="private").json()[
        "id"
    ]
    _upload(client, sid, "other.txt", b"Not selected, never sent.")
    assert drain() == 3
    url = f"/api/v1/stacks/{sid}/eval"

    s = client.get(f"{url}/golden-set/suggestion", params={"documentId": [pub, priv]}).json()
    assert (s["answerable"], s["accessDenied"], s["negative"]) == (4, 1, 2) and len(s["documents"]) == 2 and s["tools"] == []
    body = {"documentIds": [pub, priv], "planner": PLANNER, "description": "HR and refunds assistant"}
    refused = client.post(f"{url}/golden-set", json=body)
    assert refused.status_code == 422 and refused.json()["title"] == "Consent required" and not provider.planner_requests

    out = client.post(f"{url}/golden-set", json=body | {"consent": True})
    assert out.status_code == 200, out.text
    g = out.json()
    assert g["repairs"] == 1 and g["dataSent"]["documents"] == ["hr.txt", "policy.pdf"] and g["dataSent"]["egress"] == "external"
    sent = "".join(m.content for r in provider.planner_requests for m in r.messages)
    assert "Not selected" not in sent and "Salary bands" in sent  # only the selected documents' passages
    cases = {c["id"]: c for c in g["cases"]}
    assert all(c["generatedBy"].startswith("golden-set@2 gemini:fake-chat") and "reviewed" not in c for c in cases.values())
    denied = cases["gen-access-denied-001"]
    assert denied["principal"] == "eval-no-access" and denied["turns"][0]["expect"] == {"documentsNotRetrieved": ["hr.txt"]}
    owner = next(c for c in cases.values() if c["turns"][0]["expect"].get("relevantDocuments") == ["hr.txt"])
    assert owner["principal"] == "bob"
    assert client.get(f"{url}/datasets").json()["items"] == []  # nothing stored by generating

    # The review screen approves one case, then saves as JSON; Excel export and preview round-trip.
    owner["reviewed"] = True
    picked = [owner, denied]
    saved = client.post(f"{url}/datasets", params={"name": "golden", "format": "json"}, content=json.dumps(picked).encode())
    assert saved.status_code == 201, saved.text
    ds = saved.json()
    assert (ds["generated"], ds["unreviewedGenerated"]) == (2, 1)
    xlsx = client.get(f"{url}/datasets/{ds['id']}", params={"format": "xlsx"})
    assert xlsx.headers["content-type"].startswith("application/vnd.openxmlformats")
    back = client.post(f"{url}/datasets/preview", params={"format": "xlsx"}, content=xlsx.content).json()
    stored = client.get(f"{url}/datasets/{ds['id']}").json()["items"]
    assert stored[0]["reviewedBy"] == "local-user" and "reviewedBy" not in stored[1]  # stamped by the server (ADR-0049)
    # The round trip keeps the content; the reviewer columns are read on export and ignored on import.
    unstamped = [{k: v for k, v in c.items() if k not in ("reviewedBy", "reviewedAt")} for c in stored]
    assert back["lineErrors"] == [] and back["items"] == unstamped
    bad = client.post(f"{url}/datasets/preview", params={"format": "csv"}, content=b"id,user,minCitations\nx,q,many\n").json()
    assert bad["items"] == [] and bad["lineErrors"][0]["line"] == 2

    started = client.post(f"{url}/runs", json={"datasetId": ds["id"], "targets": [{}]})
    assert started.status_code == 202 and started.json()["unreviewedGenerated"] == 1
    drain()
    report = client.get(f"{url}/runs/{started.json()['id']}").json()["report"]
    turns = {r["caseId"]: r["turns"][0] for r in report["results"]}
    check = next(a for a in turns["gen-access-denied-001"]["assertions"] if a["name"] == "documentsNotRetrieved")
    assert check["passed"]  # the outsider never retrieved hr.txt
    assert turns[owner["id"]]["retrieval"]["found"] == 1  # bob did


def test_the_generator_is_told_what_the_tools_answer(gs):
    """A negative question must be one no tool answers either: the allowed tools' descriptions go with the passages,
    as reported by the server (tools/list, nothing called); a server that does not answer leaves the names only."""
    from iakare_mcp_demo.server import build_server
    from iakare_runtime.errors import ErrorCode, RuntimeFailure
    from iakare_runtime.tools.mcp_toolkit import McpToolkit
    from tests.runtime.fakes import support_stack

    client, provider, drain = gs
    client.put("/api/v1/secrets", json={"ref": KEY_REF, "value": SECRET_VALUE})
    project = client.post("/api/v1/projects", json={"name": "tools"}).json()
    spec = support_stack().model_dump(mode="json", exclude_none=True)
    sid = client.post("/api/v1/stacks", json={"projectId": project["id"], "name": "support", "document": spec}).json()["id"]
    assert client.post(f"/api/v1/stacks/{sid}/revisions", json={"message": "runnable"}).status_code in (200, 201)
    doc = _upload(client, sid, "policy.txt", b"Refunds are processed within 5 business days.").json()["id"]
    assert drain() == 1
    url = f"/api/v1/stacks/{sid}/eval"
    allowed = client.get(f"{url}/golden-set/suggestion", params={"documentId": [doc]}).json()["tools"]
    assert allowed and "get_order_status" in allowed

    client.app.state.runtime.toolkit_factory = lambda qid, config, refs, secrets: McpToolkit(qid, build_server(), config, bearer=None)
    body = {"documentIds": [doc], "planner": PLANNER, "consent": True, "answerable": 3, "accessDenied": 0, "negative": 1}
    g = client.post(f"{url}/golden-set", json=body).json()  # the first reply is invalid, the repair valid
    assert g["toolsSent"] == allowed and g["toolsSource"] == "described by the server" and g["dataSent"]["tools"] == allowed
    prompt = provider.planner_requests[-1].messages[0].content
    tools_block = prompt.split("<<<tools>>>", 1)[1].split("<<<end tools>>>", 1)[0]
    line = next(x for x in tools_block.splitlines() if x.startswith("- get_order_status: "))
    assert line != "- get_order_status: (no description)"  # the server's own description
    assert "Write 3 answerable items, for these passages in this order: P1, P1, P1." in prompt

    def down(qid, config, refs, secrets):
        raise RuntimeFailure(ErrorCode.unavailable, "connection refused")

    client.app.state.runtime.toolkit_factory = down
    g = client.post(f"{url}/golden-set", json=body).json()
    assert g["toolsSent"] == allowed and g["toolsSource"] == "names only: the server did not answer"
    assert "- get_order_status: (no description)" in provider.planner_requests[-1].messages[0].content
