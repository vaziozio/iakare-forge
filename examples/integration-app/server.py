"""An app outside the Forge that uses its released apps: the backend of a company's own chat (ADR-0047).

The browser talks only to this backend; this backend talks to the Forge, server to server. It:
- lists the apps the Forge has released (`GET /runtime/v1/apps`), with the session values each one needs;
- keeps one Forge session per conversation and sends who the user is and the session values the company knows
  (an employee id, a customer's phone): the model never chooses them;
- relays the user's decision on an action the agent proposed (Confirm / Decline);
- relays the user's thumbs up or down on an answer (ADR-0062).

Standard library only. Run: python examples/integration-app/server.py, then open http://127.0.0.1:8099.

Authentication (ADR-0051): give this backend the Forge application keys of the apps it serves, comma-separated, in
`IAKARE_APP_KEYS` (one key per app; create them in the studio, Release panel → Application keys). Each key lists only
its own app, so the dropdown shows the apps of the keys given. A key created with "may name the end user" lets this
backend say who the user is (`X-Iakare-Principal`); with any other key every request is anonymous and the user field
is not sent. Keys stay in this process: never sent to the browser, never logged.

Without `IAKARE_APP_KEYS` it falls back to the development path: no key, the user in `X-Iakare-Principal`, which only
a Forge in `local` auth mode accepts, from this machine.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

FORGE_URL = os.environ.get("FORGE_URL", "http://127.0.0.1:8001").rstrip("/")
if not FORGE_URL.startswith(("http://", "https://")):
    raise SystemExit("FORGE_URL must be an http(s) URL")
HOST, PORT = "127.0.0.1", int(os.environ.get("PORT", "8099"))
PAGE = Path(__file__).with_name("index.html")
APP_ID = re.compile(r"^[0-9a-f-]{36}$")
SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
USER = re.compile(r"^[A-Za-z0-9._@-]{1,120}$")
TIMEOUT_S = 120
APP_KEYS = [k.strip() for k in os.environ.get("IAKARE_APP_KEYS", "").split(",") if k.strip()]
if any(not k.startswith("iak_") for k in APP_KEYS):
    raise SystemExit("IAKARE_APP_KEYS: Forge application keys start with iak_")


class ForgeError(Exception):
    def __init__(self, status: int, title: str, detail: str | None) -> None:
        super().__init__(title)
        self.status, self.title, self.detail = status, title, detail


def forge(method: str, path: str, body: dict[str, Any] | None = None, user: str | None = None, key: str | None = None) -> Any:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    if user:
        headers["X-Iakare-Principal"] = user
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(FORGE_URL + path, data=data, method=method, headers=headers)  # noqa: S310 - http(s) only, checked above
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as res:  # noqa: S310
            raw = res.read().decode()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        try:
            problem = json.loads(exc.read().decode())
        except ValueError:
            problem = {}
        raise ForgeError(exc.code, problem.get("title") or exc.reason, problem.get("detail")) from None
    except (urllib.error.URLError, TimeoutError) as exc:
        raise ForgeError(502, "The Forge did not answer", str(exc)[:200]) from None


# app id -> (its key, whether that key may name the end user); refreshed with every catalog read
_ROUTES: dict[str, tuple[str | None, bool]] = {}


def apps() -> list[dict[str, Any]]:
    if not APP_KEYS:  # development: no key, the local Forge lists every released app
        items = list(forge("GET", "/runtime/v1/apps")["items"])
        _ROUTES.clear()
        _ROUTES.update({a["id"]: (None, True) for a in items})
        return items
    items, routes = [], {}
    for key in APP_KEYS:
        try:
            out = forge("GET", "/runtime/v1/apps", key=key)
        except ForgeError as exc:
            if exc.status in (401, 403):  # revoked or expired: its app leaves the dropdown, the others stay
                continue
            raise
        named = bool((out.get("credential") or {}).get("assertPrincipal"))
        for a in out["items"]:
            items.append(a | {"endUser": "named" if named else "anonymous"})
            routes[a["id"]] = (key, named)
    _ROUTES.clear()
    _ROUTES.update(routes)
    return items


def _route(app_id: str) -> tuple[str | None, bool]:
    if app_id not in _ROUTES:
        raise ForgeError(404, "This app is not released any more", None)
    return _ROUTES[app_id]


# vote id -> (app, run, user): the browser gets a random id for its own answer, never the Forge's run id, so it can
# vote only on answers this backend gave it. The oldest go first; a restart forgets them (the vote is optional).
_VOTES: dict[str, tuple[str, str, str]] = {}
MAX_VOTES = 1000
REASONS = {"incorrect", "incomplete", "unsupported", "wrong_action", "unclear", "other"}


def vote(req: dict[str, Any]) -> dict[str, Any]:
    known = _VOTES.get(str(req.get("voteId", "")))
    if known is None:
        raise ForgeError(404, "This answer can no longer be voted on", None)
    choice, reason = req.get("vote"), req.get("reason")
    if choice not in ("up", "down", None) or (reason is not None and reason not in REASONS):
        raise ForgeError(400, "Vote up or down", None)
    app_id, run_id, user = known
    key, named = _route(app_id)
    out = forge(
        "PUT", f"/runtime/v1/apps/{app_id}/runs/{run_id}/feedback", {"vote": choice, "reason": reason}, user if named else None, key
    )
    return {"vote": out["vote"], "reason": out["reason"]}


def chat(req: dict[str, Any]) -> dict[str, Any]:
    app_id, user = str(req.get("appId", "")), str(req.get("user", ""))
    if not APP_ID.match(app_id):
        raise ForgeError(400, "Choose an app", None)
    if not USER.match(user):
        raise ForgeError(400, "Who is the user?", "letters, digits and . _ @ - only")
    # Only released apps: the same list the dropdown shows, read again so a stale page cannot reach another app.
    if app_id not in {a["id"] for a in apps()}:
        raise ForgeError(404, "This app is not released any more", None)
    key, named = _route(app_id)
    values = {str(k): str(v) for k, v in (req.get("sessionValues") or {}).items() if str(v).strip()}
    body: dict[str, Any] = {"question": str(req.get("message") or "").strip()[:4000], "sessionValues": values}
    if req.get("sessionId") and SESSION_ID.match(str(req["sessionId"])):
        body["sessionId"] = req["sessionId"]
    decision = req.get("decision")
    if decision:
        body["decision"] = {"actionId": str(decision["actionId"]), "approve": bool(decision["approve"])}
        body["question"] = body["question"] or ("Yes, confirm." if decision["approve"] else "No, don't do it.")
    if not body["question"]:
        raise ForgeError(400, "Type a message", None)
    out = forge("POST", f"/runtime/v1/apps/{app_id}/invoke", body, user if named else None, key)
    # The browser gets what the chat and its details panel show; run ids, spans and token counts stay here.
    tools = out.get("toolCalls") or []
    vote_id = secrets.token_urlsafe(16)
    _VOTES[vote_id] = (app_id, out["runId"], user)
    while len(_VOTES) > MAX_VOTES:
        _VOTES.pop(next(iter(_VOTES)), None)
    return {
        "voteId": vote_id,
        "sessionId": out["sessionId"],
        "revision": out["revision"],
        "answer": out["answer"],
        "citations": [
            {"n": c["n"], "filename": c["filename"], "page": c.get("page"), "text": c["text"][:600]} for c in out.get("citations") or []
        ],
        "invalidCitations": out.get("invalidCitations") or [],
        "noEvidence": bool(out.get("noEvidence")),
        "pendingAction": out.get("pendingAction"),
        "action": out.get("action"),
        "stopReason": out.get("stopReason"),
        "tools": [{"tool": c.get("tool"), "status": c.get("status"), "reason": c.get("reason"), "ms": c.get("durationMs")} for c in tools],
        "guardrails": [
            {"check": g.get("check"), "outcome": g.get("outcome"), "signals": g.get("signals") or []}
            for g in out.get("guardrails") or []
            if g.get("outcome") not in (None, "allowed")
        ],
        "model": out.get("model"),
        "latencyMs": out.get("latencyMs"),
        "costUsd": (out.get("cost") or {}).get("usd"),
    }


def end(req: dict[str, Any]) -> dict[str, Any]:
    app_id, session_id = str(req.get("appId", "")), str(req.get("sessionId", ""))
    if APP_ID.match(app_id) and SESSION_ID.match(session_id) and app_id in _ROUTES:
        key, named = _ROUTES[app_id]
        user = str(req.get("user") or "") or None
        forge("DELETE", f"/runtime/v1/apps/{app_id}/sessions/{session_id}", user=user if named else None, key=key)
    return {"ended": True}


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, payload: Any, content_type: str = "application/json") -> None:
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _run(self, fn: Any, *args: Any) -> None:
        try:
            self._send(200, fn(*args))
        except ForgeError as exc:
            self._send(exc.status, {"title": exc.title, "detail": exc.detail})

    def do_GET(self) -> None:
        if self.path in ("/", "/index.html"):
            self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/apps":
            self._run(lambda: {"items": apps()})
        else:
            self._send(404, {"title": "Not found"})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        if length > 64_000:
            self._send(413, {"title": "Too large"})
            return
        try:
            req = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self._send(400, {"title": "Invalid JSON"})
            return
        if self.path == "/api/chat":
            self._run(chat, req)
        elif self.path == "/api/vote":
            self._run(vote, req)
        elif self.path == "/api/end":
            self._run(end, req)
        else:
            self._send(404, {"title": "Not found"})

    def log_message(self, fmt: str, *args: Any) -> None:  # method and path only: no message text in the log
        if self.path == "/api/apps" and args[1:2] == ("200",):
            return  # the page polls the catalog every 5 s
        print(f"{self.command} {self.path.split('?')[0]} {args[1] if len(args) > 1 else ''}")


if __name__ == "__main__":
    print(f"Integration app on http://{HOST}:{PORT} (Forge: {FORGE_URL})")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
