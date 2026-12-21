"""`iakare plan | apply | verify` (ADR-0028): a local release through the API. Exit codes: 0 applied (or a plan
printed), 1 failed or degraded, 2 usage error or a refused plan (hash mismatch, invalidated, blocked)."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from iakare_core.eval_cli import Api

Out = Callable[[str], None]


def _print_plan(p: dict[str, Any], out: Out) -> None:
    body = p["plan"]
    out(f"plan {p['id']} for v{p['revision']} ({p['environment']}): {p['status']}")
    out(f"hash {p['hash']}")
    for op in body["operations"]:
        where = op.get("node") or op.get("environment")
        out(f"  {op['step']}. {op['type']} {op['target']} {where or ''}".rstrip())
        for pre in op.get("preconditions", []):
            out(f"       {'ok ' if pre['met'] else 'NOT'} {pre['check']} {pre['ref']}")
        if op["type"] == "configure_local":
            out(f"       {op['changes']}")
    impact = body["impact"]
    out(f"  data sent to: {', '.join(impact['dataSentTo']) or 'nobody'}; deletes: {impact['deletes']}")
    if impact["writeToolsWithConfirmation"]:
        out(f"  write tools (with the user's confirmation): {', '.join(impact['writeToolsWithConfirmation'])}")
    q = body.get("quality") or {}
    if q:
        ev = q.get("evidence")
        source = f" (evaluation {ev['runId']} on {ev['dataset']['name']} v{ev['dataset']['version']})" if ev else ""
        out(f"  quality: {q['status']}{source}")
        for c in q.get("checks", []):
            out(f"       {'ok ' if c['status'] == 'pass' else 'NOT'} {c['metric']} {c['measured']} {c['op']} {c['value']}")
        if q.get("override"):
            out(f"       released without passing evidence by {q['override']['by']}: {q['override']['reason']}")
    for b in body["blockers"]:
        out(f"  BLOCKER: {b}")


def _print_operation(op: dict[str, Any], out: Out) -> None:
    out(f"operation {op['id']}: {op['status']} (v{op['beforeRevision'] or '-'} -> v{op['afterRevision']})")
    for s in op["steps"]:
        out(f"  {s['step']}. {s['type']} {s.get('node', '')} {s['status']}: {s.get('detail', '')}".rstrip(": "))
        for c in s.get("checks", []):
            out(f"       {c['node']} {c['status']}: {c['detail']}")


def cmd_plan(args: Any, api: Api, out: Out) -> int:
    p = api.call("POST", f"/api/v1/stacks/{args.stack}/plans", {"revision": args.revision} if args.revision else {}, idempotent=True)
    _print_plan(p, out)
    out(f"to apply: iakare apply --stack {args.stack} --plan {p['id']} --hash {p['hash']}")
    return 2 if p["plan"]["blockers"] else 0


def cmd_apply(args: Any, api: Api, out: Out) -> int:
    base = f"/api/v1/stacks/{args.stack}/plans/{args.plan}"
    api.call("POST", f"{base}/approve", {"hash": args.hash}, idempotent=True)  # the approval names the exact hash
    op = api.call("POST", f"{base}/apply", idempotent=True)
    _print_operation(op, out)
    return 0 if op["status"] == "applied" else 1


def cmd_verify(args: Any, api: Api, out: Out) -> int:
    op = api.call("POST", f"/api/v1/stacks/{args.stack}/operations/{args.operation}/verify", idempotent=True)
    _print_operation(op, out)
    return 0 if op["status"] == "applied" else 1


def add_commands(sub: Any) -> None:
    default_api = os.environ.get("IAKARE_API_URL", "http://127.0.0.1:8000")
    p = sub.add_parser("plan", help="Plan a local release of a saved version (prints operations and hash)")
    p.add_argument("--stack", required=True)
    p.add_argument("--revision", type=int, help="default: the latest saved version")
    p.add_argument("--api", default=default_api)
    p.set_defaults(func=lambda a: cmd_plan(a, Api(a.api), print))
    a = sub.add_parser("apply", help="Approve the exact plan hash and apply it (exit 0 applied, 1 failed/degraded)")
    a.add_argument("--stack", required=True)
    a.add_argument("--plan", required=True)
    a.add_argument("--hash", required=True, help="the hash printed by `iakare plan`")
    a.add_argument("--api", default=default_api)
    a.set_defaults(func=lambda x: cmd_apply(x, Api(x.api), print))
    v = sub.add_parser("verify", help="Repeat the checks of the active release's operation")
    v.add_argument("--stack", required=True)
    v.add_argument("--operation", required=True)
    v.add_argument("--api", default=default_api)
    v.set_defaults(func=lambda x: cmd_verify(x, Api(x.api), print))
