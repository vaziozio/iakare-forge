import { defaultPrincipal, principalStorageKey } from "../auth";
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, type EvalCase, type ReviewGoldenSet, type ReviewItem, type ReviewSources } from "../api/client";
import { caseKind, editCase, reviewLabel } from "./goldenFormat";
import { type Decision, expectations, highlight, needsReview, reviewedCases, summarize } from "./hitlFormat";

const KIND_LABEL: Record<ReturnType<typeof caseKind>, string> = {
  answerable: "answerable",
  access_denied: "access denied",
  negative: "should decline",
  other: "case",
};

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : String(err);
}

/** HITL actions (ADR-0034): work that waits on a person, across every project. Nothing here runs anything. */
export function HitlScreen({ onHome, onOpenStack }: { onHome: () => void; onOpenStack: (stackId: string) => void }) {
  const [items, setItems] = useState<ReviewItem[] | null>(null);
  const [notIncluded, setNotIncluded] = useState<string[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const q = await api.reviewQueue();
      setItems(q.items);
      setNotIncluded(q.notIncluded);
      setSelected((cur) => cur ?? q.items[0]?.datasetId ?? null);
    } catch (err) {
      setError(errorText(err));
    }
  }, []);

  useEffect(() => {
    const t = setTimeout(() => void load(), 0);
    return () => clearTimeout(t);
  }, [load]);

  return (
    <div className="hitl">
      <header className="hitl-top">
        <button className="link" onClick={onHome}>
          ◆ Iakare Forge
        </button>
        <h2>HITL actions</h2>
        <span className="muted small">Work that waits on a person, across every project. Nothing on this screen runs anything.</span>
      </header>
      <div className="hitl-body">
        <aside className="hitl-queue" aria-label="Waiting on a person">
          <h4>Waiting on a person</h4>
          {items === null && !error && <p className="muted small">Loading…</p>}
          {items?.length === 0 && <p className="muted small">Nothing waits on a person.</p>}
          <ul>
            {items?.map((i) => (
              <li key={i.datasetId}>
                <button
                  className={`hitl-item ${selected === i.datasetId ? "on" : ""}`}
                  onClick={() => {
                    setSaved(null);
                    setSelected(i.datasetId);
                  }}
                >
                  <span className="badge warning">Golden set</span>
                  <strong>
                    {i.name} v{i.version}
                  </strong>
                  <span className="muted small">
                    {i.stackName} · {i.projectName}
                  </span>
                  <span className="small">
                    {i.unreviewed} of {i.cases} cases not reviewed
                  </span>
                </button>
              </li>
            ))}
          </ul>
          {notIncluded.length > 0 && (
            <p className="muted small">Not on this screen yet: {notIncluded.join(", ")}. They stay where they happen.</p>
          )}
          {error && <p className="error small">{error}</p>}
        </aside>
        <main className="hitl-main">
          {saved && <p className="ok-line">{saved}</p>}
          {selected ? (
            <GoldenSetReview
              key={selected}
              datasetId={selected}
              onOpenStack={onOpenStack}
              onSaved={(msg) => {
                setSaved(msg);
                setSelected(null);
                void load();
              }}
            />
          ) : (
            !saved && <p className="muted">Pick an item on the left.</p>
          )}
        </main>
      </div>
    </div>
  );
}

