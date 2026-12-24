import { describe, expect, it } from "vitest";
import type { EvalResultRow, QualityStack } from "../api/client";
import {
  answersLine,
  caseReview,
  caseRows,
  feedbackLine,
  onlineVotesLine,
  passLine,
  redactionLine,
  releaseLine,
  reviewersLine,
  reviewState,
  runVoteText,
  voteLine,
  when,
} from "./qualityFormat";

const result = (caseId: string, passed: boolean, extra: Partial<EvalResultRow> = {}): EvalResultRow => ({
  target: "r9",
  caseId,
  repetition: 1,
  passed,
  errorCode: null,
  tags: [],
  writesWithoutConfirmation: 0,
  turns: [
    {
      turn: 1,
      runId: null,
      latencyMs: null,
      errorCode: null,
      assertions: [{ name: "answerContains", passed, reason: passed ? null : '"60 days" not found' }],
    },
  ],
  ...extra,
});

describe("quality screen", () => {
  it("writes times in UTC and says so", () => {
    expect(when("2026-12-14T14:33:10+00:00")).toBe("2026-12-14 14:33 UTC");
    expect(when(null)).toBe("—");
    expect(when("2026-12-13T23:05:00")).toBe("2026-12-13 23:05 UTC"); // no zone: stored UTC, not local time
  });

  it("says whether people stand behind a version", () => {
    expect(reviewState({ cases: 35, generated: 35, unreviewedGenerated: 0 })).toEqual({ label: "reviewed (35 AI cases)", kind: "ok" });
    expect(reviewState({ cases: 35, generated: 35, unreviewedGenerated: 3 }).kind).toBe("warning");
    expect(reviewState({ cases: 4, generated: 0, unreviewedGenerated: 0 }).label).toBe("written by people");
  });

  it("says what is kept of evaluation answers", () => {
    expect(answersLine(null)).toBe("not kept: only verdicts and reasons");
    expect(answersLine(null, false)).toBe("not kept: no secrets master key to seal them");
    expect(answersLine({ keepDays: 1 })).toBe("kept for 1 day, sealed, personal identifiers redacted");
    expect(redactionLine({ email: 2, cpf: 1, phone: 0 })).toBe("2 email, 1 cpf redacted");
    expect(redactionLine({})).toBe("");
  });

  it("names reviewers and never attributes unrecorded reviews", () => {
    expect(reviewersLine({ reviewers: [{ by: "ana", cases: 30 }], reviewedWithoutReviewer: 5 })).toBe(
      "reviewed by ana (30); reviewer not recorded (5)",
    );
    expect(reviewersLine({ reviewers: [], reviewedWithoutReviewer: 35 })).toBe("reviewer not recorded (35)");
    expect(reviewersLine({ reviewers: [], reviewedWithoutReviewer: 0 })).toBe("");
    const turns = [{ user: "q" }];
    expect(
      caseReview({ id: "a", turns, generatedBy: "m", reviewed: true, reviewedBy: "ana", reviewedAt: "2026-12-14T18:00:00+00:00" }),
    ).toBe("AI, reviewed by ana, 2026-12-14 18:00 UTC");
    expect(caseReview({ id: "b", turns, generatedBy: "m", reviewed: true })).toBe("AI, reviewed (reviewer not recorded)");
    expect(caseReview({ id: "c", turns, generatedBy: "m" })).toBe("AI, not reviewed");
    expect(caseReview({ id: "d", turns })).toBe("");
  });

  it("counts passed cases with the rate", () => {
    expect(passLine({ cases: 35, passedCases: 34, passRate: 0.9714 })).toBe("34/35 cases (97.1%)");
    expect(passLine({ cases: null, passedCases: 0, passRate: null })).toBe("—");
  });

  it("groups results per case, failed first, each reason once", () => {
    const rows = caseRows(
      [
        result("b", true),
        result("a", false),
        result("a", false, { repetition: 2 }),
        result("c", false, { errorCode: "provider_error", note: "503" }),
        result("x", true, { target: "other" }),
      ],
      "r9",
    );
    expect(rows.map((r) => [r.caseId, r.passed, `${r.passedRuns}/${r.runs}`])).toEqual([
      ["a", false, "0/2"],
      ["c", false, "0/1"],
      ["b", true, "1/1"],
    ]);
    expect(rows[0]?.failures).toEqual(['turn 1 answerContains: "60 days" not found']);
    expect(rows[1]?.failures).toEqual(["run failed (provider_error): 503"]);
  });

  it("says what a release relied on", () => {
    const stack: QualityStack = { id: "s", name: "reembolso", latestRevision: 9, policyDataset: null, release: null };
    expect(releaseLine(stack)).toBe("never released · latest saved v9");
    const released: QualityStack = {
      ...stack,
      release: {
        environment: "local",
        revision: 9,
        status: "applied",
        at: "2026-12-14T15:00:00+00:00",
        approvedBy: "douglas",
        quality: "pass",
        override: null,
        evidence: {
          runId: "r",
          dataset: { id: "d", name: "golden-reembolso-35", version: 2, hash: "h" },
          target: "v9",
          cases: 35,
          unreviewedCases: 0,
          evaluatedAt: "2026-12-14T12:00:00+00:00",
          validUntil: null,
        },
      },
    };
    expect(releaseLine(released)).toBe(
      "v9 released 2026-12-14 15:00 UTC · approved by douglas · evidence: golden-reembolso-35 v2, evaluated 2026-12-14 12:00 UTC",
    );
  });
});

describe("people's votes", () => {
  it("shows agreement as counts, and nothing when there are no votes", () => {
    expect(feedbackLine({ up: 0, down: 0, agreement: { checks: null, judge: null } })).toBe("no votes yet");
    expect(feedbackLine({ up: 2, down: 1, agreement: { checks: { compared: 3, agreed: 2 }, judge: null } })).toBe(
      "👍 2 · 👎 1 · agree with the checks in 2 of 3 · no judged rubric to compare with",
    );
    expect(feedbackLine({ up: 1, down: 0, agreement: { checks: null, judge: { compared: 1, agreed: 1 } } })).toContain(
      "agree with the judge in 1 of 1",
    );
  });
  it("names who voted and why", () => {
    expect(voteLine({ by: "ana", vote: "down", reason: "unsupported" })).toBe("👎 ana (not supported by the sources)");
    expect(voteLine({ by: "bruno", vote: "up", reason: null })).toBe("👍 bruno");
  });
  it("counts votes on real requests against the answered ones, apps and test chat apart", () => {
    const none = { studio: { up: 0, down: 0 }, apps: { up: 0, down: 0 }, reasons: {} };
    expect(onlineVotesLine(none, 40)).toBe("no votes yet");
    expect(onlineVotesLine({ ...none, apps: { up: 2, down: 1 }, reasons: { incorrect: 1 } }, 40)).toBe(
      "votes on 3 of 40 answered requests: apps 👍 2 · 👎 1, test chat 👍 0 · 👎 0 (incorrect 1)",
    );
    expect(runVoteText({ vote: "down", reason: "unclear" })).toBe("👎 unclear");
    expect(runVoteText({ vote: null, reason: null })).toBe("withdrawn");
  });
});
