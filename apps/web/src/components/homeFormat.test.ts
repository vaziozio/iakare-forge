import { describe, expect, it } from "vitest";
import type { ProjectStacks } from "./Home";
import { newestFirst } from "./homeFormat";

const stack = (id: string, updatedAt: string) => ({ id, projectId: "p", name: id, draftVersion: 1, latestRevision: 1, updatedAt });
const group = (name: string, stacks: ReturnType<typeof stack>[]): ProjectStacks => ({
  project: { id: name, name, description: null, status: "active", createdAt: "2026-12-01T00:00:00Z" },
  stacks,
});

describe("home architectures", () => {
  it("lists the most recently updated first, projects ordered by their newest stack", () => {
    const out = newestFirst([
      group("Default", [stack("old", "2026-12-07T10:00:00Z"), stack("mid", "2026-12-09T10:00:00Z")]),
      group("Empty", []),
      group("IMDb", [stack("imdb-256", "2026-12-09T22:00:00Z"), stack("imdb-512", "2026-12-11T06:00:00Z")]),
    ]);
    expect(out.map((g) => [g.project.name, g.stacks.map((s) => s.id)])).toEqual([
      ["IMDb", ["imdb-512", "imdb-256"]],
      ["Default", ["mid", "old"]],
    ]);
  });
});
