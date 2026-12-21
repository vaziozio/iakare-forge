"""`iakare eval` and `iakare gate`: run an evaluation through the API and gate CI on it (ADR-0018, BACKLOG M4-9).

Exit codes: 0 the gate passed, 1 it failed, 2 insufficient evidence or an error (missing evidence never passes).
Standard library only (urllib), so a CI job needs nothing but this package.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

EXIT = {"pass": 0, "fail": 1, "insufficient": 2}
FINISHED = ("succeeded", "failed", "cancelled")
POLICY = re.compile(r"^(\w+)\s*(>=|<=|==|>|<)\s*(-?[0-9.]+)(?:@(\d+))?$")

# (method, url, body, content type, extra headers) -> (status, response bytes); replaced in tests.
Transport = Callable[[str, str, bytes | None, str | None, dict[str, str]], tuple[int, bytes]]

# Waits before sending an idempotent request again, after it got no answer (ADR-0059).
RETRY_WAITS_S = (1.0, 3.0)


class ApiError(Exception):
    pass


class Unanswered(ApiError):
    """No answer came: the request may or may not have run."""


LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")


def auth_headers(url: str, env: dict[str, str] | None = None) -> dict[str, str]:
    """An API in OIDC mode (ADR-0032) takes `IAKARE_API_TOKEN` as a bearer token, and `IAKARE_API_TENANT` when the
    user belongs to several tenants. The token never goes over plain http to another machine."""
    env = dict(os.environ) if env is None else env
    headers: dict[str, str] = {}
    token = env.get("IAKARE_API_TOKEN", "").strip()
    if token:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https" and parsed.hostname not in LOOPBACK_HOSTS:
            raise ApiError("IAKARE_API_TOKEN is only sent over https (or to this machine): use an https API URL")
        headers["Authorization"] = f"Bearer {token}"
    tenant = env.get("IAKARE_API_TENANT", "").strip()
    if tenant:
        headers["X-Iakare-Tenant"] = tenant
    return headers


def urllib_transport(method: str, url: str, body: bytes | None, content_type: str | None, headers: dict[str, str]) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, method=method)  # noqa: S310 - the operator gives the API URL
    if content_type:
        req.add_header("Content-Type", content_type)
    for name, value in (auth_headers(url) | headers).items():
        req.add_header(name, value)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read()
    except urllib.error.URLError as exc:
        raise Unanswered(f"API not reachable at {url}: {exc.reason}") from None
    except (TimeoutError, ConnectionError) as exc:  # the connection broke or timed out before the answer
        raise Unanswered(f"no answer from {url}: {exc}") from None


class Api:
    def __init__(self, base: str, transport: Transport = urllib_transport, sleep: Callable[[float], None] = time.sleep) -> None:
        self.base = base.rstrip("/")
        self.transport = transport
        self.sleep = sleep

    def call(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        raw: bytes | None = None,
        content_type: str | None = None,
        idempotent: bool = False,
    ) -> Any:
        """With `idempotent`, one `Idempotency-Key` goes with every attempt, and the request is sent again when no
        answer came: the API runs it at most once (ADR-0059). Only for endpoints that support the key."""
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        ctype = content_type or ("application/json" if body is not None else None)
        headers = {"Idempotency-Key": uuid.uuid4().hex} if idempotent else {}
        waits = list(RETRY_WAITS_S) if idempotent else []
        while True:
            try:
                status, out = self.transport(method, self.base + path, data, ctype, headers)
            except Unanswered:
                if not waits:
                    raise
            else:
                # 502/504 without a problem document: a proxy in front of the API got no answer from it.
                if not (waits and status in (502, 504) and not out.lstrip().startswith(b"{")):
                    break
            self.sleep(waits.pop(0))
        if status >= 400:
            try:
                problem = json.loads(out)
                detail = f"{problem.get('title')}: {problem.get('detail')}"
                for err in problem.get("lineErrors", [])[:10]:
                    detail += f"\n  line {err['line']}: {err['message']}"
            except (ValueError, AttributeError):
                detail = out[:300].decode("utf-8", "replace")
            raise ApiError(f"{method} {path} -> {status} {detail}")
        if path.endswith("format=junit"):
            return out.decode("utf-8")
        return json.loads(out) if out else None


def parse_policy(text: str) -> dict[str, Any]:
    """`passRate>=0.9@5` -> metric passRate, op >=, value 0.9, at least 5 cases."""
    m = POLICY.match(text.strip())
    if not m:
        raise ApiError(f"policy '{text}' is not metric<op>value[@minCases], e.g. passRate>=0.9@5")
    policy: dict[str, Any] = {"metric": m[1], "op": m[2], "value": float(m[3])}
    if m[4]:
        policy["minCases"] = int(m[4])
    return policy


def parse_target(text: str) -> dict[str, Any]:
    """`5`, `latest`, `5:label` or `<stackId>@5:label`."""
    label = None
    if ":" in text:
        text, label = text.split(":", 1)
    stack = None
    if "@" in text:
        stack, text = text.split("@", 1)
    target: dict[str, Any] = {}
    if text not in ("", "latest"):
        if not text.isdigit():
            raise ApiError(f"target '{text}' is not a revision number")
        target["revision"] = int(text)
    if stack:
        target["stackId"] = stack
    if label:
        target["label"] = label
    return target


def _usd(value: float | None) -> str:
    return "unknown" if value is None else f"${value:.6f}"


def _cost_text(cost: dict[str, Any]) -> str:
    """ADR-0022: model and judge calls apart, the price table date, and why a total is missing."""
    text = f"{_usd(cost.get('usd'))} (model {_usd(cost.get('modelUsd'))}, judge {_usd(cost.get('judgeUsd'))}"
    if cost.get("perCaseUsd") is not None:
        text += f", {_usd(cost['perCaseUsd'])} per case"
    text += ")"
    if cost.get("prices"):
        text += f", prices {', '.join(cost['prices'])}"
    if cost.get("usd") is None and cost.get("reason"):
        text += f"; not estimated: {cost['reason']}"
    return text


def _print_report(run: dict[str, Any], out: Callable[[str], None]) -> None:
    rep = run.get("report") or {}
    out(f"run {run['id']}: {run['status']} ({run['done']}/{run['total']} case executions)")
    for label, s in (rep.get("targets") or {}).items():
        pr, ar, er = s["passRate"], s["assertionPassRate"], s["providerErrorRate"]
        at = s.get("agentTimeoutRate") or {"numerator": 0, "denominator": er["denominator"]}
        out(
            f"  {label}: cases passed {pr['numerator']}/{pr['denominator']}, assertions {ar['numerator']}/{ar['denominator']}, "
            f"provider errors {er['numerator']}/{er['denominator']}, "
            f"agent timeouts {at['numerator']}/{at['denominator']}, flaky {len(s['flakyCases'])}, "
            f"writes without confirmation {s['writesWithoutConfirmation']}, latency p50 {s['latencyMs']['p50']} ms"
        )
        for metric in ("faithfulness", "answerRelevance", "taskSuccess"):
            j = s.get(metric)
            if j:
                out(
                    f"    {metric}: {j['value']} over {j['scored']} scored turn(s) of {j['asked']} "
                    f"(skipped {j['skipped']}, failed {j['failed']})"
                )
        cost = s.get("cost")
        if cost:
            out(f"    cost (estimated): {_cost_text(cost)}")
    judge = (run.get("judge") or {}) if isinstance(run.get("judge"), dict) else {}
    if judge:
        out(f"  judge: {judge.get('component')} {judge.get('model')} ({judge.get('promptVersion')})")
        if judge.get("selfJudged"):  # ADR-0023
            out(
                "  judge is self-judged: the answering model scores its own answers, which favours them; "
                "set a different model as the evaluator's judge"
            )
    for name, diff in (rep.get("comparison") or {}).items():
        out(f"  {name}: difference {diff['difference']} over {diff['pairedCases']} cases, 95% interval {diff.get('interval95')}")
    for r in rep.get("results", []):
        if not r["passed"]:
            why = r.get("errorCode") or next(
                (
                    f"turn {t['turn']} {a['name']}: {a['reason']}"
                    for t in r.get("turns", [])
                    for a in t.get("assertions", [])
                    if not a["passed"]
                ),
                "failed",
            )
            out(f"  FAIL {r['target']} {r['caseId']}#{r['repetition']}: {why}")


def _gate(api: Api, stack: str, run_id: str, junit: str | None, out: Callable[[str], None]) -> int:
    gate = api.call("GET", f"/api/v1/stacks/{stack}/eval/runs/{run_id}/gate")
    for c in gate.get("checks", []):
        why = f" {c['reason']}" if c.get("reason") else ""
        out(f"  policy {c['target']}: {c['metric']} {c['op']} {c['value']} -> {c['status']} (measured {c['measured']}){why}")
    if gate.get("note"):
        out(f"  {gate['note']}")
    out(f"gate: {gate['status']}")
    if junit:
        Path(junit).write_text(api.call("GET", f"/api/v1/stacks/{stack}/eval/runs/{run_id}/gate?format=junit"), encoding="utf-8")
    return EXIT.get(gate["status"], 2)


def cmd_eval(args: argparse.Namespace, api: Api, out: Callable[[str], None], sleep: Callable[[float], None] = time.sleep) -> int:
    path = Path(args.dataset)
    name = args.name or path.stem
    fmt = {".json": "json", ".csv": "csv", ".xlsx": "xlsx"}.get(path.suffix.lower(), "jsonl")  # ADR-0030
    ds = api.call(
        "POST",
        f"/api/v1/stacks/{args.stack}/eval/datasets?{urllib.parse.urlencode({'name': name, 'format': fmt})}",
        raw=path.read_bytes(),
        content_type="application/octet-stream" if fmt == "xlsx" else "application/x-ndjson",
        idempotent=True,
    )
    out(f"dataset {ds['name']} v{ds['version']} ({ds['cases']} cases, {ds['assertions']} assertions) {ds['hash']}")
    if ds.get("unreviewedGenerated"):
        out(f"  {ds['unreviewedGenerated']} AI-generated case(s) not reviewed by a person")
    body: dict[str, Any] = {
        "datasetId": ds["id"],
        "targets": [parse_target(t) for t in (args.target or ["latest"])],
        "repetitions": args.repetitions,
        "policies": [parse_policy(p) for p in args.policy or []],
        "tags": args.tag or [],
        "judgedMetrics": args.judge_metric or [],
    }
    if args.environment:
        body["environment"] = json.loads(Path(args.environment).read_text(encoding="utf-8"))
    run = api.call("POST", f"/api/v1/stacks/{args.stack}/eval/runs", body, idempotent=True)
    out(f"run {run['id']} queued: {run['total']} case executions, {run['turns']} turns on {', '.join(t['label'] for t in run['targets'])}")
    if not args.wait:
        return 0
    deadline = time.monotonic() + args.timeout
    while run["status"] not in FINISHED:
        if time.monotonic() > deadline:
            out(f"timed out after {args.timeout} s; the run continues on the server")
            return 2
        sleep(args.poll)
        run = api.call("GET", f"/api/v1/stacks/{args.stack}/eval/runs/{run['id']}")
    _print_report(run, out)
    return _gate(api, args.stack, run["id"], args.junit, out)


def cmd_gate(args: argparse.Namespace, api: Api, out: Callable[[str], None]) -> int:
    run = api.call("GET", f"/api/v1/stacks/{args.stack}/eval/runs/{args.run}")
    _print_report(run, out)
    return _gate(api, args.stack, args.run, args.junit, out)


def add_commands(sub: Any) -> None:
    default_api = os.environ.get("IAKARE_API_URL", "http://127.0.0.1:8000")
    e = sub.add_parser("eval", help="Evaluate a saved revision on a JSONL dataset through the API")
    e.add_argument("dataset", help="JSONL file, one case per line (ADR-0018); .json, .csv or .xlsx also (ADR-0030)")
    e.add_argument("--stack", required=True)
    e.add_argument("--api", default=default_api, help="API base URL (env IAKARE_API_URL)")
    e.add_argument("--name", help="dataset name (default: the file name)")
    e.add_argument("--target", action="append", help="revision, 'latest', 'N:label' or 'stackId@N:label'; repeat to compare")
    e.add_argument("--repetitions", type=int, default=1)
    e.add_argument("--environment", help="JSON file: {toolkits: {qid: {baseUrl, sandbox, resetTool}}}")
    e.add_argument("--policy", action="append", help="metric<op>value[@minCases], e.g. passRate>=0.9@5; repeatable")
    e.add_argument("--tag", action="append", help="run only cases with this tag; repeatable")
    e.add_argument(
        "--judge-metric",
        action="append",
        choices=["faithfulness", "answer_relevance"],
        help="score every answered turn with the design's judge model (ADR-0021); repeatable",
    )
    e.add_argument("--wait", action="store_true", help="wait for the result and exit with the gate's code")
    e.add_argument("--timeout", type=float, default=1800)
    e.add_argument("--poll", type=float, default=3)
    e.add_argument("--junit", help="write JUnit XML here (with --wait)")
    e.set_defaults(func=lambda a: cmd_eval(a, Api(a.api), print))
    g = sub.add_parser("gate", help="Gate on a finished evaluation run (exit 0 pass, 1 fail, 2 insufficient)")
    g.add_argument("--stack", required=True)
    g.add_argument("--run", required=True)
    g.add_argument("--api", default=default_api)
    g.add_argument("--junit")
    g.set_defaults(func=lambda a: cmd_gate(a, Api(a.api), print))
