"""API DTOs (camelCase on the wire)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from iakare_core.harness.diagnostics import ValidationReport
from iakare_core.ir.diff import StackDiff


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)


class ProjectOut(_Out):
    id: str
    name: str
    description: str | None
    status: Literal["active", "inactive"]
    createdAt: datetime


class ProjectStatusUpdate(BaseModel):
    status: Literal["active", "inactive"]


class StackCreate(BaseModel):
    projectId: str
    name: str | None = Field(default=None, max_length=120)
    document: dict[str, Any] | None = None


class DraftUpdate(BaseModel):
    document: dict[str, Any]


class StackOut(BaseModel):
    id: str
    projectId: str
    name: str
    draft: dict[str, Any]
    draftVersion: int
    semanticHash: str
    latestRevision: int
    updatedAt: datetime


class StackSummary(BaseModel):
    id: str
    projectId: str
    name: str
    draftVersion: int
    latestRevision: int
    updatedAt: datetime


class RevisionCreate(BaseModel):
    message: str | None = Field(default=None, max_length=500)


class RevisionOut(BaseModel):
    stackId: str
    revision: int
    semanticHash: str
    contentHash: str
    registryVersion: str
    message: str | None
    createdAt: datetime
    content: dict[str, Any] | None = None
    created: bool = True


class RevisionDiff(StackDiff):
    """A semantic diff between two versions of one stack (ADR-0035)."""

    fromRevision: int
    toRevision: int | None  # None: the server draft


class ImportRequest(BaseModel):
    projectId: str
    content: str = Field(max_length=1_000_000)
    format: Literal["auto", "yaml", "json"] = "auto"
    name: str | None = Field(default=None, max_length=120)


class ImportResult(BaseModel):
    stack: StackOut
    migrationNotes: list[str]
    validation: ValidationReport


class ValidationRequest(BaseModel):
    stackId: str | None = None
    revision: int | None = None
    document: dict[str, Any] | None = None


class ValidationOut(BaseModel):
    id: str | None
    stackId: str | None
    revision: int | None
    report: ValidationReport


class InstantiateRequest(BaseModel):
    instanceId: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")
    parameters: dict[str, Any] = Field(default_factory=dict)