function GoldenSetReview({
  datasetId,
  onOpenStack,
  onSaved,
}: {
  datasetId: string;
  onOpenStack: (stackId: string) => void;
  onSaved: (message: string) => void;
}) {
  const [data, setData] = useState<ReviewGoldenSet | null>(null);
  const [current, setCurrent] = useState<EvalCase[]>([]);
  const [decisions, setDecisions] = useState<(Decision | null)[]>([]);
  const [filter, setFilter] = useState<"todo" | "all">("todo");
  const [principal, setPrincipal] = useState(() => localStorage.getItem(principalStorageKey()) || defaultPrincipal());
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    api.reviewGoldenSet(datasetId).then(
      (d) => {
        if (!live) return;
        setData(d);
        setCurrent(d.items);
        setDecisions(d.items.map(() => null));
      },
      (err) => live && setError(errorText(err)),
    );
    return () => {
      live = false;
    };
  }, [datasetId]);

  const original = useMemo(() => data?.items ?? [], [data]);
  const summary = summarize(original, decisions);
  const changed = summary.approved + summary.edited + summary.rejected;
  // "To review" keeps a case while it is being edited (its first keystroke already counts as an edit).
  const shown = original.flatMap((orig, i) => {
    const decision = decisions[i] ?? null;
    const cur = current[i] ?? orig;
    const todo = needsReview(orig) && (decision === null || decision === "edited");
    return filter === "all" || todo ? [{ i, orig, cur, decision }] : [];
  });

  if (error) return <p className="error">{error}</p>;
  if (!data) return <p className="muted">Loading…</p>;

  const decide = (i: number, d: Decision | null, next?: EvalCase) => {
    setDecisions((ds) => ds.map((x, j) => (j === i ? d : x)));
    if (next) setCurrent((cs) => cs.map((c, j) => (j === i ? next : c)));
    else if (d === null) setCurrent((cs) => cs.map((c, j) => (j === i ? (original[j] ?? c) : c)));
  };

  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      const out = await api.saveEvalCases(data.stackId, data.name, reviewedCases(current, decisions));
      onSaved(
        `Saved ${out.name} v${out.version}: ${summary.approved} approved, ${summary.edited} edited, ${summary.rejected} rejected` +
          (out.unreviewedGenerated ? `, ${out.unreviewedGenerated} still not reviewed.` : "."),
      );
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  const total = original.filter(needsReview).length;
  return (
    <section className="hitl-review">
      <div className="hitl-review-head">
        <div>
          <h3>
            {data.name} v{data.version}
          </h3>
          <span className="muted small">
            Golden set of{" "}
            <button className="link small" onClick={() => onOpenStack(data.stackId)}>
              {data.stackName}
            </button>{" "}
            · project {data.projectName} · {data.cases} cases
          </span>
          {data.latestVersion !== data.version && (
            <p className="warn-line small">
              A newer version (v{data.latestVersion}) exists; saving creates v{data.latestVersion + 1} from this one.
            </p>
          )}
        </div>
        <label className="small">
          Check sources as
          <input
            value={principal}
            onChange={(e) => setPrincipal(e.target.value.trim())}
            aria-label="Principal for the source check"
            title="Only documents this principal may read are searched (not a login: local mode trusts this value)."
          />
        </label>
      </div>

      <p className="muted small">
        Approve a case when its question is clear and its expected answer is right for the documents; edit it to fix it; reject it to leave
        it out. <em>Check source</em> shows the passages of the cited documents that contain the expected text — no model is called. Nothing
        changes until you save: the review becomes a new version and the current one stays as it is.
      </p>

      <div className="hitl-progress" role="status">
        <progress max={Math.max(total, 1)} value={total - summary.pending} />
        <span className="small">
          {total - summary.pending} of {total} decided · {summary.approved} approved · {summary.edited} edited · {summary.rejected} rejected
        </span>
        <span className="hitl-filter small">
          <button className={filter === "todo" ? "on" : ""} onClick={() => setFilter("todo")}>
            To review ({summary.pending})
          </button>
          <button className={filter === "all" ? "on" : ""} onClick={() => setFilter("all")}>
            All ({original.length})
          </button>
        </span>
      </div>

      {shown.length === 0 && <p className="muted">Nothing left to review here. Save to record your decisions.</p>}
      <ol className="hitl-cases">
        {shown.map(({ i, orig, cur, decision }) => (
          <CaseCard
            key={orig.id}
            datasetId={datasetId}
            principal={principal}
            c={cur}
            decision={decision}
            onDecide={(d, next) => decide(i, d, next)}
          />
        ))}
      </ol>

      <div className="hitl-save">
        <span className="small">
          {changed === 0 ? "No decisions yet." : `${changed} decision(s) to save.`}
          {summary.pending > 0 && changed > 0 && ` ${summary.pending} case(s) stay not reviewed.`}
        </span>
        <button className="primary" disabled={busy || changed === 0} onClick={() => void save()}>
          Save as v{data.latestVersion + 1}
        </button>
      </div>
    </section>
  );
}

