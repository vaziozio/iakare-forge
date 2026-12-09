import { useCallback, useEffect, useState } from "react";
import { api, ApiError, type DeployOperation, type DeployPlan, type Release } from "../api/client";

/** Plan → approve the exact hash → apply → verify a local release (ADR-0028). Nothing external is created or deleted:
 * the only change is which saved version answers requests that name no version. */
interface Props {
  stackId: string;
  latestRevision: number | null;
  onChange?: () => void;
}

const ICON: Record<string, string> = { ok: "✓", warning: "!", failed: "✕", skipped: "–" };

function message(err: unknown): string {
  if (err instanceof ApiError) {
    const reasons = (err.problem as { reasons?: string[] }).reasons;
    return reasons?.length ? `${err.message} (${reasons.join("; ")})` : err.message;
  }
  return err instanceof Error ? err.message : String(err);
}

export function DeployPanel({ stackId, latestRevision, onChange }: Props) {
  const [release, setRelease] = useState<Release | null>(null);
  const [plan, setPlan] = useState<DeployPlan | null>(null);
  const [operation, setOperation] = useState<DeployOperation | null>(null);
  const [confirmHash, setConfirmHash] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setRelease((await api.release(stackId)).release);
    } catch (err) {
      setError(message(err));
    }
  }, [stackId]);

  useEffect(() => {
    const t = setTimeout(() => void load(), 0);
    return () => clearTimeout(t);
  }, [load]);

  async function step(fn: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (err) {
      setError(message(err));
      if (plan) {
        try {
          setPlan(await api.getPlan(stackId, plan.id));
        } catch {
          /* the error above is what matters */
        }
      }
    } finally {
      setBusy(false);
    }
  }

  const makePlan = () =>
    step(async () => {
      setOperation(null);
      setConfirmHash("");
      setPlan(await api.createPlan(stackId, latestRevision ?? undefined));
    });

  const approveAndApply = () =>
    step(async () => {
      if (!plan) return;
      const approved = await api.approvePlan(stackId, plan.id, confirmHash.trim());
      setPlan(approved);
      const op = await api.applyPlan(stackId, plan.id);
      setOperation(op);
      setPlan(await api.getPlan(stackId, plan.id));
      await load();
      onChange?.();
    });

  const verify = () =>
    step(async () => {
      if (!release) return;
      setOperation(await api.verifyOperation(stackId, release.operationId));
      await load();
    });

  const shortHash = plan ? plan.hash.slice(0, 19) : "";
  const blockers = plan?.plan.blockers ?? [];

  return (
    <div className="deploy">
      <h4>Release</h4>
      <p className="muted small">
        {release ? (
          <>
            Requests that name no version are served by <strong>v{release.revision}</strong>{" "}
            <span className={`badge ${release.status === "applied" ? "ok" : "warning"}`}>{release.status}</span>. This panel tests the
            latest saved version.
          </>
        ) : (
          "No release yet: requests that name no version get the latest saved version."
        )}
      </p>
      <div className="deploy-actions">
        <button disabled={busy || latestRevision === null || release?.revision === latestRevision} onClick={() => void makePlan()}>
          Plan release of v{latestRevision ?? "?"}
        </button>
        {release && (
          <button disabled={busy} onClick={() => void verify()}>
            Verify v{release.revision}
          </button>
        )}
      </div>
      {error && <p className="error small">{error}</p>}

      {plan && (
        <div className="deploy-plan">
          <p className="small">
            Plan for v{plan.revision} · <span className={`badge plan-${plan.status}`}>{plan.status}</span>
            {plan.reason && <span className="muted"> · {plan.reason}</span>}
          </p>
          <ol className="deploy-steps">
            {plan.plan.operations.map((op) => (
              <li key={op.step}>
                <strong>{op.type.replace("_", " ")}</strong> {op.node ?? op.target}
                {op.type === "configure_local" && <div className="muted small">{op.changes}</div>}
                {op.type === "verify" && <div className="muted small">smoke test {op.smoke}</div>}
                {(op.preconditions ?? []).map((p) => (
                  <div key={p.ref} className={`small ${p.met ? "muted" : "error"}`}>
                    {p.met ? "✓" : "✕"} credential {p.ref} {p.met ? "set" : "not set"}
                  </div>
                ))}
              </li>
            ))}
          </ol>
          <dl className="deploy-impact small">
            <dt>Data sent to</dt>
            <dd>{plan.plan.impact.dataSentTo.join(", ") || "nobody"}</dd>
            <dt>Write tools</dt>
            <dd>{plan.plan.impact.writeToolsWithConfirmation.join(", ") || "none"} (each needs the user's confirmation)</dd>
            <dt>Limits</dt>
            <dd>
              {Object.entries(plan.plan.impact.limits)
                .map(([k, v]) => `${k} ${v}`)
                .join(" · ") || "none set"}
            </dd>
            <dt>Cost</dt>
            <dd>{plan.plan.impact.cost}</dd>
            <dt>Deletes</dt>
            <dd>{plan.plan.impact.deletes}</dd>
          </dl>
          {blockers.length > 0 && (
            <ul className="error small">
              {blockers.map((b) => (
                <li key={b}>{b}</li>
              ))}
            </ul>
          )}
          {plan.status === "planned" && blockers.length === 0 && (
            <div className="deploy-approve">
              <label className="small">
                To approve, type the plan hash shown here: <code>{shortHash}…</code> (the full hash:{" "}
                <code className="hash">{plan.hash}</code>)
                <input
                  value={confirmHash}
                  onChange={(e) => setConfirmHash(e.target.value)}
                  placeholder="sha256:…"
                  spellCheck={false}
                  aria-label="Plan hash to approve"
                />
              </label>
              <button className="primary" disabled={busy || confirmHash.trim() !== plan.hash} onClick={() => void approveAndApply()}>
                Approve and apply
              </button>
            </div>
          )}
        </div>
      )}

      {operation && (
        <div className="deploy-operation">
          <p className="small">
            Operation · <span className={`badge op-${operation.status}`}>{operation.status}</span> (v{operation.beforeRevision ?? "–"} → v
            {operation.afterRevision})
          </p>
          <ol className="deploy-steps">
            {operation.steps.map((s, i) => (
              <li key={`${s.step}-${i}`}>
                {ICON[s.status] ?? "·"} <strong>{s.type.replace("_", " ")}</strong> {s.node ?? ""}{" "}
                {s.detail && <span className="muted small">{s.detail}</span>}
                {s.checks && (
                  <ul className="small">
                    {s.checks.map((c) => (
                      <li key={c.node}>
                        {ICON[c.status] ?? "·"} {c.node}: <span className="muted">{c.detail}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </li>
            ))}
          </ol>
          <p className="muted small">{operation.note}</p>
        </div>
      )}
    </div>
  );
}
