import type { EvalPolicy, QualityCheck, QualitySection } from "../api/client";

/** One release check per line, the same syntax as the evaluation gate: metric<op>value[@minCases]. */
export function policyText(checks: EvalPolicy[]): string {
  return checks.map((c) => `${c.metric}${c.op}${c.value}${c.minCases && c.minCases !== 1 ? `@${c.minCases}` : ""}`).join("\n");
}

const STATUS: Record<QualitySection["status"], string> = {
  pass: "passes the project's release policy",
  fail: "fails the project's release policy",
  insufficient: "has too little evidence for the release policy",
  missing: "has no qualifying evaluation",
  stale: "was evaluated too long ago",
  not_required: "not checked: the project has no release policy",
};

export function qualityHeadline(q: QualitySection): string {
  return STATUS[q.status];
}

/** "passRate 0.971 ≥ 0.97 ✓" — measured value against the bar; "—" when nothing was measured. */
export function checkLine(c: QualityCheck): string {
  const measured = c.measured === null ? "—" : String(Math.round(c.measured * 1000) / 1000);
  const op = c.op.replace(">=", "≥").replace("<=", "≤");
  const tail = c.status === "pass" ? "" : ` (${c.reason ?? c.status})`;
  return `${c.metric} ${measured} ${op} ${c.value}${tail}`;
}

export function qualityBadge(q: QualitySection): "ok" | "warning" | "error" {
  if (q.status === "pass") return "ok";
  if (q.status === "not_required" || q.override || q.mode === "warn") return "warning";
  return "error";
}

/** The policy's summary line: what it checks and whether it blocks. */
export function policySummary(p: {
  checks: unknown[];
  maxEvidenceAgeDays?: number;
  mode?: string;
  requireReviewedDataset?: boolean;
}): string {
  const parts = [
    `${p.checks.length} check${p.checks.length === 1 ? "" : "s"}`,
    `evidence ≤ ${p.maxEvidenceAgeDays ?? 14} days`,
    p.requireReviewedDataset === false ? "unreviewed cases allowed" : "reviewed golden set",
    p.mode === "warn" ? "warns only" : "blocks",
  ];
  return parts.join(", ");
}
