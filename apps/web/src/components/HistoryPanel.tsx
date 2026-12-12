import { useEffect, useState } from "react";
import { api, type DiffFieldChange, type DiffItemChange, type RevisionDiff, type RevisionOut } from "../api/client";
import { countOps, formatValue, groupChanges, itemTitle, shorten, sideLabel, type Side } from "./historyFormat";

/** Saved versions of a stack and a semantic diff between two of them, or a version and the draft (ADR-0035). */
interface Props {
  stackId: string;
  latestRevision: number;
  /** Changes when the server draft is saved, so the comparison with the draft is fetched again. */
  draftVersion: number;
  /** Edits in the browser that are not saved yet: they are not on the server, so not in the diff. */
  unsaved: boolean;
}

function message(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

export function HistoryPanel({ stackId, latestRevision, draftVersion, unsaved }: Props) {
  const [revisions, setRevisions] = useState<RevisionOut[] | null>(null);
  const [pair, setPair] = useState<{ from: number; to: Side } | null>(null);
  const [diff, setDiff] = useState<RevisionDiff | null>(null);
  const [error, setError] = useState<string | null>(null);

  // The list and the default pair: the draft against the latest version, or, when they are the same, the latest
  // version against the one before.
  useEffect(() => {
    let live = true;
    (async () => {
      try {
        const list = await api.revisions(stackId);
        if (!live) return;
        setRevisions(list);
        setError(null);
        if (!latestRevision) {
          setPair(null);
          return;
        }
        const draft = await api.diff(stackId, latestRevision, "draft");
        if (!live) return;
        if (draft.identical && latestRevision > 1) setPair({ from: latestRevision - 1, to: latestRevision });
        else {
          setPair({ from: latestRevision, to: "draft" });
          setDiff(draft);
        }
      } catch (err) {
        if (live) setError(message(err));
      }
    })();
    return () => {
      live = false;
    };
  }, [stackId, latestRevision, draftVersion]);

  useEffect(() => {
    if (!pair) return;
    let live = true;
    api
      .diff(stackId, pair.from, pair.to)
      .then((d) => live && (setDiff(d), setError(null)))
      .catch((err) => live && setError(message(err)));
    return () => {
      live = false;
    };
  }, [stackId, pair]);

  if (error && !revisions) {
    return (
      <div className="inspector version-history">
        <h3>History</h3>
        <p className="error">{error}</p>
      </div>
    );
  }
  if (!revisions) return <div className="inspector version-history muted">Loading versions…</div>;

  const sides: Side[] = ["draft", ...revisions.map((r) => r.revision)];
  const shown = diff && pair && diff.fromRevision === pair.from && (diff.toRevision ?? "draft") === pair.to ? diff : null;

  return (
    <div className="inspector version-history">
      <h3>History</h3>
      {revisions.length === 0 ? (
        <p className="muted">
          No saved version yet. Use More → Save as new version… to keep one; then you can compare it with later changes.
        </p>
      ) : (
        <>
          <div className="history-pick">
            <label>
              From
              <select
                aria-label="Compare from"
                value={pair?.from ?? ""}
                onChange={(e) => pair && setPair({ ...pair, from: Number(e.target.value) })}
              >
                {revisions.map((r) => (
                  <option key={r.revision} value={r.revision}>
                    v{r.revision}
                  </option>
                ))}
              </select>
            </label>
            <span aria-hidden>→</span>
            <label>
              To
              <select
                aria-label="Compare to"
                value={pair ? String(pair.to) : "draft"}
                onChange={(e) => pair && setPair({ ...pair, to: e.target.value === "draft" ? "draft" : Number(e.target.value) })}
              >
                {sides.map((s) => (
                  <option key={String(s)} value={String(s)}>
                    {sideLabel(s)}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {unsaved && pair?.to === "draft" && (
            <p className="muted small">Unsaved edits in this browser are not included: Save first to compare them.</p>
          )}
          {error && <p className="error">{error}</p>}
          {pair && pair.from === pair.to ? (
            <p className="muted">Pick two different versions.</p>
          ) : shown ? (
            <DiffView diff={shown} pair={pair!} />
          ) : (
            <p className="muted">Comparing…</p>
          )}
        </>
      )}
      <h4>Versions</h4>
      <ol className="history-list">
        {revisions.map((r) => (
          <li key={r.revision}>
            <button
              className="link"
              title="Compare with the version before"
              disabled={r.revision === 1}
              onClick={() => setPair({ from: r.revision - 1, to: r.revision })}
            >
              v{r.revision}
            </button>{" "}
            {r.message ? <span>{r.message}</span> : <span className="muted">no message</span>}
            <div className="muted small">
              {new Date(r.createdAt).toLocaleString()} · registry {r.registryVersion} ·{" "}
              <span title={r.semanticHash}>{r.semanticHash.slice(7, 15)}</span>
            </div>
          </li>
        ))}
      </ol>
    </div>
  );
}

function DiffView({ diff, pair }: { diff: RevisionDiff; pair: { from: number; to: Side } }) {
  const ops = countOps(diff.changes);
  const extras = [diff.layoutChanged && "boxes moved on the canvas", diff.provenanceChanged && "origin notes changed"].filter(Boolean);
  return (
    <div className="diff-view" aria-label={`Changes from ${sideLabel(pair.from)} to ${sideLabel(pair.to)}`}>
      {diff.identical ? (
        <p>
          <strong>No changes</strong> to the architecture from {sideLabel(pair.from)} to {sideLabel(pair.to)}.
        </p>
      ) : (
        <p>
          {sideLabel(pair.from)} → {sideLabel(pair.to)}: <span className="diff-op added">{ops.added} added</span> ·{" "}
          <span className="diff-op removed">{ops.removed} removed</span> · <span className="diff-op changed">{ops.changed} changed</span>
        </p>
      )}
      {extras.length > 0 && <p className="muted small">Also: {extras.join("; ")} (not part of the architecture).</p>}
      {groupChanges(diff.changes).map((g) => (
        <section key={g.kind} className="diff-group">
          <h4>{g.label}</h4>
          <ul>
            {g.changes.map((c) => (
              <ItemRow key={`${c.kind}:${c.path.join("/")}:${c.id}`} change={c} />
            ))}
          </ul>
        </section>
      ))}
    </div>
  );
}

function ItemRow({ change }: { change: DiffItemChange }) {
  return (
    <li className={`diff-item ${change.op}`}>
      <div>
        <span className={`diff-op ${change.op}`}>{change.op}</span> <strong>{itemTitle(change)}</strong>{" "}
        {change.summary && <span className="muted small">{change.summary}</span>}
      </div>
      {change.fields.length > 0 && (
        <ul className="diff-fields">
          {change.fields.map((f) => (
            <FieldRow key={f.field} field={f} />
          ))}
        </ul>
      )}
    </li>
  );
}

function FieldRow({ field }: { field: DiffFieldChange }) {
  return (
    <li>
      <code>{field.field}</code>
      {field.op !== "added" && <Value label="before" value={field.before} />}
      {field.op !== "removed" && <Value label="after" value={field.after} />}
    </li>
  );
}

function Value({ label, value }: { label: "before" | "after"; value: unknown }) {
  const [open, setOpen] = useState(false);
  const full = formatValue(value);
  const short = shorten(full);
  return (
    <div className={`diff-value ${label}`}>
      <span className="muted small">{label}</span> <span className="diff-text">{open ? full : short.text}</span>
      {short.cut && (
        <button className="link small" onClick={() => setOpen(!open)}>
          {open ? "less" : "show all"}
        </button>
      )}
    </div>
  );
}
