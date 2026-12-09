// Describe the application in your own words; a planner model (or keyword rules) fills the wizard answers.
// The model only interprets: its JSON is validated on the server, and every answer stays editable in the next steps.
// Nothing is sent to a hosted provider without the consent box (ADR-0014).
import { useState } from "react";
import { api, type ConsensusItem, type Interpretation, type PlannerProvider, type WizardInput } from "../api/client";

const PLANNERS: { value: PlannerProvider | "rules"; title: string; hosted: boolean; needsModel?: boolean }[] = [
  { value: "gemini", title: "Gemini (default model)", hosted: true },
  { value: "openai", title: "OpenAI", hosted: true, needsModel: true },
  { value: "anthropic", title: "Anthropic", hosted: true, needsModel: true },
  { value: "local", title: "Local model server", hosted: false },
  { value: "rules", title: "Keyword rules only (nothing is sent)", hosted: false },
];

const FIELD_LABEL: Record<string, string> = {
  useCase: "What",
  dataSensitivity: "Data",
  modelProvider: "Model provider",
  priority: "Priority",
  evaluation: "Quality monitoring",
  expectedDailyUsers: "Daily users",
};

export function DescribePanel(props: {
  answers: WizardInput;
  onInterpreted: (result: Interpretation) => void;
  /** The description, when the wizard holds it (so a file's text can be added to it). */
  text?: string;
  onText?: (text: string) => void;
}) {
  const [own, setOwn] = useState("");
  const text = props.text ?? own;
  const setText = props.onText ?? setOwn;
  const [planner, setPlanner] = useState<PlannerProvider | "rules">("gemini");
  const [modelId, setModelId] = useState("");
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<Interpretation | null>(null);
  const spec = PLANNERS.find((p) => p.value === planner)!;
  const ready = text.trim().length > 0 && (!spec.hosted || consent) && (!spec.needsModel || modelId.trim().length > 0);

  const run = async (refresh = false) => {
    setBusy(true);
    setError(null);
    try {
      const out = await api.interpret({
        description: text,
        planner: planner === "rules" ? null : { provider: planner, modelId: modelId.trim() || null },
        consent: spec.hosted && consent,
        answers: props.answers,
        refresh,
      });
      setResult(out);
      props.onInterpreted(out);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="describe">
      <h3>Describe it in your own words (optional)</h3>
      <textarea
        rows={4}
        maxLength={4000}
        placeholder="e.g. Customers ask about their orders and returns; answer from our returns policy and look up the order status. About 2,000 users a day, keep costs low."
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
      <div className="describe-row">
        <label className="field">
          <span>Interpret with</span>
          <select value={planner} onChange={(e) => setPlanner(e.target.value as PlannerProvider | "rules")}>
            {PLANNERS.map((p) => (
              <option key={p.value} value={p.value}>
                {p.title}
              </option>
            ))}
          </select>
        </label>
        {spec.needsModel && (
          <label className="field">
            <span>Model ID</span>
            <input value={modelId} maxLength={200} onChange={(e) => setModelId(e.target.value)} />
          </label>
        )}
        <button className="primary" disabled={!ready || busy} onClick={() => void run()}>
          {busy ? "Interpreting…" : "Fill the answers"}
        </button>
      </div>
      {spec.hosted && (
        <label className="field inline consent">
          <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} />
          <span>
            Send this description to {spec.title.split(" ")[0]} using the key stored as secret://app/{planner}-api-key. Do not paste
            personal data, secrets or private documents.
          </span>
        </label>
      )}
      {error && <p className="error small">{error}</p>}
      {result && <InterpretationSummary r={result} busy={busy} onRefresh={() => void run(true)} />}
    </section>
  );
}

const show = (v: unknown) => (v === null || v === undefined ? "not set" : String(v).replaceAll("_", " "));

/** "3/3", "2/3" or "median of 100, 300, 1000": how the samples voted on one item. */
export function voteLabel(i: ConsensusItem): string {
  if (i.status === "median")
    return `median of ${i.proposals
      .filter((p) => p !== null)
      .map(show)
      .join(", ")}`;
  if (i.status === "single") return "1 sample";
  return `${i.support}/${i.samples}`;
}

