import { describe, expect, it } from "vitest";
import { callerLine, endUserLine, parseExpiry, usageLine } from "./appKeysFormat";

describe("application keys", () => {
  it("says who the end user is", () => {
    expect(endUserLine({ assertPrincipal: false })).toBe("anonymous: shared documents only");
    expect(endUserLine({ assertPrincipal: true })).toBe("names the end user (X-Iakare-Principal)");
  });

  it("shows usage, or that the key was never used", () => {
    expect(usageLine({ requests24h: 0, requests30d: 0, lastUsedAt: null })).toBe("never used");
    expect(usageLine({ requests24h: 2, requests30d: 9, lastUsedAt: "2026-12-15T10:02:00+00:00" })).toBe(
      "2 in 24 h · 9 in 30 days · last used 2026-12-15 10:02 UTC",
    );
  });

  it("says who made a run", () => {
    expect(callerLine({ principal: "ana", appKeyId: "k1" })).toBe("app key · ana");
    expect(callerLine({ principal: "ana", impersonatedBy: "local-user" })).toBe("local-user as ana");
    expect(callerLine({ principal: "local-user" })).toBe("local-user");
    expect(callerLine({})).toBe("—");
  });

  it("accepts no expiry or 1 to 365 days", () => {
    expect(parseExpiry("")).toBeNull();
    expect(parseExpiry(" 30 ")).toBe(30);
    for (const bad of ["0", "366", "1.5", "x"]) expect(parseExpiry(bad)).toBe("invalid");
  });
});
