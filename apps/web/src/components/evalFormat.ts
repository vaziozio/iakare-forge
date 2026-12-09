// Pure helpers of the Evaluate panel (ADR-0018): same target and policy syntax as the `iakare eval` CLI.
import type {
  CostEstimate,
  CostSum,
  EvalCost,
  EvalPolicy,
  EvalTargetIn,
  JudgedSummary,
  LabeledSummary,
  Rate,
  RunScore,
} from "../api/client";

const METRICS = new Set([
  "passRate",
  "assertionPassRate",
  "writesWithoutConfirmation",
  "providerErrorRate",
  "agentTimeoutRate",
  "errorRate",
  "flakyCases",
  "faithfulness",
  "answerRelevance",
  "taskSuccess",
  "recallAtK",
  "mrr",
  "ndcgAtK",
  "exactMatch",
]);

const METRIC_NAMES: Record<string, string> = {
  faithfulness: "Faithfulness",
  answer_relevance: "Answer relevance",
  task_success: "Task success (rubric)",
};

/** One judged score (ADR-0021), as a line: never a number for what was not scored. */
export function scoreText(s: Pick<RunScore, "metric" | "status" | "score" | "label" | "reason">): string {
  const name = METRIC_NAMES[s.metric] ?? s.metric;
  if (s.status === "evaluated" && s.score !== null) return `${name}: ${s.score}${s.label ? ` (${s.label})` : ""}`;
  if (s.status === "queued") return `${name}: scoring…`;
  if (s.status === "skipped") return `${name}: skipped (${s.reason ?? "no reason"})`;
  return `${name}: not scored (${s.reason ?? "failed"})`;
}

/** A judged mean with its denominator: "0.83 over 12 scored (2 skipped, 1 failed)", or "not measured". */
export function judgedText(j: JudgedSummary | null | undefined): string {
  if (!j) return "not asked";
  const rest = [j.skipped && `${j.skipped} skipped`, j.failed && `${j.failed} failed`].filter(Boolean).join(", ");
  const value = j.value === null ? "not measured" : String(j.value);
  return `${value} over ${j.scored} scored${rest ? ` (${rest})` : ""}`;
}
/** A label-based metric (ADR-0029): mean over the labeled turns measured. */
export function labeledText(l: LabeledSummary | null | undefined): string {
  if (!l) return "no labels";
  return `${l.value} over ${l.measured} labeled turn${l.measured === 1 ? "" : "s"}`;
}
/** Dollars with enough digits for fractions of a cent: "$0.000123". */
export function usdText(v: number | null | undefined): string {
  if (v === null || v === undefined) return "unknown";
  if (v === 0) return "$0";
  return v >= 0.01 ? `$${v.toFixed(4)}` : `$${v.toPrecision(3)}`;
}

/** One run's estimated cost (ADR-0022): "≈ $2.04e-5 estimated (prices 2026-12-08)", or why there is none. */
export function costText(c: CostEstimate | null | undefined): string {
  if (!c) return "";
  if (c.usd === null) return `cost not estimated (${c.reason ?? "no price"})`;
  return `≈ ${usdText(c.usd)} estimated (prices ${c.prices})`;
}

/** A total over runs or judge calls, only when all have an estimate. */
export function costSumText(c: CostSum | null | undefined): string {
  if (!c) return "";
  if (c.usd === null) {
    const missing = `not estimated for ${c.withoutEstimate} (${c.reason ?? "no price"})`;
    return c.withEstimate ? `≈ ${usdText(c.partialUsd)} for ${c.withEstimate}; ${missing}` : `cost ${missing}`;
  }
  return `≈ ${usdText(c.usd)}${c.prices.length ? ` (prices ${c.prices.join(", ")})` : ""}`;
}

/** An evaluation target's cost: total, with model and judge apart, or why there is no total. */
export function evalCostText(c: EvalCost | null | undefined): string {
  if (!c) return "not recorded";
  const parts = `model ${usdText(c.modelUsd)}, judge ${usdText(c.judgeUsd)}`;
  if (c.usd === null) return `not estimated (${parts}; ${c.reason ?? "no price"})`;
  const prices = c.prices.length ? `; prices ${c.prices.join(", ")}` : "";
  return `≈ ${usdText(c.usd)} (${parts}${c.perCaseUsd !== null ? `, ${usdText(c.perCaseUsd)} per case` : ""}${prices})`;
}

const POLICY = /^(\w+)\s*(>=|<=|==|>|<)\s*(-?[0-9.]+)(?:@(\d+))?$/;

export type Parsed<T> = { ok: true; value: T } | { ok: false; error: string };

/** "5", "latest", "5:label" or "stackId@5:label", separated by commas. Empty means the latest saved version. */
export function parseTargets(text: string): Parsed<EvalTargetIn[]> {
  const parts = text
    .split(",")
    .map((p) => p.trim())
    .filter(Boolean);
  const out: EvalTargetIn[] = [];
  for (const part of parts.length ? parts : ["latest"]) {
    let rest = part;
    const target: EvalTargetIn = {};
    const colon = rest.indexOf(":");
    if (colon >= 0) {
      target.label = rest.slice(colon + 1).trim();
      rest = rest.slice(0, colon).trim();
    }
    const at = rest.indexOf("@");
    if (at >= 0) {
      target.stackId = rest.slice(0, at).trim();
      rest = rest.slice(at + 1).trim();
    }
    if (rest !== "" && rest !== "latest") {
      if (!/^\d+$/.test(rest)) return { ok: false, error: `"${part}" is not a version number` };
      target.revision = Number(rest);
    }
    out.push(target);
  }
  return { ok: true, value: out };
}

/** One policy per line: metric<op>value[@minCases], e.g. passRate>=0.9@5. */
export function parsePolicies(text: string): Parsed<EvalPolicy[]> {
  const out: EvalPolicy[] = [];
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    if (!line) continue;
    const m = POLICY.exec(line);
    if (!m?.[1] || !METRICS.has(m[1])) return { ok: false, error: `"${line}" is not metric<op>value[@minCases] with a known metric` };
    const policy: EvalPolicy = { metric: m[1] as EvalPolicy["metric"], op: m[2] as EvalPolicy["op"], value: Number(m[3]) };
    if (m[4]) policy.minCases = Number(m[4]);
    out.push(policy);
  }
  return { ok: true, value: out };
}

/** "4/5 (80%)"; "—" when nothing was measured (never 0%). */
export function rateText(rate: Rate): string {
  if (rate.value === null) return "— (0 measured)";
  return `${rate.numerator}/${rate.denominator} (${Math.round(rate.value * 1000) / 10}%)`;
}

export function runSize(cases: number, turns: number, targets: number, repetitions: number): string {
  const executions = cases * targets * repetitions;
  const calls = turns * targets * repetitions;
  return `${executions} case run${executions === 1 ? "" : "s"}, ${calls} agent turn${calls === 1 ? "" : "s"}`;
}

/** ADR-0023: shown wherever a self-judged judge is named. */
export const SELF_JUDGED_NOTE =
  "Self-judged: no judge model is set, so the answering model scores its own answers, which tends to favour them. Set a different model as the evaluator's judge for an independent score.";

/** The judge's name, marked when it is the answering model judging itself. */
export function judgeText(j: { component: string | null; model: string | null; selfJudged?: boolean | null }): string {
  return `${j.component ?? ""} ${j.model ?? ""}`.trim() + (j.selfJudged ? " (self-judged)" : "");
}
