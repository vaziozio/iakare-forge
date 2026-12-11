import { describe, expect, it } from "vitest";
import type { EvalCase } from "../api/client";
import { expectations, highlight, needsReview, reviewedCases, summarize } from "./hitlFormat";

const gen = (id: string, extra: Partial<EvalCase> = {}): EvalCase => ({
  id,
  turns: [{ user: `q ${id}`, expect: { answerContains: ["Joker"], relevantDocuments: ["imdb-movies-2019.csv"] } }],
  generatedBy: "script:test@1",
  ...extra,
});

describe("hitl review", () => {
  it("only generated, unreviewed cases need a person", () => {
    expect(needsReview(gen("a"))).toBe(true);
    expect(needsReview(gen("b", { reviewed: true }))).toBe(false);
    expect(needsReview({ id: "hand", turns: [{ user: "hi" }] })).toBe(false);
  });

  it("counts decisions and what is still pending", () => {
    const cases = [gen("a"), gen("b"), gen("c"), gen("d", { reviewed: true }), { id: "hand", turns: [{ user: "x" }] }];
    expect(summarize(cases, ["approved", "rejected", null, null, null])).toEqual({ approved: 1, edited: 0, rejected: 1, pending: 1 });
  });

  it("builds the next version: rejected left out, approved marked reviewed, the rest unchanged", () => {
    const edited = { ...gen("b"), reviewed: true };
    const out = reviewedCases([gen("a"), edited, gen("c"), gen("d")], ["approved", "edited", "rejected", null]);
    expect(out.map((c) => [c.id, c.reviewed ?? false])).toEqual([
      ["a", true],
      ["b", true],
      ["d", false],
    ]);
  });

  it("highlights every matched term, case-insensitively, longest first", () => {
    const segs = highlight("1. Joker (2019) and JOKER 2", ["joker", "Joker (2019)"]);
    expect(segs.filter((s) => s.hit).map((s) => s.text)).toEqual(["Joker (2019)", "JOKER"]);
    expect(segs.map((s) => s.text).join("")).toBe("1. Joker (2019) and JOKER 2");
    expect(highlight("plain", [])).toEqual([{ text: "plain", hit: false }]);
    // Whole words: "22" is not highlighted inside "1,220" or "122K".
    expect(highlight("22 films; 1,220 votes; 122K", ["22"]).filter((s) => s.hit)).toEqual([{ text: "22", hit: true }]);
  });

  it("lists what a case checks in words", () => {
    const c: EvalCase = {
      id: "neg",
      turns: [{ user: "?", expect: { rubric: "Says the documents do not list actors.", maxCitations: 0 } }, { user: "again" }],
    };
    expect(expectations(c)).toEqual([
      { label: "Judged against", value: "Says the documents do not list actors." },
      { label: "Also checks", value: "maxCitations" },
      { label: "Turns", value: "2 (later turns are kept as they are)" },
    ]);
  });
});
