import { useEffect, useMemo, useState } from "react";
import {
  api,
  ApiError,
  type EvalCase,
  type EvalDataset,
  type GoldenOut,
  type GoldenSuggestion,
  type KnowledgeDoc,
  type PlannerProvider,
} from "../api/client";
import { approve, caseKind, editCase, formatOf, localProblems, newCase, reviewLabel } from "./goldenFormat";

/** Golden set (ADR-0030): generate cases from selected documents with a planner model, or import a file; review,
 * edit, add or delete them; save as a new dataset version. Nothing is stored until Save. */
interface Props {
  stackId: string;
  /** The Run panel's principal: only documents it may read are listed (a private one needs its owner). */
  principal: string;
  onSaved: (d: EvalDataset) => void;
  onClose: () => void;
}

const PROVIDERS: { value: PlannerProvider; label: string }[] = [
  { value: "gemini", label: "Gemini" },
  { value: "openai", label: "OpenAI" },
  { value: "anthropic", label: "Anthropic" },
  { value: "local", label: "Local model server" },
];

const KIND_LABEL = { answerable: "answerable", access_denied: "access denied", negative: "negative", other: "case" };

function problem(err: unknown): string[] {
  if (err instanceof ApiError) {
    const extra = (err.problem as { errors?: string[] }).errors ?? [];
    const lines = (err.problem.lineErrors ?? []).map((e) => `row ${e.line}: ${e.message}`);
    return [err.message, ...extra, ...lines];
  }
  return [err instanceof Error ? err.message : String(err)];
}

