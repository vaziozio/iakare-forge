"""The platform's fixed replies in the agent's language (ADR-0024)."""

from __future__ import annotations

from iakare_runtime import messages, rag
from iakare_runtime.executor import _previous
from iakare_runtime.providers.base import ChatMessage


def test_every_reply_has_a_text_in_every_language() -> None:
    for key in messages.keys():  # noqa: SIM118 (a module function, not a dict)
        assert set(messages.languages_of(key)) == set(messages.LANGUAGE_NAMES), key
        assert all(messages.text(key, lang).strip() for lang in messages.LANGUAGE_NAMES)


def test_language_falls_back_to_english_and_no_evidence_is_recognised_in_any_language() -> None:
    assert messages.language_of({}) == "en" and messages.language_of({"language": "xx"}) == "en"
    assert messages.language_of({"language": "pt-BR"}) == "pt-BR"
    assert messages.is_no_evidence("  " + messages.text("no_evidence", "pt-BR") + " [1]")
    assert messages.is_no_evidence(rag.NO_EVIDENCE) and not messages.is_no_evidence("Sim, fazemos.")


def test_refusals_map_to_their_reply() -> None:
    assert messages.refusal_key("it was already handled (executed)") == "action_handled"
    assert messages.refusal_key("it expired; ask for it again") == "action_expired"
    assert messages.refusal_key("there is no such action in this conversation") == "action_none"


def test_the_prompt_asks_for_the_language_only_when_it_is_not_the_default() -> None:
    english = rag.system_prompt(retrieval=True, tools=True)
    assert rag.NO_EVIDENCE in english and "Reply in" not in english
    portuguese = rag.system_prompt(retrieval=True, tools=False, language="pt-BR")
    assert messages.text("no_evidence", "pt-BR") in portuguese and rag.NO_EVIDENCE not in portuguese
    assert portuguese.endswith("Reply in Brazilian Portuguese, whatever the language of the sources or tool results.")


def test_previous_exchange_for_the_judge() -> None:
    history = [ChatMessage("user", "amanhã 10h?"), ChatMessage("assistant", "Confirma?")]
    assert _previous(history) == ("amanhã 10h?", "Confirma?") and _previous([]) is None
