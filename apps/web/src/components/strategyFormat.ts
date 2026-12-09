import type { ComponentManifest } from "../ir/types";

export interface StrategyChoice {
  ref: string;
  label: string;
  available: boolean;
}

const newer = (a: string, b: string) => a.localeCompare(b, undefined, { numeric: true }) > 0;

/** The latest version of each component id. Older versions stay in the registry so saved designs keep resolving,
 *  but a new node starts from the latest. */
export function latestPerId(manifests: Iterable<ComponentManifest>): ComponentManifest[] {
  const latest = new Map<string, ComponentManifest>();
  for (const m of manifests) {
    const seen = latest.get(m.id);
    if (!seen || newer(m.version, seen.version)) latest.set(m.id, m);
  }
  return [...latest.values()];
}

/** Every component of one category (e.g. "chunker") as a choice: the runnable ones first, planned ones marked as
 *  coming and not selectable (ADR-0033). One entry per component id, its latest version; the node's own older
 *  version (`current`) is kept as an entry so a saved design shows what it uses until the user upgrades it. */
export function strategyChoices(registry: Map<string, ComponentManifest>, category: string, current?: string): StrategyChoice[] {
  const choices = latestPerId([...registry.values()].filter((m) => m.category === category))
    .map((m) => ({
      ref: `${m.id}@${m.version}`,
      available: m.executable,
      label: m.executable ? m.displayName : `${m.displayName} — coming${m.targetMilestone ? ` (${m.targetMilestone})` : ""}`,
    }))
    .sort((a, b) => Number(b.available) - Number(a.available) || a.label.localeCompare(b.label));
  const own = current ? registry.get(current) : undefined;
  if (own && own.category === category && !choices.some((c) => c.ref === current)) {
    const at = choices.findIndex((c) => c.ref.startsWith(`${own.id}@`));
    const older = { ref: current!, available: own.executable, label: `${own.displayName} ${own.version} (older version)` };
    choices.splice(at < 0 ? choices.length : at + 1, 0, older);
  }
  return choices;
}

/** Whether switching from one component ref to another only changes its version (same id): its settings carry over. */
export function sameComponent(a: string, b: string): boolean {
  return a.split("@", 1)[0] === b.split("@", 1)[0];
}
