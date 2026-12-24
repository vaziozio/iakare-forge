// Evaluate: run a JSONL dataset of scripted conversations against saved versions and gate on the result (ADR-0018).
import { defaultPrincipal } from "../auth";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  api,
  ApiError,
  type DatasetFormat,
  type EvalDataset,
  type EvalRun,
  type EvalRunIn,
  type EvalSummary,
  type EvaluationStatus,
  type OnlineSummary,
} from "../api/client";
import { GoldenSetEditor } from "./GoldenSetEditor";
import {
  SELF_JUDGED_NOTE,
  costSumText,
  evalCostText,
  judgeText,
  judgedText,
  labeledText,
  parsePolicies,
  parseTargets,
  rateText,
  runSize,
} from "./evalFormat";
import { onlineVotesLine } from "./qualityFormat";

interface Props {
  stackId: string;
  /** The Run panel's user: the golden set lists only the documents it may read. */
  principal?: string;
  toolkits: string[];
  /** The design's evaluator, if any: its judge scores rubrics and judged metrics (ADR-0021). */
  evaluation?: EvaluationStatus | null;
}

type JudgedName = "faithfulness" | "answer_relevance";

const ACTIVE = new Set(["queued", "running", "cancelling"]);
const DEFAULT_POLICIES = "passRate>=0.8@5\nwritesWithoutConfirmation==0";

function problemText(err: unknown): string[] {
  if (err instanceof ApiError) {
    const lines = (err.problem.lineErrors ?? []).map((e) => (e.line ? `line ${e.line}: ${e.message}` : e.message));
    return [err.message, ...lines];
  }
  return [err instanceof Error ? err.message : String(err)];
}

