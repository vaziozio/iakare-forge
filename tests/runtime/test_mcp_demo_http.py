"""The demo MCP server over real Streamable HTTP (uvicorn on a free local port): bearer token, DNS-rebinding host
check, discovery and a read call through the same client the runtime uses."""

from __future__ import annotations

import asyncio
import socket
import threading
import time
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
import uvicorn

from iakare_core.plugins.contracts import ErrorCode
from iakare_mcp_demo.server import build_app
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.providers.base import ToolCall
from iakare_runtime.tools.mcp_toolkit import McpToolkit

TOKEN = "demo-token-for-tests"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def server_url() -> Iterator[str]:
    port = _free_port()
    config = uvicorn.Config(build_app(allowed_hosts=["127.0.0.1:*"], token=TOKEN), host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def test_health_is_open_and_mcp_requires_the_token(server_url):
    assert httpx.get(f"{server_url}/health").json() == {"status": "ok"}
    assert httpx.post(f"{server_url}/mcp", json={}).status_code == 401
    wrong_host = httpx.post(f"{server_url}/mcp", json={}, headers={"Authorization": f"Bearer {TOKEN}", "Host": "evil.example:80"})
    assert wrong_host.status_code in (403, 421)  # DNS-rebinding protection of the SDK


def test_toolkit_over_http_discovers_and_calls(server_url):
    async def go() -> Any:
        async with McpToolkit("tools", f"{server_url}/mcp", {"allowedTools": ["get_order_status"]}, bearer=TOKEN) as tk:
            offered = [t.name for t in await tk.tools()]
            return offered, await tk.call(ToolCall("1", "get_order_status", {"order_id": "A1003"}))

    offered, outcome = run(go())
    assert offered == ["get_order_status"]
    assert outcome.status == "ok" and '"status": "delivered"' in outcome.content


@pytest.mark.parametrize("bearer", [None, "wrong-token"])
def test_missing_or_wrong_token_is_unauthenticated(server_url, bearer):
    async def go() -> None:
        async with McpToolkit("tools", f"{server_url}/mcp", {"timeoutMs": 2000}, bearer=bearer) as tk:
            await tk.discover()

    with pytest.raises(RuntimeFailure) as exc:
        run(go())
    assert exc.value.code == ErrorCode.unauthenticated and TOKEN not in exc.value.message
