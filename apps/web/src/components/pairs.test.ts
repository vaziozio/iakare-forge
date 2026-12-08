import { describe, expect, it } from "vitest";
import { parsePairs } from "./SchemaForm";

describe("parsePairs", () => {
  it("reads key=value lines and keeps '=' inside values", () => {
    expect(parsePairs("customer_phone = +55 11 90000-0001\nnote=a=b")).toEqual({ customer_phone: "+55 11 90000-0001", note: "a=b" });
  });

  it("ignores half-typed lines and returns undefined when empty", () => {
    expect(parsePairs("customer_name=\n=value\nno equals")).toBeUndefined();
    expect(parsePairs("")).toBeUndefined();
  });
});
