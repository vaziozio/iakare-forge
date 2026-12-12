import { describe, expect, it } from "vitest";
import { rangeText } from "./schemaFormat";

describe("schema form helpers", () => {
  it("states the allowed range of a numeric field", () => {
    expect(rangeText({ type: "integer", minimum: 1, maximum: 730 })).toBe("Allowed: 1–730");
    expect(rangeText({ type: "integer", minimum: 1000, maximum: 1000000 })).toBe("Allowed: 1,000–1,000,000");
    expect(rangeText({ type: "number", minimum: 0 })).toBe("Allowed: at least 0");
    expect(rangeText({ type: "integer", maximum: 100 })).toBe("Allowed: at most 100");
    expect(rangeText({ type: "integer" })).toBeNull();
  });
});
