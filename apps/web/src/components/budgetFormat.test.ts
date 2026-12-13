import { describe, expect, it } from "vitest";
import type { Budget } from "../api/client";
import { alertText, budgetStatus, evidenceText, meter, parseThresholds, thresholdsText } from "./budgetFormat";

const base: Budget = {
  id: "b1",
  scope: "stack",
  scopeId: "s1",
  monthlyUsd: 10,
  onReach: "block",
  thresholds: [0.5, 0.8, 1],
  timezone: "UTC",
  period: "2026-12",
  spentUsd: 4,
  usedFraction: 0.4,
  withoutEstimate: 0,
  projectedUsd: 8,
  exhaustsOn: null,
  reached: false,
  estimated: true,
  updatedBy: "local-user",
  updatedAt: null,
  alerts: [],
};

describe("budget panel text", () => {
  it("parses thresholds as percentages", () => {
    expect(parseThresholds("50, 80, 100")).toEqual([0.5, 0.8, 1]);
    expect(parseThresholds("80% 50%")).toEqual([0.5, 0.8]);
    expect(parseThresholds("")).toMatch(/at least one/);
    expect(parseThresholds("0, 200")).toMatch(/not a percentage/);
    expect(thresholdsText([0.5, 0.8, 1])).toBe("50, 80, 100");
  });

  it("says whether runs are refused, and when the limit is reached at this rate", () => {
    expect(budgetStatus(base).tone).toBe("ok");
    const over = budgetStatus({ ...base, projectedUsd: 12.4, exhaustsOn: "2026-12-26" });
    expect(over).toMatchObject({ tone: "warn" });
    expect(over.text).toContain("2026-12-26");
    expect(budgetStatus({ ...base, reached: true }).text).toContain("refused");
    expect(budgetStatus({ ...base, reached: true, onReach: "alert" }).text).toContain("alert only");
    expect(budgetStatus({ ...base, projectedUsd: null }).text).toContain("Too early");
  });

  it("draws the bar up to the limit", () => {
    expect(meter(base)).toEqual({ spent: 40, forecast: 80 });
    expect(meter({ ...base, spentUsd: 15, projectedUsd: 30 })).toEqual({ spent: 100, forecast: 100 });
    expect(meter({ ...base, monthlyUsd: 0, spentUsd: 1 })).toEqual({ spent: 100, forecast: null });
  });

  it("describes alerts and evidence", () => {
    expect(alertText({ kind: "threshold", threshold: 0.8, spentUsd: 8, limitUsd: 10, projectedUsd: null, at: "2026-12-12T19:43:48" })).toBe(
      "2026-12-12 19:43 UTC · 80% of the limit reached ($8.0000 of $10.0000)",
    );
    expect(
      evidenceText({
        rule: "evaluation_share",
        severity: "medium",
        subject: {},
        evidence: { share: 0.9783, usd: 2.3256 },
        suggestion: "",
      }),
    ).toBe("share 98% · usd $2.3256");
  });
});
