import { describe, expect, it } from "vitest";
import type { EvalCase } from "../api/client";
import { approve, caseKind, editCase, formatOf, localProblems, newCase, reviewLabel } from "./goldenFormat";

const generated: EvalCase = {
  id: "gen-answerable-001",
  tags: ["generated", "answerable"],
  turns: [{ user: "How long?", expect: { relevantDocuments: ["policy.pdf"], expectedAnswer: "5 days", minCitations: 1 } }],
  generatedBy: "golden-set@1 openai:m",
};

describe("golden set review", () => {
  it("labels AI cases until a person edits or approves them, keeping other checks", () => {
    expect(caseKind(generated)).toBe("answerable");
    expect(reviewLabel(generated)).toBe("AI · not reviewed");
    expect(reviewLabel(approve(generated))).toBe("AI · reviewed");
    const edited = editCase(generated, { expectedAnswer: "", relevantDocuments: "policy.pdf | faq.pdf", principal: " bob " });
    expect(edited.reviewed).toBe(true);
    expect(edited.principal).toBe("bob");
    expect(edited.turns[0]?.expect).toEqual({ relevantDocuments: ["policy.pdf", "faq.pdf"], minCitations: 1 });
    expect(reviewLabel({ id: "x", turns: [{ user: "q" }] })).toBeNull();
  });

  it("finds problems before saving and picks formats from file names", () => {
    const blank = newCase([generated]);
    expect(blank).toEqual({ id: "case-2", turns: [{ user: "" }] });
    expect(localProblems([generated, blank, { ...generated }])).toEqual([
      "case-2: a turn has no question",
      "gen-answerable-001: duplicate id",
    ]);
    expect(formatOf("golden.XLSX")).toBe("xlsx");
    expect(formatOf("cases.ndjson")).toBe("jsonl");
    expect(formatOf("notes.txt")).toBeNull();
  });
});
