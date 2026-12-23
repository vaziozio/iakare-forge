"""The Forge's own MCP server (ADR-0060), through the SDK's client and against the real API: it reads and validates,
changes nothing, and leaves out what its reader's model provider should not get."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from mcp.client.client import Client
from mcp.client.stdio import StdioServerParameters, stdio_client

from iakare_core.eval_cli import Api, ApiError
from iakare_core.ir.yaml_io import dump_yaml
from iakare_mcp.client import ReadOnlyForge
from iakare_mcp.server import build_server
from tests.integration.test_online_eval import online  # noqa: F401 - the fixture is used by name
from tests.integration.test_release_gate import evaluate, upload

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "stack.yaml"


class Forge:
    """The MCP server in process, on the test API; `sent` records every request it makes."""

    def __init__(self, client: Any, root: Path, project: str | None = None) -> None:
        self.sent: list[tuple[str, str, bytes | None]] = []

        def transport(method: str, url: str, body: bytes | None, ctype: str | None, extra: dict[str, str]) -> tuple[int, bytes]:
            self.sent.append((method, url, body))
            r = client.request(method, url, content=body, headers=extra | ({"Content-Type": ctype} if ctype else {}))
            return r.status_code, r.content

        self.server = build_server(ReadOnlyForge(Api("", transport), project=project), root=root)

    def __call__(self, tool: str, **args: Any) -> tuple[bool, str]:
        async def go() -> tuple[bool, str]:
            async with Client(self.server) as c:
                r = await c.call_tool(tool, args)
                return bool(r.is_error), "".join(b.text for b in r.content)

        return asyncio.run(go())

    def ok(self, tool: str, **args: Any) -> Any:
        error, text = self(tool, **args)
        assert not error, text
        return json.loads(text)

    def refused(self, tool: str, **args: Any) -> str:
        error, text = self(tool, **args)
        assert error, text
        return text


def _import(client: Any, project: dict[str, Any], doc: dict[str, Any], name: str) -> str:
    doc["metadata"]["name"] = name
    r = client.post("/api/v1/stacks/import", json={"projectId": project["id"], "content": dump_yaml(doc)})
    assert r.status_code == 201, r.text
    body = r.json()
    return str((body.get("stack") or body)["id"])


def test_every_tool_is_declared_read_only_and_none_writes(client, tmp_path):
    forge = Forge(client, tmp_path)

    async def go() -> Any:
        async with Client(forge.server) as c:
            return (await c.list_tools()).tools

    tools = asyncio.run(go())
    assert {t.name for t in tools} == {
        "forge_status", "list_components", "get_component", "list_projects", "list_designs", "get_design", "compare_versions",
        "design_status", "validate_design", "list_runs", "get_run", "list_evaluations", "get_evaluation",
    }  # fmt: skip
    assert all(t.annotations.read_only_hint and not t.annotations.destructive_hint and t.description for t in tools)


def test_the_registry_answers_with_what_exists(client, tmp_path):
    forge = Forge(client, tmp_path)
    assert forge.ok("forge_status")["limitedToProject"] is None
    every = {c["id"] for c in forge.ok("list_components")}
    runnable = {c["id"] for c in forge.ok("list_components", executable_only=True)}
    assert "agent.bounded" in runnable < every
    agent = forge.ok("get_component", component_id="agent.bounded", version="0.1.0")
    assert "maxSteps" in agent["configSchema"]["properties"]
    assert "404" in forge.refused("get_component", component_id="agent.swarm", version="0.1.0")


def test_validation_reports_problems_and_stores_nothing(client, project, stack_doc, tmp_path):
    sid = _import(client, project, stack_doc, "one")
    (tmp_path / "stack.yaml").write_text(EXAMPLE.read_text(encoding="utf-8"), encoding="utf-8")
    forge = Forge(client, tmp_path)
    by_file = forge.ok("validate_design", path="stack.yaml")
    assert by_file["status"] == forge.ok("validate_design", stack_id=sid)["status"] != "blocked"

    bad = json.loads(json.dumps(stack_doc))
    bad["nodes"][0]["config"] = {"inventedField": 1}
    blocked = forge.ok("validate_design", document=json.dumps(bad))
    assert blocked["status"] == "blocked"
    assert any(d["ruleId"] == "node.config_schema" and d["severity"] == "blocker" for d in blocked["diagnostics"])

    posts = [(url, json.loads(body or b"{}")) for method, url, body in forge.sent if method != "GET"]
    assert len(posts) == 3 and all(url == "/api/v1/validations" and set(body) == {"document"} for url, body in posts)
    assert "exactly one" in forge.refused("validate_design") and "exactly one" in forge.refused("validate_design", path="a", stack_id=sid)


def test_only_design_files_under_the_working_directory_are_read(client, tmp_path):
    root = tmp_path / "case"
    root.mkdir()
    (tmp_path / "outside.yaml").write_text("secret: 1", encoding="utf-8")
    (root / ".env").write_text("KEY=1", encoding="utf-8")
    forge = Forge(client, root)
    for path in ("../outside.yaml", str(tmp_path / "outside.yaml")):
        assert "inside" in forge.refused("validate_design", path=path)
    assert "ends in" in forge.refused("validate_design", path=".env")
    assert "Could not read" in forge.refused("validate_design", path="missing.yaml")
    try:
        (root / "link.yaml").symlink_to(tmp_path / "outside.yaml")
    except OSError:
        pass  # Windows without the right to create links
    else:
        assert "inside" in forge.refused("validate_design", path="link.yaml")
    assert forge.sent == []


def test_a_limited_server_refuses_other_projects(client, project, stack_doc, tmp_path):
    other = client.post("/api/v1/projects", json={"name": "other"}).json()
    mine, theirs = _import(client, project, stack_doc, "mine"), _import(client, other, stack_doc, "theirs")
    forge = Forge(client, tmp_path, project=project["id"])
    assert [p["id"] for p in forge.ok("list_projects")] == [project["id"]]
    assert [d["id"] for d in forge.ok("list_designs", project_id=project["id"])] == [mine]
    assert "another project" in forge.refused("list_designs", project_id=other["id"])
    for tool, extra in (
        ("get_design", {}),
        ("design_status", {}),
        ("validate_design", {}),
        ("list_runs", {}),
        ("list_evaluations", {}),
        ("compare_versions", {"from_revision": 1, "to_revision": 1}),
        ("get_run", {"run_id": "r"}),
        ("get_evaluation", {"run_id": "r"}),
    ):
        assert "another project" in forge.refused(tool, stack_id=theirs, **extra), tool
    assert "name: mine" in forge("get_design", stack_id=mine)[1]


@pytest.mark.parametrize("bad", ["../projects", "a/b", "..", "x?format=json", "", "a%2f"])
def test_an_id_cannot_reach_another_endpoint(client, tmp_path, bad):
    forge = Forge(client, tmp_path)
    assert "not a valid id" in forge.refused("get_design", stack_id=bad)
    assert forge.sent == []


def test_runs_and_evaluations_without_who_asked_or_document_names(online, tmp_path):  # noqa: F811
    client, state, sid, _, app = online()
    run = evaluate(client, app, state, sid, upload(client, sid, reviewed=True)["id"], 1)
    forge = Forge(client, tmp_path)

    [listed] = forge.ok("list_evaluations", stack_id=sid)
    got = forge.ok("get_evaluation", stack_id=sid, run_id=run)
    assert listed["id"] == got["id"] == run and got["gate"]["status"] in ("pass", "insufficient")
    [target] = got["targets"].values()
    assert (target["passRate"]["numerator"], target["passRate"]["denominator"], got["failures"]) == (1, 1, [])

    api_runs = client.get(f"/api/v1/stacks/{sid}/runs?limit=5").json()["items"]
    if api_runs:
        rows = forge.ok("list_runs", stack_id=sid)
        assert rows[0]["id"] == api_runs[0]["id"] and not {"principal", "impersonatedBy", "appKeyId"} & set(rows[0])
        assert forge.ok("get_run", stack_id=sid, run_id=rows[0]["id"])["spans"]

    status = forge.ok("design_status", stack_id=sid)
    names = [d["filename"] for d in client.get(f"/api/v1/stacks/{sid}/knowledge").json()["items"]]
    assert all(n not in json.dumps(status) for n in names) and "secret://" not in json.dumps(status)
    assert {m for m, _, _ in forge.sent} == {"GET"}


def _evaluation(results: list[dict[str, Any]]) -> dict[str, Any]:
    return {"id": "e1", "status": "succeeded", "report": {"targets": {"v1": {"cases": 2}}, "gate": {"status": "fail"}, "results": results}}


def test_an_evaluation_shows_which_checks_failed_and_the_count_per_tag(tmp_path):
    def result(case: str, passed: bool, tags: list[str]) -> dict[str, Any]:
        check = {"name": "noProposal", "passed": passed, "reason": None if passed else "proposed one"}
        return {
            "target": "v1",
            "caseId": case,
            "repetition": 1,
            "passed": passed,
            "tags": tags,
            "turns": [{"turn": 1, "assertions": [check]}],
        }

    body = json.dumps(_evaluation([result("a", True, ["security"]), result("b", False, ["security", "iso"])])).encode()
    server = build_server(ReadOnlyForge(Api("", lambda *_: (200, body))), root=tmp_path)

    async def go() -> Any:
        async with Client(server) as c:
            return json.loads((await c.call_tool("get_evaluation", {"stack_id": "s", "run_id": "e1"})).content[0].text)

    got = asyncio.run(go())
    assert got["targets"]["v1"]["passedByTag"] == {"iso": "0/1", "security": "1/2"}
    [failure] = got["failures"]
    assert failure["caseId"] == "b" and failure["failedChecks"] == [{"turn": 1, "check": "noProposal", "reason": "proposed one"}]


def test_an_answer_over_the_limit_is_refused_not_cut(tmp_path):
    body = json.dumps([{"id": "p", "name": "x" * 70_000}]).encode()
    server = build_server(ReadOnlyForge(Api("", lambda *_: (200, body))), root=tmp_path)

    async def go() -> Any:
        async with Client(server) as c:
            return await c.call_tool("list_projects", {})

    r = asyncio.run(go())
    assert r.is_error and "limit 60000" in r.content[0].text


def test_a_malformed_project_limit_is_refused():
    with pytest.raises(ApiError):
        ReadOnlyForge(Api(""), project="../x")


def test_over_stdio_as_a_coding_agent_starts_it(tmp_path):
    """A real child process: the tools list over stdio, and a clear error when no API answers."""
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "iakare_mcp"], cwd=tmp_path, env=dict(os.environ) | {"IAKARE_API_URL": "http://127.0.0.1:9"}
    )

    async def go() -> Any:
        async with Client(stdio_client(params)) as c:
            return len((await c.list_tools()).tools), await c.call_tool("forge_status", {})

    count, status = asyncio.run(go())
    assert count == 13 and status.is_error and "API not reachable" in status.content[0].text
