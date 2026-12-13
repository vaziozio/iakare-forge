/** A model answer split for display: citation markers, **bold** and `code` (the markdown models commonly emit), and
 * plain text. Rendered as React elements only: nothing from the answer is ever inserted as HTML. */
export type AnswerSegment =
  | { kind: "text"; value: string }
  | { kind: "bold"; value: string }
  | { kind: "code"; value: string }
  | { kind: "cite"; n: number; value: string };

const TOKEN = /(\[\d{1,3}\]|\*\*[^*\n]+?\*\*|`[^`\n]+?`)/g;

export function answerSegments(text: string): AnswerSegment[] {
  const out: AnswerSegment[] = [];
  for (const part of text.split(TOKEN)) {
    if (!part) continue;
    const cite = /^\[(\d{1,3})\]$/.exec(part);
    if (cite) out.push({ kind: "cite", n: Number(cite[1]), value: part });
    else if (part.length > 4 && part.startsWith("**") && part.endsWith("**")) out.push({ kind: "bold", value: part.slice(2, -2) });
    else if (part.length > 2 && part.startsWith("`") && part.endsWith("`")) out.push({ kind: "code", value: part.slice(1, -1) });
    else out.push({ kind: "text", value: part });
  }
  return out;
}

/** What the input guardrail found, from its trace span (ADR-0044): the question's signals and the check of retrieved
 * passages and tool results. Null for other steps or when there is nothing to say. */
export function guardrailLine(span: { name: string; attributes: Record<string, unknown> }): string | null {
  if (span.name !== "guardrail.input") return null;
  const a = span.attributes;
  const list = (v: unknown) => (Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : []);
  const parts: string[] = [];
  const signals = list(a.signals);
  parts.push(signals.length ? `question: ${signals.join(", ")}` : "question: no injection signal");
  if (typeof a.contentChecked === "number") {
    const flagged = Number(a.contentFlagged ?? 0);
    const dropped = Number(a.contentDropped ?? 0);
    let text = `passages and tool results: ${a.contentChecked} checked, ${flagged} flagged`;
    if (dropped) text += `, ${dropped} removed before the model`;
    const cs = list(a.contentSignals);
    if (cs.length) text += ` (${cs.join(", ")})`;
    parts.push(text);
  }
  return parts.join(" · ");
}
