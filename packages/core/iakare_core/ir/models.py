"""Architecture IR v2alpha1 (spec 03 + 13). Pydantic models are the canonical definition."""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Annotated, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

API_VERSION_V2: Final = "iakare-forge/v2alpha1"
API_VERSION_V1 = "evalmesh.io/v1alpha1"
# Same schema as v2alpha1, published under the project's former name; read and rewritten, never written (ADR-0008).
API_VERSION_V2_LEGACY: Final = "evalmesh.io/v2alpha1"

ID_PATTERN = r"^[A-Za-z][A-Za-z0-9_-]{0,63}$"
COMPONENT_REF_PATTERN = r"^[a-z][a-z0-9-]*(\.[a-z0-9][a-z0-9-]*)+@\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?$"
SECRET_REF_PATTERN = r"^secret://[a-z0-9][a-z0-9._/-]{0,199}$"  # noqa: S105 - reference format, not a secret

Identifier = Annotated[str, StringConstraints(pattern=ID_PATTERN)]
ComponentRefStr = Annotated[str, StringConstraints(pattern=COMPONENT_REF_PATTERN)]
SecretRef = Annotated[str, StringConstraints(pattern=SECRET_REF_PATTERN)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class EdgeKind(StrEnum):
    data = "data"
    dependency = "dependency"
    control = "control"
    telemetry = "telemetry"


class DeploymentMode(StrEnum):
    existing = "existing"
    local = "local"
    managed = "managed"


class Metadata(_Strict):
    name: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    id: str | None = None
    project: str | None = None
    environment: str = "development"
    revision: int = Field(default=0, ge=0)
    description: str | None = Field(default=None, max_length=2000)


class LayoutEntry(_Strict):
    x: float = 0.0
    y: float = 0.0
    collapsed: bool | None = None


class Endpoint(_Strict):
    node: Identifier
    port: Identifier


class Node(_Strict):
    id: Identifier
    componentRef: ComponentRefStr
    label: str | None = Field(default=None, max_length=120)
    deploymentMode: DeploymentMode = DeploymentMode.local
    config: dict[str, Any] = Field(default_factory=dict)
    credentialRefs: dict[Identifier, SecretRef] = Field(default_factory=dict)
    enabled: bool = True


class Edge(_Strict):
    id: Identifier
    source: Endpoint
    target: Endpoint
    kind: EdgeKind = EdgeKind.data


class PublicPort(_Strict):
    """Maps a port exposed by a subgraph instance to internal ports.

    Input public ports may fan out to several internal targets; output public ports map to exactly one.
    """

    id: Identifier
    direction: Literal["input", "output"]
    targets: list[Endpoint] = Field(min_length=1)


class ParameterBinding(_Strict):
    """Propagates a subgraph parameter into ``targets`` given as ``<innerNode>.<configKey>``."""

    parameter: Identifier
    targets: list[Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_-]*\.[A-Za-z][A-Za-z0-9_]*$")]] = Field(min_length=1)


class SubgraphInstance(_Strict):
    id: Identifier
    label: str | None = Field(default=None, max_length=120)
    templateRef: ComponentRefStr | None = None
    publicPorts: list[PublicPort] = Field(default_factory=list)
    parameters: dict[Identifier, Any] = Field(default_factory=dict)
    parameterBindings: list[ParameterBinding] = Field(default_factory=list)
    requiredCapabilities: list[str] = Field(default_factory=list)
    nodes: list[Node] = Field(default_factory=list)
    edges: list[Edge] = Field(default_factory=list)
    subgraphs: list[SubgraphInstance] = Field(default_factory=list)
    layout: dict[str, LayoutEntry] = Field(default_factory=dict)


class Entrypoint(_Strict):
    id: Identifier
    node: Identifier
    port: Identifier


class Policy(_Strict):
    id: Identifier
    rule: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,99}$")]
    params: dict[str, Any] = Field(default_factory=dict)


class ProvenanceChange(_Strict):
    """One planner adjustment applied to the wizard's template (ADR-0015): what changed, from what, and why."""

    target: str = Field(max_length=120)  # "feature.releaseGate" or "<node>.<key>"
    before: Any = None
    after: Any = None
    why: str = Field(default="", max_length=300)


class Provenance(_Strict):
    origin: str = "manual"
    planner: str | None = None
    migratedFrom: str | None = None
    notes: list[str] = Field(default_factory=list)
    tailoredBy: str | None = Field(default=None, max_length=120)  # planner model whose adjustments were applied
    adjustments: list[ProvenanceChange] = Field(default_factory=list, max_length=40)


class StackSpec(_Strict):
    apiVersion: Literal["iakare-forge/v2alpha1"] = API_VERSION_V2
    kind: Literal["StackSpec"] = "StackSpec"
    metadata: Metadata
    requirements: dict[str, Any] = Field(default_factory=dict)
    nodes: list[Node] = Field(default_factory=list)
    edges: list[Edge] = Field(default_factory=list)
    subgraphs: list[SubgraphInstance] = Field(default_factory=list)
    entrypoints: list[Entrypoint] = Field(default_factory=list)
    policies: list[Policy] = Field(default_factory=list)
    runtime: dict[str, Any] = Field(default_factory=dict)
    layout: dict[str, LayoutEntry] = Field(default_factory=dict)
    provenance: Provenance = Field(default_factory=Provenance)

    @field_validator("apiVersion", mode="before")
    @classmethod
    def _rename_legacy_api_version(cls, v: object) -> object:
        # Drafts/revisions stored before the rename still load; they are written back under the new name.
        return API_VERSION_V2 if v == API_VERSION_V2_LEGACY else v

    @field_validator("nodes", "edges", "subgraphs", "entrypoints", "policies")
    @classmethod
    def _limit_size(cls, value: list[Any]) -> list[Any]:
        if len(value) > 2000:
            raise ValueError("too many items (max 2000)")
        return value


def parse_component_ref(ref: str) -> tuple[str, str]:
    """Split ``name@version``."""
    if not re.match(COMPONENT_REF_PATTERN, ref):
        raise ValueError(f"invalid component reference: {ref!r}")
    name, version = ref.split("@", 1)
    return name, version
