"""Long-term memory per customer in the database (ADR-0041): the store the runtime reads and writes, the data
subject's access and erasure (LGPD arts. 18 II and VI), and the TTL purge.

The customer is never stored as given: `subject_hash` is an HMAC of the design, a namespace and the channel's customer
id, with a key derived from the secrets master key. Evaluation runs use their own namespace, so a golden case that
names a real customer id never reads or writes that customer's facts.
"""

from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from iakare_api.db import release
from iakare_api.models import CustomerFact, Stack, utcnow
from iakare_runtime.longterm import Fact

LIVE, EVAL = "live", "eval"


def subject_hash(key: bytes | None, stack_id: str, subject: str, namespace: str = LIVE) -> str:
    message = f"customer-fact:{stack_id}:{namespace}:{subject.strip()}".encode()
    if key is None:  # no master key (dev without secrets): still never the plain id
        return hashlib.sha256(message).hexdigest()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def _fact(row: CustomerFact) -> Fact:
    return Fact(row.id, row.text, row.created_at, row.expires_at)


class DbFacts:
    """`iakare_runtime.longterm.FactStore` over `customer_facts`, for one design and namespace. Reads release the
    connection (no connection is held during model calls); a confirmed fact is committed at once, like the action
    that stored it."""

    def __init__(self, session: Session, stack: Stack, key: bytes | None, namespace: str = LIVE) -> None:
        self.session, self.stack, self.key, self.namespace = session, stack, key, namespace

    def _hash(self, subject: str) -> str:
        return subject_hash(self.key, self.stack.id, subject, self.namespace)

    def facts(self, subject: str, now: datetime) -> list[Fact]:
        rows = self.session.scalars(
            select(CustomerFact)
            .where(CustomerFact.stack_id == self.stack.id, CustomerFact.subject_hash == self._hash(subject), CustomerFact.expires_at > now)
            .order_by(CustomerFact.created_at)
        ).all()
        out = [_fact(r) for r in rows]
        release(self.session)
        return out

    def add(self, subject: str, text: str, now: datetime, ttl_days: int) -> Fact:
        row = CustomerFact(
            tenant_id=self.stack.tenant_id,
            stack_id=self.stack.id,
            subject_hash=self._hash(subject),
            text=text,
            created_at=now,
            expires_at=now + timedelta(days=ttl_days),
        )
        self.session.add(row)
        self.session.commit()
        return _fact(row)


def list_for(session: Session, stack: Stack, key: bytes | None, subject: str) -> list[CustomerFact]:
    """Every stored fact of one customer in this design, expired ones included until the purge removes them."""
    h = subject_hash(key, stack.id, subject)
    return list(session.scalars(select(CustomerFact).where(CustomerFact.stack_id == stack.id, CustomerFact.subject_hash == h)))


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
