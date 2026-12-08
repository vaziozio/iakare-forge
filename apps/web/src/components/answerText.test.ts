import { describe, expect, it } from "vitest";
import { answerSegments } from "./answerText";

describe("answerSegments", () => {
  it("splits citations, bold and code and keeps the rest as text", () => {
    expect(answerSegments("Com a **Ana** às **10:00** (código `B39000CB4`) [1].")).toEqual([
      { kind: "text", value: "Com a " },
      { kind: "bold", value: "Ana" },
      { kind: "text", value: " às " },
      { kind: "bold", value: "10:00" },
      { kind: "text", value: " (código " },
      { kind: "code", value: "B39000CB4" },
      { kind: "text", value: ") " },
      { kind: "cite", n: 1, value: "[1]" },
      { kind: "text", value: "." },
    ]);
  });

  it("leaves unmatched markers and HTML as plain text", () => {
    expect(answerSegments("2 ** 3 and <b>x</b>")).toEqual([{ kind: "text", value: "2 ** 3 and <b>x</b>" }]);
  });
});
