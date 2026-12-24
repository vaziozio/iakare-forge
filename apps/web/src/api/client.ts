// Thin typed client for /api/v1. Never sends or receives secret values: only secret:// references.
import type { ComponentManifest, Diagnostic, StackSpec, SubgraphTemplate, ValidationReport } from "../ir/types";
import { CLIENT_HEADER, CLIENT_VALUE, getMe, SESSION_ENDED, type Me } from "../auth";

export interface Problem {
  reasons?: { node: string; reason: string }[];
  code?: string;
  retryable?: boolean;
  /** Sanitized by the API: no quoted values, tokens or personal data patterns. */
  providerStatus?: number | null;
  providerCode?: string | null;
  providerMessage?: string | null;
  providerRequestId?: string | null;
  /** The failed run, whose steps GET /stacks/{id}/runs/{runId} returns. */
  runId?: string;
  type: string;
  title: string;
  status: number;
  detail?: string;
  correlationId?: string | null;
  diagnostics?: Diagnostic[];
  paths?: string[];
  errors?: { loc: string[]; msg: string }[];
  /** A rejected evaluation dataset: problems per line (1-based; 0 for the whole file). */
  lineErrors?: { line: number; message: string }[];
  currentDraftVersion?: number;
}

export class ApiError extends Error {
  readonly problem: Problem;
  constructor(problem: Problem) {
    super(problem.detail ? `${problem.title}: ${problem.detail}` : problem.title);
    this.problem = problem;
  }
}

export interface Project {
  id: string;
  name: string;
  description: string | null;
  /** ADR-0036: inactive projects are hidden from the project list; nothing of them is deleted. */
  status: "active" | "inactive";
  createdAt: string;
}

export interface StackOut {
  id: string;
  projectId: string;
  name: string;
  draft: StackSpec;
  draftVersion: number;
  semanticHash: string;
  latestRevision: number;
  updatedAt: string;
}

export interface StackSummary {
  id: string;
  projectId: string;
  name: string;
  draftVersion: number;
  latestRevision: number;
  updatedAt: string;
}

export interface RevisionOut {
  stackId: string;
  revision: number;
  semanticHash: string;
  contentHash: string;
  registryVersion: string;
  message: string | null;
  createdAt: string;
  created: boolean;
}

/** Semantic diff between two versions (ADR-0035). */
export type DiffItemKind = "architecture" | "node" | "edge" | "subgraph" | "entrypoint" | "policy" | "publicPort";
export type DiffOp = "added" | "removed" | "changed";

export interface DiffFieldChange {
  field: string;
  op: DiffOp;
  before?: unknown;
  after?: unknown;
}

export interface DiffItemChange {
  kind: DiffItemKind;
  op: DiffOp;
  id: string;
  path: string[];
  summary: string;
  fields: DiffFieldChange[];
}

export interface RevisionDiff {
  identical: boolean;
  beforeHash: string;
  afterHash: string;
  changes: DiffItemChange[];
  layoutChanged: boolean;
  provenanceChanged: boolean;
  fromRevision: number;
  /** null: the server draft. */
  toRevision: number | null;
}

export type UseCase = "chat" | "docs_qa" | "support_agent";
export type Provider = "gemini" | "openai" | "anthropic" | "self_hosted";
export type Priority = "cost" | "balanced" | "quality";
export type Sensitivity = "public" | "internal" | "confidential";

export interface WizardInput {
  name: string;
  useCase: UseCase;
  dataSensitivity: Sensitivity;
  modelProvider: Provider;
  priority: Priority;
  evaluation: boolean;
  expectedDailyUsers: number | null;
}

export type PlannerProvider = "gemini" | "openai" | "anthropic" | "openai-compatible" | "local";

/** One interpreted answer: how sure the planner is and whether the description said it. */
export interface InterpretedField<T> {
  value: T;
  confidence: "high" | "medium" | "low";
  origin: "stated" | "inferred";
}

export interface Interpretation {
  source: "llm" | "rules";
  planner: { provider: PlannerProvider; model: string | null; promptVersion: string } | null;
  rulesVersion: string;
  fallbackReason: string | null;
  repairs: number;
  validationErrors: string[];
  proposal: {
    requirements: {
      name?: string;
      useCase: InterpretedField<UseCase>;
      dataSensitivity?: InterpretedField<Sensitivity>;
      modelProvider?: InterpretedField<Provider>;
      priority?: InterpretedField<Priority>;
      evaluation?: InterpretedField<boolean>;
      expectedDailyUsers?: InterpretedField<number>;
    };
    suggestedTemplates: { template: "lean" | "balanced" | "robust"; why: string; adjust?: TemplateAdjustment }[];
    assumptions: string[];
    missingInputs: string[];
  };
  answers: WizardInput;
  /** Keyword matches in the description that point elsewhere than the planner's answer (deterministic check). */
  disagreements: { field: string; planner: string | number | boolean | null; rules: string | number | boolean }[];
  promptInjectionSignals: string[];
  dataSent: { to: PlannerProvider | null; egress: "none" | "local" | "external" };
  usage: { inputTokens: number | null; outputTokens: number | null; source: string };
  latencyMs: number;
  /** Several samples are voted item by item (ADR-0016); temperature is sent only where the provider honours it. */
  sampling: { requested: number; valid: number; failures: string[]; temperature: number | null; temperatureNote: string | null };
  consensus: Consensus | null;
  /** "cache": reused, no new call and no cost; "shared": joined an identical call in progress; "call"; "none": no model. */
  served: "cache" | "shared" | "call" | "none";
  limits: { callsLastMinute: number; tokensToday: number; callsPerMinute: number; dailyTokens: number };
}

export interface ConsensusItem {
  target: string;
  status: "unanimous" | "majority" | "median" | "single" | "no_majority" | "minority";
  kept: boolean;
  value?: unknown;
  proposals: unknown[];
  support: number;
  samples: number;
  resolvedBy: "planner" | "rules" | "template";
}

export interface Consensus {
  requested: number;
  samples: number;
  fields: ConsensusItem[];
  templates: ConsensusItem[];
  adjustments: ConsensusItem[];
}

/** Planner adjustments to one template; the server applies only what is allowed and reports the rest. */
export interface TemplateAdjustment {
  features?: Partial<Record<"inputGuard" | "outputGuard" | "memory" | "evaluation" | "releaseGate", boolean | null>>;
  featureReasons?: Record<string, string>;
  settings?: { node: string; key: string; value: unknown; why?: string }[];
}

/** Local profile of a file given to the wizard (ADR-0031): metadata only, plus the text extract for this browser. */
export interface UnitStats {
  unit: "paragraph" | "section" | "row" | "item";
  count: number;
  medianTokens: number;
  p90Tokens: number;
  maxTokens: number;
}

export interface FileProfile {
  version: string;
  filename: string;
  kind: "pdf" | "text" | "markdown" | "csv" | "json";
  bytes: number;
  pages: number;
  pagesWithText: number;
  characters: number;
  approxTokens: number;
  units: UnitStats;
  headings: number;
  headingsMethod: "markdown" | "heuristic" | "none";
  tables: number;
  tableRows: number;
  columns?: number | null;
  language: { value: string; method: string };
  piiSignals: Record<string, number>;
  promptInjectionSignals: string[];
  warnings: string[];
  extract: string;
  extractTruncated: boolean;
}

export type FileShape = Pick<FileProfile, "kind" | "units" | "headings" | "headingsMethod" | "tables">;

export interface ChunkingSuggestion {
  rules: string;
  chunkSize: number;
  overlap: number;
  basis: string;
  reasons: Record<string, string>;
  unsupported: string[];
  measured: boolean;
}

export interface AdjustmentReport {
  by: string;
  applied: { node: string; key: string; before: unknown; after: unknown; why: string }[];
  features: { feature: string; on: boolean; why: string }[];
  rejected: { target: string; reason: string }[];
  reverted: string | null;
}

export interface InterpretRequest {
  description: string;
  planner: {
    provider: PlannerProvider;
    modelId?: string | null;
    baseUrl?: string | null;
    credentialRef?: string | null;
    samples?: number | null;
  } | null;
  consent: boolean;
  answers?: WizardInput;
  /** Ask the planner again instead of reusing the cached interpretation. */
  refresh?: boolean;
}

