"""The runtime's outbound clients share one TLS context (iakare_runtime.tls): a new default context per client
loaded the CA bundle each time, ~130 ms of CPU on the event loop per model call."""

from __future__ import annotations

import ssl
import time

from iakare_runtime.providers.http_providers import OpenAIProvider
from iakare_runtime.tls import client_tls


def test_one_shared_verifying_context():
    ctx = client_tls()
    assert ctx is client_tls()
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname


def test_a_provider_client_reuses_it_and_is_cheap_to_build():
    provider = OpenAIProvider("https://api.openai.com/v1", "k", compatible=False)
    client_tls()  # built once
    started = time.perf_counter()
    for _ in range(20):
        provider._client(10)
    per_client_ms = (time.perf_counter() - started) / 20 * 1000
    assert per_client_ms < 50, per_client_ms  # a fresh CA bundle load alone took ~130 ms
