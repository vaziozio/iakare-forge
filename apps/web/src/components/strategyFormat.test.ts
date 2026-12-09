import { describe, expect, it } from "vitest";
import type { ComponentManifest } from "../ir/types";
import { latestPerId, sameComponent, strategyChoices } from "./strategyFormat";

const m = (id: string, version: string, executable: boolean, category = "chunker", targetMilestone: string | null = "M5") =>
  ({ id, version, executable, category, targetMilestone, displayName: id }) as unknown as ComponentManifest;

const registry = new Map(
  [
    m("chunker.semantic", "0.1.0", false),
    m("chunker.recursive", "0.1.0", true),
    m("chunker.recursive", "0.2.0", true),
    m("parser.http", "0.1.0", true, "parser"),
  ].map((x) => [`${x.id}@${x.version}`, x]),
);

describe("strategyChoices", () => {
  it("lists runnable strategies first and planned ones as coming, latest version only", () => {
    expect(strategyChoices(registry, "chunker")).toEqual([
      { ref: "chunker.recursive@0.2.0", label: "chunker.recursive", available: true },
      { ref: "chunker.semantic@0.1.0", label: "chunker.semantic — coming (M5)", available: false },
    ]);
  });

  it("keeps the node's own older version as an entry after the latest", () => {
    expect(strategyChoices(registry, "chunker", "chunker.recursive@0.1.0").map((c) => c.label)).toEqual([
      "chunker.recursive",
      "chunker.recursive 0.1.0 (older version)",
      "chunker.semantic — coming (M5)",
    ]);
    expect(strategyChoices(registry, "chunker", "chunker.recursive@0.2.0")).toHaveLength(2);
  });
});

describe("latestPerId", () => {
  it("keeps one manifest per id, its latest version (numeric order)", () => {
    const refs = latestPerId([m("a", "0.9.0", true), m("a", "0.10.0", true), m("b", "1.0.0", true)]).map((x) => `${x.id}@${x.version}`);
    expect(refs.sort()).toEqual(["a@0.10.0", "b@1.0.0"]);
  });
});

describe("sameComponent", () => {
  it("is true only for two versions of one component", () => {
    expect(sameComponent("chunker.recursive@0.1.0", "chunker.recursive@0.2.0")).toBe(true);
    expect(sameComponent("chunker.recursive@0.2.0", "chunker.semantic@0.1.0")).toBe(false);
  });
});
