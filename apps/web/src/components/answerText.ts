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
