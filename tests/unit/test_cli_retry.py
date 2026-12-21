"""The CLI's requests: one key per idempotent request, sent again only when no answer came (ADR-0059)."""

from __future__ import annotations

import pytest

from iakare_core.eval_cli import RETRY_WAITS_S, Api, ApiError, Unanswered


class _Flaky:
    """Fails with these outcomes in order (an exception to raise, or a status and body), then answers 201."""

    def __init__(self, *outcomes: object) -> None:
        self.outcomes, self.calls = list(outcomes), []

    def __call__(self, method: str, url: str, body: bytes | None, ctype: str | None, extra: dict[str, str]) -> tuple[int, bytes]:
        self.calls.append(extra)
        outcome = self.outcomes.pop(0) if self.outcomes else (201, b'{"ok": true}')
        if isinstance(outcome, Exception):
            raise outcome
        return outcome  # type: ignore[return-value]


def _api(transport: _Flaky, waits: list[float]) -> Api:
    return Api("http://api.test", transport, sleep=waits.append)


def test_an_unanswered_idempotent_request_is_sent_again_with_the_same_key():
    transport, waits = _Flaky(Unanswered("reset"), (502, b"Bad Gateway")), []
    assert _api(transport, waits).call("POST", "/x", {}, idempotent=True) == {"ok": True}
    assert len({c["Idempotency-Key"] for c in transport.calls}) == 1 and len(transport.calls) == 3
    assert waits == list(RETRY_WAITS_S)


def test_it_gives_up_after_the_last_wait():
    transport, waits = _Flaky(*[Unanswered("down")] * 5), []
    with pytest.raises(Unanswered):
        _api(transport, waits).call("POST", "/x", {}, idempotent=True)
    assert len(transport.calls) == len(RETRY_WAITS_S) + 1


@pytest.mark.parametrize("answer", [(500, b'{"title": "boom"}'), (502, b'{"title": "Bad gateway from the API"}'), (409, b"{}")])
def test_an_answer_from_the_api_is_never_sent_again(answer):
    transport = _Flaky(answer)
    with pytest.raises(ApiError):
        _api(transport, []).call("POST", "/x", {}, idempotent=True)
    assert len(transport.calls) == 1


def test_other_requests_carry_no_key_and_are_not_sent_again():
    transport = _Flaky(Unanswered("reset"))
    with pytest.raises(Unanswered):
        _api(transport, []).call("POST", "/app-keys", {})
    assert transport.calls == [{}]