export interface Candidate {
  id: "lean" | "balanced" | "robust";
  title: string;
  summary: string;
  recommended: boolean;
  stack: StackSpec;
  components: string[];
  rationale: string[];
  tradeoffs: string[];
  assumptions: string[];
  unknowns: string[];
  dataLeavesNetwork: boolean;
  validation: {
    status: string;
    blockers: number;
    warnings: number;
    pendingNodes: string[];
  };
  /** From the real runtime compiler: can this design run in this version (after filling needsConfig)? */
  execution?: { canRun: boolean; needsConfig: string[]; blockers: string[] } | null;
  /** Planner adjustments applied (and refused) on this design, when the answers came from a description. */
  adjustments?: AdjustmentReport | null;
}

// ---------------------------------------------------------------- runtime (M2)

export interface Reason {
  node: string;
  reason: string;
  component?: string;
}

export interface RuntimeStatus {
  revision: number | null;
  /** The release of the local environment (ADR-0028); null when none was applied. */
  release?: { revision: number; status: "applied" | "degraded" } | null;
  draftAhead: boolean;
  secretBackend: { configured: boolean; error: string | null };
  serving: {
    runnable: boolean;
    reasons: Reason[];
    notExecuted: Reason[];
    model?: string;
    retrieval?: boolean;
    memory?: boolean;
    toolkits?: string[];
    guardrails?: string[];
    /** The design's evaluator (ADR-0021): online scoring of a sample of real runs. */
    evaluation?: EvaluationStatus | null;
  };
  ingestion: { present: boolean; runnable: boolean; reasons: Reason[] };
  credentials: { ref: string; set: boolean }[];
  /** Empty settings that run with a documented default (never written back into the design). */
  defaults: { node: string; key: string; value: string | number | boolean; source: string }[];
  knowledge: {
    vectorNode: string;
    activeVersion: number | null;
    fingerprint: string | null;
    chunks: number;
    documents: Record<string, number>;
    /** Indexed documents parsed or chunked differently from the latest revision (M2-F2): a reindex re-chunks them. */
    staleDocuments: number;
    reindexing: boolean;
  } | null;
  vectorStore?: { reachable: boolean };
}

export interface KnowledgeDoc {
  id: string;
  filename: string;
  mime: string;
  sizeBytes: number;
  status: "queued" | "processing" | "indexed" | "failed";
  error: string | null;
  /** Indexed with a caveat, e.g. a PDF whose text layer is nearly empty. */
  warning: string | null;
  pages: number | null;
  chunks: number;
  visibility: "everyone" | "private";
  owner: string;
  revision: number;
  createdAt: string;
}

export interface Citation {
  n: number;
  chunkId: string;
  documentId: string;
  filename: string;
  page: number;
  score: number;
  text: string;
}

export interface Span {
  name: string;
  node: string | null;
  start_ms: number;
  duration_ms: number;
  status: string;
  attributes: Record<string, unknown>;
}

export interface InvokeResult {
  runId: string;
  revision: number;
  answer: string;
  citations: Citation[];
  invalidCitations: number[];
  noEvidence: boolean;
  model: string;
  usage: { inputTokens: number | null; outputTokens: number | null; source: string };
  /** Estimated from the dated price table (ADR-0022); usd is null with the reason when the model has no price. */
  cost?: CostEstimate;
  latencyMs: number;
  spans: Span[];
  principal: string;
  toolCalls: ToolCallRecord[];
  stopReason: "answered" | "no_evidence" | "max_steps" | "blocked" | "withheld" | "action_refused" | "cost_limit";
  guardrails: GuardrailRecord[];
  /** The conversation this run belongs to (created by the server when none was sent). */
  sessionId: string;
  /** sha256 of the agent's instructions, when it has some. */
  instructionsHash: string | null;
  /** A write the agent proposed, waiting for the user's confirmation (ADR-0017). */
  pendingAction: PendingAction | null;
  /** The user's decision on a pending action in this run, and what happened. */
  action: ActionOutcome | null;
}

export interface PendingAction {
  id: string;
  toolkit: string;
  tool: string;
  /** The model's arguments only; values the platform binds (e.g. a phone number) are not shown. */
  arguments: Record<string, unknown>;
  expiresAt: string;
}

export interface ActionOutcome {
  id: string | null;
  tool?: string;
  decision: "confirmed" | "declined";
  status: "executed" | "failed" | "rejected" | "refused";
  reason: string | null;
}

export interface InvokeOptions {
  /** A saved version; without it the request is served by the release (ADR-0028), or the latest version. */
  revision?: number;
  sessionId?: string;
  /** Values the channel knows for the conversation (bound to tool arguments, never sent to the model). */
  sessionValues?: Record<string, string>;
  decision?: { actionId: string; approve: boolean };
}

/** What a guardrail decided. Signal names and redaction counts only: the checked text is never returned twice. */
export interface GuardrailRecord {
  node: string;
  check: "input" | "output";
  outcome: "allowed" | "flagged" | "blocked" | "redacted" | "withheld";
  signals?: string[];
  redactions?: Record<string, number>;
  reason: string | null;
}

/** One tool call made (or refused) during a run. Arguments and results are never returned. */
export interface ToolCallRecord {
  step: number;
  tool: string;
  toolkit: string | null;
  status: "ok" | "blocked" | "error" | "timeout" | "pending";
  reason: string | null;
  durationMs: number;
  actionId?: string;
  /** Run because the user confirmed it. */
  confirmed?: boolean;
}

export interface DiscoveredTool {
  name: string;
  title: string | null;
  description: string;
  effect: "read" | "write" | "unknown";
  readOnlyHint: boolean | null;
  destructiveHint: boolean | null;
  schemaHash: string;
  inputSchema: Record<string, unknown>;
}

export interface DiscoveredModel {
  id: string;
  displayName: string | null;
  purposes: string[];
}

export interface Recommendation {
  planner: string;
  notice: string;
  candidates: Candidate[];
}

const API_UNREACHABLE: Problem = {
  type: "about:blank",
  title: "Iakare Forge API is not reachable",
  status: 0,
  detail: "Start the API (see docs/getting-started.md) and try again.",
};

/** The problem document of a failed response. A non-JSON 5xx comes from the dev proxy or nginx and means the API
 * process behind it is down (the Vite proxy even answers 502 with the status text "OK"). */
async function problemFrom(res: Response): Promise<Problem> {
  try {
    return (await res.json()) as Problem;
  } catch {
    return res.status >= 500
      ? { ...API_UNREACHABLE, status: res.status }
      : { type: "about:blank", title: res.statusText || "Request failed", status: res.status };
  }
}

/** A person with roles in several tenants works in the one /auth/me chose (the first; ADR-0054). */
function tenantHeader(): string | null {
  const me = getMe();
  return me?.tenant && (me.tenants?.length ?? 0) > 1 ? me.tenant : null;
}

/** A 401 to a signed-in studio means its session ended: the sign-in screen takes over (ADR-0054). */
function noticeSessionEnd(res: Response): void {
  if (res.status === 401 && getMe()?.mode === "oidc") window.dispatchEvent(new Event(SESSION_ENDED));
}

/** Members of the tenant (ADR-0055). */
export interface MemberPerson {
  userId: string;
  name: string | null;
  email: string | null;
  subject: string;
  lastSignInAt: string | null;
}
export interface MemberRole {
  id: string;
  role: "viewer" | "editor" | "operator" | "admin";
  projectId: string | null;
  projectName: string | null;
  grantedBy: string;
  grantedAt: string | null;
}
export interface Members {
  mode: "local" | "oidc";
  items: (MemberPerson & { roles: MemberRole[] })[];
  /** People who signed in and have no role; null when not listed (local mode, or several tenants). */
  waiting: MemberPerson[] | null;
  projects: { id: string; name: string }[];
}
export interface GrantRole {
  email?: string;
  userId?: string;
  role: MemberRole["role"];
  projectId: string | null;
}

/** Waits before sending an idempotent request again, after it got no answer (ADR-0059). */
export const IDEMPOTENT_RETRY_WAITS_MS = [500, 1500];

