// Runs view (ADR-0027): a dashboard of stored run numbers per UTC day and per version, and the run table.
// Nothing here is estimated in the browser, and no question, answer or tool data exists to show.
import { Fragment, useCallback, useEffect, useState } from "react";
import { api, type Dashboard, type DashboardFigures, type RunDetail, type RunFilters, type RunRow } from "../api/client";
import { callerLine } from "./appKeysFormat";
import { BudgetPanel } from "./BudgetPanel";
import { costSumText, rateText, usdText } from "./evalFormat";
import { runVoteText } from "./qualityFormat";
import { DAILY_METRICS, type Metric, niceMax, shortDay, traceLink } from "./runsFormat";

const W = 300;
const H = 120;
const PAD = { l: 46, r: 8, t: 10, b: 20 };

function DailyChart({ metric, daily }: { metric: Metric; daily: Dashboard["daily"] }) {
  const [hover, setHover] = useState<number | null>(null);
  const values = daily.map((d) => metric.value(d));
  const max = niceMax(Math.max(0, ...values.map((v) => v ?? 0)));
  const iw = W - PAD.l - PAD.r;
  const ih = H - PAD.t - PAD.b;
  const step = iw / Math.max(1, daily.length);
  const x = (i: number) => PAD.l + step * i + step / 2;
  const y = (v: number) => PAD.t + ih - (v / max) * ih;
  const barW = Math.max(2, Math.min(18, step - 2));
  // Line: segments only between measured days; an unmeasured day is a gap.
  const segments: string[] = [];
  let current = "";
  values.forEach((v, i) => {
    if (v === null) {
      if (current) segments.push(current);
      current = "";
    } else current += `${current ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
  });
  if (current) segments.push(current);
  const hv = hover === null ? undefined : values[hover];
  const hd = hover === null ? undefined : daily[hover];
  return (
    <figure className="chart">
      <figcaption>{metric.title}</figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${metric.title} per UTC day`} onMouseLeave={() => setHover(null)}>
        {[0, 0.5, 1].map((f) => (
          <g key={f}>
            <line className="grid" x1={PAD.l} x2={W - PAD.r} y1={y(max * f)} y2={y(max * f)} />
            <text className="tick" x={PAD.l - 4} y={y(max * f) + 3} textAnchor="end">
              {metric.format(max * f)}
            </text>
          </g>
        ))}
        {metric.kind === "bar"
          ? values.map((v, i) =>
              v === null || v === 0 ? null : (
                <path
                  key={i}
                  className={`mark${hover === i ? " on" : ""}${metric.partial?.(daily[i]!) ? " partial" : ""}`}
                  d={barPath(x(i) - barW / 2, y(v), barW, PAD.t + ih - y(v))}
                />
              ),
            )
          : segments.map((d, i) => <path key={i} className="line" d={d} />)}
        {metric.kind === "line" &&
          values.map((v, i) => (v === null ? null : <circle key={i} className="dot" cx={x(i)} cy={y(v)} r={hover === i ? 4 : 2.5} />))}
        {hover !== null && <line className="crosshair" x1={x(hover)} x2={x(hover)} y1={PAD.t} y2={PAD.t + ih} />}
        {daily.map((d, i) =>
          i === 0 || i === daily.length - 1 || (daily.length <= 8 && i % 2 === 0) ? (
            <text key={d.day} className="tick" x={x(i)} y={H - 6} textAnchor="middle">
              {shortDay(d.day)}
            </text>
          ) : null,
        )}
        {daily.map((d, i) => (
          // Hit targets: the whole day column, larger than the mark.
          <rect key={d.day} className="hit" x={PAD.l + step * i} y={PAD.t} width={step} height={ih} onMouseEnter={() => setHover(i)} />
        ))}
      </svg>
      <div className="chart-tip muted small" aria-live="polite">
        {hd === undefined
          ? " "
          : `${hd.day}: ${hv === null || hv === undefined ? "not measured" : metric.format(hv)}` +
            (metric.key === "cost" && hd.cost.withoutEstimate
              ? ` (partial: ${hd.cost.withoutEstimate} of ${hd.runs} runs have no estimate)`
              : "")}
      </div>
    </figure>
  );
}

/** A bar with 4px rounded top corners anchored on the baseline. */
function barPath(x: number, y: number, w: number, h: number): string {
  const r = Math.min(4, w / 2, h);
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}

function judgedText(f: DashboardFigures): string {
  const parts = Object.entries(f.judged).map(([m, j]) => `${m.replace("_", " ")} ${j.mean.toFixed(2)} (${j.scored})`);
  return parts.length ? parts.join(" · ") : "—";
}

function Tile({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="tile">
      <div className="muted small">{label}</div>
      <div className="tile-value">{value}</div>
      {note && <div className="muted small">{note}</div>}
    </div>
  );
}

