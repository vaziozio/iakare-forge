import { describe, expect, it } from "vitest";
import type { ChunkingSuggestion } from "../api/client";
import { PROFILE_BY, piiSummary, withChunking } from "./fileProfileFormat";

const SUG: ChunkingSuggestion = {
  rules: "chunking-rules@1",
  chunkSize: 256,
  overlap: 32,
  basis: "b",
  reasons: { chunkSize: "short units", overlap: "an eighth" },
  unsupported: [],
  measured: false,
};

describe("withChunking", () => {
  it("adds chunk settings to every design and keeps the planner's other settings", () => {
    const planner = {
      robust: {
        settings: [
          { node: "parser", key: "maxPages", value: 80 },
          { node: "chunk", key: "chunkSize", value: 900 },
        ],
      },
    };
    const { adjustments, by } = withChunking(planner, "gpt", SUG);
    expect(by).toBe(`gpt + ${PROFILE_BY}`);
    expect(Object.keys(adjustments ?? {})).toEqual(["lean", "balanced", "robust"]);
    expect(adjustments?.robust?.settings?.map((s) => `${s.node}.${s.key}=${String(s.value)}`)).toEqual([
      "parser.maxPages=80",
      "chunk.chunkSize=256",
      "chunk.overlap=32",
    ]);
    expect(adjustments?.lean?.settings?.[0]?.why).toBe("short units");
  });
  it("leaves the planner's adjustments alone without a suggestion", () => {
    expect(withChunking(undefined, undefined, null)).toEqual({ adjustments: undefined, by: undefined });
  });
});

describe("piiSummary", () => {
  it("lists counts, never values", () => {
    const p = { piiSignals: { email: 2, payment_card: 1 } } as unknown as Parameters<typeof piiSummary>[0];
    expect(piiSummary(p)).toBe("2 email, 1 payment card");
  });
});
