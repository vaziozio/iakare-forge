import { describe, expect, it } from "vitest";
import {
  costSumText,
  costText,
  evalCostText,
  judgeText,
  judgedText,
  labeledText,
  parsePolicies,
  parseTargets,
  rateText,
  runSize,
  scoreText,
  usdText,
} from "./evalFormat";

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
    expect(labeledText(null)).toBe("no labels");
    expect(labeledText({ value: 0.5, measured: 2 })).toBe("0.5 over 2 labeled turns");
    expect(parsePolicies("recallAtK>=0.8@5").ok).toBe(true);
    expect(judgedText({ value: 0.75, scored: 2, asked: 4, skipped: 1, failed: 1, reasons: {} })).toBe(
      "0.75 over 2 scored (1 skipped, 1 failed)",
    );
    expect(judgedText({ value: null, scored: 0, asked: 1, skipped: 1, failed: 0, reasons: {} })).toBe(
      "not measured over 0 scored (1 skipped)",
    );
  });

  it("shows cost as an estimate with its price date, never a guessed number (ADR-0022)", () => {
    const base = { estimated: true as const, notIncluded: ["embeddings"] };
    expect(costText({ ...base, usd: 0.0000204, prices: "2026-12-08", reason: null })).toBe("≈ $0.0000204 estimated (prices 2026-12-08)");
    expect(costText({ ...base, usd: null, prices: null, reason: "no price for openai/x in table 2026-12-08" })).toBe(
      "cost not estimated (no price for openai/x in table 2026-12-08)",
    );
    expect(usdText(0)).toBe("$0");
    expect(usdText(1.23456)).toBe("$1.2346");
    expect(
      evalCostText({
        usd: 0.0046,
        modelUsd: 0.004,
        judgeUsd: 0.0006,
        perCaseUsd: 0.0023,
        turnsWithoutEstimate: 0,
        judgeScoresWithoutEstimate: 0,
        reason: null,
        prices: ["2026-12-08"],
        estimated: true,
      }),
    ).toBe("≈ $0.00460 (model $0.00400, judge $0.000600, $0.00230 per case; prices 2026-12-08)");
    const none = { usd: null, meanUsd: null, partialUsd: 0, withEstimate: 0, withoutEstimate: 2, reason: null, prices: [] };
    expect(costSumText({ ...none, estimated: true })).toBe("cost not estimated for 2 (no price)");
    expect(costSumText({ ...none, partialUsd: 0.0001331, withEstimate: 1, reason: "old", estimated: true })).toBe(
      "≈ $0.000133 for 1; not estimated for 2 (old)",
    );
  });

  it("marks a self-judged judge (ADR-0023)", () => {
    expect(judgeText({ component: "model.openai", model: "gpt-6-luna", selfJudged: true })).toBe("model.openai gpt-6-luna (self-judged)");
    expect(judgeText({ component: "model.gemini", model: "gemini-4-neon", selfJudged: false })).toBe("model.gemini gemini-4-neon");
    expect(judgeText({ component: "model.gemini", model: null, selfJudged: null })).toBe("model.gemini");
  });
});