export function EvalPanel({ stackId, principal = defaultPrincipal(), toolkits, evaluation = null }: Props) {
  const [goldenOpen, setGoldenOpen] = useState(false);
  const [exportFormat, setExportFormat] = useState<DatasetFormat>("csv");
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
  const [judged, setJudged] = useState<JudgedName[]>([]);
  const judge = evaluation?.judge ?? null;

  const refresh = useCallback(async () => {
    try {
      const [d, r] = await Promise.all([api.evalDatasets(stackId), api.evalRuns(stackId)]);
      const active = d.items.filter((x) => x.status !== "inactive"); // ADR-0048: set aside, kept in Quality
      setDatasets(active);
      setRuns(r.items);
      setDatasetId((cur) => (active.some((x) => x.id === cur) ? cur : active[0]?.id || ""));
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
        judgedMetrics: judge ? judged : [],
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
        <button disabled={busy} onClick={() => setGoldenOpen(true)}>
          Golden set…
        </button>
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
        {dataset && (
          <span className="small dataset-export">
            {dataset.unreviewedGenerated ? (
              <span className="badge warning">{dataset.unreviewedGenerated} AI cases not reviewed</span>
            ) : null}{" "}
            <select value={exportFormat} onChange={(e) => setExportFormat(e.target.value as DatasetFormat)} aria-label="Export format">
              <option value="csv">CSV</option>
              <option value="xlsx">Excel</option>
              <option value="json">JSON</option>
              <option value="jsonl">JSONL</option>
            </select>{" "}
            <a href={api.evalDatasetUrl(stackId, dataset.id, exportFormat)} download>
              Download
            </a>
          </span>
        )}
      </div>

      {goldenOpen && (
        <GoldenSetEditor
          stackId={stackId}
          principal={principal}
          onClose={() => setGoldenOpen(false)}
          onSaved={(d) => {
            setGoldenOpen(false);
            setDatasetId(d.id);
            void refresh();
          }}
        />
      )}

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
          Metrics: passRate, assertionPassRate, writesWithoutConfirmation, providerErrorRate, agentTimeoutRate, errorRate, flakyCases; with
          a judge: faithfulness, answerRelevance, taskSuccess; with labels in the dataset (relevantDocuments, expectedAnswer): recallAtK,
          mrr, ndcgAtK, exactMatch. "@5": at least 5 cases (judged or labeled metrics: 5 measured turns), otherwise the gate is
          insufficient, never passed.
        </span>
      </div>
      <fieldset className="field">
        <legend>Judged by a model</legend>
        {judge ? (
          <>
            {(["faithfulness", "answer_relevance"] as const).map((m) => (
              <label key={m} className="small">
                <input
                  type="checkbox"
                  checked={judged.includes(m)}
                  onChange={(e) => setJudged((cur) => (e.target.checked ? [...cur, m] : cur.filter((x) => x !== m)))}
                />{" "}
                {m === "faithfulness" ? "Faithfulness (answer supported by what the model was given)" : "Answer relevance"}
              </label>
            ))}
            <span className="muted small">
              Judge: {judgeText(judge)} (node {judge.node}), the same for every version in the run. Rubrics in the dataset
              {dataset?.rubrics ? ` (${dataset.rubrics})` : ""} are judged too. A judge's scores are signals, not truth.
            </span>
            {judge.selfJudged && <span className="self-judged small">{SELF_JUDGED_NOTE}</span>}
          </>
        ) : (
          <span className="muted small">
            {evaluation?.judgeProblem
              ? `No judge: ${evaluation.judgeProblem}.`
              : "No judge: add an evaluator to the design to score rubrics, faithfulness or relevance."}
            {dataset?.rubrics ? ` This dataset has ${dataset.rubrics} rubric(s): the run will be refused without a judge.` : ""}
          </span>
        )}
      </fieldset>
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
      {evaluation && <OnlineSection stackId={stackId} evaluation={evaluation} />}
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
        {row("Provider errors (turns)", (s) => rateText(s.providerErrorRate))}
        {row("Agent deadline reached (turns)", (s) => (s.agentTimeoutRate ? rateText(s.agentTimeoutRate) : "—"))}
        {row(
          "All errors (turns)",
          (s) =>
            (s.errorRate ? rateText(s.errorRate) : "—") + (Object.keys(s.errorsByCode).length ? ` ${JSON.stringify(s.errorsByCode)}` : ""),
        )}
        {row("Unstable cases", (s) => (s.flakyCases.length ? s.flakyCases.join(", ") : "none"))}
        {row("Latency p50 / p95", (s) =>
          s.latencyMs.p50 === null ? "—" : `${s.latencyMs.p50} / ${s.latencyMs.p95} ms (${s.latencyMs.turns} turns)`,
        )}
        {labels.some((l) => summaries[l]?.faithfulness) && row("Faithfulness (judged)", (s) => judgedText(s.faithfulness))}
        {labels.some((l) => summaries[l]?.answerRelevance) && row("Answer relevance (judged)", (s) => judgedText(s.answerRelevance))}
        {labels.some((l) => summaries[l]?.taskSuccess) && row("Task success, rubric (judged)", (s) => judgedText(s.taskSuccess))}
        {labels.some((l) => summaries[l]?.recallAtK) && row("Recall@k (labels)", (s) => labeledText(s.recallAtK))}
        {labels.some((l) => summaries[l]?.mrr) && row("MRR (labels)", (s) => labeledText(s.mrr))}
        {labels.some((l) => summaries[l]?.ndcgAtK) && row("nDCG@k (labels)", (s) => labeledText(s.ndcgAtK))}
        {labels.some((l) => summaries[l]?.exactMatch) && row("Exact match (expected answer)", (s) => labeledText(s.exactMatch))}
        {row(
          "Tokens in / out",
          (s) =>
            `${s.tokens.input} / ${s.tokens.output}` +
            (s.tokens.turnsWithoutUsage ? ` (${s.tokens.turnsWithoutUsage} turns unreported)` : ""),
        )}
        {labels.some((l) => summaries[l]?.cost) && row("Cost (estimated)", (s) => evalCostText(s.cost))}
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
      {run.judge && (
        <p className="muted small">
          Judge: {judgeText(run.judge)} · prompt {run.judge.promptVersion}
          {run.judgedMetrics?.length ? ` · ${run.judgedMetrics.join(", ")}` : ""}
          {run.judge.selfJudged && <span className="self-judged"> · {SELF_JUDGED_NOTE}</span>}
        </p>
      )}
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

/** Real requests (online): measured on every run, and judged scores of the sampled ones. Not comparable to datasets. */
function OnlineSection({ stackId, evaluation }: { stackId: string; evaluation: EvaluationStatus }) {
  const [summary, setSummary] = useState<OnlineSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(
    () =>
      api.onlineEval(stackId).then(
        (s) => {
          setSummary(s);
          setError(null);
        },
        (err) => setError(problemText(err)[0] ?? "could not load"),
      ),
    [stackId],
  );
  useEffect(() => {
    const t = setTimeout(() => void load(), 0);
    return () => clearTimeout(t);
  }, [load]);
  return (
    <details className="eval-online">
      <summary>Real requests, last 7 days (online)</summary>
      {error && <p className="error small">{error}</p>}
      {summary && (
        <>
          <p className="muted small">
            {summary.runs.total} runs · errors {rateText(summary.runs.errorRate)} · latency p50 {summary.runs.latencyMs.p50 ?? "—"} / p95{" "}
            {summary.runs.latencyMs.p95 ?? "—"} ms · tokens {summary.runs.tokens.input} in / {summary.runs.tokens.output} out
            {summary.runs.tokens.runsWithoutUsage ? ` (${summary.runs.tokens.runsWithoutUsage} runs unreported)` : ""}
            {summary.runs.cost && ` · requests ${costSumText(summary.runs.cost)}`}
            {summary.judgeCost && ` · judge ${costSumText(summary.judgeCost)}`}
          </p>
          {Object.keys(summary.judged).length === 0 ? (
            <p className="muted small">
              {evaluation.online ? "No sampled run yet." : `No judged scores: online quality checks are off (${evaluation.offReason}).`}
            </p>
          ) : (
            <ul className="reasons">
              {Object.entries(summary.judged).map(([metric, j]) => (
                <li key={metric}>
                  {metric}: {j.mean === null ? "not measured" : j.mean} over {j.evaluated} scored of {j.sampled} sampled
                  {j.queued ? `, ${j.queued} waiting` : ""}
                  {j.skipped ? `, ${j.skipped} skipped` : ""}
                  {j.failed ? `, ${j.failed} failed` : ""}
                  {Object.keys(j.reasons).length > 0 && <span className="muted small"> {JSON.stringify(j.reasons)}</span>}{" "}
                  <span className="muted small">
                    · {j.judges.join(", ")} · sample rate {j.inclusionProbability.join(", ")}
                  </span>
                </li>
              ))}
            </ul>
          )}
          <p className="muted small">People: {onlineVotesLine(summary.votes, summary.runs.total - summary.runs.failed)}.</p>
          <p className="muted small">{summary.population}.</p>
          <button className="small" onClick={() => void load()}>
            Refresh
          </button>
        </>
      )}
    </details>
  );
}
