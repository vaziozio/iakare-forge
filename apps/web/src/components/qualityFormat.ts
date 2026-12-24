import type {
  EvalCase,
  EvalResultRow,
  FeedbackReason,
  OnlineVotes,
  QualityDatasetVersion,
  QualityRun,
  QualityStack,
  RunFeedback,
  RunVote,
  TurnVote,
} from "../api/client";

/** "2026-12-14 14:33 UTC": the API stores UTC; the screen says so instead of guessing a zone. */
export function when(iso: string | null | undefined): string {
  if (!iso) return "—";
  // The API stores UTC; a time without a zone (SQLite) is UTC too, never the browser's local time.
  const d = new Date(/[zZ]|[+-]\d\d:?\d\d$/.test(iso) ? iso : `${iso}Z`);
  if (Number.isNaN(d.getTime())) return "—";
  return `${d.toISOString().slice(0, 16).replace("T", " ")} UTC`;
}

export type ReviewState = { label: string; kind: "ok" | "warning" | "muted" };

/** Whether people stand behind a version's cases (ADR-0030): AI-generated cases count only once reviewed. */
export function reviewState(v: Pick<QualityDatasetVersion, "cases" | "generated" | "unreviewedGenerated">): ReviewState {
  const generated = v.generated ?? 0;
  const pending = v.unreviewedGenerated ?? 0;
  if (pending > 0) return { label: `${pending} of ${generated} AI cases not reviewed`, kind: "warning" };
  if (generated > 0) return { label: `reviewed (${generated} AI cases)`, kind: "ok" };
  return { label: "written by people", kind: "muted" };
}

/** "reviewed by ana (30), bruno (5); reviewer not recorded (2)": cases reviewed before reviewers were recorded are counted apart, never attributed. */
export function reviewersLine(v: Pick<QualityDatasetVersion, "reviewers" | "reviewedWithoutReviewer">): string {
  const named = (v.reviewers ?? []).map((r) => `${r.by} (${r.cases})`);
  const parts = named.length ? [`reviewed by ${named.join(", ")}`] : [];
  if (v.reviewedWithoutReviewer) parts.push(`reviewer not recorded (${v.reviewedWithoutReviewer})`);
  return parts.join("; ");
}

/** The review badge of one case: who and when, or that nobody was recorded. */
export function caseReview(c: EvalCase): string {
  if (!c.reviewed) return c.generatedBy ? "AI, not reviewed" : "";
  const who = c.reviewedBy ? `reviewed by ${c.reviewedBy}, ${when(c.reviewedAt)}` : "reviewed (reviewer not recorded)";
  return c.generatedBy ? `AI, ${who}` : who;
}

/** "35/35 cases (100%)" for one target of a run; "—" before the run finished. */
export function passLine(t: { cases: number | null; passedCases: number; passRate: number | null }): string {
  if (t.cases === null || t.cases === undefined) return "—";
  const pct = t.passRate === null ? "" : ` (${Math.round(t.passRate * 1000) / 10}%)`;
  return `${t.passedCases}/${t.cases} cases${pct}`;
}

export interface CaseRow {
  caseId: string;
  tags: string[];
  passed: boolean;
  /** Passed repetitions of the case, out of `runs`. */
  passedRuns: number;
  runs: number;
  /** Why it failed: run errors and failed checks, each once. */
  failures: string[];
}

/** Every case of one target, failed first: the results of a run grouped by case across repetitions. */
export function caseRows(results: EvalResultRow[], target: string): CaseRow[] {
  const by = new Map<string, CaseRow>();
  for (const r of results) {
    if (r.target !== target) continue;
    const row = by.get(r.caseId) ?? { caseId: r.caseId, tags: r.tags ?? [], passed: true, passedRuns: 0, runs: 0, failures: [] };
    row.runs += 1;
    if (r.passed) row.passedRuns += 1;
    else row.passed = false;
    const reasons = r.errorCode
      ? [`run failed (${r.errorCode})${r.note ? `: ${r.note}` : ""}`]
      : r.turns.flatMap((t) => t.assertions.filter((a) => !a.passed).map((a) => `turn ${t.turn} ${a.name}: ${a.reason ?? "failed"}`));
    for (const x of reasons) if (!row.failures.includes(x)) row.failures.push(x);
    by.set(r.caseId, row);
  }
  return [...by.values()].sort((a, b) => Number(a.passed) - Number(b.passed) || a.caseId.localeCompare(b.caseId));
}

