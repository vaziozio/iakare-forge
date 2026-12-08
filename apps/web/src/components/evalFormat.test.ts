import { describe, expect, it } from "vitest";
import { parsePolicies, parseTargets, rateText, runSize } from "./evalFormat";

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
});
