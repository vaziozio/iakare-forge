import type { DatasetFormat, EvalCase } from "../api/client";

/** Pure helpers of the golden-set review screen (ADR-0030). */

export type CaseKind = "answerable" | "access_denied" | "negative" | "other";

export function caseKind(c: EvalCase): CaseKind {
  for (const k of ["answerable", "access_denied", "negative"] as const) if (c.tags?.includes(k)) return k;
  return "other";
}

/** "AI, not reviewed" until a person edits or approves it; hand-written cases have no badge. */
export function reviewLabel(c: EvalCase): string | null {
  if (!c.generatedBy) return null;
  return c.reviewed ? "AI · reviewed" : "AI · not reviewed";
}

export interface FirstTurnPatch {
  id?: string;
  principal?: string;
  user?: string;
  expectedAnswer?: string;
  relevantDocuments?: string;
}

/** Edit the case and its first turn; every other check is kept. Editing counts as a review. */
export function editCase(c: EvalCase, patch: FirstTurnPatch): EvalCase {
  const [first, ...rest] = c.turns;
  const expect: Record<string, unknown> = { ...(first?.expect ?? {}) };
  if (patch.expectedAnswer !== undefined) {
    if (patch.expectedAnswer.trim()) expect.expectedAnswer = patch.expectedAnswer;
    else delete expect.expectedAnswer;
  }
  if (patch.relevantDocuments !== undefined) {
    const docs = splitList(patch.relevantDocuments);
    if (docs.length) expect.relevantDocuments = docs;
    else delete expect.relevantDocuments;
  }
  const turn: EvalCase["turns"][number] = { ...(first ?? { user: "" }) };
  if (Object.keys(expect).length) turn.expect = expect;
  else delete turn.expect;
  if (patch.user !== undefined) turn.user = patch.user;
  const out: EvalCase = { ...c, turns: [turn, ...rest] };
  if (patch.id !== undefined) out.id = patch.id;
  if (patch.principal !== undefined) {
    if (patch.principal.trim()) out.principal = patch.principal.trim();
    else delete out.principal;
  }
  if (out.generatedBy) out.reviewed = true;
  return out;
}

export function approve(c: EvalCase): EvalCase {
  return c.generatedBy ? { ...c, reviewed: true } : c;
}

export function splitList(text: string): string[] {
  return text
    .split(/[|,]/)
    .map((s) => s.trim())
    .filter(Boolean);
}

export function newCase(existing: EvalCase[]): EvalCase {
  const ids = new Set(existing.map((c) => c.id));
  let n = existing.length + 1;
  while (ids.has(`case-${n}`)) n++;
  return { id: `case-${n}`, turns: [{ user: "" }] };
}

/** Problems the server would refuse, shown before saving. */
export function localProblems(cases: EvalCase[]): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  if (!cases.length) out.push("no cases");
  for (const c of cases) {
    if (!/^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$/.test(c.id)) out.push(`${c.id || "(empty id)"}: id must be letters, digits, _ . -`);
    if (seen.has(c.id)) out.push(`${c.id}: duplicate id`);
    seen.add(c.id);
    if (c.turns.some((t) => !t.user.trim())) out.push(`${c.id}: a turn has no question`);
  }
  return out;
}

export function formatOf(filename: string): DatasetFormat | null {
  const ext = filename.toLowerCase().split(".").pop();
  if (ext === "csv" || ext === "xlsx" || ext === "json") return ext;
  if (ext === "jsonl" || ext === "ndjson") return "jsonl";
  return null;
}
