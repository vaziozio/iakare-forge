"""The replies the platform writes itself, in the agent's language (ADR-0024).

Every key has a text in every language (tested). A new language is one entry per key here plus its name in
`LANGUAGE_NAMES`; the agent manifest lists the codes it accepts.
"""

from __future__ import annotations

DEFAULT = "en"
LANGUAGE_NAMES = {"en": "English", "pt-BR": "Brazilian Portuguese"}

_TEXT: dict[str, dict[str, str]] = {
    "no_evidence": {
        "en": "I could not find this in the documents available to you.",
        "pt-BR": "Não encontrei isso nos documentos disponíveis para você.",
    },
    "input_blocked": {
        "en": "This request was blocked by the input check. Rephrase the question and try again.",
        "pt-BR": "Esta mensagem foi bloqueada pela verificação de entrada. Reformule a pergunta e tente de novo.",
    },
    "withheld": {
        "en": "I could not support this answer with the documents or tools available, so it was withheld.",
        "pt-BR": "Não consegui sustentar esta resposta com os documentos ou ferramentas disponíveis, então ela foi retida.",
    },
    "cost_limit": {
        "en": "I stopped here because this request reached the agent's cost limit.",
        "pt-BR": "Parei aqui porque este pedido atingiu o limite de custo do agente.",
    },
    "step_limit": {
        "en": "I could not finish this request within the agent's step limit.",
        "pt-BR": "Não consegui concluir este pedido dentro do limite de passos do agente.",
    },
    # A decision on an action that was not applied (ADR-0024): nothing was done, and the model is not called.
    "action_handled": {
        "en": "That action was already handled, so nothing new was done.",
        "pt-BR": "Essa ação já foi tratada, então nada novo foi feito.",
    },
    "action_expired": {
        "en": "That action expired before it was confirmed, so nothing was done. Ask for it again if you still want it.",
        "pt-BR": "Essa ação expirou antes de ser confirmada, então nada foi feito. Peça de novo se ainda quiser.",
    },
    "action_none": {
        "en": "There is no pending action to confirm or decline in this conversation, so nothing was done.",
        "pt-BR": "Não há nenhuma ação pendente para confirmar ou recusar nesta conversa, então nada foi feito.",
    },
}


def language_of(config: dict[str, object]) -> str:
    """The agent's language, or the default when unset or unknown."""
    value = str(config.get("language") or DEFAULT)
    return value if value in LANGUAGE_NAMES else DEFAULT


def text(key: str, language: str = DEFAULT) -> str:
    texts = _TEXT[key]
    return texts.get(language) or texts[DEFAULT]


def keys() -> tuple[str, ...]:
    return tuple(_TEXT)


def languages_of(key: str) -> tuple[str, ...]:
    return tuple(_TEXT[key])


def is_no_evidence(answer: str) -> bool:
    """A no-evidence reply in any language: a model may answer in English despite the setting."""
    stripped = answer.strip()
    return any(stripped.startswith(t) for t in _TEXT["no_evidence"].values())


def refusal_key(reason: str) -> str:
    """Which fixed reply fits why a decision was not applied (the action store's reason)."""
    if reason.startswith("it expired"):
        return "action_expired"
    if reason.startswith("it was already handled"):
        return "action_handled"
    return "action_none"


def reply_in(language: str) -> str | None:
    """The system-prompt line asking the model to reply in the agent's language; None for the default."""
    if language == DEFAULT:
        return None
    return f"Reply in {LANGUAGE_NAMES[language]}, whatever the language of the sources or tool results."
