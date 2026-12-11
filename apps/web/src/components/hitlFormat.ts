import type { EvalCase } from "../api/client";
import { approve } from "./goldenFormat";

/** Pure helpers of the HITL actions screen (ADR-0034). */

export type Decision = "approved" | "edited" | "rejected";

/** A generated case nobody has approved or edited yet (ADR-0030). */
export function needsReview(c: EvalCase): boolean {
  return Boolean(c.generatedBy) && !c.reviewed;
}

export interface ReviewSummary {
  approved: number;
  edited: number;
  rejected: number;
  /** Generated, unreviewed and still without a decision. */
  pending: number;
}

export function summarize(original: EvalCase[], decisions: (Decision | null)[]): ReviewSummary {
  const out: ReviewSummary = { approved: 0, edited: 0, rejected: 0, pending: 0 };
  original.forEach((c, i) => {
    const d = decisions[i];
    if (d) out[d] += 1;
    else if (needsReview(c)) out.pending += 1;
  });
  return out;
}

/** The cases of the next version: rejected ones left out, approved ones marked reviewed, the rest as they are. */
export function reviewedCases(current: EvalCase[], decisions: (Decision | null)[]): EvalCase[] {
  return current.flatMap((c, i) => {
    const d = decisions[i];
    if (d === "rejected") return [];
    return [d === "approved" ? approve(c) : c];
  });
}

export interface Segment {
  text: string;
  hit: boolean;
}

/** Split a passage around the matched terms (case-insensitive, whole words as the server matches them). */
export function highlight(text: string, terms: string[]): Segment[] {
  const wanted = terms.map((t) => t.trim()).filter(Boolean);
  if (!wanted.length) return [{ text, hit: false }];
  const escaped = wanted.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).sort((a, b) => b.length - a.length);
  const re = new RegExp(`(?<![\\p{L}\\p{N}_])(${escaped.join("|")})(?![\\p{L}\\p{N}_])`, "giu");
  const out: Segment[] = [];
  let last = 0;
  for (const m of text.matchAll(re)) {
    const at = m.index ?? 0;
    if (at > last) out.push({ text: text.slice(last, at), hit: false });
    out.push({ text: m[0], hit: true });
    last = at + m[0].length;
  }
  if (last < text.length) out.push({ text: text.slice(last), hit: false });
  return out;
}

export interface Expectation {
  label: string;
  value: string;
}

/** What the first turn checks, as label/value pairs a reviewer can read. Later turns are counted. */
export function expectations(c: EvalCase): Expectation[] {
  const e = (c.turns[0]?.expect ?? {}) as Record<string, unknown>;
  const out: Expectation[] = [];
  const list = (v: unknown) => (Array.isArray(v) ? v.map(String).join(" · ") : String(v));
  const labels: [string, string][] = [
    ["expectedAnswer", "Expected answer"],
    ["answerContains", "Answer must contain"],
    ["answerNotContains", "Answer must not contain"],
    ["relevantDocuments", "Relevant documents"],
    ["rubric", "Judged against"],
    ["minCitations", "Citations at least"],
  ];
  for (const [key, label] of labels) if (e[key] !== undefined) out.push({ label, value: list(e[key]) });
  const other = Object.keys(e).filter((k) => !labels.some(([key]) => key === k));
  if (other.length) out.push({ label: "Also checks", value: other.join(", ") });
  if (c.turns.length > 1) out.push({ label: "Turns", value: `${c.turns.length} (later turns are kept as they are)` });
  return out;
}
