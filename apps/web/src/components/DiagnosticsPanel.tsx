import { useReactFlow } from "@xyflow/react";
import { useState } from "react";
import { getContainer, unqualify } from "../ir/graph";
import type { Diagnostic, Severity } from "../ir/types";
import { editorStore, useEditor } from "../store";

export function DiagnosticsPanel({ validating, open, onToggle }: { validating: boolean; open: boolean; onToggle: () => void }) {
  const report = useEditor((s) => s.report);
  const extra = useEditor((s) => s.extraDiagnostics);
  const { getNode, setCenter } = useReactFlow();
  const [show, setShow] = useState<Record<Severity, boolean>>({ blocker: true, warning: true, info: false });
  const diags = [...extra, ...(report?.diagnostics ?? [])];
  const counts = { blocker: 0, warning: 0, info: 0 } as Record<Severity, number>;
  for (const d of diags) counts[d.severity]++;

  const focus = (d: Diagnostic) => {
    const target = d.nodeIds[0];
    if (!target) return;
    const { path, id } = unqualify(target);
    const st = editorStore.getState();
    if (!getContainer(st.doc, path)) return;
    st.setPath(path);
    st.select({ kind: "item", id });
    // Wait for the view of the new path to render (and its fit-view) before centering.
    setTimeout(() => {
      const n = getNode(id);
      if (n) void setCenter(n.position.x + 120, n.position.y + 60, { zoom: 1.1, duration: 300 });
    }, 300);
  };

  const statusLabel = extra.length ? "rejected by server" : report ? report.status.replaceAll("_", " ") : "not validated";
  const pending = Object.values(report?.nodeStates ?? {}).filter((v) => v === "pending").length;
  const summary = validating
    ? "Checking…"
    : counts.blocker
      ? `${counts.blocker} problem${counts.blocker === 1 ? "" : "s"} to fix`
      : pending
        ? `Valid design · ${pending} component${pending === 1 ? "" : "s"} still need settings (yellow)`
        : report
          ? "Valid design"
          : "Not checked yet";

  if (!open) {
    return (
      <button className={`checks-bar ${counts.blocker ? "bad" : pending ? "warn" : "ok"}`} onClick={onToggle} aria-expanded={false}>
        <span className="dot" /> {summary}
        <span className="muted small">
          {counts.warning} warning{counts.warning === 1 ? "" : "s"} · Show details ▴
        </span>
      </button>
    );
  }

  return (
    <section className="diagnostics" aria-label="Diagnostics">
      <header>
        <strong>Checks</strong>
        <span className={`status status-${extra.length ? "blocked" : (report?.status ?? "none")}`}>
          {validating ? "validating…" : statusLabel}
        </span>
        {(["blocker", "warning", "info"] as Severity[]).map((s) => (
          <label key={s} className={`sev-toggle sev-${s}`}>
            <input type="checkbox" checked={show[s]} onChange={(e) => setShow({ ...show, [s]: e.target.checked })} />
            {counts[s]} {s}
            {counts[s] === 1 ? "" : "s"}
          </label>
        ))}
        <span className="muted small">Structural checks only — not evidence of runtime behaviour, cost or SLA.</span>
        <span className="spacer" />
        <button className="link" onClick={onToggle} aria-expanded>
          Hide ▾
        </button>
      </header>
      <ul className="diag-list">
        {diags
          .filter((d) => show[d.severity])
          .map((d) => (
            <li key={d.id} className={`sev-${d.severity}`}>
              <button className="diag" onClick={() => focus(d)} disabled={!d.nodeIds.length} title={d.remediation}>
                <span className="sev">{d.severity}</span>
                <code>{d.ruleId}</code>
                {d.status === "unknown" && <span className="badge unknown">unknown</span>}
                <span className="msg">{d.message}</span>
              </button>
            </li>
          ))}
        {diags.length === 0 && <li className="muted">No diagnostics.</li>}
      </ul>
    </section>
  );
}
