import { describe, expect, it } from "vitest";
import type { QualitySection } from "../api/client";
import { checkLine, policySummary, policyText, qualityBadge, qualityHeadline } from "./deployFormat";
import { parsePolicies } from "./evalFormat";

const base: QualitySection = {
  required: true,
  mode: "block",
  status: "fail",
  policy: null,
  evidence: null,
  checks: [],
  notes: [],
  override: null,
};

describe("release quality", () => {
  it("writes the policy in the gate syntax, which parses back to the same checks", () => {
    const text = policyText([
      { metric: "passRate", op: ">=", value: 0.97, minCases: 20 },
      { metric: "writesWithoutConfirmation", op: "==", value: 0, minCases: 1 },
    ]);
    expect(text).toBe("passRate>=0.97@20\nwritesWithoutConfirmation==0");
    const parsed = parsePolicies(text);
    expect(parsed.ok && parsed.value).toEqual([
      { metric: "passRate", op: ">=", value: 0.97, minCases: 20 },
      { metric: "writesWithoutConfirmation", op: "==", value: 0 },
    ]);
  });

  it("shows the measured value against the bar, and why a check did not pass", () => {
    const pass = { metric: "passRate", op: ">=", value: 0.97, minCases: 20, measured: 0.97143, status: "pass", reason: null } as const;
    expect(checkLine(pass)).toBe("passRate 0.971 ≥ 0.97");
    expect(checkLine({ ...pass, measured: null, status: "insufficient", reason: "10 case(s), the policy needs 20" })).toBe(
      "passRate — ≥ 0.97 (10 case(s), the policy needs 20)",
    );
  });

  it("never shows a blocked or unchecked release as fine", () => {
    expect(qualityBadge({ ...base, status: "pass" })).toBe("ok");
    expect(qualityBadge(base)).toBe("error");
    expect(qualityBadge({ ...base, status: "missing", override: { by: "ana", reason: "rollback" } })).toBe("warning");
    expect(qualityBadge({ ...base, status: "not_required", required: false })).toBe("warning");
    expect(qualityHeadline({ ...base, status: "stale" })).toBe("was evaluated too long ago");
    expect(qualityBadge({ ...base, mode: "warn" })).toBe("warning"); // a failing version under a warn-only policy
  });

  it("says whether the policy blocks and which cases count", () => {
    expect(policySummary({ checks: [1, 2] })).toBe("2 checks, evidence ≤ 14 days, reviewed golden set, blocks");
    expect(policySummary({ checks: [1], maxEvidenceAgeDays: 30, mode: "warn", requireReviewedDataset: false })).toBe(
      "1 check, evidence ≤ 30 days, unreviewed cases allowed, warns only",
    );
  });
});
