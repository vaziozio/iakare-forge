"""Long-term memory per customer in the database (ADR-0041): the store the runtime reads and writes, the data
subject's access and erasure (LGPD arts. 18 II and VI), and the TTL purge.

The customer is never stored as given: `subject_hash` is an HMAC of the design, a namespace and the channel's customer
id, with a key derived from the secrets master key. Evaluation runs use their own namespace, so a golden case that
names a real customer id never reads or writes that customer's facts.

With a secrets master key every fact is sealed at rest like a secret (ADR-0043): a data key per fact, wrapped by the
master key, so the database never holds the text, and a design may allow identifiers in facts (`allowedPii`).
Without one, facts are stored in plain text and the store says so (`encrypts=False`): no identifier is then accepted.
"""

from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from iakare_api.db import release
from iakare_api.models import CustomerFact, Stack, utcnow
from iakare_core.plugins.contracts import ErrorCode
from iakare_runtime.errors import RuntimeFailure
from iakare_runtime.longterm import Fact
from iakare_runtime.secrets import SealedSecret, SecretCipher

LIVE, EVAL = "live", "eval"


def subject_hash(key: bytes | None, stack_id: str, subject: str, namespace: str = LIVE) -> str:
    message = f"customer-fact:{stack_id}:{namespace}:{subject.strip()}".encode()
    if key is None:  # no master key (dev without secrets): still never the plain id
        return hashlib.sha256(message).hexdigest()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def _fact(row: CustomerFact, cipher: SecretCipher | None) -> Fact:
    if row.ciphertext is not None and row.wrapped_key is not None:
        if cipher is None:
            raise RuntimeFailure(ErrorCode.unavailable, "sealed customer facts need IAKARE_SECRETS_MASTER_KEY")
        text = cipher.open(SealedSecret(wrapped_key=row.wrapped_key, ciphertext=row.ciphertext))
    else:
        text = row.text or ""
    return Fact(row.id, text, row.created_at, row.expires_at)


class DbFacts:
    """`iakare_runtime.longterm.FactStore` over `customer_facts`, for one design and namespace. Reads release the
    connection (no connection is held during model calls); a confirmed fact is committed at once, like the action
    that stored it."""

    def __init__(
        self, session: Session, stack: Stack, key: bytes | None, namespace: str = LIVE, *, cipher: SecretCipher | None = None
    ) -> None:
        self.session, self.stack, self.key, self.namespace, self.cipher = session, stack, key, namespace, cipher
        self.encrypts = cipher is not None

    def _hash(self, subject: str) -> str:
        return subject_hash(self.key, self.stack.id, subject, self.namespace)

    def facts(self, subject: str, now: datetime) -> list[Fact]:
        rows = self.session.scalars(
            select(CustomerFact)
            .where(CustomerFact.stack_id == self.stack.id, CustomerFact.subject_hash == self._hash(subject), CustomerFact.expires_at > now)
            .order_by(CustomerFact.created_at)
        ).all()
        out = [_fact(r, self.cipher) for r in rows]
        release(self.session)
        return out

    def add(self, subject: str, text: str, now: datetime, ttl_days: int) -> Fact:
        row = CustomerFact(
            tenant_id=self.stack.tenant_id,
            stack_id=self.stack.id,
            subject_hash=self._hash(subject),
            created_at=now,
            expires_at=now + timedelta(days=ttl_days),
        )
        if self.cipher is not None:
            sealed = self.cipher.seal(text)
            row.wrapped_key, row.ciphertext = sealed.wrapped_key, sealed.ciphertext
        else:
            row.text = text
        self.session.add(row)
        self.session.commit()
        return Fact(row.id, text, row.created_at, row.expires_at)


def list_for(session: Session, stack: Stack, key: bytes | None, subject: str, cipher: SecretCipher | None = None) -> list[Fact]:
    """Every stored fact of one customer in this design, opened, expired ones included until the purge removes them."""
    h = subject_hash(key, stack.id, subject)
    rows = session.scalars(select(CustomerFact).where(CustomerFact.stack_id == stack.id, CustomerFact.subject_hash == h))
    return [_fact(r, cipher) for r in rows]


def erase(session: Session, stack: Stack, key: bytes | None, subject: str) -> int:
    h = subject_hash(key, stack.id, subject)
    result = session.execute(delete(CustomerFact).where(CustomerFact.stack_id == stack.id, CustomerFact.subject_hash == h))
    return int(getattr(result, "rowcount", 0) or 0)


def erase_one(session: Session, stack: Stack, fact_id: str) -> int:
    result = session.execute(delete(CustomerFact).where(CustomerFact.stack_id == stack.id, CustomerFact.id == fact_id))
    return int(getattr(result, "rowcount", 0) or 0)


def purge(session: Session, tenant: str, *, now: datetime | None = None) -> int:
    """Delete one tenant's expired facts (the TTL already hides them from reads; this removes the rows)."""
    result = session.execute(delete(CustomerFact).where(CustomerFact.tenant_id == tenant, CustomerFact.expires_at <= (now or utcnow())))
    session.commit()
    return int(getattr(result, "rowcount", 0) or 0)
