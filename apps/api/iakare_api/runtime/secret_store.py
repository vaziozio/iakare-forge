"""Write-only secret store over SecretCipher (ADR-0010). Values are decrypted only inside lookup() for adapters."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from iakare_api.db import release
from iakare_api.models import SecretRow, utcnow
from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.factory import SecretLookup
from iakare_runtime.secrets import SealedSecret, SecretCipher


def put_secret(session: Session, tenant: str, cipher: SecretCipher, ref: str, value: str) -> tuple[SecretRow, bool]:
    """Create or replace. Returns the row and whether it was created."""
    sealed = cipher.seal(value)
    row = session.scalar(select(SecretRow).where(SecretRow.tenant_id == tenant, SecretRow.ref == ref))
    if row is None:
        row = SecretRow(tenant_id=tenant, ref=ref, wrapped_key=sealed.wrapped_key, ciphertext=sealed.ciphertext)
        session.add(row)
        session.flush()
        return row, True
    row.wrapped_key, row.ciphertext, row.updated_at = sealed.wrapped_key, sealed.ciphertext, utcnow()
    return row, False


def delete_secret(session: Session, tenant: str, ref: str) -> str | None:
    """Returns the deleted row id, or None when absent."""
    row = session.scalar(select(SecretRow).where(SecretRow.tenant_id == tenant, SecretRow.ref == ref))
    if row is None:
        return None
    session.delete(row)
    return row.id


def list_refs(session: Session, tenant: str) -> list[SecretRow]:
    return list(session.scalars(select(SecretRow).where(SecretRow.tenant_id == tenant).order_by(SecretRow.ref)))


def stored_refs(session: Session, tenant: str, refs: set[str]) -> set[str]:
    if not refs:
        return set()
    return set(session.scalars(select(SecretRow.ref).where(SecretRow.tenant_id == tenant, SecretRow.ref.in_(refs))))


def make_lookup(session: Session, tenant: str, cipher: SecretCipher | None) -> SecretLookup:
    def lookup(ref: str) -> str:
        if cipher is None:
            raise RuntimeFailure(ErrorCode.unavailable, "secret backend is not configured (IAKARE_SECRETS_MASTER_KEY)", retryable=False)
        row = session.scalar(select(SecretRow).where(SecretRow.tenant_id == tenant, SecretRow.ref == ref))
        release(session)
        if row is None:
            raise RuntimeFailure(ErrorCode.unauthenticated, f"credential {ref} is not set: add it in the Run panel")
        return cipher.open(SealedSecret(row.wrapped_key, row.ciphertext))

    return lookup
