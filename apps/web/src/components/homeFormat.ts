import type { ProjectStacks } from "./Home";

/** Newest first: each project's stacks by last update, and projects by their most recent stack. Empty projects go. */
export function newestFirst(groups: ProjectStacks[]): ProjectStacks[] {
  const time = (iso: string) => Date.parse(iso) || 0;
  return groups
    .filter((g) => g.stacks.length > 0)
    .map((g) => ({ ...g, stacks: [...g.stacks].sort((a, b) => time(b.updatedAt) - time(a.updatedAt)) }))
    .sort((a, b) => time(b.stacks[0]?.updatedAt ?? "") - time(a.stacks[0]?.updatedAt ?? ""));
}
