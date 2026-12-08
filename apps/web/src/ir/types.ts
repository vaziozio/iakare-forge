// Hand-maintained mirror of packages/schemas (ADR-0006). Keep in sync with iakare_core.ir.models.

export type EdgeKind = "data" | "dependency" | "control" | "telemetry";
export type DeploymentMode = "existing" | "local" | "managed";
export type Direction = "input" | "output";

export interface Endpoint {
  node: string;
  port: string;
}

export interface IRNode {
  id: string;
  componentRef: string;
  label?: string | null;
  deploymentMode: DeploymentMode;
  config: Record<string, unknown>;
  credentialRefs: Record<string, string>;
  enabled: boolean;
}

export interface IREdge {
  id: string;
  source: Endpoint;
  target: Endpoint;
  kind: EdgeKind;
}

export interface LayoutEntry {
  x: number;
  y: number;
  collapsed?: boolean | null;
}

export interface PublicPort {
  id: string;
  direction: Direction;
  targets: Endpoint[];
}

export interface ParameterBinding {
  parameter: string;
  targets: string[];
}

export interface Container {
  nodes: IRNode[];
  edges: IREdge[];
  subgraphs: SubgraphInstance[];
  layout: Record<string, LayoutEntry>;
}

export interface SubgraphInstance extends Container {
  id: string;
  label?: string | null;
  templateRef?: string | null;
  publicPorts: PublicPort[];
  parameters: Record<string, unknown>;
  parameterBindings: ParameterBinding[];
  requiredCapabilities: string[];
}

export interface Policy {
  id: string;
  rule: string;
  params: Record<string, unknown>;
}

export interface StackSpec extends Container {
  apiVersion: "iakare-forge/v2alpha1";
  kind: "StackSpec";
  metadata: {
    name: string;
    id?: string | null;
    project?: string | null;
    environment: string;
    revision: number;
    description?: string | null;
  };
  requirements: Record<string, unknown>;
  entrypoints: { id: string; node: string; port: string }[];
  policies: Policy[];
  runtime: Record<string, unknown>;
  provenance: {
    origin: string;
    planner?: string | null;
    migratedFrom?: string | null;
    notes: string[];
    /** Planner model whose adjustments were applied to the wizard template (ADR-0015). */
    tailoredBy?: string | null;
    adjustments?: { target: string; before?: unknown; after?: unknown; why: string }[];
  };
}

export interface PortSpec {
  id: string;
  direction: Direction;
  type: string;
  kind: EdgeKind;
  cardinality: "one" | "many";
  required: boolean;
  description?: string | null;
}

export type ComponentStatus = "planned" | "experimental" | "implemented";

export interface JsonSchema {
  type?: string | string[];
  enum?: unknown[];
  properties?: Record<string, JsonSchema>;
  required?: string[];
  items?: JsonSchema;
  minimum?: number;
  maximum?: number;
  default?: unknown;
  description?: string;
  format?: string;
  pattern?: string;
  maxLength?: number;
  additionalProperties?: boolean | JsonSchema;
}

export interface ComponentManifest {
  id: string;
  version: string;
  category: string;
  displayName: string;
  description: string;
  documentationUrl?: string | null;
  capabilities: string[];
  ports: PortSpec[];
  configSchema: JsonSchema;
  credentialSchema: JsonSchema;
  deploymentModes: DeploymentMode[];
  constraints: {
    requiresAnyInput: string[];
    requiredExampleFields: string[];
    readinessRequired: string[];
    /** Documented defaults used at run time when a readiness key is empty. */
    fallbacks: ConfigFallback[];
  };
  license: string;
  dataHandling: { egress: "none" | "external" | "configurable"; requiresEgressConsent: boolean; maySendToJudge: string[] };
  status: ComponentStatus;
  executable: boolean;
  targetMilestone?: string | null;
}

export interface SubgraphTemplate {
  id: string;
  version: string;
  displayName: string;
  description: string;
  capabilities: string[];
  parameters: { id: string; description: string; default: unknown }[];
  body: Omit<SubgraphInstance, "id" | "templateRef" | "parameters"> & Partial<SubgraphInstance>;
}

export type Severity = "blocker" | "warning" | "info";
export type NodeState = "configured" | "pending" | "invalid" | "disabled";

export interface Diagnostic {
  id: string;
  ruleId: string;
  severity: Severity;
  status: "fail" | "unknown";
  message: string;
  remediation: string;
  nodeIds: string[];
  edgeIds: string[];
  path?: string | null;
}

export interface ValidationReport {
  status: "passed" | "passed_with_warnings" | "blocked";
  semanticHash: string | null;
  registryVersion: string;
  observedAt: string;
  counts: Record<Severity, number>;
  diagnostics: Diagnostic[];
  nodeStates: Record<string, NodeState>;
  executable: boolean;
  notes: string[];
}

export const KNOWN_POLICY_RULES = [
  "enforce_document_acl",
  "deny_unapproved_writes",
  "require_explicit_consent_for_external_payloads",
  "redact_payloads",
  "fail_closed_on_missing_evidence",
] as const;

export interface ConfigFallback {
  key: string;
  value: string | number | boolean;
  whenProvider?: string | null;
  source: string;
  verifiedOn: string;
}
