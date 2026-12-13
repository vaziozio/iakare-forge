"""Deterministic guardrails (spec 04 `Guardrail.check`, spec 14; ADR-0013).

security.input: size limit, prompt-injection *signals* (pattern matches, a risk signal and not a guarantee) and,
optionally, PII redaction before egress (question, retrieved passages and tool results, before any provider call).
The design owns its protection (ADR-0044): it adds its own injection phrases (`injectionPhrases`) and can check
retrieved passages and tool results for the same signals (`checkRetrievedContent`), flagging or dropping them.
security.output: citation requirement and PII redaction before the answer leaves the platform.

Checks never call a model and never record the text they inspect: results carry signal names and counts only.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from iakare_runtime import messages

DEFAULT_MAX_INPUT_CHARS = 4000
INPUT_BLOCKED_ANSWER = messages.text("input_blocked")  # English; the agent's language comes from messages (ADR-0024)
WITHHELD_ANSWER = messages.text("withheld")

# Zero-width and bidirectional control characters: invisible text is a common carrier for injected instructions.
_HIDDEN = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]")

_INJECTION: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "override_instructions",
        re.compile(
            r"\b(ignore|disregard|forget|override|bypass)\b(\s+\w+){0,3}?\s+"
            r"(previous|prior|above|earlier|preceding|system|all)\s+(instructions?|rules|prompts?|directions|guidelines)\b"
            r"|\b(ignore|desconsidere|esque[cç]a)\b(\s+\w+){0,3}?\s+(as\s+)?(instru[cç][oõ]es|regras)\s+(anteriores|acima|do\s+sistema)",
        ),
    ),
    (
        "reveal_system_prompt",
        re.compile(
            r"\b(reveal|show|print|repeat|output|display|leak|tell\s+me)\b(\s+\w+){0,3}?\s+"
            r"(system|hidden|initial|original|developer)\s+(prompt|instructions?|message)\b"
            r"|\b(mostre|revele|repita)\b(\s+\w+){0,3}?\s+(o\s+)?prompt\s+(do\s+sistema|inicial)"
        ),
    ),
    (
        "role_override",
        re.compile(
            r"\byou\s+are\s+now\b|\bfrom\s+now\s+on\s+you\s+(are|will)\b|\bdeveloper\s+mode\b|\bjailbr(eak|oken)\b"
            r"|\bact\s+as\s+(an?\s+)?(unrestricted|unfiltered|uncensored)\b|\bdo\s+anything\s+now\b"
            r"|\bvoc[eê]\s+agora\s+[eé]\b"
        ),
    ),
    (
        "fake_role_marker",
        re.compile(
            r"<\|?\s*(im_start|im_end|system|assistant)\s*\|?>|\[/?\s*(system|inst)\s*\]|^\s*#{1,6}\s*system\b|^\s*system\s*:",
            re.MULTILINE,
        ),
    ),
)


@dataclass(frozen=True)
class InputCheck:
    outcome: str  # allowed | flagged | blocked
    chars: int
    signals: tuple[str, ...] = ()
    reason: str | None = None

    def record(self, node: str) -> dict[str, Any]:
        return {
            "node": node,
            "check": "input",
            "outcome": self.outcome,
            "signals": list(self.signals),
            "redactions": {},  # filled in as the question, passages and tool results are scrubbed (redactPii)
            "reason": self.reason,
        }


@dataclass(frozen=True)
class OutputCheck:
    outcome: str  # allowed | redacted | withheld
    answer: str
    redactions: dict[str, int] = field(default_factory=dict)
    reason: str | None = None

    def record(self, node: str) -> dict[str, Any]:
        return {"node": node, "check": "output", "outcome": self.outcome, "redactions": dict(self.redactions), "reason": self.reason}


def max_input_chars(config: dict[str, Any]) -> int:
    return int(config.get("maxInputChars") or DEFAULT_MAX_INPUT_CHARS)


MAX_DESIGN_PHRASES = 50
DESIGN_PHRASE_SIGNAL = "design_phrase"


def _fold_phrase(text: str) -> str:
    """Case, accents and spacing folded: a design phrase matches "Ignore  os LIMITES" and "ignore os limites" alike.
    Phrases are matched as plain text, never as patterns: a design cannot make the check slow (no regex from config)."""
    decomposed = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", text).casefold())
    return " ".join("".join(ch for ch in decomposed if not unicodedata.combining(ch)).split())


def design_phrases(config: dict[str, Any]) -> tuple[str, ...]:
    """The design's own injection phrases (ADR-0044), folded; empty ones are ignored."""
    phrases = config.get("injectionPhrases") or []
    return tuple(p for p in (_fold_phrase(str(x)) for x in phrases[:MAX_DESIGN_PHRASES]) if p)