/** A new `Idempotency-Key`: 128 random bits, as hex (crypto.randomUUID needs a secure context, the studio may not). */
function newIdempotencyKey(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");
}

/** No answer from the API: the connection failed, or the proxy in front of it says the API is down or slow. The
 * request may have run, so only an idempotent one is sent again. */
function unanswered(res: Response): boolean {
  return (res.status === 502 || res.status === 504) && !(res.headers.get("content-type") ?? "").includes("json");
}

/** With `idempotent`, the request carries one key for all its attempts and is sent again when no answer came: the
 * API runs it at most once and gives the first answer to a repeat (ADR-0059). Only for endpoints that support the
 * key; the others refuse it. */
async function request<T>(path: string, init: RequestInit = {}, { idempotent = false } = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set(CLIENT_HEADER, CLIENT_VALUE);
  const tenant = tenantHeader();
  if (tenant && !headers.has("X-Iakare-Tenant")) headers.set("X-Iakare-Tenant", tenant);
  if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  if (idempotent) headers.set("Idempotency-Key", newIdempotencyKey());
  const waits = idempotent ? [...IDEMPOTENT_RETRY_WAITS_MS] : [];
  let res: Response;
  for (;;) {
    try {
      res = await fetch(path, { ...init, headers });
    } catch (err) {
      const wait = err instanceof DOMException && err.name === "AbortError" ? undefined : waits.shift();
      if (wait !== undefined) {
        await new Promise((resolve) => setTimeout(resolve, wait));
        continue;
      }
      // Network-level failure: the web server (and its /api proxy) is not reachable at all.
      throw new ApiError({ ...API_UNREACHABLE, detail: "The web server stopped responding. Restart it and reload the page." });
    }
    const wait = unanswered(res) ? waits.shift() : undefined;
    if (wait === undefined) break;
    await new Promise((resolve) => setTimeout(resolve, wait));
  }
  if (!res.ok) {
    noticeSessionEnd(res);
    throw new ApiError(await problemFrom(res));
  }
  const type = res.headers.get("content-type") ?? "";
  return (type.includes("json") ? await res.json() : await res.text()) as T;
}

const json = (body: unknown) => JSON.stringify(body);
const IDEMPOTENT = { idempotent: true };

/** ADR-0045: a monthly cost budget on a design, project or tenant, with this month's estimated spend. */
export type BudgetScope = "stack" | "project" | "tenant";
export interface BudgetAlert {
  kind: "threshold" | "forecast";
  threshold: number;
  spentUsd: number;
  limitUsd: number;
  projectedUsd: number | null;
  at: string;
}
export interface Budget {
  id: string;
  scope: BudgetScope;
  scopeId: string;
  monthlyUsd: number;
  onReach: "block" | "alert";
  thresholds: number[];
  timezone: string;
  period: string;
  spentUsd: number;
  usedFraction: number;
  withoutEstimate: number;
  projectedUsd: number | null;
  exhaustsOn: string | null;
  reached: boolean;
  estimated: boolean;
  updatedBy: string;
  updatedAt: string | null;
  alerts: BudgetAlert[];
}
export interface BudgetScopeRow {
  scope: BudgetScope;
  scopeId: string;
  name: string | null;
  readable: boolean;
  canEdit: boolean;
  budget: Budget | null;
}
export interface BudgetIn {
  scope: BudgetScope;
  scopeId: string;
  monthlyUsd: number;
  onReach: "block" | "alert";
  thresholds: number[];
  timezone: string;
}
export interface DriverRow {
  usd: number;
  runs: number;
  share: number;
  inputTokens?: number;
  outputTokens?: number;
  stackId?: string;
  name?: string | null;
  revision?: number;
  model?: string;
  source?: string;
}
export interface Opportunity {
  rule: string;
  severity: "high" | "medium" | "low";
  subject: Record<string, unknown>;
  evidence: Record<string, unknown>;
  suggestion: string;
}
export interface BudgetDrivers {
  budget: Budget;
  totalUsd: number;
  byDesign: DriverRow[];
  byVersion: DriverRow[];
  byModel: DriverRow[];
  bySource: DriverRow[];
  opportunities: Opportunity[];
}

/** Local mode: a model server on this machine configured by the operator (probe result, not a catalog). */
export interface LocalModels {
  configured: boolean;
  reachable?: boolean;
  chatModel?: string;
  embedModel?: string;
  missing?: string[];
  error?: string | null;
}

export interface EvaluationStatus {
  node: string;
  online: boolean;
  offReason: string | null;
  sampleRate: number;
  judged: string[];
  everyRun: string[];
  notMeasured: Record<string, string>;
  /** ADR-0023: `selfJudged` when no judge is set and the answering model judges its own answers. */
  judge: { node: string; component: string; model: string | null; selfJudged?: boolean } | null;
  /** Why the connected judge cannot be used (e.g. it is the answering model). */
  judgeProblem?: string | null;
  dailyJudgeCalls: number;
}

/** Estimated cost (ADR-0022): never a guessed price; `prices` is the price table date. */
export interface CostEstimate {
  usd: number | null;
  estimated: true;
  prices: string | null;
  reason: string | null;
  notIncluded: string[];
}

/** A total over many runs or calls: given only when every one has an estimate. */
export interface CostSum {
  usd: number | null;
  meanUsd: number | null;
  /** Sum over the items that have an estimate; never the total when some lack one. */
  partialUsd: number;
  withEstimate: number;
  withoutEstimate: number;
  reason: string | null;
  prices: string[];
  estimated: true;
}

/** Evaluation target cost: model calls of its turns and judge calls apart. */
export interface EvalCost {
  usd: number | null;
  modelUsd: number | null;
  judgeUsd: number | null;
  perCaseUsd: number | null;
  turnsWithoutEstimate: number;
  judgeScoresWithoutEstimate: number;
  reason: string | null;
  prices: string[];
  estimated: true;
}

/** A judged score of a run (ADR-0021): score, label, status and provenance; never content. */
export interface RunScore {
  metric: string;
  metricVersion: string;
  source: "online" | "offline";
  status: "queued" | "evaluated" | "skipped" | "failed";
  score: number | null;
  label: string | null;
  reason: string | null;
  judgeComponent: string | null;
  judgeModel: string | null;
  /** ADR-0023: true when the answering model judged itself; null on scores from before it was recorded. */
  selfJudged?: boolean | null;
  promptVersion: string;
  inclusionProbability: number | null;
  evalRunId: string | null;
  costUsd?: number | null;
}

export interface RunDetail {
  id: string;
  traceId: string;
  status: string;
  errorCode: string | null;
  spans: Span[];
  source: "request" | "eval";
  scores: RunScore[];
  /** ADR-0062: every version of the caller's vote, oldest first. */
  votes: RunVote[];
  cost?: CostEstimate;
}

/** Runs view (ADR-0027): stored numbers only, never content. */
export interface DashboardFigures {
  runs: number;
  failed: number;
  errorRate: Rate;
  latencyMs: { p50: number | null; p95: number | null; runs: number };
  tokens: { input: number; output: number };
  cost: CostSum;
  judged: Record<string, { mean: number; scored: number }>;
  coverage: { sampled: number; evaluated: number };
}

export interface Dashboard {
  window: { days: number; since: string; until: string; timezone: "UTC" };
  source: "request" | "eval";
  population: string;
  totals: DashboardFigures & { errorsByCode: Record<string, number> };
  daily: (DashboardFigures & { day: string })[];
  byVersion: (DashboardFigures & { revision: number; model: string; errorsByCode: Record<string, number> })[];
  traceUiUrl: string | null;
}

export interface RunRow {
  id: string;
  traceId: string;
  source: "request" | "eval";
  revision: number;
  status: string;
  errorCode: string | null;
  model: string | null;
  latencyMs: number;
  inputTokens: number | null;
  outputTokens: number | null;
  costUsd: number | null;
  costNote: string | null;
  citations: number;
  noEvidence: boolean;
  createdAt: string;
  scores: { metric: string; source: string; status: string; score: number | null; reason: string | null }[];
  /** ADR-0062: the caller's current vote. */
  vote: RunVote | null;
  /** The end user whose document access applied. */
  principal?: string;
  /** ADR-0052: the studio user who asked as `principal` (Ask as); null for a request as oneself. */
  impersonatedBy?: string | null;
  /** ADR-0051: the application key that made the request. */
  appKeyId?: string | null;
}

