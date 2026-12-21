from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure, from_http_status
from iakare_runtime.netguard import check_endpoint
from iakare_runtime.secrets import SecretBackendUnavailable, SecretCipher, validate_ref


def test_secret_roundtrip_and_redaction():
    cipher = SecretCipher([Fernet.generate_key().decode()])
    sealed = cipher.seal("sk-test-value")
    assert b"sk-test-value" not in sealed.ciphertext + sealed.wrapped_key
    assert "sk-test" not in repr(sealed)
    assert cipher.open(sealed) == "sk-test-value"


def test_secret_rotation_keeps_values_readable():
    old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    sealed = SecretCipher([old]).seal("v")
    both = SecretCipher([new, old])
    rotated = both.rotate(sealed)
    assert SecretCipher([new]).open(rotated) == "v"
    with pytest.raises(RuntimeFailure) as exc:
        SecretCipher([new]).open(sealed)
    assert exc.value.code == ErrorCode.unauthenticated


def test_secret_backend_requires_valid_key_and_bounds():
    with pytest.raises(SecretBackendUnavailable):
        SecretCipher.from_setting(None)
    with pytest.raises(SecretBackendUnavailable):
        SecretCipher(["not-a-fernet-key"])
    cipher = SecretCipher([Fernet.generate_key().decode()])
    for bad in ("", "x" * 8193):
        with pytest.raises(ValueError):
            cipher.seal(bad)
    assert validate_ref("secret://app/gemini-api-key")
    with pytest.raises(ValueError):
        validate_ref("sk-plain-key")


def _resolver(mapping):
    return lambda host, port: mapping[host]


@pytest.mark.parametrize(
    ("url", "addresses", "allow_private", "ok"),
    [
        ("https://api.example.com/v1", ["93.184.216.34"], False, True),
        ("http://ollama.local:11434/v1", ["192.168.1.20"], True, True),
        ("http://ollama.local:11434/v1", ["192.168.1.20"], False, False),
        ("http://localhost:8000/v1", ["127.0.0.1"], False, False),
        ("http://meta.example:80/", ["169.254.169.254"], True, False),
        ("http://mapped.example:80/", ["::ffff:169.254.169.254"], True, False),
        ("http://linklocal.example:80/", ["fe80::1"], True, False),
        ("http://zero.example:80/", ["0.0.0.0"], True, False),
        ("http://mixed.example:80/", ["93.184.216.34", "10.0.0.5"], False, False),
        # Loopback is loopback in IPv6 too, though Python also calls ::1 reserved (its /8 is IANA-reserved).
        ("http://localhost:8000/v1", ["127.0.0.1", "::1"], True, True),
        ("http://localhost:8000/v1", ["127.0.0.1", "::1"], False, False),
        ("http://v6only.example:8000/v1", ["::1"], True, True),
        ("http://v6only.example:8000/v1", ["::1"], False, False),
        ("http://unspecified.example:80/", ["::"], True, False),
        ("http://reserved.example:80/", ["240.0.0.1"], True, False),
        ("http://multicast.example:80/", ["ff02::1"], True, False),
    ],
)
def test_ssrf_guard_matrix(url, addresses, allow_private, ok):
    host = url.split("//", 1)[1].split("/", 1)[0].split(":")[0]
    call = lambda: check_endpoint(url, allow_private=allow_private, resolver=_resolver({host: addresses}))  # noqa: E731
    if ok:
        assert call().startswith("http")
    else:
        with pytest.raises(RuntimeFailure) as exc:
            call()
        assert exc.value.code == ErrorCode.forbidden


@pytest.mark.parametrize(("allow_private", "ok"), [(True, True), (False, False)])
def test_an_ipv6_loopback_literal_follows_the_private_setting(allow_private, ok):
    url = "http://[::1]:8000/v1"
    if ok:
        assert check_endpoint(url, allow_private=True).startswith("http://[::1]")
    else:
        with pytest.raises(RuntimeFailure, match="private endpoints are disabled"):
            check_endpoint(url, allow_private=False)


@pytest.mark.parametrize(
    "url",
    ["ftp://x.example/", "http://user:pw@x.example/", "https://x.example/v1?key=1", "http://x.example:22/", "http:///nohost"],
)
def test_ssrf_guard_rejects_malformed(url):
    with pytest.raises(RuntimeFailure):
        check_endpoint(url, allow_private=True, resolver=lambda h, p: ["93.184.216.34"])


@pytest.mark.parametrize(
    ("status", "code", "retryable"),
    [
        (401, ErrorCode.unauthenticated, False),
        (403, ErrorCode.forbidden, False),
        (404, ErrorCode.not_found, False),
        (429, ErrorCode.rate_limited, True),
        (500, ErrorCode.unavailable, True),
        (503, ErrorCode.unavailable, True),
        (504, ErrorCode.timeout, True),
        (400, ErrorCode.invalid_input, False),
    ],
)
def test_http_status_mapping(status, code, retryable):
    failure = from_http_status(status, "p", "req-1")
    assert (failure.code, failure.retryable, failure.provider_request_id) == (code, retryable, "req-1")


# ---------------------------------------------------------------- factory: the only place secrets are dereferenced


def test_factory_builds_each_provider_and_requires_credentials():
    from iakare_runtime.factory import embedding_fingerprint, embedding_kind, model_kind, provider_for
    from iakare_runtime.providers.gemini import GeminiProvider
    from iakare_runtime.providers.http_providers import AnthropicProvider, OpenAIProvider

    lookups: list[str] = []

    def secrets(ref: str) -> str:
        lookups.append(ref)
        return "value"

    refs = {"api": "secret://app/k"}
    assert isinstance(provider_for("gemini", {}, refs, secrets, allow_private_endpoints=False), GeminiProvider)
    assert isinstance(provider_for("openai", {}, refs, secrets, allow_private_endpoints=False), OpenAIProvider)
    assert isinstance(provider_for("anthropic", {}, refs, secrets, allow_private_endpoints=False), AnthropicProvider)
    assert lookups == ["secret://app/k"] * 3
    with pytest.raises(RuntimeFailure) as exc:
        provider_for("gemini", {}, {}, secrets, allow_private_endpoints=False)
    assert exc.value.code == ErrorCode.unauthenticated
    with pytest.raises(RuntimeFailure, match="baseUrl"):
        provider_for("openai-compatible", {}, {}, secrets, allow_private_endpoints=True)
    local = provider_for("openai-compatible", {"baseUrl": "http://127.0.0.1:11434/v1"}, {}, secrets, allow_private_endpoints=True)
    assert isinstance(local, OpenAIProvider) and local.compatible
    with pytest.raises(RuntimeFailure) as exc:
        provider_for("openai-compatible", {"baseUrl": "http://127.0.0.1:11434/v1"}, {}, secrets, allow_private_endpoints=False)
    assert exc.value.code == ErrorCode.forbidden
    with pytest.raises(RuntimeFailure):
        provider_for("mystery", {}, refs, secrets, allow_private_endpoints=False)
    assert model_kind("model.openai-compatible@0.1.0") == "openai-compatible"
    with pytest.raises(RuntimeFailure):
        model_kind("vector.qdrant@0.1.0")
    with pytest.raises(RuntimeFailure):
        embedding_kind({"provider": "anthropic"})
    assert embedding_fingerprint({"provider": "gemini", "modelId": "e", "dimensions": 768}) == "gemini:e:768"
