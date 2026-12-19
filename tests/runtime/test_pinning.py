"""The SSRF guard's address is the one connected to (ADR-0058): real local servers, DNS simulated by the resolver."""

from __future__ import annotations

import asyncio
import ssl
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx
import httpx2
import pytest

from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime import pinning
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.factory import provider_for, toolkit_for
from iakare_runtime.pinning import PinnedTransport, PinnedTransport2, guarded_transport, guarded_transport2


class _Echo(BaseHTTPRequestHandler):
    def _answer(self) -> None:
        body = self.rfile.read(int(self.headers.get("content-length") or 0))
        self.server.seen.append((self.headers["host"], body))  # type: ignore[attr-defined]
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    do_GET = do_POST = _answer

    def log_message(self, *args: Any) -> None:
        pass


@pytest.fixture
def server(monkeypatch) -> Iterator[Any]:
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(pinning, "getproxies", dict)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Echo)
    srv.seen = []  # type: ignore[attr-defined]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


def _get(lib: Any, transport: Any, url: str, **kw: Any) -> Any:
    async def go() -> Any:
        async with lib.AsyncClient(transport=transport, timeout=5) as client:
            return await client.request("POST" if kw else "GET", url, **kw)

    return asyncio.run(go())


LIBS = [(httpx, guarded_transport), (httpx2, guarded_transport2)]


@pytest.mark.parametrize(("lib", "make"), LIBS, ids=["httpx", "httpx2"])
def test_the_connection_goes_to_the_checked_address_and_keeps_the_host_name(server, lib, make):
    port = server.server_port
    url = f"http://models.example.test:{port}/v1"  # a reserved name: it resolves nowhere but in this resolver
    transport = make(url, allow_private=True, allowed_ports=frozenset({port}), resolver=lambda h, p: ["127.0.0.1"])
    assert _get(lib, transport, url, content=b"hello").text == "ok"
    assert server.seen == [(f"models.example.test:{port}", b"hello")]


@pytest.mark.parametrize(("lib", "make"), LIBS, ids=["httpx", "httpx2"])
def test_a_name_that_changes_after_the_check_never_reaches_the_new_address(server, lib, make):
    """DNS rebinding: public when checked, loopback when connecting. The second answer is checked too."""
    port = server.server_port
    url = f"http://rebind.example.test:{port}/v1"
    transport = make(url, allow_private=False, allowed_ports=frozenset({port}), resolver=lambda h, p: ["127.0.0.1"])
    with pytest.raises(RuntimeFailure) as exc:
        _get(lib, transport, url)
    assert exc.value.code == ErrorCode.forbidden and server.seen == []


def test_one_resolution_per_request_and_the_next_address_when_one_refuses(server):
    port, calls = server.server_port, []

    def resolver(host: str, p: int) -> list[str]:
        calls.append(host)
        return ["127.0.0.3", "127.0.0.2", "127.0.0.1"]  # nothing listens on the first two

    url = f"http://many.example.test:{port}/"
    transport = guarded_transport(url, allow_private=True, allowed_ports=frozenset({port}), resolver=resolver)
    assert _get(httpx, transport, url, content=b"once").text == "ok"
    assert calls == ["many.example.test"] and server.seen == [(f"many.example.test:{port}", b"once")]


class _Recorder(httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if len(self.requests) == 1:
            raise httpx.ConnectTimeout("slow")
        return httpx.Response(200)


def test_the_addresses_share_the_connect_timeout_and_an_ipv6_address_is_a_valid_url():
    inner = _Recorder()
    transport = PinnedTransport(
        allow_private=True, allowed_ports=frozenset({443}), resolver=lambda h, p: ["2001:4860:4860::8888", "93.184.216.34"], inner=inner
    )
    assert _get(httpx, transport, "https://two.example.test/x").status_code == 200
    first, second = inner.requests
    assert (first.url.host, second.url.host) == ("93.184.216.34", "2001:4860:4860::8888")
    assert str(second.url) == "https://[2001:4860:4860::8888]/x"
    assert first.extensions["timeout"]["connect"] <= 2.5 and first.extensions["timeout"]["read"] == 5
    assert {r.headers["host"] for r in inner.requests} == {"two.example.test"}
    assert {r.extensions["sni_hostname"] for r in inner.requests} == {"two.example.test"}


def _certificate(tmp_path: Any, name: str) -> tuple[str, str]:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    cert_file, key_file = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return str(cert_file), str(key_file)


@pytest.mark.parametrize(("lib", "cls"), [(httpx, PinnedTransport), (httpx2, PinnedTransport2)], ids=["httpx", "httpx2"])
def test_tls_still_verifies_the_host_name(server, tmp_path, lib, cls):
    cert, key = _certificate(tmp_path, "models.example.test")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    port = server.server_port

    def transport() -> Any:
        inner = lib.AsyncHTTPTransport(verify=ssl.create_default_context(cafile=cert))
        return cls(allow_private=True, allowed_ports=frozenset({port}), resolver=lambda h, p: ["127.0.0.1"], inner=inner)

    assert _get(lib, transport(), f"https://models.example.test:{port}/").text == "ok"
    with pytest.raises(lib.ConnectError, match=r"(?i)certificate"):
        _get(lib, transport(), f"https://other.example.test:{port}/")


def test_an_environment_proxy_is_used_as_before(monkeypatch):
    monkeypatch.setattr(pinning, "getproxies", lambda: {"https": "http://proxy.example.test:3128", "http": "proxy.example.test:3128"})
    monkeypatch.setattr(pinning, "proxy_bypass", lambda host: host.startswith("internal."))
    assert pinning.environment_proxy("https://models.example.test/v1") == "http://proxy.example.test:3128"
    assert pinning.environment_proxy("http://models.example.test/v1") == "http://proxy.example.test:3128"
    assert pinning.environment_proxy("https://internal.example.test/v1") is None
    assert not isinstance(guarded_transport("https://models.example.test/v1", allow_private=False), PinnedTransport)
    assert isinstance(guarded_transport("https://internal.example.test/v1", allow_private=False), PinnedTransport)


def test_the_factory_pins_model_endpoints_and_mcp_servers(monkeypatch):
    monkeypatch.setattr(pinning, "getproxies", dict)
    config = {"baseUrl": "http://127.0.0.1:8000/mcp"}
    kw: dict[str, Any] = {"allow_private_endpoints": True}
    provider: Any = provider_for("openai-compatible", config, {}, lambda ref: "", **kw)
    toolkit: Any = toolkit_for("tools", config, {}, lambda ref: "", **kw)
    assert isinstance(provider._connect(), PinnedTransport) and isinstance(toolkit._connect(), PinnedTransport2)