function InterpretationSummary({ r, busy, onRefresh }: { r: Interpretation; busy: boolean; onRefresh: () => void }) {
  const req = r.proposal.requirements;
  const votes = Object.fromEntries((r.consensus?.fields ?? []).map((i) => [i.target, i]));
  const unresolved = (r.consensus?.fields ?? []).filter((i) => i.status === "no_majority");
  const dropped = [...(r.consensus?.templates ?? []), ...(r.consensus?.adjustments ?? [])].filter((i) => !i.kept);
  const fields = Object.entries(FIELD_LABEL).flatMap(([key, label]) => {
    const f = req[key as keyof typeof req];
    return f && typeof f === "object" ? [{ key, label, f }] : [];
  });
  return (
    <div className="interpretation" aria-live="polite">
      <p className="small">
        {r.source === "llm" ? (
          <>
            Filled by <strong>{r.planner?.model}</strong> ({r.planner?.provider}) from {r.sampling.valid} of {r.sampling.requested} sample
            {r.sampling.requested === 1 ? "" : "s"}, voted answer by answer
            {r.repairs > 0 && ` (${r.repairs} repaired)`}
            {r.served === "cache" ? "" : `, in ${Math.round(r.latencyMs / 100) / 10} s`};{" "}
            {r.sampling.temperature === 0 ? "temperature 0" : `temperature ${r.sampling.temperatureNote ?? "not sent"}`}. Review every
            answer in the next steps.
          </>
        ) : (
          <>
            Filled by <strong>keyword rules</strong> — no model was used{r.fallbackReason ? `: ${r.fallbackReason}` : ""}. Review every
            answer.
          </>
        )}
      </p>
      {r.served === "cache" && (
        <p className="small notice-line">
          Reused from an identical request earlier (no new call, no cost).{" "}
          <button className="link" disabled={busy} onClick={onRefresh}>
            Ask the planner again
          </button>
        </p>
      )}
      {r.sampling.failures.length > 0 && r.source === "llm" && (
        <p className="warn-line small">
          {r.sampling.failures.length} sample{r.sampling.failures.length === 1 ? "" : "s"} failed and did not vote:{" "}
          {[...new Set(r.sampling.failures)].join("; ")}
          {r.sampling.valid === 1 && ". With one sample left, the designs are not tailored."}
        </p>
      )}
      {unresolved.length > 0 && (
        <p className="warn-line small">
          No agreement between the samples on{" "}
          {unresolved
            .map(
              (i) =>
                `${FIELD_LABEL[i.target] ?? i.target} (${i.proposals.map(show).join(" / ")}): ${
                  i.resolvedBy === "rules" ? `"${show(i.value)}" from the keywords in your text` : "left to you"
                }`,
            )
            .join("; ")}
          . The description is ambiguous there: choose in the next steps.
        </p>
      )}
      {r.promptInjectionSignals.length > 0 && (
        <p className="warn-line small">
          The description contains text that looks like instructions to the model (
          {r.promptInjectionSignals.join(", ").replaceAll("_", " ")}). It was treated as data; check the answers.
        </p>
      )}
      {r.disagreements.length > 0 && (
        <p className="warn-line small">
          Keyword check disagrees:{" "}
          {r.disagreements
            .map(
              (d) =>
                `${FIELD_LABEL[d.field] ?? d.field} is "${String(d.rules).replaceAll("_", " ")}" by keywords, "${String(d.planner ?? "not set").replaceAll("_", " ")}" by the planner`,
            )
            .join("; ")}
          . Pick the right one in the next steps.
        </p>
      )}
      <ul className="interpreted">
        {fields.map(({ key, label, f }) => (
          <li key={key}>
            <span className="muted">{label}</span> <strong>{String(f.value).replaceAll("_", " ")}</strong>{" "}
            <span className={`origin ${f.origin}`}>{f.origin}</span>{" "}
            <span className={`conf ${f.confidence}`}>{f.confidence} confidence</span>
            {votes[key] && votes[key].status !== "no_majority" && (
              <span className="votes" title="Samples that gave this answer">
                {" "}
                {voteLabel(votes[key])}
              </span>
            )}
          </li>
        ))}
      </ul>
      {dropped.length > 0 && (
        <details className="small">
          <summary className="muted">
            {dropped.length} suggestion{dropped.length === 1 ? "" : "s"} not used (not enough samples agreed)
          </summary>
          <ul className="diff">
            {dropped.map((i) => (
              <li key={i.target} className="refused">
                <span className="sign">×</span> <code>{i.target.replace(":", " · ")}</code>{" "}
                <span className="muted">
                  proposed {i.proposals.map(show).join(" / ")} by {i.proposals.length} of {i.samples}
                </span>
              </li>
            ))}
          </ul>
        </details>
      )}
      {r.proposal.missingInputs.length > 0 && (
        <p className="small">
          <span className="muted">Not in the description:</span> {r.proposal.missingInputs.join("; ")}
        </p>
      )}
      {r.proposal.assumptions.length > 0 && (
        <p className="small">
          <span className="muted">Assumed:</span> {r.proposal.assumptions.join("; ")}
        </p>
      )}
    </div>
  );
}
