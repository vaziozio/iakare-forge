// Pure helpers of the Evaluate panel (ADR-0018): same target and policy syntax as the `iakare eval` CLI.
import type { EvalPolicy, EvalTargetIn, Rate } from "../api/client";

const METRICS = new Set(["passRate", "assertionPassRate", "writesWithoutConfirmation", "providerErrorRate", "flakyCases"]);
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
