// Pure helpers for the wizard's files (ADR-0031): the shape the chunking rules read, and the chunking suggestion merged
// into the planner's adjustments. The server checks every setting again (ADR-0015).
import type { ChunkingSuggestion, FileProfile, FileShape, TemplateAdjustment } from "../api/client";

export const PROFILE_BY = "document profile (rules)";
export const TIERS = ["lean", "balanced", "robust"] as const;

export function shapeOf(p: FileProfile): FileShape {
  return { kind: p.kind, units: p.units, headings: p.headings, headingsMethod: p.headingsMethod, tables: p.tables };
}

/** Adds the chunking settings to every design, replacing any chunk setting the planner proposed. */
export function withChunking(
  planner: Record<string, TemplateAdjustment> | undefined,
  plannerBy: string | undefined,
  chunking: ChunkingSuggestion | null,
): { adjustments?: Record<string, TemplateAdjustment>; by?: string } {
  if (!chunking) return { adjustments: planner, by: plannerBy };
  const settings = (["chunkSize", "overlap"] as const).map((key) => ({
    node: "chunk",
    key,
    value: chunking[key],
    why: chunking.reasons[key] ?? "",
  }));
  const out: Record<string, TemplateAdjustment> = {};
  for (const tier of TIERS) {
    const base = planner?.[tier] ?? {};
    out[tier] = { ...base, settings: [...(base.settings ?? []).filter((s) => s.node !== "chunk"), ...settings] };
  }
  return { adjustments: out, by: plannerBy ? `${plannerBy} + ${PROFILE_BY}` : PROFILE_BY };
}

export function piiSummary(p: FileProfile): string | null {
  const parts = Object.entries(p.piiSignals).map(([k, n]) => `${n} ${k.replace("_", " ")}`);
  return parts.length ? parts.join(", ") : null;
}

export function sizeLabel(bytes: number): string {
  return bytes >= 1_000_000 ? `${(bytes / 1_000_000).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1000))} kB`;
}
