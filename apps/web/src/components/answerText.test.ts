import { describe, expect, it } from "vitest";
import { answerSegments, guardrailLine } from "./answerText";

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

describe("guardrailLine", () => {
  it("shows the input guardrail's signals and its check of passages", () => {
    expect(guardrailLine({ name: "retrieve", attributes: {} })).toBeNull();
    expect(guardrailLine({ name: "guardrail.input", attributes: { signals: [] } })).toBe("question: no injection signal");
    expect(
      guardrailLine({
        name: "guardrail.input",
        attributes: {
          signals: ["design_phrase"],
          contentChecked: 5,
          contentFlagged: 1,
          contentDropped: 1,
          contentSignals: ["design_phrase"],
        },
      }),
    ).toBe("question: design_phrase · passages and tool results: 5 checked, 1 flagged, 1 removed before the model (design_phrase)");
  });
});
