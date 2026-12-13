// Monthly cost budgets (ADR-0045) in the Runs view: the design's own budget, its project's and its tenant's, each
// with this month's estimated spend, the forecast, the alerts and what drives the spend. The API decides everything;
// this panel only shows it and sends what a person sets.
import { useCallback, useEffect, useState } from "react";
import { api, type Budget, type BudgetDrivers, type BudgetScopeRow, type DriverRow } from "../api/client";
import { usdText } from "./evalFormat";
import {
  alertText,
  budgetStatus,
  evidenceText,
  meter,
  parseThresholds,
  pct,
  RULE_TITLE,
  SCOPE_LABEL,
  thresholdsText,
} from "./budgetFormat";

const ZONES = Array.from(new Set(["UTC", "America/Sao_Paulo", Intl.DateTimeFormat().resolvedOptions().timeZone]));

function Meter({ b }: { b: Budget }) {
  const m = meter(b);
  const status = budgetStatus(b);
  return (
    <div className="budget-meter" role="img" aria-label={`${pct(b.usedFraction)} of the monthly limit spent`}>
      <div className={`budget-fill ${status.tone}`} style={{ width: `${m.spent}%` }} />
      {m.forecast !== null && (
        <div className="budget-forecast" style={{ left: `calc(${m.forecast}% - 1px)` }} title="Forecast at month end" />
      )}
    </div>
  );
}

