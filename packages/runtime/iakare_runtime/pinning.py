"""Connect only to an address the SSRF guard checked (ADR-0058, BACKLOG M2-F3).

`check_endpoint` resolves a name and checks every address, but an HTTP client resolves the name again when it
connects, and DNS can answer something else the second time (rebinding). The transports here resolve once, check what
came back and connect to that address. The request keeps its `Host` header, and TLS keeps verifying the certificate
against the host name (SNI), so servers see the same request as before.

Two HTTP libraries are in use: httpx (providers, parser, reranker) and httpx2 (the MCP SDK). Both have the same
transport interface, so one implementation serves both.
"""

from __future__ import annotations

import asyncio
import ipaddress
import time
from typing import Any
from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass

import httpx
import httpx2

from iakare_runtime.netguard import DEFAULT_ALLOWED_PORTS, Resolver, checked_addresses, system_resolver
from iakare_runtime.tls import client_tls

MAX_ADDRESSES = 4  # tried in order when a connection fails


def environment_proxy(url: str) -> str | None:
    """The outbound proxy the environment sets for this URL, if any. Behind a proxy the platform does not connect to
    the endpoint: the proxy resolves the name, so the proxy is what must restrict destinations."""
    parts = urlsplit(url)
    proxies = getproxies()
    proxy = proxies.get(parts.scheme) or proxies.get("all")
    if not proxy or proxy_bypass(parts.netloc.rsplit("@", 1)[-1]):
        return None
    return proxy if "://" in proxy else f"http://{proxy}"


def _is_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


class _Pinned:
    """Transport behaviour shared by httpx and httpx2; `_lib` is the library and `_inner` its own transport."""

    _lib: Any

    def __init__(self, *, allow_private: bool, allowed_ports: frozenset[int], resolver: Resolver, inner: Any = None) -> None:
        self._allow_private = allow_private
        self._ports = allowed_ports
        self._resolver = resolver
        self._inner = inner or self._lib.AsyncHTTPTransport(verify=client_tls())

    async def handle_async_request(self, request: Any) -> Any:
        url = request.url
        port = url.port or (443 if url.scheme == "https" else 80)
        # Name resolution blocks: it runs in a thread, not on the event loop.
        found = await asyncio.to_thread(
            checked_addresses, url.host, port, allow_private=self._allow_private, allowed_ports=self._ports, resolver=self._resolver
        )
        # IPv4 first: a host with both kinds often serves, or is reachable, on IPv4 only.
        addresses = sorted(found, key=lambda a: ":" in a)[:MAX_ADDRESSES]
        extensions = dict(request.extensions)
        if not _is_literal(url.host):
            extensions["sni_hostname"] = url.raw_host.decode("ascii")
        timeouts = dict(extensions.get("timeout") or {})
        limit = timeouts.get("connect")
        started = time.monotonic()
        for left in range(len(addresses), 0, -1):
            if limit is not None:  # the addresses share one connect timeout
                extensions["timeout"] = timeouts | {"connect": max((limit - (time.monotonic() - started)) / left, 0.001)}
            target = url.copy_with(host=addresses[-left])
            pinned = self._lib.Request(request.method, target, headers=request.headers, stream=request.stream, extensions=dict(extensions))
            try:
                return await self._inner.handle_async_request(pinned)
            except (self._lib.ConnectError, self._lib.ConnectTimeout):  # nothing was sent: the next address is safe to try
                if left == 1:
                    raise
        raise self._lib.ConnectError("no address to connect to")

    async def aclose(self) -> None:
        await self._inner.aclose()


class PinnedTransport(_Pinned, httpx.AsyncBaseTransport):
    _lib = httpx


class PinnedTransport2(_Pinned, httpx2.AsyncBaseTransport):
    _lib = httpx2


def guarded_transport(
    url: str, *, allow_private: bool, allowed_ports: frozenset[int] = DEFAULT_ALLOWED_PORTS, resolver: Resolver = system_resolver
) -> httpx.AsyncBaseTransport:
    """A new transport for one client of a user-supplied endpoint: pinned, or through the environment's proxy."""
    if (proxy := environment_proxy(url)) is not None:
        return httpx.AsyncHTTPTransport(verify=client_tls(), proxy=proxy)
    return PinnedTransport(allow_private=allow_private, allowed_ports=allowed_ports, resolver=resolver)


def guarded_transport2(
    url: str, *, allow_private: bool, allowed_ports: frozenset[int] = DEFAULT_ALLOWED_PORTS, resolver: Resolver = system_resolver
) -> httpx2.AsyncBaseTransport:
    """`guarded_transport` for httpx2, the client of the MCP SDK."""
    if (proxy := environment_proxy(url)) is not None:
        return httpx2.AsyncHTTPTransport(verify=client_tls(), proxy=proxy)
    return PinnedTransport2(allow_private=allow_private, allowed_ports=allowed_ports, resolver=resolver)
