import type { DiffItemChange, DiffItemKind } from "../api/client";

/** Pure helpers of the History panel (ADR-0035). */

/** "draft" is the server draft; a number is a saved version. */
export type Side = "draft" | number;

const GROUPS: { kind: DiffItemKind; label: string }[] = [
  { kind: "architecture", label: "Architecture" },
  { kind: "subgraph", label: "Subgroups" },
  { kind: "node", label: "Components" },
  { kind: "edge", label: "Connections" },
  { kind: "entrypoint", label: "Entry points" },
  { kind: "policy", label: "Policies" },
  { kind: "publicPort", label: "Public ports" },
];

export interface DiffGroup {
  kind: DiffItemKind;
  label: string;
  changes: DiffItemChange[];
}

/** Changes grouped by kind in a fixed order; empty groups are left out. */
export function groupChanges(changes: DiffItemChange[]): DiffGroup[] {
  return GROUPS.map((g) => ({ ...g, changes: changes.filter((c) => c.kind === g.kind) })).filter((g) => g.changes.length > 0);
}

/** "retrieval › rerank" for an item inside subgroups, its id otherwise; the architecture has no id. */
export function itemTitle(c: DiffItemChange): string {
  if (c.kind === "architecture") return "Architecture";
  return [...c.path, c.id].join(" › ");
}

export function countOps(changes: DiffItemChange[]): { added: number; removed: number; changed: number } {
  const out = { added: 0, removed: 0, changed: 0 };
  for (const c of changes) out[c.op] += 1;
  return out;
}

/** A value as one line: strings as they are, everything else as JSON. */
export function formatValue(value: unknown): string {
  if (value === undefined) return "—";
  if (typeof value === "string") return value;
  return JSON.stringify(value);
}

export const SHORT_VALUE = 160;

/** The value cut to `max` characters, and whether it was cut. */
export function shorten(text: string, max = SHORT_VALUE): { text: string; cut: boolean } {
  return text.length > max ? { text: `${text.slice(0, max)}…`, cut: true } : { text, cut: false };
}

export function sideLabel(side: Side): string {
  return side === "draft" ? "draft" : `v${side}`;
}
