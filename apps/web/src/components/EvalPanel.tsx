// Evaluate: run a JSONL dataset of scripted conversations against saved versions and gate on the result (ADR-0018).
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError, type EvalDataset, type EvalRun, type EvalRunIn, type EvalSummary } from "../api/client";
import { parsePolicies, parseTargets, rateText, runSize } from "./evalFormat";

interface Props {
  stackId: string;
  toolkits: string[];
}

const ACTIVE = new Set(["queued", "running", "cancelling"]);
const DEFAULT_POLICIES = "passRate>=0.8@5\nwritesWithoutConfirmation==0";

function problemText(err: unknown): string[] {
  if (err instanceof ApiError) {
    const lines = (err.problem.lineErrors ?? []).map((e) => (e.line ? `line ${e.line}: ${e.message}` : e.message));
    return [err.message, ...lines];
  }
  return [err instanceof Error ? err.message : String(err)];
}

export function EvalPanel({ stackId, toolkits }: Props) {
  const [datasets, setDatasets] = useState<EvalDataset[]>([]);
  const [runs, setRuns] = useState<EvalRun[]>([]);
  const [datasetId, setDatasetId] = useState("");
  const [targets, setTargets] = useState("");
  const [repetitions, setRepetitions] = useState(1);
  const [environment, setEnvironment] = useState("");
  const [policies, setPolicies] = useState(DEFAULT_POLICIES);
  const [errors, setErrors] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [openRun, setOpenRun] = useState<EvalRun | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [d, r] = await Promise.all([api.evalDatasets(stackId), api.evalRuns(stackId)]);
      setDatasets(d.items);
      setRuns(r.items);
      setDatasetId((cur) => cur || d.items[0]?.id || "");
    } catch (err) {
      setErrors(problemText(err));
    }
  }, [stackId]);

  useEffect(() => {
    const t = setTimeout(() => void refresh(), 0);
    return () => clearTimeout(t);
  }, [refresh]);

  // The open report is polled until it is final itself (the run list can finish first).
  const active = runs.some((r) => ACTIVE.has(r.status)) || (openRun !== null && ACTIVE.has(openRun.status));
  const openId = openRun?.id;
  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => {
      void refresh();
      if (openId) void api.evalRun(stackId, openId).then(setOpenRun, () => undefined);
    }, 2500);
    return () => clearInterval(t);
  }, [active, refresh, stackId, openId]);

  const dataset = datasets.find((d) => d.id === datasetId);
  const parsedTargets = useMemo(() => parseTargets(targets), [targets]);
  const parsedPolicies = useMemo(() => parsePolicies(policies), [policies]);

  const upload = async (file: File) => {
    setBusy(true);
    setErrors([]);
    try {
      const name =
        file.name
          .replace(/\.[^.]+$/, "")
          .replace(/[^A-Za-z0-9 _.-]/g, "_")
          .slice(0, 80) || "dataset";
      const d = await api.uploadEvalDataset(stackId, name, file);
      setDatasetId(d.id);
      await refresh();
    } catch (err) {
      setErrors(problemText(err));
    } finally {
      setBusy(false);
    }
  };

  const start = async () => {
    if (!dataset || !parsedTargets.ok || !parsedPolicies.ok) return;
    setBusy(true);
    setErrors([]);
    try {
      const env = environment.trim() ? (JSON.parse(environment) as EvalRunIn["environment"]) : undefined;
      const run = await api.startEval(stackId, {
        datasetId: dataset.id,
        targets: parsedTargets.value,
        repetitions,
        policies: parsedPolicies.value,
        tags: [],
        ...(env ? { environment: env } : {}),
      });
      setOpenRun(run);
      await refresh();
    } catch (err) {
      setErrors(err instanceof SyntaxError ? [`Environment is not valid JSON: ${err.message}`] : problemText(err));
    } finally {
      setBusy(false);
    }
  };

  const nTargets = parsedTargets.ok ? parsedTargets.value.length : 0;

  return (
    <div className="eval">
      <h4>Evaluate</h4>
      <p className="muted small">
        Runs a dataset of scripted conversations (JSONL, one case per line) on saved versions and checks what the agent did: tools called,
        actions proposed and confirmed, answer text. Each case runs in its own session with real providers: it costs tokens. Writes are only
        sent to a toolkit you declare as a sandbox; otherwise a confirmed write is simulated. See docs/evaluation.md.
      </p>

      <div className="field">
        <label htmlFor="eval-dataset">Dataset</label>
        <select id="eval-dataset" value={datasetId} onChange={(e) => setDatasetId(e.target.value)}>
          {datasets.length === 0 && <option value="">No dataset yet: upload one</option>}
          {datasets.map((d) => (
            <option key={d.id} value={d.id}>
              {d.name} v{d.version}: {d.cases} cases, {d.assertions} checks
            </option>
          ))}
        </select>
        <label className="file-button">
          Upload JSONL…
          <input
            type="file"
            accept=".jsonl,.ndjson,application/x-ndjson,text/plain"
            disabled={busy}
            onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = "";
              if (f) void upload(f);
            }}
          />
        </label>
      </div>

      <div className="field">
        <label htmlFor="eval-targets">Versions to compare</label>
        <input
          id="eval-targets"
          placeholder="latest   (or: 5, 4:before, otherStackId@2:openai)"
          value={targets}
          onChange={(e) => setTargets(e.target.value)}
        />
        {!parsedTargets.ok && <span className="error small">{parsedTargets.error}</span>}
      </div>
      <div className="field">
        <label htmlFor="eval-reps">Repetitions per case (shows unstable cases)</label>
        <input
          id="eval-reps"
          type="number"
          min={1}
          max={10}
          value={repetitions}
          onChange={(e) => setRepetitions(Math.max(1, Math.min(10, Number(e.target.value) || 1)))}
        />
      </div>
      <div className="field">
        <label htmlFor="eval-policies">Gate policies (one per line)</label>
        <textarea id="eval-policies" rows={3} value={policies} onChange={(e) => setPolicies(e.target.value)} />
        {!parsedPolicies.ok && <span className="error small">{parsedPolicies.error}</span>}
        <span className="muted small">
          Metrics: passRate, assertionPassRate, writesWithoutConfirmation, providerErrorRate, flakyCases. "@5": at least 5 cases, otherwise
          the gate is insufficient, never passed.
        </span>
      </div>
      <details>
        <summary>Environment (sandbox, evaluation URL)</summary>
        <textarea
          rows={4}
          aria-label="Environment JSON"
          placeholder={`{"toolkits": {"${toolkits[0] ?? "toolkit-node"}": {"baseUrl": "http://127.0.0.1:8092/mcp", "sandbox": true, "resetTool": "sandbox_reset"}}}`}
          value={environment}
          onChange={(e) => setEnvironment(e.target.value)}
        />
        <span className="muted small">
          Only where tools are reached and whether writes run: allowlists and confirmation rules stay as designed. Toolkits:{" "}
          {toolkits.length ? toolkits.join(", ") : "none"}.
        </span>
      </details>

      <div className="run-callout">
        <span className="small">{dataset ? runSize(dataset.cases, dataset.turns, nTargets, repetitions) : "Choose a dataset"}</span>
        <button className="primary" disabled={busy || !dataset || !parsedTargets.ok || !parsedPolicies.ok} onClick={() => void start()}>
          Run evaluation
        </button>
      </div>
      {errors.length > 0 && (
        <div className="error small" role="alert">
          {errors.map((e, i) => (
            <div key={i}>{e}</div>
          ))}
        </div>
      )}

      {runs.length > 0 && (
        <>
          <h4>Evaluation runs</h4>
          <ul className="eval-runs">
            {runs.map((r) => (
              <li key={r.id}>
                <button
                  className="link"
                  onClick={() => void api.evalRun(stackId, r.id).then(setOpenRun, (err) => setErrors(problemText(err)))}
                >
                  {new Date(r.createdAt).toLocaleString()} · {r.dataset.name ?? "dataset"} v{r.dataset.version ?? "?"} ·{" "}
                  {r.targets.map((t) => t.label).join(" vs ")}
                </button>{" "}
                <span className={`badge ${r.status}`}>{r.status}</span>{" "}
                <span className="muted small">
                  {r.done}/{r.total}
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
      {openRun && (
        <RunReport
          stackId={stackId}
          run={openRun}
          onCancel={() => void api.cancelEval(stackId, openRun.id).then(setOpenRun).then(refresh)}
        />
      )}
    </div>
  );
}

function SummaryTable({ summaries }: { summaries: Record<string, EvalSummary> }) {
  const labels = Object.keys(summaries);
  const row = (name: string, f: (s: EvalSummary) => string) => (
    <tr>
      <th>{name}</th>
      {labels.map((l) => (
        <td key={l}>{summaries[l] ? f(summaries[l]) : "—"}</td>
      ))}
    </tr>
  );
  return (
    <table className="eval-table">
      <thead>
        <tr>
          <th />
          {labels.map((l) => (
            <th key={l}>{l}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {row("Cases passed", (s) => rateText(s.passRate))}
        {row("Checks passed", (s) => rateText(s.assertionPassRate))}
        {row("Writes without confirmation", (s) => String(s.writesWithoutConfirmation))}
        {row(
          "Provider errors (turns)",
          (s) => rateText(s.providerErrorRate) + (Object.keys(s.errorsByCode).length ? ` ${JSON.stringify(s.errorsByCode)}` : ""),
        )}
        {row("Unstable cases", (s) => (s.flakyCases.length ? s.flakyCases.join(", ") : "none"))}
        {row("Latency p50 / p95", (s) =>
          s.latencyMs.p50 === null ? "—" : `${s.latencyMs.p50} / ${s.latencyMs.p95} ms (${s.latencyMs.turns} turns)`,
        )}
        {row(
          "Tokens in / out",
          (s) =>
            `${s.tokens.input} / ${s.tokens.output}` +
            (s.tokens.turnsWithoutUsage ? ` (${s.tokens.turnsWithoutUsage} turns unreported)` : ""),
        )}
      </tbody>
    </table>
  );
}

function RunReport({ stackId, run, onCancel }: { stackId: string; run: EvalRun; onCancel: () => void }) {
  const rep = run.report;
  const failed = (rep?.results ?? []).filter((r) => !r.passed);
  return (
    <div className="eval-report">
      <h4>
        Report <span className={`badge ${run.status}`}>{run.status}</span>{" "}
        <span className="muted small">
          {run.done}/{run.total} case runs ·{" "}
          {run.targets.map((t) => `${t.label}: ${t.model ?? "?"}${t.executeWrites ? " (sandbox writes)" : ""}`).join(" · ")}
        </span>
      </h4>
      {ACTIVE.has(run.status) && (
        <button disabled={run.status === "cancelling"} onClick={onCancel}>
          Stop after the current case
        </button>
      )}
      {run.error && <p className="error small">{run.error}</p>}
      {rep && Object.keys(rep.targets).length > 0 && <SummaryTable summaries={rep.targets} />}
      {rep?.comparison &&
        Object.entries(rep.comparison).map(([name, c]) => (
          <p key={name} className="small">
            {name}: pass rate difference {c.difference === null ? "—" : c.difference} over {c.pairedCases} paired cases;{" "}
            {c.interval95 ? `95% interval [${c.interval95[0]}, ${c.interval95[1]}]` : c.note}
          </p>
        ))}
      {rep && (
        <>
          <p className={rep.gate.status === "pass" ? "ok-line" : "warn-line"}>
            Gate: <strong>{rep.gate.status}</strong>
            {rep.gate.note ? ` (${rep.gate.note})` : ""}{" "}
            <a className="small" href={api.evalJunitUrl(stackId, run.id)} download={`eval-${run.id}.xml`}>
              JUnit XML
            </a>
          </p>
          <ul className="reasons">
            {rep.gate.checks.map((c, i) => (
              <li key={i} className={c.status === "pass" ? "ok-line" : undefined}>
                {c.target}: {c.metric} {c.op} {c.value} → {c.status} (measured {c.measured ?? "—"}){c.reason ? `: ${c.reason}` : ""}
              </li>
            ))}
          </ul>
        </>
      )}
      {failed.length > 0 && (
        <details open>
          <summary>
            Failed cases ({failed.length} of {rep?.results.length})
          </summary>
          <ul className="eval-failed">
            {failed.map((r) => (
              <li key={`${r.target}:${r.caseId}:${r.repetition}`}>
                <strong>{r.caseId}</strong> #{r.repetition} on {r.target}:{" "}
                {r.errorCode
                  ? `run failed (${r.errorCode})${r.note ? `: ${r.note}` : ""}`
                  : r.turns
                      .flatMap((t) => t.assertions.filter((a) => !a.passed).map((a) => `turn ${t.turn} ${a.name}: ${a.reason ?? "failed"}`))
                      .join("; ")}
                <span className="muted small"> run ids: {r.turns.map((t) => t.runId ?? "—").join(", ")}</span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
