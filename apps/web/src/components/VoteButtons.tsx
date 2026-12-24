// Thumbs up or down on one answer (ADR-0061 evaluations, ADR-0062 real requests); clicking the current one withdraws it.
import { type ReactNode, useState } from "react";
import type { FeedbackReason } from "../api/client";
import { REASONS } from "./qualityFormat";

type Current = { vote: "up" | "down" | null; reason: FeedbackReason | null };

export function VoteButtons({
  mine,
  onVote,
  children,
}: {
  mine: Current | null;
  onVote: (vote: "up" | "down" | null, reason: FeedbackReason | null) => Promise<void>;
  children?: ReactNode;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const send = (vote: "up" | "down" | null, reason: FeedbackReason | null = null) => {
    setBusy(true);
    onVote(vote, reason)
      .then(
        () => setError(null),
        (e: unknown) => setError(e instanceof Error ? e.message : String(e)),
      )
      .finally(() => setBusy(false));
  };
  return (
    <div className="quality-vote small">
      {(["up", "down"] as const).map((v) => (
        <button
          key={v}
          type="button"
          disabled={busy}
          aria-pressed={mine?.vote === v}
          aria-label={v === "up" ? "Good answer" : "Bad answer"}
          title={mine?.vote === v ? "Withdraw your vote" : v === "up" ? "Good answer" : "Bad answer"}
          onClick={() => send(mine?.vote === v ? null : v)}
        >
          {v === "up" ? "👍" : "👎"}
        </button>
      ))}
      {mine?.vote === "down" && (
        <select
          aria-label="Reason"
          disabled={busy}
          value={mine.reason ?? ""}
          onChange={(e) => send("down", (e.target.value || null) as FeedbackReason | null)}
        >
          <option value="">reason (optional)</option>
          {Object.entries(REASONS).map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      )}
      {children}
      {error && <span className="error">{error}</span>}
    </div>
  );
}