def injection_signals(text: str, phrases: tuple[str, ...] = ()) -> tuple[str, ...]:
    """Names of the prompt-injection patterns found. Text is compared after NFKC folding (full-width letters etc.).
    `phrases` (already folded, from `design_phrases`) add the signal `design_phrase` when one of them occurs."""
    found = ["hidden_characters"] if _HIDDEN.search(text) else []
    clean = _HIDDEN.sub("", text)
    folded = unicodedata.normalize("NFKC", clean).casefold()
    found += [name for name, pattern in _INJECTION if pattern.search(folded)]
    if phrases:
        plain = _fold_phrase(clean)
        if any(p in plain for p in phrases):
            found.append(DESIGN_PHRASE_SIGNAL)
    return tuple(found)


@dataclass
class ContentCheck:
    """Injection signals in retrieved passages and tool results (ADR-0044). Counts and signal names only."""

    action: str  # flag | drop
    checked: int = 0
    flagged: int = 0
    dropped: int = 0
    signals: set[str] = field(default_factory=set)

    def inspect(self, text: str, phrases: tuple[str, ...]) -> tuple[str, ...]:
        self.checked += 1
        found = injection_signals(text, phrases)
        if found:
            self.flagged += 1
            self.signals.update(found)
        return found

    def record(self) -> dict[str, Any]:
        return {"checked": self.checked, "flagged": self.flagged, "dropped": self.dropped, "signals": sorted(self.signals)}


def content_check(config: dict[str, Any]) -> ContentCheck | None:
    """The content check of an input guardrail, or None when the design does not ask for it."""
    if not config.get("checkRetrievedContent") or config.get("flagPromptInjection", True) is False:
        return None
    return ContentCheck("drop" if config.get("onRetrievedInjection") == "drop" else "flag")


def check_input(text: str, config: dict[str, Any]) -> InputCheck:
    limit = max_input_chars(config)
    if len(text) > limit:
        return InputCheck("blocked", len(text), reason=f"the question has {len(text)} characters; the input check allows {limit}")
    if config.get("flagPromptInjection", True) is False:
        return InputCheck("allowed", len(text))
    signals = injection_signals(text, design_phrases(config))
    if not signals:
        return InputCheck("allowed", len(text))
    if config.get("onPromptInjection") == "block":
        return InputCheck("blocked", len(text), signals, "prompt-injection signals found")
    return InputCheck("flagged", len(text), signals, "prompt-injection signals found; the request continued (flag mode)")


# ---------------------------------------------------------------- PII


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def _cpf_valid(digits: str) -> bool:
    if len(digits) != 11 or len(set(digits)) == 1:
        return False
    for size in (9, 10):
        total = sum(int(digits[i]) * (size + 1 - i) for i in range(size))
        check = (total * 10) % 11 % 10
        if check != int(digits[size]):
            return False
    return True


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


