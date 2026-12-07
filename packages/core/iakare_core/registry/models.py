"""Component manifest contract (spec 04, 13, 17). Manifests are data; they never execute code."""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from iakare_core.ir.models import DeploymentMode, EdgeKind, Identifier

SemanticType = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9]*(\.[a-z0-9]+)*\.v\d+$")]
ComponentName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]*(\.[a-z0-9][a-z0-9-]*)+$")]
SemVer = Annotated[str, StringConstraints(pattern=r"^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?$")]


class ComponentStatus(StrEnum):
    planned = "planned"
    experimental = "experimental"
    implemented = "implemented"


class Category(StrEnum):
    entrypoint = "entrypoint"
    agent = "agent"
    workflow = "workflow"
    toolkit = "toolkit"
    source = "source"
    parser = "parser"
    chunker = "chunker"
    embedding = "embedding"
    vector_store = "vector_store"
    ingestion = "ingestion"
    retriever = "retriever"
    reranker = "reranker"
    memory = "memory"
    guardrail = "guardrail"
    cache = "cache"
    model = "model"
    model_gateway = "model_gateway"
    telemetry = "telemetry"
    observability = "observability"
    dataset = "dataset"
    evaluator = "evaluator"
    policy = "policy"
    output = "output"
    alert = "alert"
    ci_gate = "ci_gate"
    storage = "storage"


class PortSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: Identifier
    direction: Literal["input", "output"]
    type: SemanticType
    kind: EdgeKind = EdgeKind.data
    cardinality: Literal["one", "many"] = "many"
    required: bool = False
    sensitivity: Literal["public", "internal", "confidential", "secret"] = "internal"
    protocol: Literal["sync", "async", "stream"] = "sync"
    description: str | None = None


class ConfigFallback(BaseModel):
    """A documented default used when a readiness key is left empty, so a design can run before it is tuned.

    The design is never rewritten: validation reports the fallback as info, and the runtime records the
    effective value on every run. Values must be checked against the provider's official documentation.
    """

    model_config = ConfigDict(extra="forbid")

    key: str
    value: str | int | float | bool
    whenProvider: str | None = Field(default=None, description="Applies only when config.provider equals this value.")
    source: str = Field(description="Official documentation page the value was checked against.")
    verifiedOn: date


class Constraints(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requiresAnyInput: list[Identifier] = Field(default_factory=list)
    requiredExampleFields: list[str] = Field(default_factory=list)
    readinessRequired: list[str] = Field(
        default_factory=list, description="Config keys that must be non-null for the node to be 'configured'."
    )
    fallbacks: list[ConfigFallback] = Field(default_factory=list)

    def fallback_for(self, key: str, config: dict[str, Any]) -> ConfigFallback | None:
        """The fallback for an empty readiness key, or None when the key is set or no fallback applies."""
        if config.get(key) not in (None, ""):
            return None
        for fb in self.fallbacks:
            if fb.key == key and (fb.whenProvider is None or fb.whenProvider == config.get("provider")):
                return fb
        return None


class DataHandling(BaseModel):
    model_config = ConfigDict(extra="forbid")

    maySendToJudge: list[str] = Field(default_factory=list)
    requiresEgressConsent: bool = False
    egress: Literal["none", "external", "configurable"] = "none"


class ComponentManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: ComponentName
    version: SemVer
    category: Category
    displayName: str
    description: str
    documentationUrl: str | None = None
    capabilities: list[str] = Field(default_factory=list)
    ports: list[PortSpec] = Field(default_factory=list)
    configSchema: dict[str, Any] = Field(default_factory=lambda: {"type": "object"})
    credentialSchema: dict[str, Any] = Field(default_factory=lambda: {"type": "object", "properties": {}, "additionalProperties": False})
    deploymentModes: list[DeploymentMode] = Field(min_length=1)
    supportedRegions: list[str] | None = None
    constraints: Constraints = Field(default_factory=Constraints)
    healthProbe: Literal["none", "adapter_defined", "http"] = "none"
    adapterVersion: SemVer | None = None
    compatibilityVersion: str = "v2alpha1"
    license: str = "TBD-before-release"
    dataHandling: DataHandling = Field(default_factory=DataHandling)
    status: ComponentStatus = ComponentStatus.planned
    executable: bool = False
    targetMilestone: str | None = None

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.version}"

    def port(self, port_id: str) -> PortSpec | None:
        return next((p for p in self.ports if p.id == port_id), None)

    def credential_names(self) -> set[str]:
        props = self.credentialSchema.get("properties", {})
        return set(props) if isinstance(props, dict) else set()

    @model_validator(mode="after")
    def _check(self) -> ComponentManifest:
        ids = [p.id for p in self.ports]
        if len(ids) != len(set(ids)):
            raise ValueError(f"{self.id}: duplicate port ids")
        if self.executable and self.status == ComponentStatus.planned:
            raise ValueError(f"{self.id}: planned components cannot be executable")
        for name in self.constraints.requiresAnyInput:
            port = self.port(name)
            if port is None or port.direction != "input":
                raise ValueError(f"{self.id}: requiresAnyInput references unknown input port {name!r}")
        return self


class TemplateParameter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: Identifier
    description: str = ""
    default: Any = None


class SubgraphTemplate(BaseModel):
    """A reusable subgraph (spec 13, 15). Pure data; instantiated by copying into the stack."""

    model_config = ConfigDict(extra="forbid")

    id: ComponentName
    version: SemVer
    displayName: str
    description: str
    capabilities: list[str] = Field(default_factory=list)
    parameters: list[TemplateParameter] = Field(default_factory=list)
    # The body is a SubgraphInstance-shaped mapping without the instance id.
    body: dict[str, Any]

    @property
    def ref(self) -> str:
        return f"{self.id}@{self.version}"