export interface RunFilters {
  source?: "request" | "eval";
  status?: "succeeded" | "failed";
  revision?: number;
  before?: string;
  limit?: number;
}

/** Deployment plan, approval and local release (ADR-0028). */
export interface PlanOperation {
  step: number;
  type: "connect_existing" | "configure_local" | "verify";
  target: string;
  node?: string;
  component?: string;
  environment?: string;
  before?: number | null;
  after?: number;
  changes?: string;
  detail?: Record<string, unknown>;
  preconditions?: { check: string; ref: string; met: boolean }[];
  probes?: string[];
  smoke?: string;
}

export interface DeployPlan {
  id: string;
  status: "planned" | "approved" | "applied" | "failed" | "invalidated" | "expired";
  reason: string | null;
  hash: string;
  revision: number;
  environment: string;
  createdBy: string;
  createdAt: string;
  approvedBy: string | null;
  approvedAt: string | null;
  expiresAt: string | null;
  plan: {
    revision: number;
    currentRelease: number | null;
    operations: PlanOperation[];
    impact: {
      requests: string;
      dataSentTo: string[];
      writeToolsWithConfirmation: string[];
      limits: Record<string, number>;
      traceExport: boolean;
      cost: string;
      deletes: string;
    };
    quality: QualitySection;
    blockers: string[];
  };
  operation?: DeployOperation | null;
}

/** A project's bar for a release (ADR-0046): set by its admins, checked again on every plan. */
export interface ReleasePolicy {
  checks: EvalPolicy[];
  maxEvidenceAgeDays?: number;
  /** block (default): no approval without passing evidence. warn: the plan shows the verdict, the approver decides. */
  mode?: "block" | "warn";
  /** false: AI-generated cases nobody reviewed may count as evidence. */
  requireReviewedDataset?: boolean;
  /** design id -> dataset name its evidence must come from */
  datasets?: Record<string, string>;
}

export interface QualityCheck {
  metric: string;
  op: string;
  value: number;
  minCases: number;
  measured: number | null;
  status: "pass" | "fail" | "insufficient";
  reason: string | null;
}

export interface QualitySection {
  required: boolean;
  mode: "block" | "warn" | null;
  status: "pass" | "fail" | "insufficient" | "missing" | "stale" | "not_required";
  policy: ReleasePolicy | null;
  evidence: {
    runId: string;
    dataset: { id: string; name: string; version: number; hash: string };
    target: string;
    cases: number | null;
    unreviewedCases: number;
    evaluatedAt: string;
    validUntil: string | null;
  } | null;
  checks: QualityCheck[];
  notes: string[];
  override: { by: string; reason: string } | null;
}

export interface LabeledSummary {
  value: number;
  measured: number;
}

export interface DeployCheck {
  node: string;
  target: string;
  status: "ok" | "warning" | "failed";
  detail: string;
}

export interface DeployOperation {
  id: string;
  planId: string;
  status: "applying" | "verifying" | "applied" | "degraded" | "failed";
  beforeRevision: number | null;
  afterRevision: number;
  steps: { step: number; type: string; node?: string; status: string; detail?: string; checks?: DeployCheck[] }[];
  note: string;
}

export interface Release {
  environment: string;
  revision: number;
  status: "applied" | "degraded";
  operationId: string;
  updatedAt: string;
}

export interface OnlineJudged {
  sampled: number;
  evaluated: number;
  queued: number;
  skipped: number;
  failed: number;
  mean: number | null;
  reasons: Record<string, number>;
  judges: string[];
  promptVersions: string[];
  inclusionProbability: number[];
}

export interface OnlineSummary {
  window: { days: number; since: string };
  revision: number | null;
  population: string;
  runs: {
    total: number;
    failed: number;
    errorRate: Rate;
    latencyMs: { p50: number | null; p95: number | null; runs: number };
    tokens: { input: number; output: number; runsWithoutUsage: number };
    cost?: CostSum;
  };
  judged: Record<string, OnlineJudged>;
  votes: OnlineVotes;
  judgeCost?: CostSum;
}

/** Offline agent evaluation (ADR-0018). Reports hold outcomes, run ids, latency and tokens: never answers or arguments. */
export interface EvalDataset {
  id: string;
  name: string;
  version: number;
  /** ADR-0048: an inactive version is kept and readable, but not evaluated and never release evidence. */
  status?: "active" | "inactive";
  hash: string;
  cases: number;
  turns: number;
  assertions: number;
  /** Turns with a rubric, judged by the design's judge model (ADR-0021). */
  rubrics?: number;
  tags: string[];
  createdAt: string;
  created?: boolean;
  /** ADR-0030: AI-generated cases, and those no person edited or approved yet. */
  generated?: number;
  unreviewedGenerated?: number;
  /** ADR-0049: reviewed cases per reviewer, and those reviewed before reviewers were recorded. */
  reviewers?: { by: string; cases: number }[];
  reviewedWithoutReviewer?: number;
}

/** One evaluation case as stored (ADR-0018, ADR-0030). `expect` keeps every check, edited or not. */
export interface EvalCase {
  id: string;
  tags?: string[];
  principal?: string;
  now?: string;
  sessionValues?: Record<string, string>;
  turns: { user: string; decision?: "confirm" | "decline"; expect?: Record<string, unknown> }[];
  generatedBy?: string;
  reviewed?: boolean;
  /** Set by the server when the case is saved reviewed (ADR-0049); absent: reviewed before reviewers were recorded. */
  reviewedBy?: string;
  reviewedAt?: string;
}

/** A project's quality (ADR-0048): golden sets with every version, evaluations, and each release's evidence. */
export interface Who {
  by: string;
  at: string | null;
}

export interface QualityDatasetVersion extends EvalDataset {
  savedBy: Who | null;
  statusChanges: { by: string; at: string | null; status: "active" | "inactive"; reason: string | null }[];
  runs: number;
}

export interface QualityDataset {
  stackId: string;
  stackName: string;
  name: string;
  versions: QualityDatasetVersion[];
  /** The newest active version: what a new evaluation or a release plan uses. */
  currentVersion: number | null;
}

export interface QualityRun extends EvalRun {
  stackId: string;
  stackName: string;
  startedBy: Who | null;
  gate: "pass" | "fail" | "insufficient" | null;
  perTarget: {
    label: string;
    stackId: string | null;
    revision: number | null;
    cases: number | null;
    passedCases: number;
    passRate: number | null;
    writesWithoutConfirmation: number | null;
  }[];
  /** Days its answers are kept (the project's setting when it started); null: not kept (ADR-0050). */
  answersKept: number | null;
  /** The releases that relied on this evaluation, e.g. "reembolso v9". */
  evidenceFor: string[];
}

export interface QualityStack {
  id: string;
  name: string;
  latestRevision: number;
  policyDataset: string | null;
  release: {
    environment: string;
    revision: number;
    status: string;
    at: string | null;
    approvedBy: string | null;
    quality: QualitySection["status"] | null;
    override: { by: string; reason: string } | null;
    evidence: QualitySection["evidence"] | null;
  } | null;
}

/** ADR-0051: a key an application outside the studio uses on /runtime/v1 for one app; the secret is never listed. */
export interface AppKey {
  id: string;
  name: string;
  /** e.g. "iak_3f9a0c1b2d4e_…": enough to recognise it. */
  prefix: string;
  status: "active" | "revoked" | "expired";
  assertPrincipal: boolean;
  ratePerMinute: number;
  createdBy: string;
  createdAt: string;
  expiresAt: string | null;
  revokedAt: string | null;
  revokedBy: string | null;
  lastUsedAt: string | null;
  requests24h: number;
  requests30d: number;
}

/** ADR-0050: whether a project keeps the answers of its evaluation turns (sealed, redacted, expiring). */
export interface EvalAnswersSetting {
  projectId: string;
  setting: { keepDays: number } | null;
  canEdit: boolean;
  /** False without a secrets master key: nothing can be kept. */
  sealing: boolean;
  maxDays: number;
  deletedTurns?: number;
}

