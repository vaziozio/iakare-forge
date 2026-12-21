"""SSRF guard for user-supplied endpoints (spec 08, BACKLOG M2-3).

Checks scheme, credentials in URL, port, and every address the host resolves to. Link-local, cloud metadata,
multicast, unspecified and reserved ranges are always blocked; private/loopback ranges only when the deployment
explicitly allows private endpoints (self-hosted mode). Callers must also disable redirects and connect through
`iakare_runtime.pinning`, which opens the connection to an address checked here: DNS could answer something else to a
client that resolves the name again (rebinding, ADR-0058).
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable, Sequence
from urllib.parse import urlsplit

from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure

Resolver = Callable[[str, int], Sequence[str]]

METADATA_ADDRESSES = frozenset({"169.254.169.254", "fd00:ec2::254", "100.100.100.200"})
DEFAULT_ALLOWED_PORTS = frozenset({80, 443, 8000, 8080, 11434})


def system_resolver(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise RuntimeFailure(ErrorCode.invalid_input, "endpoint host does not resolve") from exc
    return sorted({str(info[4][0]) for info in infos})


def _blocked(addr: ipaddress.IPv4Address | ipaddress.IPv6Address, allow_private: bool) -> str | None:
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        return _blocked(addr.ipv4_mapped, allow_private)
    if str(addr) in METADATA_ADDRESSES:
        return "cloud metadata address"
    if addr.is_link_local:
        return "link-local address"
    if addr.is_loopback:  # before `is_reserved`: Python calls ::1 reserved too, as its /8 is IANA-reserved
        return None if allow_private else "private or loopback address (private endpoints are disabled)"
    if addr.is_multicast or addr.is_unspecified or addr.is_reserved:
        return "non-routable address"
    if addr.is_private and not allow_private:
        return "private or loopback address (private endpoints are disabled)"
    return None


def checked_addresses(
    host: str,
    port: int,
    *,
    allow_private: bool,
    allowed_ports: frozenset[int] = DEFAULT_ALLOWED_PORTS,
    resolver: Resolver = system_resolver,
) -> list[str]:
    """Every address of the host, all of them allowed, or RuntimeFailure(invalid_input/forbidden)."""
    if port not in allowed_ports:
        raise RuntimeFailure(ErrorCode.forbidden, f"port {port} is not allowed")
    try:
        literal: ipaddress.IPv4Address | ipaddress.IPv6Address | None = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    addresses = [str(literal)] if literal else list(resolver(host, port))
    if not addresses:
        raise RuntimeFailure(ErrorCode.invalid_input, "endpoint host does not resolve")
    for raw in addresses:
        reason = _blocked(ipaddress.ip_address(raw.split("%", 1)[0]), allow_private)
        if reason:
            raise RuntimeFailure(ErrorCode.forbidden, f"endpoint resolves to a blocked destination: {reason}")
    return addresses


def check_endpoint(
    url: str,
    *,
    allow_private: bool,
    allowed_ports: frozenset[int] = DEFAULT_ALLOWED_PORTS,
    resolver: Resolver = system_resolver,
) -> str:
    """Return the normalized base URL or raise RuntimeFailure(invalid_input/forbidden)."""
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https"):
        raise RuntimeFailure(ErrorCode.invalid_input, "endpoint must use http or https")
    if parts.username or parts.password:
        raise RuntimeFailure(ErrorCode.invalid_input, "credentials in the URL are not allowed; use a secret reference")
    if not parts.hostname:
        raise RuntimeFailure(ErrorCode.invalid_input, "endpoint has no host")
    if parts.query or parts.fragment:
        raise RuntimeFailure(ErrorCode.invalid_input, "endpoint must not contain a query or fragment")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as exc:
        raise RuntimeFailure(ErrorCode.invalid_input, "invalid port") from exc
    checked_addresses(parts.hostname, port, allow_private=allow_private, allowed_ports=allowed_ports, resolver=resolver)
    return f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/')}"