export function GoldenSetEditor({ stackId, principal, onSaved, onClose }: Props) {
  const [docs, setDocs] = useState<KnowledgeDoc[]>([]);
  const [hidden, setHidden] = useState(0);
  const [selected, setSelected] = useState<string[]>([]);
  const [suggestion, setSuggestion] = useState<GoldenSuggestion | null>(null);
  const [counts, setCounts] = useState({ answerable: 0, accessDenied: 0, negative: 0 });
  const [description, setDescription] = useState("");
  const [provider, setProvider] = useState<PlannerProvider>("gemini");
  const [modelId, setModelId] = useState("");
  const [consent, setConsent] = useState(false);
  const [cases, setCases] = useState<EvalCase[]>([]);
  const [generated, setGenerated] = useState<GoldenOut | null>(null);
  const [name, setName] = useState("golden");
  const [errors, setErrors] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    api
      .knowledge(stackId, principal)
      .then((k) => {
        if (!live) return;
        setDocs(k.items.filter((d) => d.status === "indexed"));
        setHidden(k.hiddenByAcl);
      })
      .catch(() => live && setDocs([]));
    return () => {
      live = false;
    };
  }, [stackId, principal]);

  useEffect(() => {
    let live = true;
    api
      .goldenSuggestion(stackId, selected)
      .then((s) => {
        if (!live) return;
        setSuggestion(s);
        setCounts({ answerable: s.answerable, accessDenied: s.accessDenied, negative: s.negative });
      })
      .catch((err) => live && setErrors(problem(err)));
    return () => {
      live = false;
    };
  }, [stackId, selected]);

  const problems = useMemo(() => localProblems(cases), [cases]);
  const unreviewed = cases.filter((c) => c.generatedBy && !c.reviewed).length;
  const external = provider !== "local";

  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setErrors([]);
    try {
      await fn();
    } catch (err) {
      setErrors(problem(err));
    } finally {
      setBusy(false);
    }
  }

  const generate = () =>
    run(async () => {
      const out = await api.generateGoldenSet(stackId, {
        description: description.trim() || undefined,
        documentIds: selected,
        planner: { provider, modelId: modelId.trim() || undefined },
        consent,
        ...counts,
      });
      setGenerated(out);
      setCases((prev) => [...prev.filter((c) => !out.cases.some((n) => n.id === c.id)), ...out.cases]);
    });

  const importFile = (file: File) =>
    run(async () => {
      const fmt = formatOf(file.name);
      if (!fmt) throw new Error("Use a .csv, .xlsx, .json or .jsonl file.");
      const out = await api.previewEvalFile(stackId, file, fmt);
      if (out.lineErrors.length) {
        setErrors([`${file.name}: nothing imported (${out.rowsAre})`, ...out.lineErrors.map((e) => `row ${e.line}: ${e.message}`)]);
        return;
      }
      setCases(out.items);
      setGenerated(null);
    });

  const save = () =>
    run(async () => {
      const d = await api.saveEvalCases(stackId, name.trim(), cases);
      onSaved(d);
    });

  const update = (i: number, next: EvalCase) => setCases((cs) => cs.map((c, j) => (j === i ? next : c)));

  return (
    <div className="golden">
      <div className="golden-head">
        <h4>Golden set</h4>
        <button className="link" onClick={onClose} aria-label="Close golden set">
          ✕
        </button>
      </div>
      <p className="muted small">
        Questions with labels for an evaluation. Generated cases get their labels from how they are built: the document a passage came from,
        who may read it. The model writes only the question and a short answer. Every case stays <em>AI · not reviewed</em> until you edit
        or approve it. Nothing is saved until you press Save.
      </p>

      <details open={cases.length === 0}>
        <summary>Generate from documents</summary>
        <div className="field">
          <span className="small">Documents (as {principal}):</span>
          {docs.length === 0 && <span className="muted small">No indexed document visible to {principal}.</span>}
          {docs.map((d) => (
            <label key={d.id} className="small check">
              <input
                type="checkbox"
                checked={selected.includes(d.id)}
                onChange={(e) => setSelected((s) => (e.target.checked ? [...s, d.id] : s.filter((x) => x !== d.id)))}
              />{" "}
              {d.filename} {d.visibility === "private" && <span className="badge">private</span>}
            </label>
          ))}
          {hidden > 0 && (
            <span className="muted small">
              {hidden} private document(s) of other people are not listed: set the Run panel's user to their owner to include them.
            </span>
          )}
        </div>
        <div className="field">
          <label htmlFor="golden-desc">Description (default: the design's)</label>
          <textarea id="golden-desc" rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
        </div>
        {suggestion && (
          <div className="golden-counts small">
            {(["answerable", "accessDenied", "negative"] as const).map((k) => (
              <label key={k}>
                {k === "accessDenied" ? "access denied" : k}{" "}
                <input
                  type="number"
                  min={0}
                  max={k === "answerable" ? 20 : k === "accessDenied" ? 5 : 10}
                  value={counts[k]}
                  onChange={(e) => setCounts((c) => ({ ...c, [k]: Number(e.target.value) }))}
                />
              </label>
            ))}
            <span className="muted">Suggested: {suggestion.reason}.</span>
          </div>
        )}
        <div className="field golden-planner">
          <select value={provider} onChange={(e) => setProvider(e.target.value as PlannerProvider)} aria-label="Planner provider">
            {PROVIDERS.map((p) => (
              <option key={p.value} value={p.value}>
                {p.label}
              </option>
            ))}
          </select>
          <input
            placeholder="model (default: documented)"
            value={modelId}
            onChange={(e) => setModelId(e.target.value)}
            aria-label="Planner model"
          />
        </div>
        {external && (
          <label className="small check">
            <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} /> Send the description
            {selected.length ? ` and passages of ${selected.length} selected document(s)` : ""}
            {suggestion?.tools.length ? `, and the descriptions of the design's ${suggestion.tools.length} allowed tool(s)` : ""} to{" "}
            {provider}. Private documents are sent only when selected here.
          </label>
        )}
        <button disabled={busy || (external && !consent)} onClick={() => void generate()}>
          {busy ? "Working…" : "Generate cases"}
        </button>
      </details>

      {generated && (
        <p className="muted small">
          {generated.cases.length} cases from {generated.passagesSent} passages of {generated.documentsSent.join(", ") || "no document"},
          sent to {generated.dataSent.to ?? "nobody"} ({generated.usage.inputTokens + generated.usage.outputTokens} tokens
          {generated.repairs ? ", 1 repair" : ""}).
          {generated.toolsSent.length
            ? ` Negative questions avoid what ${generated.toolsSent.length} tool(s) can answer (${generated.toolsSource}).`
            : ""}{" "}
          {generated.note}.
        </p>
      )}
      <div className="golden-actions">
        <label className="file-button">
          Import CSV / Excel / JSON…
          <input
            type="file"
            accept=".csv,.xlsx,.json,.jsonl,.ndjson"
            disabled={busy}
            onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = "";
              if (f) void importFile(f);
            }}
          />
        </label>
        <button onClick={() => setCases((cs) => [...cs, newCase(cs)])}>Add case</button>
        {unreviewed > 0 && <button onClick={() => setCases((cs) => cs.map(approve))}>Approve all ({unreviewed})</button>}
      </div>

      {errors.length > 0 && (
        <ul className="error small">
          {errors.slice(0, 20).map((e, i) => (
            <li key={i}>{e}</li>
          ))}
        </ul>
      )}

      <ol className="golden-cases">
        {cases.map((c, i) => {
          const t = c.turns[0];
          const exp = (t?.expect ?? {}) as { expectedAnswer?: string; relevantDocuments?: string[] };
          const label = reviewLabel(c);
          const others = Object.keys(t?.expect ?? {}).filter((k) => k !== "expectedAnswer" && k !== "relevantDocuments");
          return (
            <li key={i} className="golden-case">
              <div className="golden-case-head small">
                <input value={c.id} aria-label="Case id" onChange={(e) => update(i, editCase(c, { id: e.target.value }))} />
                <span className="badge">{KIND_LABEL[caseKind(c)]}</span>
                {label && <span className={`badge ${c.reviewed ? "ok" : "warning"}`}>{label}</span>}
                {label && !c.reviewed && (
                  <button className="link" onClick={() => update(i, approve(c))}>
                    Approve
                  </button>
                )}
                <button className="link" onClick={() => setCases((cs) => cs.filter((_, j) => j !== i))} aria-label={`Delete ${c.id}`}>
                  Delete
                </button>
              </div>
              <textarea
                rows={2}
                value={t?.user ?? ""}
                aria-label="Question"
                onChange={(e) => update(i, editCase(c, { user: e.target.value }))}
              />
              <div className="golden-fields small">
                <label>
                  Expected answer
                  <input value={exp.expectedAnswer ?? ""} onChange={(e) => update(i, editCase(c, { expectedAnswer: e.target.value }))} />
                </label>
                <label>
                  Relevant documents
                  <input
                    value={(exp.relevantDocuments ?? []).join(" | ")}
                    onChange={(e) => update(i, editCase(c, { relevantDocuments: e.target.value }))}
                  />
                </label>
                <label>
                  Asked by
                  <input
                    value={c.principal ?? ""}
                    placeholder="eval"
                    onChange={(e) => update(i, editCase(c, { principal: e.target.value }))}
                  />
                </label>
              </div>
              {(others.length > 0 || c.turns.length > 1) && (
                <div className="muted small">
                  {others.length > 0 && <>Also checks: {others.join(", ")}. </>}
                  {c.turns.length > 1 && <>{c.turns.length} turns: later turns are kept as they are (edit them in a file).</>}
                </div>
              )}
            </li>
          );
        })}
      </ol>

      {cases.length > 0 && (
        <div className="golden-save">
          <label className="small">
            Save as
            <input value={name} onChange={(e) => setName(e.target.value)} aria-label="Dataset name" />
          </label>
          <button className="primary" disabled={busy || problems.length > 0 || !name.trim()} onClick={() => void save()}>
            Save {cases.length} cases{unreviewed ? ` (${unreviewed} not reviewed)` : ""}
          </button>
          {problems.length > 0 && <span className="error small">{problems.slice(0, 3).join("; ")}</span>}
        </div>
      )}
    </div>
  );
}
