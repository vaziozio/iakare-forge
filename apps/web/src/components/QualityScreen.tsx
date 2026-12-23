import { useCallback, useEffect, useState } from "react";
import {
  api,
  type EvalAnswersSetting,
  type EvalCase,
  type EvalAnswerTurn,
  type EvalRun,
  type FeedbackReason,
  type Project,
  type ProjectQuality,
  type QualityDataset,
  type QualityDatasetVersion,
  type QualityRun,
  type RunAnswers,
  type RunFeedback,
} from "../api/client";
import { policySummary } from "./deployFormat";
import {
  answersLine,
  caseReview,
  caseRows,
  feedbackLine,
  passLine,
  REASONS,
  redactionLine,
  releaseLine,
  reviewersLine,
  reviewState,
  runsOf,
  voteLine,
  when,
} from "./qualityFormat";

type Selected = { kind: "dataset"; stackId: string; name: string } | { kind: "runs" } | null;

const GATE_BADGE: Record<string, string> = { pass: "ok", fail: "error", insufficient: "warning" };

/** A project's quality (ADR-0048): golden sets with every version, the evaluations run on them, each release's evidence. */
export function QualityScreen({
  projectId,
  onHome,
  onOpenStack,
}: {
  projectId: string;
  onHome: () => void;
  onOpenStack: (stackId: string) => void;
}) {
  const [projects, setProjects] = useState<Project[]>([]);
  const [project, setProject] = useState(projectId);
  const [data, setData] = useState<ProjectQuality | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<Selected>(null);

  const load = useCallback(async () => {
    try {
      const q = await api.projectQuality(project);
      setData(q);
      setError(null);
      setSelected(
        (cur) => cur ?? (q.datasets[0] ? { kind: "dataset", stackId: q.datasets[0].stackId, name: q.datasets[0].name } : { kind: "runs" }),
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }, [project]);

  useEffect(() => {
    const t = setTimeout(() => void load(), 0);
    return () => clearTimeout(t);
  }, [load]);
  useEffect(() => {
    api.projects().then(setProjects, () => setProjects([]));
  }, []);

  const dataset =
    selected?.kind === "dataset" ? data?.datasets.find((d) => d.stackId === selected.stackId && d.name === selected.name) : undefined;

  return (
    <div className="hitl quality">
      <header className="hitl-top">
        <button className="link" onClick={onHome}>
          ◆ Iakare Forge
        </button>
        <h2>Quality</h2>
        {projects.length > 1 && (
          <select
            aria-label="Project"
            value={project}
            onChange={(e) => {
              setSelected(null);
              setData(null);
              setProject(e.target.value);
            }}
          >
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
        )}
        <span className="muted small">Golden sets, every version kept; the evaluations run on them; what each release relied on.</span>
      </header>
      <div className="hitl-body">
        <aside className="hitl-queue" aria-label="Golden sets">
          {error && <p className="error small">{error}</p>}
          {!data && !error && <p className="muted small">Loading…</p>}
          {data && (
            <>
              <h4>Release policy</h4>
              <p className="small">{data.policy ? policySummary(data.policy) : "none: releases are not gated by evaluations"}</p>
              <AnswersSetting projectId={data.projectId} onChanged={() => void load()} />
              <h4>Golden sets</h4>
              {data.datasets.length === 0 && <p className="muted small">No golden set in this project yet.</p>}
              <ul>
                {data.datasets.map((d) => {
                  const current = d.versions.find((v) => v.version === d.currentVersion);
                  const state = current ? reviewState(current) : null;
                  const on = selected?.kind === "dataset" && selected.stackId === d.stackId && selected.name === d.name;
                  return (
                    <li key={`${d.stackId}:${d.name}`}>
                      <button
                        className={`hitl-item ${on ? "on" : ""}`}
                        onClick={() => setSelected({ kind: "dataset", stackId: d.stackId, name: d.name })}
                      >
                        <strong>{d.name}</strong>
                        <span className="muted small">
                          {d.stackName} · {d.currentVersion ? `current v${d.currentVersion}` : "no active version"} · {d.versions.length}{" "}
                          version
                          {d.versions.length === 1 ? "" : "s"}
                        </span>
                        {state && <span className={`badge ${state.kind}`}>{state.label}</span>}
                      </button>
                    </li>
                  );
                })}
              </ul>
              <h4>Evaluations</h4>
              <ul>
                <li>
                  <button className={`hitl-item ${selected?.kind === "runs" ? "on" : ""}`} onClick={() => setSelected({ kind: "runs" })}>
                    <strong>All evaluation runs</strong>
                    <span className="muted small">{data.runs.length} in this project</span>
                  </button>
                </li>
              </ul>
            </>
          )}
        </aside>
        <main className="hitl-main">
          {data && (
            <section className="quality-releases">
              <h3>Releases</h3>
              <ul className="quality-list">
                {data.stacks
                  .filter((s) => s.release)
                  .map((s) => (
                    <li key={s.id}>
                      <button className="link" onClick={() => onOpenStack(s.id)}>
                        {s.name}
                      </button>{" "}
                      {s.release?.quality && (
                        <span className={`badge ${s.release.override ? "warning" : (GATE_BADGE[s.release.quality] ?? "muted")}`}>
                          {s.release.override ? "override" : s.release.quality}
                        </span>
                      )}
                      <div className="muted small">{releaseLine(s)}</div>
                    </li>
                  ))}
              </ul>
              {data.stacks.some((s) => !s.release) && (
                <p className="muted small">
                  Never released:{" "}
                  {data.stacks
                    .filter((s) => !s.release)
                    .map((s) => s.name)
                    .join(", ")}
                </p>
              )}
            </section>
          )}
          {data && dataset && (
            <DatasetView
              key={`${dataset.stackId}:${dataset.name}`}
              dataset={dataset}
              runs={runsOf(data.runs, dataset.stackId, dataset.name)}
              canManage={data.canManage}
              onChanged={() => void load()}
            />
          )}
          {data && selected?.kind === "runs" && <RunsTable runs={data.runs} />}
        </main>
      </div>
    </div>
  );
}

function DatasetView({
  dataset,
  runs,
  canManage,
  onChanged,
}: {
  dataset: QualityDataset;
  runs: QualityRun[];
  canManage: boolean;
  onChanged: () => void;
}) {
  const [open, setOpen] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const setStatus = async (v: QualityDatasetVersion, status: "active" | "inactive") => {
    const reason =
      status === "inactive" ? window.prompt(`Why set ${dataset.name} v${v.version} aside? (optional, kept in the audit log)`) : null;
    if (reason === null && status === "inactive") return; // cancelled
    try {
      await api.setDatasetStatus(dataset.stackId, v.id, status, reason || undefined);
      setError(null);
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <section>
      <h3>
        {dataset.name} <span className="muted small">· {dataset.stackName}</span>
      </h3>
      <p className="muted small">
        Every version is kept. New evaluations and release plans use the newest <strong>active</strong> version
        {dataset.currentVersion ? ` (now v${dataset.currentVersion})` : " (none is active)"}; an inactive one stays readable here.
        {canManage ? "" : " Only project admins change a version's status."}
      </p>
      {error && <p className="error small">{error}</p>}
      <table className="quality-table">
        <thead>
          <tr>
            <th>Version</th>
            <th>Status</th>
            <th>Cases</th>
            <th>Review</th>
            <th>Saved</th>
            <th>Evaluations</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {dataset.versions.map((v) => {
            const state = reviewState(v);
            const last = v.statusChanges[v.statusChanges.length - 1];
            return (
              <tr key={v.id} className={v.status === "inactive" ? "inactive" : undefined}>
                <td>
                  v{v.version}
                  {v.version === dataset.currentVersion && <span className="badge ok">current</span>}
                </td>
                <td>
                  {v.status ?? "active"}
                  {last && (
                    <div className="muted small">
                      {last.status} by {last.by}, {when(last.at)}
                      {last.reason ? `: ${last.reason}` : ""}
                    </div>
                  )}
                </td>
                <td>{v.cases}</td>
                <td>
                  <span className={`badge ${state.kind}`}>{state.label}</span>
                  {reviewersLine(v) && <div className="muted small">{reviewersLine(v)}</div>}
                </td>
                <td className="small">{v.savedBy ? `${v.savedBy.by}, ${when(v.savedBy.at)}` : when(v.createdAt)}</td>
                <td>{v.runs}</td>
                <td className="quality-actions">
                  <button className="link" onClick={() => setOpen(open === v.version ? null : v.version)}>
                    {open === v.version ? "Hide cases" : "View cases"}
                  </button>
                  {canManage &&
                    (v.status === "inactive" ? (
                      <button className="link" onClick={() => void setStatus(v, "active")}>
                        Make active
                      </button>
                    ) : (
                      <button className="link" onClick={() => void setStatus(v, "inactive")}>
                        Set aside
                      </button>
                    ))}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {open !== null && <CasesView stackId={dataset.stackId} version={dataset.versions.find((v) => v.version === open)!} />}
      <h3>Evaluations of {dataset.name}</h3>
      <RunsTable runs={runs} />
    </section>
  );
}

function CasesView({ stackId, version }: { stackId: string; version: QualityDatasetVersion }) {
  const [cases, setCases] = useState<EvalCase[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.evalDataset(stackId, version.id).then(
      (d) => setCases(d.items),
      (err) => setError(err instanceof Error ? err.message : String(err)),
    );
  }, [stackId, version.id]);
  if (error) return <p className="error small">{error}</p>;
  if (!cases) return <p className="muted small">Loading cases…</p>;
  return (
    <div className="quality-cases">
      <p className="muted small">
        v{version.version}: {cases.length} cases ·{" "}
        <a href={api.evalDatasetUrl(stackId, version.id, "jsonl")} download>
          JSONL
        </a>{" "}
        ·{" "}
        <a href={api.evalDatasetUrl(stackId, version.id, "xlsx")} download>
          Excel
        </a>
      </p>
      <ol>
        {cases.map((c) => (
          <li key={c.id}>
            <strong>{c.id}</strong> {caseReview(c) && <span className={`badge ${c.reviewed ? "ok" : "warning"}`}>{caseReview(c)}</span>}{" "}
            {(c.tags ?? []).map((t) => (
              <span key={t} className="badge muted">
                {t}
              </span>
            ))}
            {c.turns.map((t, i) => (
              <div key={i} className="quality-turn">
                <span className="muted small">turn {i + 1}</span> {t.user}
                {t.expect && <div className="muted small">expects: {Object.keys(t.expect).join(", ")}</div>}
              </div>
            ))}
          </li>
        ))}
      </ol>
    </div>
  );
}

/** ADR-0050: keep the answers of evaluation turns, for a few days, sealed and redacted. Off by default. */
function AnswersSetting({ projectId, onChanged }: { projectId: string; onChanged: () => void }) {
  const [s, setS] = useState<EvalAnswersSetting | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.evalAnswers(projectId).then(setS, (e: unknown) => setError(String(e)));
  }, [projectId]);
  if (!s) return error ? <p className="error small">{error}</p> : null;
  const keep = () => {
    const raw = window.prompt(
      `Keep the answers of evaluations started from now on for how many days (1–${s.maxDays})? Questions and answers are sealed, personal identifiers redacted; tool arguments are never kept.`,
      "30",
    );
    const days = raw ? Number(raw) : NaN;
    if (!Number.isInteger(days) || days < 1 || days > s.maxDays) return;
    api.keepEvalAnswers(projectId, days).then(
      (x) => {
        setS(x);
        onChanged();
      },
      (e: unknown) => setError(String(e)),
    );
  };
  const stop = () => {
    if (!window.confirm("Stop keeping evaluation answers and delete every answer kept for this project? This cannot be undone.")) return;
    api.stopEvalAnswers(projectId).then(
      (x) => {
        setS(x);
        onChanged();
      },
      (e: unknown) => setError(String(e)),
    );
  };
  return (
    <>
      <h4>Evaluation answers</h4>
      <p className="small">{answersLine(s.setting, s.sealing)}</p>
      {s.canEdit && s.sealing && (
        <p className="small">
          <button type="button" className="link" onClick={keep}>
            {s.setting ? "Change days" : "Keep answers…"}
          </button>
          {s.setting && (
            <>
              {" · "}
              <button type="button" className="link" onClick={stop}>
                Stop and delete
              </button>
            </>
          )}
        </p>
      )}
      {error && <p className="error small">{error}</p>}
    </>
  );
}

/** The kept answer of one case in one run, loaded on demand; each read is audited by the API. */
function CaseAnswer({
  run,
  caseId,
  target,
  feedback,
  onFeedback,
}: {
  run: QualityRun;
  caseId: string;
  target: string;
  feedback: RunFeedback | null;
  onFeedback: (f: RunFeedback) => void;
}) {
  const [a, setA] = useState<RunAnswers | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.runAnswers(run.stackId, run.id, caseId).then(setA, (e: unknown) => setError(String(e)));
  }, [run.stackId, run.id, caseId]);
  if (error) return <p className="error small">{error}</p>;
  if (!a) return <p className="muted small">Loading answer…</p>;
  const turns = a.items.filter((t) => t.target === target);
  if (!turns.length) return <p className="muted small">{a.reason ?? "Nothing kept for this case."}</p>;
  return (
    <div className="quality-answer">
      {turns.map((t) => (
        <div key={`${t.repetition}-${t.turn}`}>
          <div className="muted small">
            {turns.some((x) => x.repetition > 1) ? `run ${t.repetition}, ` : ""}turn {t.turn}
            {t.stopReason ? ` · ${t.stopReason}` : ""}
            {t.errorCode ? ` · failed (${t.errorCode})` : ""}
            {t.pendingTool ? ` · proposed ${t.pendingTool}` : ""}
            {t.tools?.length ? ` · tools ${t.tools.join(", ")}` : ""}
          </div>
          <p className="small">
            <strong>User:</strong> {t.question}
          </p>
          <p className="small quality-answer-text">
            <strong>Agent:</strong> {t.answer ?? "—"}
            {t.truncated ? " […]" : ""}
          </p>
          {t.citations && t.citations.length > 0 && (
            <div className="muted small">
              Sources: {t.citations.map((c) => `[${c.n}] ${c.filename}${c.page ? ` p.${c.page}` : ""}`).join(" · ")}
            </div>
          )}
          {redactionLine(t.redactions) && <div className="muted small">{redactionLine(t.redactions)}</div>}
          {t.answer && feedback && <Vote run={run} turn={t} feedback={feedback} onFeedback={onFeedback} />}
        </div>
      ))}
      <div className="muted small">Kept until {when(turns[0]!.expiresAt)}.</div>
    </div>
  );
}

/** ADR-0061: the person's thumbs up or down on one answer; clicking the current one withdraws it. */
function Vote({
  run,
  turn,
  feedback,
  onFeedback,
}: {
  run: QualityRun;
  turn: EvalAnswerTurn;
  feedback: RunFeedback;
  onFeedback: (f: RunFeedback) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const here = feedback.items.filter(
    (v) => v.target === turn.target && v.caseId === turn.caseId && v.repetition === turn.repetition && v.turn === turn.turn,
  );
  const mine = here.find((v) => v.mine);
  const others = here.filter((v) => !v.mine && v.vote);
  const send = (vote: "up" | "down" | null, reason: FeedbackReason | null = null) => {
    setBusy(true);
    const { target, caseId, repetition, turn: n } = turn;
    api
      .voteOnAnswer(run.stackId, run.id, { target, caseId, repetition, turn: n, vote, reason })
      .then(
        (f) => {
          setError(null);
          onFeedback(f);
        },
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
      {others.length > 0 && <span className="muted">{others.map(voteLine).join(" · ")}</span>}
      {error && <span className="error">{error}</span>}
    </div>
  );
}

function RunsTable({ runs }: { runs: QualityRun[] }) {
  const [open, setOpen] = useState<string | null>(null);
  if (!runs.length) return <p className="muted small">No evaluation yet.</p>;
  return (
    <table className="quality-table">
      <thead>
        <tr>
          <th>When (finished)</th>
          <th>Design</th>
          <th>Golden set</th>
          <th>Versions tested</th>
          <th>Gate</th>
          <th>Started by</th>
          <th>Release evidence</th>
        </tr>
      </thead>
      <tbody>
        {runs.map((r) => (
          <RunRow key={r.id} run={r} open={open === r.id} onToggle={() => setOpen(open === r.id ? null : r.id)} />
        ))}
      </tbody>
    </table>
  );
}

function RunRow({ run, open, onToggle }: { run: QualityRun; open: boolean; onToggle: () => void }) {
  const [full, setFull] = useState<EvalRun | null>(null);
  const [answer, setAnswer] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<RunFeedback | null>(null);
  const [feedbackError, setFeedbackError] = useState<string | null>(null);
  useEffect(() => {
    if (open && !full) api.evalRun(run.stackId, run.id).then(setFull, () => setFull(null));
  }, [open, full, run.stackId, run.id]);
  useEffect(() => {
    if (open)
      api.runFeedback(run.stackId, run.id).then(
        (f) => {
          setFeedback(f);
          setFeedbackError(null);
        },
        (e: unknown) => setFeedbackError(e instanceof Error ? e.message : String(e)),
      );
  }, [open, run.stackId, run.id]);
  return (
    <>
      <tr className="quality-run" onClick={onToggle}>
        <td className="small">{when(run.finishedAt ?? run.createdAt)}</td>
        <td>{run.stackName}</td>
        <td>
          {run.dataset.name} v{run.dataset.version}
          {run.tags.length > 0 && <div className="muted small">only tags {run.tags.join(", ")}</div>}
        </td>
        <td className="small">
          {run.perTarget.length
            ? run.perTarget.map((t) => (
                <div key={t.label}>
                  {t.revision ? `v${t.revision}` : t.label}: {passLine(t)}
                </div>
              ))
            : run.status}
        </td>
        <td>{run.gate ? <span className={`badge ${GATE_BADGE[run.gate]}`}>{run.gate}</span> : "—"}</td>
        <td className="small">{run.startedBy?.by ?? "—"}</td>
        <td className="small">{run.evidenceFor.length ? run.evidenceFor.join(", ") : "—"}</td>
      </tr>
      {open && (
        <tr>
          <td colSpan={7} className="quality-run-detail">
            {!full?.report && <p className="muted small">Loading cases…</p>}
            {full?.report && (
              <>
                {full.report.gate.checks.length > 0 && (
                  <ul className="reasons">
                    {full.report.gate.checks.map((c, i) => (
                      <li key={i} className={c.status === "pass" ? "ok-line" : undefined}>
                        {c.target}: {c.metric} {c.op} {c.value} → {c.status} (measured {c.measured ?? "—"}){c.reason ? `: ${c.reason}` : ""}
                      </li>
                    ))}
                  </ul>
                )}
                {run.answersKept === null ? (
                  <p className="quality-vote muted small">
                    <button type="button" disabled aria-label="Good answer">
                      👍
                    </button>
                    <button type="button" disabled aria-label="Bad answer">
                      👎
                    </button>
                    Voting needs the answers, and this run did not keep them (Evaluation answers, on the left).
                  </p>
                ) : (
                  <p className="muted small">
                    People's votes: {feedbackError ?? (feedback ? feedbackLine(feedback) : "loading…")}. They do not change the gate.
                  </p>
                )}
                {full.targets.map((t) => (
                  <div key={t.label}>
                    <strong className="small">
                      {t.stackName} v{t.revision} {t.model ? `· ${t.model}` : ""}
                    </strong>
                    <ul className="quality-caselist">
                      {caseRows(full.report!.results, t.label).map((c) => (
                        <li key={c.caseId} className={c.passed ? "ok-line" : "fail-line"}>
                          {c.passed ? "✓" : "✕"} <strong>{c.caseId}</strong>
                          {c.runs > 1 && (
                            <span className="muted small">
                              {" "}
                              {c.passedRuns}/{c.runs}
                            </span>
                          )}
                          {run.answersKept !== null && (
                            <button
                              type="button"
                              className="link small"
                              onClick={() => setAnswer(answer === `${t.label}/${c.caseId}` ? null : `${t.label}/${c.caseId}`)}
                            >
                              {answer === `${t.label}/${c.caseId}` ? "Hide answer" : "Show answer"}
                            </button>
                          )}
                          {c.failures.length > 0 && <div className="small">{c.failures.join("; ")}</div>}
                          {answer === `${t.label}/${c.caseId}` && (
                            <CaseAnswer run={run} caseId={c.caseId} target={t.label} feedback={feedback} onFeedback={setFeedback} />
                          )}
                        </li>
                      ))}
                    </ul>
                  </div>
                ))}
              </>
            )}
          </td>
        </tr>
      )}
    </>
  );
}
