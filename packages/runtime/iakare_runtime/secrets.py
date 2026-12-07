"""Envelope encryption for stored secrets (ADR-0010). Values never leave this module except to adapters."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from iakare_core.ir.models import SECRET_REF_PATTERN
from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure

_REF = re.compile(SECRET_REF_PATTERN)
MAX_SECRET_BYTES = 8192


class SecretBackendUnavailable(RuntimeError):
    pass


def validate_ref(ref: str) -> str:
    if not _REF.match(ref):
        raise ValueError("secret reference must look like secret://scope/name")
    return ref


@dataclass(frozen=True)
class SealedSecret:
    wrapped_key: bytes  # data key encrypted with a master key
    ciphertext: bytes  # value encrypted with the data key

    def __repr__(self) -> str:  # never print key material
        return "SealedSecret(<redacted>)"


class SecretCipher:
    """MultiFernet over master keys: the first key encrypts, all keys decrypt (rotation)."""

    def __init__(self, master_keys: Sequence[str]) -> None:
        keys = [k.strip() for k in master_keys if k.strip()]
        if not keys:
            raise SecretBackendUnavailable("no master key configured (IAKARE_SECRETS_MASTER_KEY)")
        try:
            self._master = MultiFernet([Fernet(k) for k in keys])
        except ValueError as exc:
            raise SecretBackendUnavailable("invalid master key format (expected Fernet key)") from exc

    @classmethod
    def from_setting(cls, value: str | None) -> SecretCipher:
        return cls((value or "").split(","))

    def seal(self, value: str) -> SealedSecret:
        raw = value.encode("utf-8")
        if not raw or len(raw) > MAX_SECRET_BYTES:
            raise ValueError(f"secret value must be 1..{MAX_SECRET_BYTES} bytes")
        data_key = Fernet.generate_key()
        return SealedSecret(wrapped_key=self._master.encrypt(data_key), ciphertext=Fernet(data_key).encrypt(raw))

    def open(self, sealed: SealedSecret) -> str:
        try:
            data_key = self._master.decrypt(sealed.wrapped_key)
            return Fernet(data_key).decrypt(sealed.ciphertext).decode("utf-8")
        except InvalidToken as exc:
            raise RuntimeFailure(ErrorCode.unauthenticated, "stored secret cannot be decrypted with the configured master key") from exc

    def rotate(self, sealed: SealedSecret) -> SealedSecret:
        """Re-wrap the data key with the current first master key; the value ciphertext is unchanged."""
        try:
            return SealedSecret(wrapped_key=self._master.rotate(sealed.wrapped_key), ciphertext=sealed.ciphertext)
        except InvalidToken as exc:
            raise RuntimeFailure(ErrorCode.unauthenticated, "stored secret cannot be decrypted with the configured master key") from exc
