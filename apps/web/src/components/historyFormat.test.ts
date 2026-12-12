import { describe, expect, it } from "vitest";
import type { DiffItemChange } from "../api/client";
import { countOps, formatValue, groupChanges, itemTitle, shorten, sideLabel } from "./historyFormat";

const change = (over: Partial<DiffItemChange>): DiffItemChange => ({
  kind: "node",
  op: "changed",
  id: "n",
  path: [],
  summary: "",
  fields: [],
  ...over,
});

describe("historyFormat", () => {
  it("groups changes in a fixed order and drops empty groups", () => {
    const groups = groupChanges([change({ kind: "edge", id: "e" }), change({ kind: "architecture", id: "" }), change({ id: "a" })]);
    expect(groups.map((g) => g.label)).toEqual(["Architecture", "Components", "Connections"]);
  });

  it("titles items with their subgroup path", () => {
    expect(itemTitle(change({ id: "rerank", path: ["retrieval"] }))).toBe("retrieval › rerank");
    expect(itemTitle(change({ kind: "architecture", id: "" }))).toBe("Architecture");
  });

  it("counts operations", () => {
    expect(countOps([change({ op: "added" }), change({ op: "added" }), change({ op: "removed" })])).toEqual({
      added: 2,
      removed: 1,
      changed: 0,
    });
  });

  it("formats values on one line", () => {
    expect(formatValue("hello")).toBe("hello");
    expect(formatValue(5)).toBe("5");
    expect(formatValue(null)).toBe("null");
    expect(formatValue({ a: [1, 2] })).toBe('{"a":[1,2]}');
    expect(formatValue(undefined)).toBe("—");
  });

  it("shortens long values", () => {
    expect(shorten("abc", 5)).toEqual({ text: "abc", cut: false });
    expect(shorten("abcdefgh", 5)).toEqual({ text: "abcde…", cut: true });
  });

  it("labels sides", () => {
    expect(sideLabel("draft")).toBe("draft");
    expect(sideLabel(3)).toBe("v3");
  });
});