function Form({ row, onSaved, onCancel }: { row: BudgetScopeRow; onSaved: () => void; onCancel: () => void }) {
  const b = row.budget;
  const [usd, setUsd] = useState(b ? String(b.monthlyUsd) : "");
  const [onReach, setOnReach] = useState<"block" | "alert">(b?.onReach ?? "block");
  const [thresholds, setThresholds] = useState(thresholdsText(b?.thresholds ?? [0.5, 0.8, 1]));
  const [zone, setZone] = useState(b?.timezone ?? "UTC");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  async function save() {
    const parsed = parseThresholds(thresholds);
    const limit = Number(usd);
    if (typeof parsed === "string") return setError(parsed);
    if (!usd.trim() || !Number.isFinite(limit) || limit < 0) return setError("The limit is an amount in USD, 0 or more.");
    setSaving(true);
    setError(null);
    try {
      await api.setBudget({ scope: row.scope, scopeId: row.scopeId, monthlyUsd: limit, onReach, thresholds: parsed, timezone: zone });
      onSaved();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="budget-form">
      <label>
        Limit per month (USD){" "}
        <input
          name="monthlyUsd"
          type="number"
          min={0}
          step="0.01"
          value={usd}
          onChange={(e) => setUsd(e.target.value)}
          style={{ width: "8em" }}
        />
      </label>
      <label>
        When reached{" "}
        <select name="onReach" value={onReach} onChange={(e) => setOnReach(e.target.value as "block" | "alert")}>
          <option value="block">block new runs</option>
          <option value="alert">alert only</option>
        </select>
      </label>
      <label>
        Alert at (% of the limit){" "}
        <input name="thresholds" value={thresholds} onChange={(e) => setThresholds(e.target.value)} style={{ width: "9em" }} />
      </label>
      <label>
        Month in time zone{" "}
        <select name="timezone" value={zone} onChange={(e) => setZone(e.target.value)}>
          {ZONES.map((z) => (
            <option key={z} value={z}>
              {z}
            </option>
          ))}
        </select>
      </label>
      <button className="primary" onClick={() => void save()} disabled={saving}>
        {saving ? "Saving…" : "Save budget"}
      </button>
      <button onClick={onCancel}>Cancel</button>
      {error && <div className="banner bad">{error}</div>}
      <div className="muted small">
        Spend counts every run of this {row.scope === "stack" ? "design" : row.scope} (requests and evaluations) and judge calls, at the
        dated price table. A budget fits inside its parent&apos;s. Blocking refuses runs whose model has no price.
      </div>
    </div>
  );
}

function Breakdown({ title, rows, label }: { title: string; rows: DriverRow[]; label: (r: DriverRow) => string }) {
  if (!rows.length) return null;
  return (
    <table className="grid-table budget-breakdown">
      <thead>
        <tr>
          <th>{title}</th>
          <th>Runs</th>
          <th>Cost</th>
          <th>Share</th>
        </tr>
      </thead>
      <tbody>
        {rows.slice(0, 8).map((r, i) => (
          <tr key={i}>
            <td>{label(r)}</td>
            <td>{r.runs}</td>
            <td>{usdText(r.usd)}</td>
            <td>
              <span className="share-bar" style={{ width: `${Math.max(2, r.share * 60)}px` }} /> {pct(r.share)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Drivers({ d }: { d: BudgetDrivers }) {
  return (
    <div className="budget-drivers">
      <h4>What drives the spend this month · {usdText(d.totalUsd)}</h4>
      {d.opportunities.length ? (
        <ul className="opportunities">
          {d.opportunities.map((o, i) => (
            <li key={i} className={`opportunity ${o.severity}`}>
              <strong>
                {o.severity === "high" ? "⛔" : o.severity === "medium" ? "⚠" : "ℹ"} {RULE_TITLE[o.rule] ?? o.rule}
              </strong>{" "}
              <span className="muted small">({o.severity})</span>
              <div>{o.suggestion}</div>
              <div className="muted small">{evidenceText(o)}</div>
            </li>
          ))}
        </ul>
      ) : (
        <div className="muted small">No opportunity found by the rules this month.</div>
      )}
      <div className="breakdowns">
        <Breakdown
          title="Source"
          rows={d.bySource}
          label={(r) => (r.source === "request" ? "real requests" : r.source === "eval" ? "evaluation turns" : "judge calls")}
        />
        <Breakdown title="Model" rows={d.byModel} label={(r) => r.model ?? "—"} />
        <Breakdown title="Version" rows={d.byVersion} label={(r) => `${r.name ?? r.stackId?.slice(0, 8)} v${r.revision}`} />
        {d.byDesign.length > 1 && <Breakdown title="Design" rows={d.byDesign} label={(r) => r.name ?? r.stackId ?? "—"} />}
      </div>
      <div className="muted small">
        Suggestions only: nothing is changed. Switch models after an evaluation shows the cheaper one is as good.
      </div>
    </div>
  );
}

function ScopeRow({ row, reload }: { row: BudgetScopeRow; reload: () => void }) {
  const [editing, setEditing] = useState(false);
  const [drivers, setDrivers] = useState<BudgetDrivers | null>(null);
  const [error, setError] = useState<string | null>(null);
  const b = row.budget;

  async function toggleDrivers() {
    if (!b) return;
    if (drivers) return setDrivers(null);
    try {
      setDrivers(await api.budgetDrivers(b.id));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function remove() {
    if (!b || !window.confirm(`Remove the monthly budget of ${SCOPE_LABEL[row.scope].toLowerCase()}? Runs are kept.`)) return;
    try {
      await api.deleteBudget(b.id);
      reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  const status = b ? budgetStatus(b) : null;
  return (
    <div className={`budget-row ${status?.tone ?? ""}`} data-scope={row.scope}>
      <div className="row">
        <strong>{SCOPE_LABEL[row.scope]}</strong>
        <span className="muted small">{row.name}</span>
        {b && (
          <span className={`chip ${b.onReach === "block" ? "bad" : ""}`}>{b.onReach === "block" ? "blocks at limit" : "alert only"}</span>
        )}
        <span className="spacer" />
        {!row.readable && <span className="muted small">Only tenant admins see this budget.</span>}
        {row.readable &&
          !b &&
          !editing &&
          (row.canEdit ? <button onClick={() => setEditing(true)}>Set a budget</button> : <span className="muted small">No budget</span>)}
        {b && !editing && (
          <>
            <button onClick={() => void toggleDrivers()}>{drivers ? "Hide drivers" : "What drives the spend"}</button>
            {row.canEdit && <button onClick={() => setEditing(true)}>Edit</button>}
            {row.canEdit && (
              <button className="link" onClick={() => void remove()}>
                Remove
              </button>
            )}
          </>
        )}
      </div>
      {b && (
        <>
          <div className="budget-figures">
            <span className="tile-value">{usdText(b.spentUsd)}</span>
            <span className="muted">
              of {usdText(b.monthlyUsd)} in {b.period} ({pct(b.usedFraction)}) · estimated
              {b.withoutEstimate ? ` · ${b.withoutEstimate} without an estimate` : ""}
            </span>
          </div>
          <Meter b={b} />
          {status && (
            <div className={`budget-status ${status.tone}`}>
              {status.icon} {status.text}
            </div>
          )}
          {b.alerts.length > 0 && (
            <ul className="budget-alerts small">
              {b.alerts.map((a, i) => (
                <li key={i}>{alertText(a)}</li>
              ))}
            </ul>
          )}
        </>
      )}
      {editing && (
        <Form
          row={row}
          onSaved={() => {
            setEditing(false);
            reload();
          }}
          onCancel={() => setEditing(false)}
        />
      )}
      {error && <div className="banner bad">{error}</div>}
      {drivers && <Drivers d={drivers} />}
    </div>
  );
}

export function BudgetPanel({ stackId }: { stackId: string }) {
  const [rows, setRows] = useState<BudgetScopeRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setRows((await api.budgetsForDesign(stackId)).scopes);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [stackId]);

  useEffect(() => {
    const timer = setTimeout(() => void load(), 0);
    return () => clearTimeout(timer);
  }, [load]);

  return (
    <section className="budget-panel">
      <h3>Monthly budget</h3>
      {error && <div className="banner bad">{error}</div>}
      {rows?.map((r) => (
        <ScopeRow key={r.scope} row={r} reload={() => void load()} />
      ))}
    </section>
  );
}