/** One evaluation turn as the agent answered it; personal identifiers redacted. Never tool arguments or results. */
export interface EvalAnswerTurn {
  target: string;
  caseId: string;
  repetition: number;
  turn: number;
  expiresAt: string;
  question: string | null;
  answer: string | null;
  redactions: Record<string, number>;
  truncated: boolean;
  errorCode?: string | null;
  stopReason?: string | null;
  tools?: string[];
  pendingTool?: string | null;
  citations?: { n: number; filename: string; page: number | null }[];
}

export interface RunAnswers {
  kept: boolean;
  keepDays?: number;
  reason: string | null;
  items: EvalAnswerTurn[];
}

export type FeedbackReason = "incorrect" | "incomplete" | "unsupported" | "wrong_action" | "unclear" | "other";

/** ADR-0061: one person's vote on one evaluation turn, with its earlier versions; `vote: null` was withdrawn. */
export interface TurnVote {
  target: string;
  caseId: string;
  repetition: number;
  turn: number;
  by: string;
  mine: boolean;
  vote: "up" | "down" | null;
  reason: FeedbackReason | null;
  at: string;
  earlier: { vote: "up" | "down" | null; reason: FeedbackReason | null; at: string }[];
}

export interface RunFeedback {
  items: TurnVote[];
  up: number;
  down: number;
  /** null: no current vote on a turn with that verdict. */
  agreement: Record<"checks" | "judge", { compared: number; agreed: number } | null>;
}

/** ADR-0062: one version of the vote on a real request, by the caller that made it. */
export interface RunVote {
  vote: "up" | "down" | null;
  reason: FeedbackReason | null;
  at: string | null;
}

/** Current votes on real requests: the studio's test chat and the applications apart. */
export interface OnlineVotes {
  studio: { up: number; down: number };
  apps: { up: number; down: number };
  reasons: Partial<Record<FeedbackReason, number>>;
}

export interface VoteInput {
  target: string;
  caseId: string;
  repetition: number;
  turn: number;
  vote: "up" | "down" | null;
  reason?: FeedbackReason | null;
}

export interface ProjectQuality {
  projectId: string;
  policy: ReleasePolicy | null;
  answers: { keepDays: number } | null;
  canManage: boolean;
  stacks: QualityStack[];
  datasets: QualityDataset[];
  runs: QualityRun[];
}

/** HITL actions (ADR-0034): work that waits on a person, across projects. */
export interface ReviewItem {
  kind: "golden_set";
  datasetId: string;
  name: string;
  version: number;
  projectId: string;
  projectName: string;
  stackId: string;
  stackName: string;
  cases: number;
  unreviewed: number;
  createdAt: string;
}

export interface ReviewGoldenSet extends EvalDataset {
  projectId: string;
  projectName: string;
  stackId: string;
  stackName: string;
  latestVersion: number;
  items: EvalCase[];
}

/** Passages of a case's relevant documents that contain its expected text (plain matching, no model). */
export interface ReviewSources {
  caseId: string;
  terms: string[];
  documents: string[];
  hidden: number;
  missing: string[];
  passages: { document: string; page: number; ordinal: number; matched: string[]; text: string }[];
}

export type DatasetFormat = "json" | "jsonl" | "csv" | "xlsx";

export interface GoldenSuggestion {
  answerable: number;
  accessDenied: number;
  negative: number;
  reason: string;
  documents: { id: string; filename: string; private: boolean }[];
  tools: string[];
}

export interface GoldenIn {
  description?: string;
  documentIds: string[];
  planner: { provider: PlannerProvider; modelId?: string; baseUrl?: string };
  consent: boolean;
  answerable?: number;
  accessDenied?: number;
  negative?: number;
}

export interface GoldenOut {
  cases: EvalCase[];
  generatedBy: string;
  size: { answerable: number; accessDenied: number; negative: number; reason: string };
  passagesSent: number;
  documentsSent: string[];
  toolsSent: string[];
  toolsSource: string;
  repairs: number;
  usage: { inputTokens: number; outputTokens: number };
  dataSent: { to: string | null; egress: string; documents: string[]; tools: string[] };
  note: string;
}

export interface EvalTargetIn {
  revision?: number;
  stackId?: string;
  label?: string;
}

export interface EvalPolicy {
  metric:
    | "passRate"
    | "assertionPassRate"
    | "writesWithoutConfirmation"
    | "providerErrorRate"
    | "agentTimeoutRate"
    | "errorRate"
    | "flakyCases"
    | "faithfulness"
    | "answerRelevance"
    | "taskSuccess"
    | "recallAtK"
    | "mrr"
    | "ndcgAtK"
    | "exactMatch";
  op: ">=" | "<=" | "==" | ">" | "<";
  value: number;
  minCases?: number;
  target?: string;
}

export interface EvalRunIn {
  datasetId: string;
  targets: EvalTargetIn[];
  repetitions: number;
  environment?: { toolkits: Record<string, { baseUrl?: string; sandbox?: boolean; resetTool?: string }> };
  policies: EvalPolicy[];
  tags: string[];
  judgedMetrics?: ("faithfulness" | "answer_relevance")[];
}

export interface Rate {
  value: number | null;
  numerator: number;
  denominator: number;
}

export interface EvalSummary {
  cases: number;
  executions: number;
  expectedExecutions: number;
  passRate: Rate;
  assertionPassRate: Rate;
  writesWithoutConfirmation: number;
  providerErrorRate: Rate;
  /** Turns ended by the design's own deadline (deadlineMs), counted apart from provider errors (M4-11). */
  agentTimeoutRate?: Rate;
  /** Turns with any error. */
  errorRate?: Rate;
  errorsByCode: Record<string, number>;
  flakyCases: string[];
  latencyMs: { p50: number | null; p95: number | null; turns: number };
  tokens: { input: number; output: number; turnsWithoutUsage: number };
  cost?: EvalCost;
  perCase: Record<string, { passed: number; runs: number }>;
  faithfulness?: JudgedSummary | null;
  answerRelevance?: JudgedSummary | null;
  taskSuccess?: JudgedSummary | null;
  /** Label-based metrics (ADR-0029); null when the dataset labels none. */
  recallAtK?: LabeledSummary | null;
  mrr?: LabeledSummary | null;
  ndcgAtK?: LabeledSummary | null;
  exactMatch?: LabeledSummary | null;
  labelsSkipped?: number;
}

/** Mean of the judge's scores over the turns it scored; skipped and failed are counted apart. */
export interface JudgedSummary {
  value: number | null;
  scored: number;
  asked: number;
  skipped: number;
  failed: number;
  reasons: Record<string, number>;
}

export interface EvalAssertion {
  name: string;
  passed: boolean;
  reason: string | null;
}

export interface EvalResultRow {
  target: string;
  caseId: string;
  repetition: number;
  passed: boolean;
  errorCode: string | null;
  note?: string;
  tags: string[];
  writesWithoutConfirmation: number;
  turns: {
    turn: number;
    runId: string | null;
    latencyMs: number | null;
    errorCode: string | null;
    stopReason?: string;
    tools?: { tool: string; status: string }[];
    assertions: EvalAssertion[];
    judged?: { metric: string; status: string; score: number | null; label: string | null; reason: string | null }[];
  }[];
}

export interface GateCheck {
  metric: string;
  op: string;
  value: number;
  minCases: number;
  target: string;
  measured: number | null;
  status: "pass" | "fail" | "insufficient";
  reason: string | null;
}

export interface EvalRun {
  id: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelling" | "cancelled";
  total: number;
  done: number;
  error: string | null;
  dataset: { id: string; name?: string; version?: number };
  datasetHash: string;
  targets: { label: string; stackId: string; stackName: string; revision: number; model: string | null; executeWrites: boolean }[];
  repetitions: number;
  turns: number;
  policies: EvalPolicy[];
  tags: string[];
  judgedMetrics?: string[];
  judge?: { node: string; component: string; model: string; promptVersion: string; selfJudged?: boolean } | null;
  createdAt: string;
  finishedAt: string | null;
  report?: {
    targets: Record<string, EvalSummary>;
    comparison: Record<
      string,
      { pairedCases: number; difference: number | null; interval95: [number, number] | null; note?: string }
    > | null;
    gate: { status: "pass" | "fail" | "insufficient"; checks: GateCheck[]; note: string | null };
    results: EvalResultRow[];
  };
}