function CaseCard({
  datasetId,
  principal,
  c,
  decision,
  onDecide,
}: {
  datasetId: string;
  principal: string;
  c: EvalCase;
  decision: Decision | null;
  onDecide: (d: Decision | null, next?: EvalCase) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [sources, setSources] = useState<ReviewSources | null>(null);
  const [sourceError, setSourceError] = useState<string | null>(null);
  const exp = (c.turns[0]?.expect ?? {}) as { expectedAnswer?: string; relevantDocuments?: string[] };
  const label = reviewLabel(c);

  const check = async () => {
    setSourceError(null);
    try {
      setSources(await api.reviewSources(datasetId, c.id, principal || defaultPrincipal()));
    } catch (err) {
      setSourceError(errorText(err));
    }
  };

  return (
    <li className={`hitl-case ${decision ?? ""}`}>
      <div className="hitl-case-head small">
        <code>{c.id}</code>
        <span className="badge">{KIND_LABEL[caseKind(c)]}</span>
        {decision ? (
          <span className={`badge ${decision === "rejected" ? "error" : "ok"}`}>{decision}</span>
        ) : (
          label && <span className="badge warning">{label}</span>
        )}
        {c.principal && <span className="muted">asked by {c.principal}</span>}
      </div>
      <p className="hitl-question">{c.turns[0]?.user}</p>
      {editing ? (
        <div className="golden-fields small">
          <label>
            Question
            <textarea rows={2} value={c.turns[0]?.user ?? ""} onChange={(e) => onDecide("edited", editCase(c, { user: e.target.value }))} />
          </label>
          <label>
            Expected answer
            <input value={exp.expectedAnswer ?? ""} onChange={(e) => onDecide("edited", editCase(c, { expectedAnswer: e.target.value }))} />
          </label>
          <label>
            Relevant documents
            <input
              value={(exp.relevantDocuments ?? []).join(" | ")}
              onChange={(e) => onDecide("edited", editCase(c, { relevantDocuments: e.target.value }))}
            />
          </label>
          <label>
            Asked by
            <input
              value={c.principal ?? ""}
              placeholder="eval"
              onChange={(e) => onDecide("edited", editCase(c, { principal: e.target.value }))}
            />
          </label>
        </div>
      ) : (
        <dl className="hitl-expect small">
          {expectations(c).map((e) => (
            <div key={e.label}>
              <dt>{e.label}</dt>
              <dd>{e.value}</dd>
            </div>
          ))}
        </dl>
      )}

      <div className="hitl-actions">
        {decision === null ? (
          <>
            <button className="primary" onClick={() => onDecide("approved")}>
              Approve
            </button>
            <button onClick={() => setEditing(true)}>Edit</button>
            <button onClick={() => onDecide("rejected")}>Reject</button>
          </>
        ) : (
          <button
            onClick={() => {
              setEditing(false);
              onDecide(null);
            }}
          >
            Undo {decision}
          </button>
        )}
        {editing && decision === "edited" && (
          <button className="link" onClick={() => setEditing(false)}>
            Done editing
          </button>
        )}
        <button className="link" onClick={() => void check()}>
          Check source
        </button>
      </div>

      {sourceError && <p className="error small">{sourceError}</p>}
      {sources && <SourceCheck s={sources} />}
    </li>
  );
}

function SourceCheck({ s }: { s: ReviewSources }) {
  if (!s.terms.length)
    return <p className="muted small">This case has no expected text to look for; judge it from the question and its checks.</p>;
  if (!s.documents.length && !s.missing.length && !s.hidden)
    return <p className="muted small">The case cites no document. Nothing to check against.</p>;
  return (
    <div className="hitl-sources small">
      {s.missing.length > 0 && <p className="warn-line">Not in the knowledge base: {s.missing.join(", ")}.</p>}
      {s.hidden > 0 && <p className="muted">{s.hidden} cited document(s) are private to another principal and were not searched.</p>}
      {s.documents.length > 0 && s.passages.length === 0 && (
        <p className="warn-line">
          No passage of {s.documents.join(", ")} contains {s.terms.map((t) => `“${t}”`).join(" or ")}. The label may be wrong.
        </p>
      )}
      {s.passages.map((p) => (
        <figure key={`${p.document}-${p.ordinal}`} className="hitl-passage">
          <figcaption className="muted">
            {p.document} · page {p.page} · contains {p.matched.map((m) => `“${m}”`).join(", ")}
          </figcaption>
          <blockquote>
            {highlight(p.text, p.matched).map((seg, k) => (seg.hit ? <mark key={k}>{seg.text}</mark> : <span key={k}>{seg.text}</span>))}
          </blockquote>
        </figure>
      ))}
    </div>
  );
}
