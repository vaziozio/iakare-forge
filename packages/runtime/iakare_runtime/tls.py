"""One TLS context for every outbound HTTP client of the runtime.

Building a client's default context loads the CA bundle from disk: ~130-140 ms of CPU on the event loop each time
(measured 2026-12-12, Windows, httpx 0.29.0). The runtime made a new client per model call, per embedding call, per
parser call and per MCP session, so 50 simultaneous conversations spent ~13 s with the event loop blocked. The context
is built once and shared: `ssl.SSLContext` is safe to use from several clients, threads and event loops, and it is the
same verification as before (httpx's defaults, including `SSL_CERT_FILE` / `SSL_CERT_DIR` from the environment).
"""

from __future__ import annotations

import ssl
import threading

import httpx

_lock = threading.Lock()
_context: ssl.SSLContext | None = None


def client_tls() -> ssl.SSLContext:
    """The shared verifying context (certificate and host name checked), built on first use."""
    global _context  # noqa: PLW0603 - a process-wide cache, built once
    if _context is None:
        with _lock:
            if _context is None:
                _context = httpx.create_ssl_context()
    return _context