export const api = {
  /** ADR-0054: who the studio is signed in as, or how to sign in (never a 401). */
  /** `tenant`: ask as this tenant (ADR-0056); otherwise the current one, or the person's first. */
  me: (tenant?: string) => request<Me>("/auth/me", tenant ? { headers: { "X-Iakare-Tenant": tenant } } : {}),
  /** Ends the studio session; the answer says where to send the browser (the identity provider's sign-out). */
  logout: () => request<{ redirect: string }>("/auth/logout", { method: "POST" }),
  members: () => request<Members>("/api/v1/members"),
  grantRole: (body: GrantRole) =>
    request<{ id: string; created: boolean }>("/api/v1/members", { method: "POST", body: json(body) }, IDEMPOTENT),
  removeRole: (membershipId: string) => request<void>(`/api/v1/members/${encodeURIComponent(membershipId)}`, { method: "DELETE" }),
  localModels: () => request<LocalModels>("/api/v1/local-models"),
  components: () => request<ComponentManifest[]>("/api/v1/registry/components"),
  templates: () => request<SubgraphTemplate[]>("/api/v1/registry/templates"),
  projects: () => request<Project[]>("/api/v1/projects"),
  createProject: (name: string) => request<Project>("/api/v1/projects", { method: "POST", body: json({ name }) }, IDEMPOTENT),
  setProjectStatus: (projectId: string, status: Project["status"]) =>
    request<Project>(`/api/v1/projects/${encodeURIComponent(projectId)}`, { method: "PATCH", body: json({ status }) }),
  stacks: (projectId: string) => request<StackSummary[]>(`/api/v1/projects/${encodeURIComponent(projectId)}/stacks`),
  stack: (id: string) => request<StackOut>(`/api/v1/stacks/${encodeURIComponent(id)}`),
  createStack: (projectId: string, name: string, document?: StackSpec) =>
    request<StackOut>("/api/v1/stacks", { method: "POST", body: json({ projectId, name, document }) }, IDEMPOTENT),
  recommend: (input: WizardInput, adjustments?: Record<string, TemplateAdjustment>, adjustedBy?: string) =>
    request<Recommendation>("/api/v1/wizard/recommendations", {
      method: "POST",
      body: json(adjustments ? { ...input, adjustments, adjustedBy } : input),
    }),
  profileFile: (file: File) =>
    request<FileProfile>(`/api/v1/wizard/files?filename=${encodeURIComponent(file.name)}`, {
      method: "POST",
      body: file,
      headers: { "Content-Type": "application/octet-stream" },
    }),
  suggestChunking: (files: FileShape[], modelProvider: WizardInput["modelProvider"]) =>
    request<ChunkingSuggestion>("/api/v1/wizard/chunking", { method: "POST", body: json({ files, modelProvider }) }),
  interpret: (body: InterpretRequest) => request<Interpretation>("/api/v1/wizard/interpret", { method: "POST", body: json(body) }),
  saveDraft: (id: string, document: StackSpec, draftVersion: number) =>
    request<StackOut>(`/api/v1/stacks/${encodeURIComponent(id)}/draft`, {
      method: "PUT",
      body: json({ document }),
      headers: { "If-Match": `"${draftVersion}"` },
    }),
  commitRevision: (id: string, message: string | null) =>
    request<RevisionOut>(`/api/v1/stacks/${encodeURIComponent(id)}/revisions`, { method: "POST", body: json({ message }) }, IDEMPOTENT),
  revisions: (id: string) => request<RevisionOut[]>(`/api/v1/stacks/${encodeURIComponent(id)}/revisions`),
  diff: (id: string, from: number, to: number | "draft") =>
    request<RevisionDiff>(`/api/v1/stacks/${encodeURIComponent(id)}/diff?from=${from}&to=${to}`),
  importStack: (projectId: string, content: string) =>
    request<{ stack: StackOut; migrationNotes: string[]; validation: ValidationReport }>(
      "/api/v1/stacks/import",
      {
        method: "POST",
        body: json({ projectId, content }),
      },
      IDEMPOTENT,
    ),
  exportStack: (id: string, format: "yaml" | "json", revision?: number) =>
    request<string | object>(`/api/v1/stacks/${encodeURIComponent(id)}/export?format=${format}${revision ? `&revision=${revision}` : ""}`),
  validateDocument: (document: StackSpec) =>
    request<{ report: ValidationReport }>("/api/v1/validations", { method: "POST", body: json({ document }) }),
  validateStack: (stackId: string) =>
    request<{ id: string; report: ValidationReport }>("/api/v1/validations", { method: "POST", body: json({ stackId }) }),

  // Runtime (M2). Secret values go out once (PUT) and never come back.
  runtimeStatus: (stackId: string) => request<RuntimeStatus>(`/api/v1/stacks/${encodeURIComponent(stackId)}/runtime/status`),
  putSecret: (ref: string, value: string) => request<string>("/api/v1/secrets", { method: "PUT", body: json({ ref, value }) }),
  deleteSecret: (ref: string) => request<string>(`/api/v1/secrets?ref=${encodeURIComponent(ref)}`, { method: "DELETE" }),
  discoverModels: (provider: string, credentialRef: string | null, baseUrl: string | null, purpose: "generate" | "embed") =>
    request<{ items: DiscoveredModel[] }>("/api/v1/connections/models", {
      method: "POST",
      body: json({ provider, credentialRef, baseUrl, purpose }),
    }),
  discoverTools: (baseUrl: string, credentialRef: string | null) =>
    request<{ items: DiscoveredTool[]; policy: string; unsupported: string[] }>("/api/v1/connections/tools", {
      method: "POST",
      body: json({ baseUrl, credentialRef }),
    }),
  knowledge: (stackId: string, principal: string) =>
    request<{ vectorNode: string; items: KnowledgeDoc[]; hiddenByAcl: number }>(`/api/v1/stacks/${encodeURIComponent(stackId)}/knowledge`, {
      headers: { "X-Iakare-Principal": principal },
    }),
  uploadDocument: (stackId: string, file: File, principal: string, visibility: "everyone" | "private") =>
    request<KnowledgeDoc>(
      `/api/v1/stacks/${encodeURIComponent(stackId)}/knowledge/documents?filename=${encodeURIComponent(file.name)}&visibility=${visibility}`,
      { method: "POST", body: file, headers: { "Content-Type": "application/octet-stream", "X-Iakare-Principal": principal } },
    ),
  setVisibility: (stackId: string, docId: string, visibility: "everyone" | "private", principal: string) =>
    request<KnowledgeDoc>(`/api/v1/stacks/${encodeURIComponent(stackId)}/knowledge/documents/${encodeURIComponent(docId)}`, {
      method: "PATCH",
      body: json({ visibility }),
      headers: { "X-Iakare-Principal": principal },
    }),
  deleteDocument: (stackId: string, docId: string, principal: string) =>
    request<string>(`/api/v1/stacks/${encodeURIComponent(stackId)}/knowledge/documents/${encodeURIComponent(docId)}`, {
      method: "DELETE",
      headers: { "X-Iakare-Principal": principal },
    }),
  retryDocument: (stackId: string, docId: string, principal: string) =>
    request<KnowledgeDoc>(
      `/api/v1/stacks/${encodeURIComponent(stackId)}/knowledge/documents/${encodeURIComponent(docId)}/retry`,
      {
        method: "POST",
        headers: { "X-Iakare-Principal": principal },
      },
      IDEMPOTENT,
    ),
  reindex: (stackId: string) =>
    request<{ jobId: string; status: string }>(
      `/api/v1/stacks/${encodeURIComponent(stackId)}/knowledge/reindex`,
      { method: "POST" },
      IDEMPOTENT,
    ),
  invoke: (stackId: string, question: string, principal: string, options: InvokeOptions = {}) =>
    request<InvokeResult>(`/runtime/v1/apps/${encodeURIComponent(stackId)}/invoke`, {
      method: "POST",
      body: json({ question, ...options }),
      headers: { "X-Iakare-Principal": principal },
    }),
  invokeStream,
  evalDatasets: (stackId: string) => request<{ items: EvalDataset[] }>(`/api/v1/stacks/${encodeURIComponent(stackId)}/eval/datasets`),
  goldenSuggestion: (stackId: string, documentIds: string[]) =>
    request<GoldenSuggestion>(
      `/api/v1/stacks/${encodeURIComponent(stackId)}/eval/golden-set/suggestion?${documentIds.map((d) => `documentId=${encodeURIComponent(d)}`).join("&")}`,
    ),
  generateGoldenSet: (stackId: string, body: GoldenIn) =>
    request<GoldenOut>(`/api/v1/stacks/${encodeURIComponent(stackId)}/eval/golden-set`, { method: "POST", body: json(body) }),
  previewEvalFile: (stackId: string, file: File, format: DatasetFormat) =>
    request<{ items: EvalCase[]; lineErrors: { line: number; message: string }[]; rowsAre: string }>(
      `/api/v1/stacks/${encodeURIComponent(stackId)}/eval/datasets/preview?format=${format}`,
      { method: "POST", body: file, headers: { "Content-Type": "application/octet-stream" } },
    ),
  reviewQueue: () => request<{ items: ReviewItem[]; notIncluded: string[] }>("/api/v1/review/queue"),
  reviewGoldenSet: (datasetId: string) => request<ReviewGoldenSet>(`/api/v1/review/golden-sets/${encodeURIComponent(datasetId)}`),
  reviewSources: (datasetId: string, caseId: string, principal: string) =>
    request<ReviewSources>(`/api/v1/review/golden-sets/${encodeURIComponent(datasetId)}/sources?caseId=${encodeURIComponent(caseId)}`, {
      headers: { "X-Iakare-Principal": principal },
    }),
  saveEvalCases: (stackId: string, name: string, cases: EvalCase[]) =>
    request<EvalDataset>(
      `/api/v1/stacks/${encodeURIComponent(stackId)}/eval/datasets?name=${encodeURIComponent(name)}&format=json`,
      {
        method: "POST",
        body: json(cases),
      },
      IDEMPOTENT,
    ),
  evalDatasetUrl: (stackId: string, datasetId: string, format: DatasetFormat) =>
    `/api/v1/stacks/${encodeURIComponent(stackId)}/eval/datasets/${encodeURIComponent(datasetId)}?format=${format}`,
  uploadEvalDataset: (stackId: string, name: string, file: File) =>
    request<EvalDataset>(
      `/api/v1/stacks/${encodeURIComponent(stackId)}/eval/datasets?name=${encodeURIComponent(name)}`,
      {
        method: "POST",
        body: file,
        headers: { "Content-Type": "application/x-ndjson" },
      },
      IDEMPOTENT,
    ),
  startEval: (stackId: string, body: EvalRunIn) =>
    request<EvalRun>(`/api/v1/stacks/${encodeURIComponent(stackId)}/eval/runs`, { method: "POST", body: json(body) }, IDEMPOTENT),
  evalRuns: (stackId: string) => request<{ items: EvalRun[] }>(`/api/v1/stacks/${encodeURIComponent(stackId)}/eval/runs`),
  evalRun: (stackId: string, runId: string) =>
    request<EvalRun>(`/api/v1/stacks/${encodeURIComponent(stackId)}/eval/runs/${encodeURIComponent(runId)}`),
  cancelEval: (stackId: string, runId: string) =>
    request<EvalRun>(`/api/v1/stacks/${encodeURIComponent(stackId)}/eval/runs/${encodeURIComponent(runId)}/cancel`, { method: "POST" }),
  evalJunitUrl: (stackId: string, runId: string) =>
    `/api/v1/stacks/${encodeURIComponent(stackId)}/eval/runs/${encodeURIComponent(runId)}/gate?format=junit`,
  budgetsForDesign: (stackId: string) => request<{ scopes: BudgetScopeRow[] }>(`/api/v1/budgets/for-design/${encodeURIComponent(stackId)}`),
  setBudget: (body: BudgetIn) => request<Budget>("/api/v1/budgets", { method: "PUT", body: json(body) }),
  deleteBudget: (id: string) => request<string>(`/api/v1/budgets/${encodeURIComponent(id)}`, { method: "DELETE" }),
  budgetDrivers: (id: string) => request<BudgetDrivers>(`/api/v1/budgets/${encodeURIComponent(id)}/drivers`),
  dashboard: (stackId: string, days: number, source: "request" | "eval") =>
    request<Dashboard>(`/api/v1/stacks/${encodeURIComponent(stackId)}/dashboard?days=${days}&source=${source}`),
  runs: (stackId: string, f: RunFilters) => {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(f)) if (v !== undefined && v !== "") q.set(k, String(v));
    return request<{ items: RunRow[]; nextBefore: string | null; traceUiUrl: string | null }>(
      `/api/v1/stacks/${encodeURIComponent(stackId)}/runs?${q.toString()}`,
    );
  },
  release: (stackId: string) =>
    request<{ release: Release | null; latestRevision: number | null }>(`/api/v1/stacks/${encodeURIComponent(stackId)}/release`),
  createPlan: (stackId: string, revision?: number, gateOverride?: { reason: string }) =>
    request<DeployPlan>(
      `/api/v1/stacks/${encodeURIComponent(stackId)}/plans`,
      {
        method: "POST",
        body: json({ ...(revision ? { revision } : {}), ...(gateOverride ? { gateOverride } : {}) }),
      },
      IDEMPOTENT,
    ),
  projectQuality: (projectId: string) => request<ProjectQuality>(`/api/v1/projects/${encodeURIComponent(projectId)}/quality`),
  evalDataset: (stackId: string, datasetId: string) =>
    request<EvalDataset & { items: EvalCase[] }>(
      `/api/v1/stacks/${encodeURIComponent(stackId)}/eval/datasets/${encodeURIComponent(datasetId)}`,
    ),
  setDatasetStatus: (stackId: string, datasetId: string, status: "active" | "inactive", reason?: string) =>
    request<EvalDataset>(`/api/v1/stacks/${encodeURIComponent(stackId)}/eval/datasets/${encodeURIComponent(datasetId)}`, {
      method: "PATCH",
      body: json({ status, ...(reason ? { reason } : {}) }),
    }),
  evalAnswers: (projectId: string) => request<EvalAnswersSetting>(`/api/v1/projects/${encodeURIComponent(projectId)}/eval-transcripts`),
  keepEvalAnswers: (projectId: string, keepDays: number) =>
    request<EvalAnswersSetting>(`/api/v1/projects/${encodeURIComponent(projectId)}/eval-transcripts`, {
      method: "PUT",
      body: json({ keepDays }),
    }),
  stopEvalAnswers: (projectId: string) =>
    request<EvalAnswersSetting>(`/api/v1/projects/${encodeURIComponent(projectId)}/eval-transcripts`, { method: "DELETE" }),
  runAnswers: (stackId: string, runId: string, caseId: string) =>
    request<RunAnswers>(
      `/api/v1/stacks/${encodeURIComponent(stackId)}/eval/runs/${encodeURIComponent(runId)}/transcripts?caseId=${encodeURIComponent(caseId)}`,
    ),
  runFeedback: (stackId: string, runId: string) =>
    request<RunFeedback>(`/api/v1/stacks/${encodeURIComponent(stackId)}/eval/runs/${encodeURIComponent(runId)}/feedback`),
  voteOnAnswer: (stackId: string, runId: string, vote: VoteInput) =>
    request<RunFeedback>(`/api/v1/stacks/${encodeURIComponent(stackId)}/eval/runs/${encodeURIComponent(runId)}/feedback`, {
      method: "PUT",
      body: json(vote),
    }),
  appKeys: (stackId: string) => request<{ items: AppKey[]; maxActive: number }>(`/api/v1/stacks/${encodeURIComponent(stackId)}/app-keys`),
  /** The response is the only time the key itself is sent. */
  createAppKey: (stackId: string, body: { name: string; assertPrincipal: boolean; expiresInDays: number | null; ratePerMinute: number }) =>
    request<AppKey & { key: string }>(`/api/v1/stacks/${encodeURIComponent(stackId)}/app-keys`, { method: "POST", body: json(body) }),
  revokeAppKey: (stackId: string, keyId: string) =>
    request<AppKey>(`/api/v1/stacks/${encodeURIComponent(stackId)}/app-keys/${encodeURIComponent(keyId)}`, { method: "DELETE" }),
  releasePolicy: (projectId: string) =>
    request<{ projectId: string; policy: ReleasePolicy | null; canEdit: boolean }>(
      `/api/v1/projects/${encodeURIComponent(projectId)}/release-policy`,
    ),
  setReleasePolicy: (projectId: string, policy: ReleasePolicy) =>
    request<{ projectId: string; policy: ReleasePolicy | null; canEdit: boolean }>(
      `/api/v1/projects/${encodeURIComponent(projectId)}/release-policy`,
      { method: "PUT", body: json(policy) },
    ),
  clearReleasePolicy: (projectId: string) =>
    request<{ projectId: string; policy: null; canEdit: boolean }>(`/api/v1/projects/${encodeURIComponent(projectId)}/release-policy`, {
      method: "DELETE",
    }),
  approvePlan: (stackId: string, planId: string, hash: string) =>
    request<DeployPlan>(
      `/api/v1/stacks/${encodeURIComponent(stackId)}/plans/${encodeURIComponent(planId)}/approve`,
      {
        method: "POST",
        body: json({ hash }),
      },
      IDEMPOTENT,
    ),
  getPlan: (stackId: string, planId: string) =>
    request<DeployPlan>(`/api/v1/stacks/${encodeURIComponent(stackId)}/plans/${encodeURIComponent(planId)}`),
  applyPlan: (stackId: string, planId: string) =>
    request<DeployOperation>(
      `/api/v1/stacks/${encodeURIComponent(stackId)}/plans/${encodeURIComponent(planId)}/apply`,
      { method: "POST" },
      IDEMPOTENT,
    ),
  verifyOperation: (stackId: string, operationId: string) =>
    request<DeployOperation>(
      `/api/v1/stacks/${encodeURIComponent(stackId)}/operations/${encodeURIComponent(operationId)}/verify`,
      {
        method: "POST",
      },
      IDEMPOTENT,
    ),
  getRun: (stackId: string, runId: string) =>
    request<RunDetail>(`/api/v1/stacks/${encodeURIComponent(stackId)}/runs/${encodeURIComponent(runId)}`),
  onlineEval: (stackId: string, revision?: number, days = 7) =>
    request<OnlineSummary>(
      `/api/v1/stacks/${encodeURIComponent(stackId)}/eval/online?days=${days}${revision ? `&revision=${revision}` : ""}`,
    ),
  voteOnRun: (stackId: string, runId: string, principal: string, vote: "up" | "down" | null, reason: FeedbackReason | null) =>
    request<RunVote>(`/runtime/v1/apps/${encodeURIComponent(stackId)}/runs/${encodeURIComponent(runId)}/feedback`, {
      method: "PUT",
      body: json({ vote, reason }),
      headers: { "X-Iakare-Principal": principal },
    }),
  deleteSession: (stackId: string, sessionId: string) =>
    request<{ sessionId: string; deleted: Record<string, number> }>(
      `/runtime/v1/apps/${encodeURIComponent(stackId)}/sessions/${encodeURIComponent(sessionId)}`,
      { method: "DELETE" },
    ),
};

