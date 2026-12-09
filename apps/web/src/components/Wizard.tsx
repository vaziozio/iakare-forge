// Guided wizard: 3 questions → validated candidate architectures → open one in the editor.
// Designs come from deterministic rules on the server (nothing measured). Optionally, a planner model interprets a
// free-text description into the same answers first (DescribePanel); it never composes the architecture itself.
import { useEffect, useRef, useState } from "react";
import {
  api,
  type AdjustmentReport,
  type Candidate,
  type ChunkingSuggestion,
  type FileProfile,
  type Interpretation,
  type Recommendation,
  type TemplateAdjustment,
  type WizardInput,
} from "../api/client";
import { DescribePanel, voteLabel } from "./DescribePanel";
import { WizardFiles } from "./WizardFiles";
import { shapeOf, withChunking } from "./fileProfileFormat";

export const DEFAULT_INPUT: WizardInput = {
  name: "my-ai-app",
  useCase: "docs_qa",
  dataSensitivity: "internal",
  modelProvider: "gemini",
  priority: "balanced",
  evaluation: true,
  expectedDailyUsers: null,
};

/** The one-click demo: a policy assistant that answers from uploaded documents with citations (Gemini). */
export const DEMO_INPUT: WizardInput = {
  ...DEFAULT_INPUT,
  name: "demo-policy-assistant",
  useCase: "docs_qa",
  modelProvider: "gemini",
  priority: "cost",
  expectedDailyUsers: 50,
};

/** The same demo on the local model server (no API key; documents and questions stay on this machine). */
export const DEMO_LOCAL_INPUT: WizardInput = { ...DEMO_INPUT, name: "demo-local-assistant", modelProvider: "self_hosted" };

interface Choice<T extends string> {
  value: T;
  title: string;
  text: string;
  icon?: string;
}

const USE_CASES: Choice<WizardInput["useCase"]>[] = [
  { value: "chat", icon: "💬", title: "Chat assistant", text: "A conversational assistant that answers from the model's own knowledge." },
  {
    value: "docs_qa",
    icon: "📄",
    title: "Answer questions from documents",
    text: "Upload PDFs or text; answers cite the passages they came from (RAG).",
  },
  {
    value: "support_agent",
    icon: "🎧",
    title: "Customer support agent",
    text: "Answers from your help docs and looks up orders through tools (MCP).",
  },
];
const SENSITIVITY: Choice<WizardInput["dataSensitivity"]>[] = [
  { value: "public", title: "Public", text: "Nothing sensitive." },
  { value: "internal", title: "Internal", text: "Company data, not personal." },
  { value: "confidential", title: "Confidential", text: "Personal or regulated data." },
];
const PROVIDERS: Choice<WizardInput["modelProvider"]>[] = [
  { value: "gemini", title: "Google Gemini", text: "Hosted API" },
  { value: "openai", title: "OpenAI", text: "Hosted API" },
  { value: "anthropic", title: "Anthropic", text: "Hosted API" },
  { value: "self_hosted", title: "Self-hosted", text: "OpenAI-compatible endpoint in your network" },
];
const PRIORITIES: Choice<WizardInput["priority"]>[] = [
  { value: "cost", title: "Keep it simple", text: "Fewest parts, lowest running cost." },
  { value: "balanced", title: "Balanced", text: "Basic protection and quality monitoring." },
  { value: "quality", title: "Highest quality", text: "Guardrails, test set and a release gate." },
];

const STEPS = ["What", "Data & model", "Priorities", "Choose a design"];

function Choices<T extends string>(props: { items: Choice<T>[]; value: T; onChange: (v: T) => void; columns?: number; name: string }) {
  return (
    <div
      className="choices"
      role="radiogroup"
      aria-label={props.name}
      style={{ gridTemplateColumns: `repeat(${props.columns ?? props.items.length}, 1fr)` }}
    >
      {props.items.map((c) => (
        <button
          key={c.value}
          role="radio"
          aria-checked={props.value === c.value}
          className={`choice ${props.value === c.value ? "on" : ""}`}
          onClick={() => props.onChange(c.value)}
        >
          {c.icon && <span className="choice-icon">{c.icon}</span>}
          <strong>{c.title}</strong>
          <span className="muted">{c.text}</span>
        </button>
      ))}
    </div>
  );
}

