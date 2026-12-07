import { describe, expect, it } from "vitest";
import { parseSse } from "./client";

describe("parseSse", () => {
  it("reads the event name and JSON data", () => {
    expect(parseSse('event: delta\ndata: {"text":"Hi"}')).toEqual({ event: "delta", data: { text: "Hi" } });
  });
  it("defaults to message and ignores blocks without data", () => {
    expect(parseSse('data: {"a":1}')).toEqual({ event: "message", data: { a: 1 } });
    expect(parseSse(": keep-alive")).toBeNull();
  });
});
