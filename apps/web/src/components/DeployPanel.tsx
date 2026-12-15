import { useCallback, useEffect, useState } from "react";
import { api, ApiError, type DeployOperation, type DeployPlan, type Release, type ReleasePolicy } from "../api/client";
import { AppKeys } from "./AppKeys";
import { checkLine, policySummary, policyText, qualityBadge, qualityHeadline } from "./deployFormat";
import { parsePolicies } from "./evalFormat";

/** Plan → approve the exact hash → apply → verify a local release (ADR-0028). Nothing external is created or deleted:
 * the only change is which saved version answers requests that name no version. With a project release policy
 * (ADR-0046), the plan also carries the version's evaluation, and a version without passing evidence is blocked. */
interface Props {
  stackId: string;
  projectId: string | null;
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

export function DeployPanel({ stackId, projectId, latestRevision, onChange }: Props) {
  const [release, setRelease] = useState<Release | null>(null);
  const [policy, setPolicy] = useState<ReleasePolicy | null>(null);
  const [canEditPolicy, setCanEditPolicy] = useState(false);
  const [policyDraft, setPolicyDraft] = useState("");
  const [maxAge, setMaxAge] = useState("14");
  const [datasetDraft, setDatasetDraft] = useState("");
  const [modeDraft, setModeDraft] = useState<"block" | "warn">("block");
  const [reviewedDraft, setReviewedDraft] = useState(true);
  const [overrideReason, setOverrideReason] = useState("");
  const [plan, setPlan] = useState<DeployPlan | null>(null);
  const [operation, setOperation] = useState<DeployOperation | null>(null);
  const [confirmHash, setConfirmHash] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setRelease((await api.release(stackId)).release);
      if (projectId) {
        const p = await api.releasePolicy(projectId);
        setPolicy(p.policy);
        setCanEditPolicy(p.canEdit);
        setPolicyDraft(p.policy ? policyText(p.policy.checks) : "passRate>=0.97@20\nwritesWithoutConfirmation==0");
        setMaxAge(String(p.policy?.maxEvidenceAgeDays ?? 14));
        setDatasetDraft(p.policy?.datasets?.[stackId] ?? "");
        setModeDraft(p.policy?.mode ?? "block");
        setReviewedDraft(p.policy?.requireReviewedDataset ?? true);
      }
    } catch (err) {
      setError(message(err));
    }
  }, [stackId, projectId]);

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

  const makePlan = (override?: string) =>
    step(async () => {
      setOperation(null);
      setConfirmHash("");
      setPlan(await api.createPlan(stackId, latestRevision ?? undefined, override ? { reason: override } : undefined));
      setOverrideReason("");
    });

  const parsedPolicy = parsePolicies(policyDraft);
  const savePolicy = () =>
    step(async () => {
      if (!projectId || !parsedPolicy.ok) return;
      const datasets = { ...(policy?.datasets ?? {}) };
      if (datasetDraft.trim()) datasets[stackId] = datasetDraft.trim();
      else delete datasets[stackId];
      const saved = await api.setReleasePolicy(projectId, {
        checks: parsedPolicy.value,
        maxEvidenceAgeDays: Number(maxAge),
        datasets,
        mode: modeDraft,
        requireReviewedDataset: reviewedDraft,
      });
      setPolicy(saved.policy);
      setPlan(null);
    });
  const removePolicy = () =>
    step(async () => {
      if (!projectId) return;
      await api.clearReleasePolicy(projectId);
      setPolicy(null);
      setPlan(null);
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
  const quality = plan?.plan.quality;
  // Only a quality blocker may be waived, and only by a project admin (ADR-0046).
  const onlyQuality = blockers.length > 0 && blockers.every((b) => b.startsWith("quality ("));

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

      {projectId && (
        <details className="release-policy small">
          <summary>
            Release policy of the project:{" "}
            {policy ? (
              <span className={`badge ${policy.mode === "warn" ? "warning" : "ok"}`}>{policySummary(policy)}</span>
            ) : (
              <span className="badge warning">none — evaluations are not checked</span>
            )}
          </summary>
          <p className="muted">
            The plan looks for a finished evaluation of every case of the latest version of a golden set
            {policy?.datasets?.[stackId] ? ` (${policy.datasets[stackId]})` : ""}
            {policy?.requireReviewedDataset === false ? " (unreviewed AI cases allowed)" : " that people reviewed in full"}, gated with
            these checks. {policy?.mode === "warn" ? "It only warns: the approver decides." : "Without it, the release is blocked."} Project
            admins set it.
          </p>
          {canEditPolicy ? (
            <>
              <label htmlFor="release-checks">Checks (one per line, metric&lt;op&gt;value[@minCases])</label>
              <textarea
                id="release-checks"
                rows={3}
                value={policyDraft}
                onChange={(e) => setPolicyDraft(e.target.value)}
                spellCheck={false}
              />
              {!parsedPolicy.ok && <p className="error">{parsedPolicy.error}</p>}
              <label>
                Evidence valid for (days){" "}
                <input type="number" min={1} max={365} value={maxAge} onChange={(e) => setMaxAge(e.target.value)} />
              </label>
              <label>
                Golden set of this design (empty: any reviewed one){" "}
                <input value={datasetDraft} onChange={(e) => setDatasetDraft(e.target.value)} placeholder="dataset name" />
              </label>
              <label>
                <input type="checkbox" checked={reviewedDraft} onChange={(e) => setReviewedDraft(e.target.checked)} /> Only a golden set
                people reviewed in full counts
              </label>
              <label>
                When the evidence does not pass{" "}
                <select value={modeDraft} onChange={(e) => setModeDraft(e.target.value as "block" | "warn")}>
                  <option value="block">block the release</option>
                  <option value="warn">warn only (the approver decides)</option>
                </select>
              </label>
              <div className="deploy-actions">
                <button disabled={busy || !parsedPolicy.ok || parsedPolicy.value.length === 0} onClick={() => void savePolicy()}>
                  Save policy
                </button>
                {policy && (
                  <button disabled={busy} onClick={() => void removePolicy()}>
                    Remove policy
                  </button>
                )}
              </div>
            </>
          ) : (
            policy && <pre className="small">{policyText(policy.checks)}</pre>
          )}
        </details>
      )}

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
          {quality && (
            <div className="deploy-quality small">
              <p>
                <strong>Quality</strong> · v{plan.revision}{" "}
                <span className={`badge ${qualityBadge(quality)}`}>{qualityHeadline(quality)}</span>
                {quality.mode === "warn" && quality.status !== "pass" && <span className="muted"> · the policy only warns</span>}
              </p>
              {quality.evidence && (
                <p className="muted">
                  Evaluation {quality.evidence.runId.slice(0, 8)} on {quality.evidence.dataset.name} v{quality.evidence.dataset.version} (
                  {quality.evidence.cases ?? "?"} cases), {new Date(quality.evidence.evaluatedAt).toLocaleString()}
                  {quality.evidence.validUntil && `, valid until ${new Date(quality.evidence.validUntil).toLocaleDateString()}`}
                </p>
              )}
              {quality.checks.length > 0 && (
                <ul>
                  {quality.checks.map((c) => (
                    <li key={`${c.metric}${c.op}${c.value}`} className={c.status === "pass" ? "" : "error"}>
                      {c.status === "pass" ? "✓" : "✕"} {checkLine(c)}
                    </li>
                  ))}
                </ul>
              )}
              {quality.notes.map((n) => (
                <p key={n} className="muted">
                  {n}
                </p>
              ))}
              {quality.override && (
                <p className="warning">
                  Released without passing evidence by {quality.override.by}: “{quality.override.reason}”
                </p>
              )}
            </div>
          )}
          {blockers.length > 0 && (
            <ul className="error small">
              {blockers.map((b) => (
                <li key={b}>{b}</li>
              ))}
            </ul>
          )}
          {plan.status === "planned" && onlyQuality && canEditPolicy && (
            <details className="deploy-override small">
              <summary>Release without passing evidence (project admin)</summary>
              <p className="muted">For a hotfix or a rollback. The reason and your name go into the plan, its hash and the audit log.</p>
              <textarea
                rows={2}
                value={overrideReason}
                onChange={(e) => setOverrideReason(e.target.value)}
                placeholder="Why this version must go out without a passing evaluation (at least 10 characters)"
                aria-label="Reason to release without passing evidence"
              />
              <button disabled={busy || overrideReason.trim().length < 10} onClick={() => void makePlan(overrideReason.trim())}>
                Plan with this reason
              </button>
            </details>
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
      <AppKeys stackId={stackId} />
    </div>
  );
}