export function Wizard(props: {
  initial?: WizardInput;
  startAtResults?: boolean;
  onCancel: () => void;
  onUse: (input: WizardInput, candidate: Candidate) => Promise<void>;
}) {
  const [input, setInput] = useState<WizardInput>(props.initial ?? DEFAULT_INPUT);
  const [step, setStep] = useState(0);
  const [rec, setRec] = useState<Recommendation | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [interpretation, setInterpretation] = useState<Interpretation | null>(null);
  // Off by default: the designs open as the plain templates, which are the same on every run (ADR-0015, M3-12).
  const [tailor, setTailor] = useState(false);
  const [files, setFiles] = useState<FileProfile[]>([]);
  const [description, setDescription] = useState("");
  const [chunking, setChunking] = useState<ChunkingSuggestion | null>(null);
  const [chunkingError, setChunkingError] = useState<string | null>(null);
  const [useChunking, setUseChunking] = useState(true);
  const plannerAdjustments = (r: Interpretation | null): Record<string, TemplateAdjustment> | undefined => {
    const found = (r?.proposal.suggestedTemplates ?? []).filter((t) => t.adjust);
    return found.length ? Object.fromEntries(found.map((t) => [t.template, t.adjust as TemplateAdjustment])) : undefined;
  };
  const adjustments = plannerAdjustments(interpretation);
  const set = <K extends keyof WizardInput>(k: K, v: WizardInput[K]) => setInput((i) => ({ ...i, [k]: v }));

  const fetchCandidates = async (useTailoring = tailor) => {
    setBusy(true);
    setError(null);
    try {
      const merged = withChunking(
        useTailoring ? adjustments : undefined,
        useTailoring ? (interpretation?.planner?.model ?? undefined) : undefined,
        useChunking ? chunking : null,
      );
      setRec(await api.recommend(input, merged.adjustments, merged.by));
      setStep(3);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  // The chunking suggestion follows the files kept and the model provider (a local embedder caps the size).
  const chunkingRequest = useRef(0);
  const refreshChunking = (kept: FileProfile[], provider: WizardInput["modelProvider"]) => {
    const ticket = ++chunkingRequest.current;
    setChunkingError(null);
    if (!kept.length) {
      setChunking(null);
      return;
    }
    api
      .suggestChunking(kept.map(shapeOf), provider)
      .then((s) => ticket === chunkingRequest.current && setChunking(s))
      .catch((err: unknown) => {
        if (ticket !== chunkingRequest.current) return;
        setChunking(null);
        setChunkingError(err instanceof Error ? err.message : String(err));
      });
  };
  const changeFiles = (kept: FileProfile[]) => {
    setFiles(kept);
    refreshChunking(kept, input.modelProvider);
  };

  // One-click demo: jump straight to the designs for the preset answers.
  const autoStarted = useRef(false);
  useEffect(() => {
    if (props.startAtResults && !autoStarted.current) {
      autoStarted.current = true;
      void fetchCandidates();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const use = async (c: Candidate) => {
    setBusy(true);
    try {
      await props.onUse(input, c);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setBusy(false);
    }
  };

  return (
    <div className="wizard">
      <header className="wizard-head">
        <button className="link" onClick={props.onCancel}>
          ← Back
        </button>
        <ol className="steps">
          {STEPS.map((s, i) => (
            <li key={s} className={i === step ? "on" : i < step ? "done" : ""}>
              <span>{i + 1}</span> {s}
            </li>
          ))}
        </ol>
      </header>

      <div className="wizard-body">
        {step === 0 && (
          <>
            <h2>What do you want to build?</h2>
            <Choices name="Use case" items={USE_CASES} value={input.useCase} onChange={(v) => set("useCase", v)} />
            <DescribePanel
              answers={input}
              text={description}
              onText={setDescription}
              onInterpreted={(r) => {
                setInterpretation(r);
                setInput(r.answers);
              }}
            />
            <WizardFiles
              files={files}
              onFiles={changeFiles}
              onAddText={(text) =>
                setDescription((d) =>
                  (d.trim()
                    ? `${d.trimEnd()}

${text}`
                    : text
                  ).slice(0, 4000),
                )
              }
            />
          </>
        )}
        {step === 1 && (
          <>
            <h2>Your data and model</h2>
            {interpretation && <p className="muted small">Prefilled from your description: check each answer.</p>}
            <h3>How sensitive is the data users send or the documents you index?</h3>
            <Choices
              name="Data sensitivity"
              items={SENSITIVITY}
              value={input.dataSensitivity}
              onChange={(v) => set("dataSensitivity", v)}
            />
            <h3>Which model provider?</h3>
            <Choices
              name="Model provider"
              items={PROVIDERS}
              value={input.modelProvider}
              onChange={(v) => {
                set("modelProvider", v);
                refreshChunking(files, v);
              }}
              columns={4}
            />
            {input.dataSensitivity === "confidential" && input.modelProvider !== "self_hosted" && (
              <p className="hint warn">Confidential data would be sent to an external provider. The design will record this trade-off.</p>
            )}
            {files.length > 0 && (
              <section className="chunking-suggestion">
                <h3>How to split your documents</h3>
                {chunking ? (
                  <>
                    <label className="field inline">
                      <input type="checkbox" checked={useChunking} onChange={(e) => setUseChunking(e.target.checked)} />
                      <span>
                        Use chunks of <strong>{chunking.chunkSize}</strong> tokens with <strong>{chunking.overlap}</strong> of overlap (the
                        templates use 512 and 64).
                      </span>
                    </label>
                    <ul className="small">
                      <li>{chunking.reasons.chunkSize}</li>
                      <li>Based on the files above: {chunking.basis}.</li>
                      {chunking.unsupported.map((u) => (
                        <li key={u} className="muted">
                          {u}
                        </li>
                      ))}
                    </ul>
                    <p className="muted small">
                      Fixed rules ({chunking.rules}), not a measurement: to compare chunkings, evaluate both on a dataset with labels.
                    </p>
                  </>
                ) : (
                  <p className="muted small">{chunkingError ?? "Working out a suggestion…"}</p>
                )}
              </section>
            )}
            <p className="muted small">
              You will not enter API keys here. The design only stores a reference like secret://app/gemini-api-key.
            </p>
          </>
        )}
        {step === 2 && (
          <>
            <h2>What matters most?</h2>
            {interpretation && <p className="muted small">Prefilled from your description: check each answer.</p>}
            <Choices name="Priority" items={PRIORITIES} value={input.priority} onChange={(v) => set("priority", v)} />
            <div className="wizard-fields">
              <label className="field">
                <span>Name</span>
                <input value={input.name} maxLength={80} onChange={(e) => set("name", e.target.value)} />
              </label>
              <label className="field">
                <span>Expected daily users (optional)</span>
                <input
                  type="number"
                  min={0}
                  value={input.expectedDailyUsers ?? ""}
                  onChange={(e) => set("expectedDailyUsers", e.target.value === "" ? null : Math.max(0, Number(e.target.value)))}
                />
              </label>
              <label className="field inline">
                <input type="checkbox" checked={input.evaluation} onChange={(e) => set("evaluation", e.target.checked)} />
                <span>Monitor answer quality (traces + evaluation)</span>
              </label>
            </div>
          </>
        )}
        {step === 3 && rec && (
          <>
            <h2>Pick a design</h2>
            <p className="notice">ⓘ {rec.notice}</p>
            {adjustments && (
              <label className="field inline">
                <input
                  type="checkbox"
                  checked={tailor}
                  disabled={busy}
                  onChange={(e) => {
                    setTailor(e.target.checked);
                    void fetchCandidates(e.target.checked);
                  }}
                />
                <span>
                  Apply {interpretation?.planner?.model}'s adjustments to the designs (each one checked by the validator). Off by default:
                  the plain templates are the same on every run.
                </span>
              </label>
            )}
            {interpretation?.source === "llm" && (
              <p className="muted small">
                Your answers were prefilled by {interpretation.planner?.model} from your description; the designs themselves come from the
                rules above, and its suggestions are marked on each card.
              </p>
            )}
            <div className="candidates">
              {rec.candidates.map((c) => (
                <CandidateCard
                  key={c.id}
                  c={c}
                  busy={busy}
                  onUse={() => void use(c)}
                  suggestion={interpretation?.proposal.suggestedTemplates.find((t) => t.template === c.id)}
                  suggestedBy={interpretation?.source === "llm" ? (interpretation.planner?.model ?? "planner") : "keyword rules"}
                  votes={Object.fromEntries(
                    (interpretation?.consensus?.adjustments ?? [])
                      .filter((i) => i.target.startsWith(`${c.id}:`))
                      .map((i) => [i.target.slice(c.id.length + 1), voteLabel(i)]),
                  )}
                />
              ))}
            </div>
          </>
        )}
        {error && <p className="error">{error}</p>}
      </div>

      {step < 3 && (
        <footer className="wizard-foot">
          <button onClick={() => (step === 0 ? props.onCancel() : setStep(step - 1))}>{step === 0 ? "Cancel" : "Back"}</button>
          {step < 2 ? (
            <button className="primary" onClick={() => setStep(step + 1)}>
              Next
            </button>
          ) : (
            <button className="primary" disabled={busy || !input.name.trim()} onClick={() => void fetchCandidates()}>
              {busy ? "Generating…" : "See designs"}
            </button>
          )}
        </footer>
      )}
      {step === 3 && (
        <footer className="wizard-foot">
          <button onClick={() => setStep(2)}>Change answers</button>
        </footer>
      )}
    </div>
  );
}

function CandidateCard(props: {
  c: Candidate;
  busy: boolean;
  onUse: () => void;
  suggestion?: { template: string; why: string };
  suggestedBy?: string;
  votes?: Record<string, string>;
}) {
  const { c, busy, onUse, suggestion, suggestedBy, votes } = props;
  return (
    <article className={`candidate ${c.recommended ? "recommended" : ""}`}>
      {c.recommended && <div className="ribbon">Recommended for you</div>}
      <h3>{c.title}</h3>
      <p>{c.summary}</p>
      {suggestion && (
        <p className="planner-note small">
          Suggested by {suggestedBy}: {suggestion.why}
        </p>
      )}
      {c.adjustments && <AdjustmentDiff a={c.adjustments} votes={votes ?? {}} />}
      <div className="facts">
        <span>{c.components.length} components</span>
        <span className="ok">✓ structurally valid</span>
        <span className={c.dataLeavesNetwork ? "warn" : "ok"}>
          {c.dataLeavesNetwork ? "Data sent to provider" : "Data stays in your network"}
        </span>
        {c.execution && (
          <span
            className={c.execution.canRun ? "ok" : "warn"}
            title={
              c.execution.canRun
                ? `Runs in this version after you set: ${c.execution.needsConfig.join("; ") || "nothing"}`
                : `Design only for now: ${c.execution.blockers.join("; ")}`
            }
          >
            {c.execution.canRun ? "▶ Can run in this version" : "Design only for now"}
          </span>
        )}
      </div>
      <details open={c.recommended}>
        <summary>Why</summary>
        <ul>
          {c.rationale.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      </details>
      {c.tradeoffs.length > 0 && (
        <details>
          <summary>Trade-offs ({c.tradeoffs.length})</summary>
          <ul>
            {c.tradeoffs.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        </details>
      )}
      <details>
        <summary>Still to decide ({c.unknowns.length})</summary>
        <ul>
          {c.unknowns.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      </details>
      <details>
        <summary>Components</summary>
        <p className="muted small">{c.components.join(" · ")}</p>
      </details>
      <button className={c.recommended ? "primary" : ""} disabled={busy} onClick={onUse}>
        Use this design
      </button>
    </article>
  );
}

const FEATURE_TEXT: Record<string, string> = {
  inputGuard: "Input check",
  outputGuard: "Output check",
  memory: "Chat memory",
  evaluation: "Quality monitoring",
  releaseGate: "Release gate (test set + threshold + CI)",
};

const show = (v: unknown) => (v === null || v === undefined ? "default" : Array.isArray(v) ? v.join(", ") : String(v));

/** What the planner changed on this design, against the template; refused changes are listed with the reason. */
function AdjustmentDiff({ a, votes }: { a: AdjustmentReport; votes: Record<string, string> }) {
  const changes = a.features.length + a.applied.length;
  if (!changes && !a.rejected.length && !a.reverted)
    return <p className="muted small">{a.by}'s adjustments for this design already match the template: nothing changed.</p>;
  return (
    <details className="adjustments" open>
      <summary>
        Tailored by {a.by} ({changes} change{changes === 1 ? "" : "s"}
        {a.rejected.length ? `, ${a.rejected.length} refused` : ""})
      </summary>
      {a.reverted && <p className="warn-line small">{a.reverted}</p>}
      <ul className="diff">
        {a.features.map((f) => (
          <li key={f.feature} className={f.on ? "add" : "remove"}>
            <span className="sign">{f.on ? "+" : "−"}</span> {FEATURE_TEXT[f.feature] ?? f.feature}
            {f.why && <span className="muted"> — {f.why}</span>}
            {votes[`feature.${f.feature}`] && <span className="votes"> {votes[`feature.${f.feature}`]}</span>}
          </li>
        ))}
        {a.applied.map((s) => (
          <li key={`${s.node}.${s.key}`} className="change">
            <span className="sign">~</span> <code>{`${s.node}.${s.key}`}</code> {show(s.before)} → <strong>{show(s.after)}</strong>
            {s.why && <span className="muted"> — {s.why}</span>}
            {votes[`${s.node}.${s.key}`] && <span className="votes"> {votes[`${s.node}.${s.key}`]}</span>}
          </li>
        ))}
        {a.rejected.map((r) => (
          <li key={r.target} className="refused">
            <span className="sign">×</span> <code>{r.target}</code> <span className="muted">refused: {r.reason}</span>
          </li>
        ))}
      </ul>
    </details>
  );
}