export function RunsView({ stackId }: { stackId: string }) {
  const [days, setDays] = useState(7);
  const [source, setSource] = useState<"request" | "eval">("request");
  const [status, setStatus] = useState<"" | "succeeded" | "failed">("");
  const [revision, setRevision] = useState("");
  const [dash, setDash] = useState<Dashboard | null>(null);
  const [rows, setRows] = useState<RunRow[]>([]);
  const [next, setNext] = useState<string | null>(null);
  const [traceUi, setTraceUi] = useState<string | null>(null);
  const [open, setOpen] = useState<RunDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const filters = useCallback(
    (before?: string): RunFilters => ({
      source,
      status: status || undefined,
      revision: revision ? Number(revision) : undefined,
      before,
      limit: 50,
    }),
    [source, status, revision],
  );

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [d, r] = await Promise.all([api.dashboard(stackId, days, source), api.runs(stackId, filters())]);
      setDash(d);
      setRows(r.items);
      setNext(r.nextBefore);
      setTraceUi(r.traceUiUrl);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, [stackId, days, source, filters]);

  useEffect(() => {
    const timer = setTimeout(() => void load(), 0);
    return () => clearTimeout(timer);
  }, [load]);

  async function more() {
    if (!next) return;
    const r = await api.runs(stackId, filters(next));
    setRows((old) => [...old, ...r.items]);
    setNext(r.nextBefore);
  }

  async function show(id: string) {
    try {
      setOpen(await api.getRun(stackId, id));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  const t = dash?.totals;
  return (
    <div className="runs-view">
      <BudgetPanel stackId={stackId} />
      <div className="runs-filters">
        <label>
          Window{" "}
          <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
            {[1, 7, 14, 30, 90].map((d) => (
              <option key={d} value={d}>
                {d === 1 ? "today (UTC)" : `last ${d} days`}
              </option>
            ))}
          </select>
        </label>
        <label>
          Runs{" "}
          <select value={source} onChange={(e) => setSource(e.target.value as "request" | "eval")}>
            <option value="request">real requests</option>
            <option value="eval">evaluation turns</option>
          </select>
        </label>
        <button onClick={() => void load()} disabled={loading}>
          {loading ? "Loading…" : "Refresh"}
        </button>
        <span className="muted small">{dash?.population}. Days are UTC; nothing is stored about questions or answers.</span>
      </div>
      {error && <div className="banner bad">{error}</div>}
      {dash && t && t.runs === 0 && (
        <div className="empty">
          No {source === "request" ? "requests" : "evaluation turns"} in this window. Run a saved version from the Run panel
          {source === "eval" ? " or start an evaluation" : ""}; the numbers appear here as they are stored.
        </div>
      )}
      {dash && t && t.runs > 0 && (
        <>
          <div className="tiles">
            <Tile label="Runs" value={String(t.runs)} note={`${t.failed} failed`} />
            <Tile
              label="Error rate"
              value={rateText(t.errorRate)}
              note={Object.keys(t.errorsByCode).length ? JSON.stringify(t.errorsByCode) : undefined}
            />
            <Tile
              label="Latency p50 / p95"
              value={t.latencyMs.p50 === null ? "—" : `${Math.round(t.latencyMs.p50)} / ${Math.round(t.latencyMs.p95 ?? 0)} ms`}
            />
            <Tile
              label="Estimated cost"
              value={t.cost.usd !== null ? usdText(t.cost.usd) : `≈ ${usdText(t.cost.partialUsd)}`}
              note={
                t.cost.usd !== null
                  ? `${t.cost.meanUsd !== null ? usdText(t.cost.meanUsd) : "—"} per run`
                  : `partial: ${t.cost.withEstimate} of ${t.runs} runs have an estimate`
              }
            />
            <Tile label="Judged" value={`${t.coverage.evaluated} / ${t.runs} runs`} note={judgedText(t)} />
          </div>
          <div className="charts">
            {DAILY_METRICS.map((m) => (
              <DailyChart key={m.key} metric={m} daily={dash.daily} />
            ))}
          </div>
          <details>
            <summary className="muted small">Numbers per day (table)</summary>
            <table className="grid-table">
              <thead>
                <tr>
                  <th>Day (UTC)</th>
                  <th>Runs</th>
                  <th>Failed</th>
                  <th>p50 / p95</th>
                  <th>Tokens in / out</th>
                  <th>Cost</th>
                  <th>Judged</th>
                </tr>
              </thead>
              <tbody>
                {dash.daily.map((d) => (
                  <tr key={d.day}>
                    <td>{d.day}</td>
                    <td>{d.runs}</td>
                    <td>{d.failed}</td>
                    <td>{d.latencyMs.p50 === null ? "—" : `${d.latencyMs.p50} / ${d.latencyMs.p95} ms`}</td>
                    <td>
                      {d.tokens.input} / {d.tokens.output}
                    </td>
                    <td>{d.runs ? costSumText(d.cost) : "—"}</td>
                    <td>{judgedText(d)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
          <h3>By version and model</h3>
          <div className="table-scroll">
            <table className="grid-table">
              <thead>
                <tr>
                  <th>Version</th>
                  <th>Model</th>
                  <th>Runs</th>
                  <th>Error rate</th>
                  <th>p50 / p95</th>
                  <th>Cost per run</th>
                  <th>Judged (mean, scored runs)</th>
                </tr>
              </thead>
              <tbody>
                {dash.byVersion.map((v) => (
                  <tr key={`${v.revision}-${v.model}`}>
                    <td>v{v.revision}</td>
                    <td>{v.model}</td>
                    <td>{v.runs}</td>
                    <td>
                      {rateText(v.errorRate)}
                      {Object.keys(v.errorsByCode).length ? ` ${JSON.stringify(v.errorsByCode)}` : ""}
                    </td>
                    <td>{v.latencyMs.p50 === null ? "—" : `${v.latencyMs.p50} / ${v.latencyMs.p95} ms`}</td>
                    <td>{v.cost.meanUsd !== null ? usdText(v.cost.meanUsd) : costSumText(v.cost)}</td>
                    <td>{judgedText(v)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      <h3>Runs</h3>
      <div className="runs-filters">
        <label>
          Status{" "}
          <select value={status} onChange={(e) => setStatus(e.target.value as "" | "succeeded" | "failed")}>
            <option value="">any</option>
            <option value="succeeded">succeeded</option>
            <option value="failed">failed</option>
          </select>
        </label>
        <label>
          Version{" "}
          <input
            type="number"
            min={1}
            value={revision}
            placeholder="any"
            onChange={(e) => setRevision(e.target.value)}
            style={{ width: "5em" }}
          />
        </label>
      </div>
      <div className="table-scroll">
        <table className="grid-table runs-table">
          <thead>
            <tr>
              <th>When (UTC)</th>
              <th>Version</th>
              <th>Model</th>
              <th>Caller</th>
              <th>Status</th>
              <th>Latency</th>
              <th>Tokens</th>
              <th>Cost</th>
              <th>Citations</th>
              <th>Scores</th>
              <th>Vote</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <Fragment key={r.id}>
                <tr
                  className={open?.id === r.id ? "on" : ""}
                  onClick={() => (open?.id === r.id ? setOpen(null) : void show(r.id))}
                  tabIndex={0}
                  onKeyDown={(e) => e.key === "Enter" && void show(r.id)}
                >
                  <td>{r.createdAt.replace("T", " ").slice(0, 19)}</td>
                  <td>v{r.revision}</td>
                  <td>{r.model ?? "—"}</td>
                  <td
                    className={r.impersonatedBy ? "warning-text" : ""}
                    title={r.impersonatedBy ? "Ask as: recorded in the audit log" : undefined}
                  >
                    {callerLine(r)}
                  </td>
                  <td className={r.status === "succeeded" ? "" : "bad-text"}>
                    {r.status === "succeeded" ? "✓ succeeded" : `✕ ${r.errorCode ?? r.status}`}
                    {r.noEvidence ? " · no evidence" : ""}
                  </td>
                  <td>{Math.round(r.latencyMs)} ms</td>
                  <td>{r.inputTokens === null ? "—" : `${r.inputTokens} / ${r.outputTokens}`}</td>
                  <td title={r.costNote ?? undefined}>{r.costUsd === null ? "—" : usdText(r.costUsd)}</td>
                  <td>{r.citations}</td>
                  <td>
                    {r.scores.length
                      ? r.scores
                          .map(
                            (s) =>
                              `${s.metric.replace("_", " ")} ${s.score !== null ? s.score.toFixed(2) : `${s.status}${s.reason ? `: ${s.reason}` : ""}`}`,
                          )
                          .join(" · ")
                      : "—"}
                  </td>
                  <td>{r.vote ? runVoteText(r.vote) : "—"}</td>
                </tr>
                {open?.id === r.id && (
                  <tr className="detail-row">
                    <td colSpan={11}>
                      <div className="run-detail">
                        <div className="row">
                          <strong>Run {open.id.slice(0, 8)}</strong>
                          <span className="muted small">
                            trace{" "}
                            {traceLink(traceUi, open.traceId) ? (
                              <a href={traceLink(traceUi, open.traceId) ?? undefined} target="_blank" rel="noreferrer">
                                {open.traceId}
                              </a>
                            ) : (
                              <code>{open.traceId}</code>
                            )}
                          </span>
                          <button className="link" onClick={() => setOpen(null)}>
                            Close
                          </button>
                        </div>
                        <ol className="run-steps small">
                          {open.spans.map((s, i) => (
                            <li key={i}>
                              <code>{s.name}</code> {s.node ? <span className="muted">{s.node}</span> : null} · {Math.round(s.duration_ms)}{" "}
                              ms · <span className={s.status === "ok" ? "" : "bad-text"}>{s.status}</span>
                            </li>
                          ))}
                        </ol>
                        {open.votes.length > 0 && (
                          <div className="muted small">
                            Votes: {open.votes.map((v) => `${runVoteText(v)} (${v.at?.replace("T", " ").slice(0, 19)} UTC)`).join(" → ")}
                          </div>
                        )}
                      </div>
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
      {!rows.length && <div className="muted small">No runs match these filters.</div>}
      {next && <button onClick={() => void more()}>Load older runs</button>}
    </div>
  );
}
