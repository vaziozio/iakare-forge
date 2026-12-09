"""parser.http client (ADR-0033) against TEST-ONLY transports: the contract, its failures and the endpoint guard."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.ingest.remote import HttpParser

PUBLIC = lambda host, port: ["93.184.216.34"]  # noqa: E731 - a resolver that never touches DNS
TOKEN = "parser-token-value-never-logged-0123456789"


def _parser(handler: Any, **kw: Any) -> HttpParser:
    return HttpParser(
        "http://parser.example",
        mime_types=frozenset({"text/csv"}),
        resolver=PUBLIC,
        allowed_ports=frozenset({80}),
        transport=httpx.MockTransport(handler),
        **kw,
    )


def _run(parser: HttpParser, data: bytes = b"a,b\n1,2\n", mime: str = "text/csv") -> Any:
    return asyncio.run(parser.parse(data, mime, "imdb movies 2011.csv"))


def _fails(parser: HttpParser, **kw: Any) -> RuntimeFailure:
    with pytest.raises(RuntimeFailure) as info:
        _run(parser, **kw)
    return info.value


def test_bytes_type_name_and_token_go_out_and_pages_come_back():
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(url=str(request.url), headers=dict(request.headers), body=request.content)
        pages = [{"number": 1, "text": "  Overview \n\n\n\n line "}, {"number": 3, "text": "Top"}, {"number": 4, "text": "   "}]
        return httpx.Response(200, json={"parser": "imdb-year@1", "pages": pages, "warning": None, "extra": "ignored"})

    result = _run(_parser(handler, token=TOKEN))
    assert seen["url"] == "http://parser.example/parse" and seen["body"] == b"a,b\n1,2\n"
    assert seen["headers"]["content-type"] == "text/csv" and seen["headers"]["x-iakare-filename"] == "imdb%20movies%202011.csv"
    assert seen["headers"]["authorization"] == f"Bearer {TOKEN}"
    assert result.parser == "imdb-year@1"
    assert [(p.number, p.text) for p in result.parsed.pages] == [(1, "Overview\n\nline"), (3, "Top")]  # empty page dropped
    assert result.parsed.total_pages == 4


def test_a_rejection_is_final_and_its_detail_is_sanitized():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"detail": f"bad file 'secret row text' with {TOKEN}"})

    err = _fails(_parser(handler, token=TOKEN))
    assert err.code == ErrorCode.invalid_input and not err.retryable
    assert "HTTP 422" in err.message and TOKEN not in err.message and "secret row text" not in err.message


@pytest.mark.parametrize(
    ("handler", "code"),
    [
        (lambda r: httpx.Response(503, text="down"), ErrorCode.unavailable),
        (lambda r: httpx.Response(429), ErrorCode.rate_limited),
        (lambda r: (_ for _ in ()).throw(httpx.ConnectTimeout("slow")), ErrorCode.timeout),
        (lambda r: (_ for _ in ()).throw(httpx.ConnectError("refused")), ErrorCode.unavailable),
    ],
)
def test_outages_are_retryable(handler: Any, code: ErrorCode):
    err = _fails(_parser(handler))
    assert err.code == code and err.retryable


@pytest.mark.parametrize(
    ("reply", "message"),
    [
        (httpx.Response(302, headers={"Location": "http://169.254.169.254/"}), "redirect"),
        (httpx.Response(200, text="not json"), "breaks the contract"),
        (httpx.Response(200, json={"parser": "x", "pages": [{"number": 2, "text": "a"}, {"number": 2, "text": "b"}]}), "must increase"),
        (httpx.Response(200, json={"parser": "x", "pages": [{"number": 1, "text": "  "}]}), "no text"),
        (httpx.Response(200, json={"parser": "bad name with spaces", "pages": [{"number": 1, "text": "a"}]}), "invalid parser name"),
        (httpx.Response(200, json={"parser": "x", "pages": [{"number": 1, "text": "a" * 2000}]}), "more than 1000 characters"),
        (httpx.Response(200, content=json.dumps({"parser": "x", "pages": [{"number": 1, "text": "a" * 200_000}]})), "too large"),
    ],
)
def test_replies_that_break_the_contract_fail_without_retry(reply: httpx.Response, message: str):
    err = _fails(_parser(lambda r: reply, max_chars=1000))
    assert message in err.message and not err.retryable


def test_types_the_node_does_not_list_never_leave():
    calls: list[httpx.Request] = []
    err = _fails(_parser(lambda r: calls.append(r) or httpx.Response(200)), mime="application/pdf")
    assert err.code == ErrorCode.unsupported and not calls


def test_the_endpoint_guard_runs_before_every_request():
    private = HttpParser(
        "http://parser.example",
        mime_types=frozenset({"text/csv"}),
        resolver=lambda host, port: ["10.0.0.7"],
        allowed_ports=frozenset({80}),
        transport=httpx.MockTransport(lambda r: httpx.Response(200)),
    )
    err = _fails(private)
    assert err.code == ErrorCode.forbidden and "private" in err.message
