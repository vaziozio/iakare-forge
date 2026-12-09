"""Which tables carry a tenant (ADR-0032), derived from the models: every one of them is under row-level security
on PostgreSQL (migration 0010 lists the same names; a test keeps the two equal)."""

from __future__ import annotations

from iakare_api.models import Base

TENANT_TABLES: tuple[str, ...] = tuple(sorted(t.name for t in Base.metadata.sorted_tables if "tenant_id" in t.c))
