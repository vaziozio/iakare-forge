import { describe, expect, it } from "vitest";
import { judgedText, parsePolicies, parseTargets, rateText, runSize, scoreText } from "./evalFormat";

describe("evaluation panel helpers", () => {
  it("parses targets like the CLI", () => {
    expect(parseTargets("")).toEqual({ ok: true, value: [{}] });
    expect(parseTargets("5, 4:old, abc@3:openai")).toEqual({
      ok: true,
      value: [{ revision: 5 }, { revision: 4, label: "old" }, { stackId: "abc", revision: 3, label: "openai" }],
    });
    expect(parseTargets("v5").ok).toBe(false);
  });

  it("parses policies and refuses unknown metrics", () => {
    expect(parsePolicies("passRate>=0.9@5\n\nwritesWithoutConfirmation == 0")).toEqual({
      ok: true,
      value: [
        { metric: "passRate", op: ">=", value: 0.9, minCases: 5 },
        { metric: "writesWithoutConfirmation", op: "==", value: 0 },
      ],
    });
    expect(parsePolicies("accuracy>=0.9").ok).toBe(false);
  });

  it("never shows an unmeasured rate as zero", () => {
    expect(rateText({ value: null, numerator: 0, denominator: 0 })).toBe("— (0 measured)");
    expect(rateText({ value: 0.8, numerator: 4, denominator: 5 })).toBe("4/5 (80%)");
    expect(runSize(3, 5, 2, 2)).toBe("12 case runs, 20 agent turns");
  });

  it("shows judged scores without inventing numbers", () => {
    const base = { metric: "faithfulness", label: null, reason: null, score: null };
    expect(scoreText({ ...base, status: "evaluated", score: 0.6667, label: "2/3 supported" })).toBe("Faithfulness: 0.6667 (2/3 supported)");
    expect(scoreText({ ...base, status: "queued" })).toBe("Faithfulness: scoring…");
    expect(scoreText({ ...base, status: "skipped", reason: "no_context" })).toBe("Faithfulness: skipped (no_context)");
    expect(scoreText({ ...base, metric: "answer_relevance", status: "failed", reason: "timeout" })).toBe(
      "Answer relevance: not scored (timeout)",
    );
    expect(judgedText(null)).toBe("not asked");
    expect(judgedText({ value: 0.75, scored: 2, asked: 4, skipped: 1, failed: 1, reasons: {} })).toBe(
      "0.75 over 2 scored (1 skipped, 1 failed)",
    );
    expect(judgedText({ value: null, scored: 0, asked: 1, skipped: 1, failed: 0, reasons: {} })).toBe(
      "not measured over 0 scored (1 skipped)",
    );
  });
});
