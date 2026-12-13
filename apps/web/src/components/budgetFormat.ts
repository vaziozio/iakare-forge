// Monthly cost budgets (ADR-0045): text for the budget panel. Every figure comes from the API; nothing is estimated here.
import type { Budget, BudgetAlert, BudgetScope, Opportunity } from "../api/client";
import { usdText } from "./evalFormat";

export const SCOPE_LABEL: Record<BudgetScope, string> = {
  stack: "This design",
  project: "Project",
  tenant: "Organisation (tenant)",
};

export const RULE_TITLE: Record<string, string> = {
  forecast_over_limit: "The month will end above the limit",
  spend_without_estimate: "Spend without a cost estimate",
  evaluation_share: "Evaluation is most of the spend",
  concentration: "One design takes most of the spend",
  large_context: "Most of the cost is input tokens",
  cheaper_target_as_good: "A cheaper version passed as many cases",
};

export function pct(fraction: number): string {
  return `${Math.round(fraction * 100)}%`;
}

/** "50, 80, 100" → [0.5, 0.8, 1]; an error message for anything else. */
export function parseThresholds(text: string): number[] | string {
  const parts = text
    .split(/[,;\s]+/)
    .map((s) => s.trim().replace(/%$/, ""))
    .filter(Boolean);
  if (!parts.length) return "Give at least one percentage, such as 50, 80, 100.";
  const out: number[] = [];
  for (const p of parts) {
    const n = Number(p);
    if (!Number.isFinite(n) || n <= 0 || n > 150) return `${p} is not a percentage between 1 and 150.`;
    out.push(Math.round(n * 100) / 10000);
  }
  return [...new Set(out)].sort((a, b) => a - b);
}

export function thresholdsText(t: number[]): string {
  return t.map((x) => String(Math.round(x * 1000) / 10)).join(", ");
}

export type Tone = "ok" | "warn" | "bad";

/** The budget's state in one line, with the tone of its icon. */
export function budgetStatus(b: Budget): { tone: Tone; icon: string; text: string } {
  if (b.reached) {
    return b.onReach === "block"
      ? { tone: "bad", icon: "⛔", text: "Limit reached: new runs are refused until the month turns or the limit is raised." }
      : { tone: "bad", icon: "⚠", text: "Limit reached: alert only, runs go on." };
  }
  if (b.projectedUsd !== null && b.projectedUsd > b.monthlyUsd) {
    return {
      tone: "warn",
      icon: "⚠",
      text: `At this rate the month ends at ${usdText(b.projectedUsd)}${b.exhaustsOn ? `; the limit is reached on ${b.exhaustsOn}` : ""}.`,
    };
  }
  if (b.projectedUsd === null) return { tone: "ok", icon: "✓", text: "Under the limit. Too early in the month for a forecast." };
  return { tone: "ok", icon: "✓", text: `Under the limit. At this rate the month ends at ${usdText(b.projectedUsd)}.` };
}

export function alertText(a: BudgetAlert): string {
  const when = `${a.at.replace("T", " ").slice(0, 16)} UTC`;
  if (a.kind === "forecast") {
    return `${when} · forecast: ${a.projectedUsd !== null ? usdText(a.projectedUsd) : "?"} by month end, above ${usdText(a.limitUsd)}`;
  }
  return `${when} · ${pct(a.threshold)} of the limit reached (${usdText(a.spentUsd)} of ${usdText(a.limitUsd)})`;
}

/** The evidence of an opportunity as short "key value" pairs, without the subject's ids. */
export function evidenceText(o: Opportunity): string {
  return Object.entries(o.evidence)
    .map(([k, v]) => {
      if (v === null || v === undefined) return null;
      if (typeof v === "number" && /share/i.test(k)) return `${k} ${pct(v)}`;
      if (typeof v === "number" && /usd/i.test(k)) return `${k} ${usdText(v)}`;
      if (typeof v === "object") return `${k} ${JSON.stringify(v)}`;
      return `${k} ${String(v)}`;
    })
    .filter(Boolean)
    .join(" · ");
}

/** Width of the spent bar and position of the forecast mark, in % of the track (the track ends at the limit). */
export function meter(b: Budget): { spent: number; forecast: number | null } {
  const limit = b.monthlyUsd;
  if (limit <= 0) return { spent: b.spentUsd > 0 ? 100 : 0, forecast: null };
  const clamp = (v: number) => Math.max(0, Math.min(100, v));
  return {
    spent: clamp((b.spentUsd / limit) * 100),
    forecast: b.projectedUsd === null ? null : clamp((b.projectedUsd / limit) * 100),
  };
}