/** Parse one server-sent event block ("event: x" and "data: {...}" lines). */
export function parseSse(block: string): { event: string; data: unknown } | null {
  let event = "message";
  const data: string[] = [];
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).trim());
  }
  if (!data.length) return null;
  return { event, data: JSON.parse(data.join("\n")) as unknown };
}

/** The API sends a heartbeat every 10 s while a run works; this long without any byte means the connection is dead
 * (e.g. the API restarted behind the dev proxy, which then keeps the browser's request open). */
export const STREAM_IDLE_MS = 45_000;

const STREAM_DEAD: Problem = {
  type: "about:blank",
  title: "The API stopped responding during the run",
  status: 504,
  detail:
    "No data for 45 s, although the API sends a heartbeat every 10 s. The run may not have finished: check that the API is running, then ask again.",
};

/** Ask with streaming: onDelta receives answer text as it is generated, onTool each tool call as it finishes;
 * resolves with the full result. Gives up when the stream is silent for `idleMs`. */
export async function invokeStream(
  stackId: string,
  question: string,
  principal: string,
  onDelta: (text: string) => void,
  options: InvokeOptions = {},
  onTool?: (call: ToolCallRecord) => void,
  idleMs: number = STREAM_IDLE_MS,
): Promise<InvokeResult> {
  const abort = new AbortController();
  let idle = false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const arm = () => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      idle = true;
      abort.abort();
    }, idleMs);
  };
  arm();
  try {
    return await readStream(stackId, question, principal, onDelta, options, onTool, abort.signal, arm);
  } catch (err) {
    if (idle) throw new ApiError(STREAM_DEAD);
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

async function readStream(
  stackId: string,
  question: string,
  principal: string,
  onDelta: (text: string) => void,
  options: InvokeOptions,
  onTool: ((call: ToolCallRecord) => void) | undefined,
  signal: AbortSignal,
  alive: () => void,
): Promise<InvokeResult> {
  let res: Response;
  try {
    res = await fetch(`/runtime/v1/apps/${encodeURIComponent(stackId)}/invoke/stream`, {
      method: "POST",
      body: json({ question, ...options }),
      headers: {
        "Content-Type": "application/json",
        "X-Iakare-Principal": principal,
        [CLIENT_HEADER]: CLIENT_VALUE,
        ...(tenantHeader() ? { "X-Iakare-Tenant": tenantHeader() as string } : {}),
      },
      signal,
    });
  } catch (err) {
    if (signal.aborted) throw err;
    throw new ApiError({ ...API_UNREACHABLE, detail: "The web server stopped responding. Restart it and reload the page." });
  }
  if (!res.ok || !res.body) {
    noticeSessionEnd(res);
    throw new ApiError(await problemFrom(res));
  }
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    let chunk: ReadableStreamReadResult<string>;
    try {
      chunk = await reader.read();
    } catch (err) {
      if (signal.aborted) throw err;
      throw new ApiError({ type: "about:blank", title: "The answer stream was interrupted", status: 502 });
    }
    const { value, done } = chunk;
    alive(); // any byte, the heartbeat included, proves the connection is alive
    if (value) buffer += value.replaceAll("\r\n", "\n");
    let cut: number;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const parsed = parseSse(buffer.slice(0, cut));
      buffer = buffer.slice(cut + 2);
      if (!parsed) continue;
      if (parsed.event === "delta") onDelta((parsed.data as { text: string }).text);
      else if (parsed.event === "tool") onTool?.(parsed.data as ToolCallRecord);
      else if (parsed.event === "done") return parsed.data as InvokeResult;
      else if (parsed.event === "error") throw new ApiError(parsed.data as Problem);
    }
    if (done) break;
  }
  throw new ApiError({ type: "about:blank", title: "The answer stream ended unexpectedly", status: 502 });
}

/** Turn a 422 problem (schema error / inline secret) into diagnostics so the panel can show it. */
export function problemDiagnostics(err: unknown): Diagnostic[] {
  if (!(err instanceof ApiError)) {
    return [diag("client.error", err instanceof Error ? err.message : String(err))];
  }
  const p = err.problem;
  if (p.diagnostics?.length) return p.diagnostics;
  if (p.paths?.length) {
    return p.paths.map((path) => {
      const m = /^nodes\.([^.]+)\./.exec(path);
      return { ...diag("security.inline_secret", `${path} looks like an inline secret`, m?.[1] ? [m[1]] : []), path };
    });
  }
  return [diag("api.error", err.message)];
}

function diag(ruleId: string, message: string, nodeIds: string[] = []): Diagnostic {
  return {
    id: `${ruleId}:${message}`,
    ruleId,
    severity: "blocker",
    status: "fail",
    message,
    remediation: ruleId === "security.inline_secret" ? "Use a secret:// reference instead of the value." : "",
    nodeIds,
    edgeIds: [],
  };
}
