// Pure helpers of the Runs view (ADR-0027).
import type { DashboardFigures } from "../api/client";

/** A trace link from the operator's template ({traceId}), or null to show the id as text. */
export function traceLink(template: string | null | undefined, traceId: string): string | null {
  if (!template || !template.includes("{traceId}")) return null;
  return template.split("{traceId}").join(encodeURIComponent(traceId));
}

/** A "nice" upper bound for an axis: 1, 2 or 5 times a power of ten, at least the max. */
export function niceMax(max: number): number {
  if (!(max > 0)) return 1;
  const p = 10 ** Math.floor(Math.log10(max));
  for (const m of [1, 2, 5, 10]) if (m * p >= max) return m * p;
  return 10 * p;
}

export interface Metric {
  key: string;
  title: string;
  /** null: nothing measured that day (drawn as a gap, never as zero). */
  value: (d: DashboardFigures) => number | null;
  /** A value that is only part of the day (e.g. cost of the runs that have an estimate): drawn outlined. */
  partial?: (d: DashboardFigures) => boolean;
  format: (v: number) => string;
  kind: "bar" | "line";
}

export const DAILY_METRICS: Metric[] = [
  { key: "runs", title: "Runs", value: (d) => d.runs, format: (v) => String(v), kind: "bar" },
  { key: "failed", title: "Failed runs", value: (d) => d.failed, format: (v) => String(v), kind: "bar" },
  {
    key: "p95",
    title: "Latency p95",
    value: (d) => d.latencyMs.p95,
    format: (v) => (v >= 1000 ? `${+(v / 1000).toFixed(1)} s` : `${Math.round(v)} ms`),
    kind: "line",
  },
  {
    // A day is a total only when every run has an estimate (ADR-0022); otherwise partial (see below).
    key: "cost",
    title: "Estimated cost (USD)",
    // Days where some runs have no estimate show the sum of those that do, outlined and labelled as partial.
    value: (d) => (d.runs === 0 ? 0 : (d.cost.usd ?? d.cost.partialUsd)),
    partial: (d) => d.runs > 0 && d.cost.usd === null,
    format: (v) => (v === 0 ? "$0" : v < 0.01 ? `$${v.toPrecision(2)}` : `$${v.toFixed(2)}`),
    kind: "bar",
  },
];

export function shortDay(iso: string): string {
  return iso.slice(5); // MM-DD
}
