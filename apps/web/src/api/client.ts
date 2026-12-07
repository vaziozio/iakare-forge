// Thin typed client for /api/v1. Never sends or receives secret values: only secret:// references.
import type { ComponentManifest, Diagnostic, StackSpec, SubgraphTemplate, ValidationReport } from "../ir/types";

export interface Problem {
  type: string;
  title: string;
  status: number;
  detail?: string;
  correlationId?: string | null;
  diagnostics?: Diagnostic[];
  paths?: string[];
  errors?: { loc: string[]; msg: string }[];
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
  message: string | null;
  createdAt: string;
  created: boolean;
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
  validation: { status: string; blockers: number; warnings: number; pendingNodes: string[] };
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

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !headers.has("Content-Type")) headers.set("Content-Type", "application/json");
  let res: Response;
  try {
    res = await fetch(path, { ...init, headers });
  } catch {
    // Network-level failure: the web server (and its /api proxy) is not reachable at all.
    throw new ApiError({ ...API_UNREACHABLE, detail: "The web server stopped responding. Restart it and reload the page." });
  }
  if (!res.ok) {
    let problem: Problem;
    try {
      problem = (await res.json()) as Problem;
    } catch {
      // Non-JSON 5xx from the dev proxy or nginx means the API process behind it is down.
      problem =
        res.status >= 500
          ? { ...API_UNREACHABLE, status: res.status }
          : { type: "about:blank", title: res.statusText || "Request failed", status: res.status };
    }
    throw new ApiError(problem);
  }
  const type = res.headers.get("content-type") ?? "";
  return (type.includes("json") ? await res.json() : await res.text()) as T;
}

const json = (body: unknown) => JSON.stringify(body);

export const api = {
  components: () => request<ComponentManifest[]>("/api/v1/registry/components"),
  templates: () => request<SubgraphTemplate[]>("/api/v1/registry/templates"),
  projects: () => request<Project[]>("/api/v1/projects"),
  createProject: (name: string) => request<Project>("/api/v1/projects", { method: "POST", body: json({ name }) }),
  stacks: (projectId: string) => request<StackSummary[]>(`/api/v1/projects/${encodeURIComponent(projectId)}/stacks`),
  stack: (id: string) => request<StackOut>(`/api/v1/stacks/${encodeURIComponent(id)}`),
  createStack: (projectId: string, name: string, document?: StackSpec) =>
    request<StackOut>("/api/v1/stacks", { method: "POST", body: json({ projectId, name, document }) }),
  recommend: (input: WizardInput) =>
    request<Recommendation>("/api/v1/wizard/recommendations", { method: "POST", body: json(input) }),
  saveDraft: (id: string, document: StackSpec, draftVersion: number) =>
    request<StackOut>(`/api/v1/stacks/${encodeURIComponent(id)}/draft`, {
      method: "PUT",
      body: json({ document }),
      headers: { "If-Match": `"${draftVersion}"` },
    }),
  commitRevision: (id: string, message: string | null) =>
    request<RevisionOut>(`/api/v1/stacks/${encodeURIComponent(id)}/revisions`, { method: "POST", body: json({ message }) }),
  revisions: (id: string) => request<RevisionOut[]>(`/api/v1/stacks/${encodeURIComponent(id)}/revisions`),
  importStack: (projectId: string, content: string) =>
    request<{ stack: StackOut; migrationNotes: string[]; validation: ValidationReport }>("/api/v1/stacks/import", {
      method: "POST",
      body: json({ projectId, content }),
    }),
  exportStack: (id: string, format: "yaml" | "json", revision?: number) =>
    request<string | object>(
      `/api/v1/stacks/${encodeURIComponent(id)}/export?format=${format}${revision ? `&revision=${revision}` : ""}`,
    ),
  validateDocument: (document: StackSpec) =>
    request<{ report: ValidationReport }>("/api/v1/validations", { method: "POST", body: json({ document }) }),
  validateStack: (stackId: string) =>
    request<{ id: string; report: ValidationReport }>("/api/v1/validations", { method: "POST", body: json({ stackId }) }),
};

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