/** One line on what a design's release relied on. */
export function releaseLine(s: QualityStack): string {
  const r = s.release;
  if (!r) return `never released · latest saved v${s.latestRevision}`;
  const base = `v${r.revision} released ${when(r.at)}${r.approvedBy ? ` · approved by ${r.approvedBy}` : ""}`;
  if (r.override) return `${base} · released without passing evidence: "${r.override.reason}" (${r.override.by})`;
  if (r.evidence)
    return `${base} · evidence: ${r.evidence.dataset.name} v${r.evidence.dataset.version}, evaluated ${when(r.evidence.evaluatedAt)}`;
  if (r.quality === "not_required" || r.quality === null) return `${base} · no release policy applied`;
  return `${base} · quality ${r.quality}`;
}

/** The runs of one golden set (any version), newest first. */
export function runsOf(runs: QualityRun[], stackId: string, name: string): QualityRun[] {
  return runs.filter((r) => r.stackId === stackId && r.dataset.name === name);
}

/** What a project keeps of its evaluation answers (ADR-0050). */
export function answersLine(setting: { keepDays: number } | null, sealing = true): string {
  if (setting) return `kept for ${setting.keepDays} day${setting.keepDays === 1 ? "" : "s"}, sealed, personal identifiers redacted`;
  return sealing ? "not kept: only verdicts and reasons" : "not kept: no secrets master key to seal them";
}

/** "2 email, 1 cpf redacted"; empty when nothing was redacted. */
export function redactionLine(redactions: Record<string, number>): string {
  const parts = Object.entries(redactions)
    .filter(([, n]) => n > 0)
    .map(([kind, n]) => `${n} ${kind}`);
  return parts.length ? `${parts.join(", ")} redacted` : "";
}

export const REASONS: Record<FeedbackReason, string> = {
  incorrect: "incorrect",
  incomplete: "incomplete",
  unsupported: "not supported by the sources",
  wrong_action: "wrong action",
  unclear: "unclear",
  other: "other",
};

/** ADR-0062: votes on real requests, always with how many requests could have one. */
export function onlineVotesLine(v: OnlineVotes, answered: number): string {
  const voted = v.studio.up + v.studio.down + v.apps.up + v.apps.down;
  if (voted === 0) return "no votes yet";
  const reasons = Object.entries(v.reasons).map(([r, n]) => `${REASONS[r as FeedbackReason]} ${n}`);
  return (
    `votes on ${voted} of ${answered} answered requests: apps 👍 ${v.apps.up} · 👎 ${v.apps.down}, ` +
    `test chat 👍 ${v.studio.up} · 👎 ${v.studio.down}${reasons.length ? ` (${reasons.join(", ")})` : ""}`
  );
}

/** One vote, or its withdrawal. */
export function runVoteText(v: Pick<RunVote, "vote" | "reason">): string {
  return v.vote ? `${v.vote === "up" ? "👍" : "👎"}${v.reason ? ` ${REASONS[v.reason]}` : ""}` : "withdrawn";
}

/** The votes of a run and how often they match the automatic verdicts (ADR-0061); counts, never a bare percentage. */
export function feedbackLine(f: Pick<RunFeedback, "up" | "down" | "agreement">): string {
  if (f.up + f.down === 0) return "no votes yet";
  const parts = [`👍 ${f.up} · 👎 ${f.down}`];
  const { checks, judge } = f.agreement;
  if (checks) parts.push(`agree with the checks in ${checks.agreed} of ${checks.compared}`);
  parts.push(judge ? `agree with the judge in ${judge.agreed} of ${judge.compared}` : "no judged rubric to compare with");
  return parts.join(" · ");
}

/** "👎 ana (incomplete)": someone else's vote. */
export function voteLine(v: Pick<TurnVote, "by" | "vote" | "reason">): string {
  return `${v.vote === "up" ? "👍" : "👎"} ${v.by}${v.reason ? ` (${REASONS[v.reason]})` : ""}`;
}
