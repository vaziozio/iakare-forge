import { describe, expect, it } from "vitest";
import { isStale, readLink } from "./links";

describe("studio addresses", () => {
  it("reads each address, and leaves the others alone", () => {
    expect(readLink("#stack=ab-1")).toEqual({ name: "stack", id: "ab-1" });
    expect(readLink("#quality")).toEqual({ name: "quality" });
    expect(readLink("#hitl")).toEqual({ name: "hitl" });
    expect(readLink("#members")).toEqual({ name: "members" });
    expect(readLink("#demo-local")).toEqual({ name: "wizard", demo: "local" });
    expect(readLink("")).toEqual({ name: "home" }); // Back to the plain address
    expect(readLink("#signin=failed")).toBeNull();
    expect(readLink("#stack=../x")).toBeNull();
  });
  it("knows when the address names another place than the one shown", () => {
    expect(isStale("#quality", { name: "quality" }, null)).toBe(false);
    expect(isStale("#quality", { name: "home" }, null)).toBe(true);
    expect(isStale("#stack=a", { name: "editor" }, "a")).toBe(false);
    expect(isStale("#stack=a", { name: "editor" }, "b")).toBe(true);
    expect(isStale("#demo", { name: "wizard", demo: false }, null)).toBe(true);
    expect(isStale("", { name: "editor" }, "a")).toBe(false);
    expect(isStale("#signin=failed", { name: "home" }, null)).toBe(false);
  });
});
