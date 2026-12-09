import { describe, expect, it } from "vitest";
import { niceMax, traceLink } from "./runsFormat";

describe("runs view helpers", () => {
  it("links a trace only from a template with {traceId}", () => {
    expect(traceLink("http://127.0.0.1:16686/trace/{traceId}", "abc")).toBe("http://127.0.0.1:16686/trace/abc");
    expect(traceLink(null, "abc")).toBeNull();
    expect(traceLink("http://jaeger/trace/", "abc")).toBeNull();
  });

  it("rounds an axis up to 1, 2 or 5 times a power of ten", () => {
    expect(niceMax(0)).toBe(1);
    expect(niceMax(3)).toBe(5);
    expect(niceMax(17)).toBe(20);
    expect(niceMax(0.00004)).toBeCloseTo(0.00005);
  });
});