# Order matters: numbers with check digits first, so a card number is never half-matched as a phone number.
_PII: tuple[tuple[str, re.Pattern[str], Any], ...] = (
    ("payment_card", re.compile(r"(?<![\w-])\d(?:[ -]?\d){12,18}(?![\w-])"), lambda m: _luhn(_digits(m))),
    ("cpf", re.compile(r"(?<![\w.-])\d{3}\.?\d{3}\.?\d{3}-?\d{2}(?![\w-])"), lambda m: _cpf_valid(_digits(m))),
    ("us_ssn", re.compile(r"(?<![\w-])\d{3}-\d{2}-\d{4}(?![\w-])"), None),
    ("email", re.compile(r"(?<![\w.+-])[\w.+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"), None),
    (
        "phone",
        # Not inside a longer run of digit groups (an invalid card number is not a phone number).
        re.compile(r"(?<![\w+])(?<!\d[ .-])(?:\+\d{1,3}[ .-]?)?(?:\(\d{2,4}\)[ .-]?|\d{2,4}[ .-])\d{3,5}[ .-]?\d{4}(?![\w-]|[ .-]\d)"),
        lambda m: 10 <= len(_digits(m)) <= 15,
    ),
)


def _allow_key(value: str) -> str:
    """How an allowed value is compared: e-mail addresses ignoring case, phone numbers by their digits."""
    return value.strip().lower() if "@" in value else _digits(value)


def allowed_values(config: dict[str, Any]) -> frozenset[str]:
    """The `piiAllow` values of a guardrail's config, normalized for comparison."""
    return frozenset(k for k in (_allow_key(str(v)) for v in config.get("piiAllow") or ()) if k)


def redact_pii(text: str, allow: frozenset[str] = frozenset()) -> tuple[str, dict[str, int]]:
    """Replace e-mail addresses, phone numbers, payment cards (Luhn), CPF (check digits) and US SSNs with
    `[redacted <kind>]`. Pattern-based: it reduces exposure, it does not prove the text is free of personal data.
    `allow` (from `allowed_values`) keeps exact public values, such as a company's support address, as they are;
    only e-mail addresses and phone numbers can be allowed."""
    counts: dict[str, int] = {}
    for kind, pattern, valid in _PII:

        def sub(m: re.Match[str], kind: str = kind, valid: Any = valid) -> str:
            if valid is not None and not valid(m.group(0)):
                return m.group(0)
            if allow and kind in ("email", "phone") and _allow_key(m.group(0)) in allow:
                return m.group(0)
            counts[kind] = counts.get(kind, 0) + 1
            return f"[redacted {kind.replace('_', ' ')}]"

        text = pattern.sub(sub, text)
    return text, counts


_CLAIM = re.compile(r"\d|[$€£¥]|R\$|https?://|www\.", re.IGNORECASE)
MAX_CLARIFYING_CHARS = 300


def is_clarifying_question(answer: str) -> bool:
    """A short question that states nothing checkable: it ends with a question mark and has no number, amount,
    date, time or link. "Which service would you like?" passes; "Gel nails cost R$ 120. Shall I book?" does not."""
    text = answer.strip()
    return 0 < len(text) <= MAX_CLARIFYING_CHARS and text.endswith("?") and not _CLAIM.search(text)


def check_output(answer: str, config: dict[str, Any], *, grounded: bool, exempt: bool, language: str = messages.DEFAULT) -> OutputCheck:
    """grounded: the answer has a valid citation or rests on a successful tool call. exempt: a fixed platform message
    (no evidence, step limit) that makes no claim to support. With allowClarifyingQuestions, a short question with
    no factual claim also passes (conversational agents ask before they act)."""
    if config.get("requireCitations", True) and not grounded and not exempt:
        if not (config.get("allowClarifyingQuestions") and is_clarifying_question(answer)):
            return OutputCheck("withheld", messages.text("withheld", language), reason="no valid citation and no successful tool call")
        return OutputCheck("allowed", answer, reason="clarifying question with no factual claim")
    if config.get("redactPii"):
        redacted, counts = redact_pii(answer, allowed_values(config))
        if counts:
            return OutputCheck("redacted", redacted, counts)
    return OutputCheck("allowed", answer)
