// Discover the tools an MCP server reports and choose which ones the agent may call.
// Read tools (declared read-only by the server) run when allowed. A write tool (or one with no declared effect) can only
// be allowed "with confirmation": the agent proposes it and it runs after the user confirms the exact call (ADR-0017).
// Allowing a tool also pins its schema hash, so a changed schema blocks it until it is reviewed again.
import { useState } from "react";
import { api, type DiscoveredTool } from "../api/client";
import type { IRNode } from "../ir/types";

const EFFECT_TEXT: Record<DiscoveredTool["effect"], string> = {
  read: "read-only (declared by the server)",
  write: "writes or is destructive: only with the user's confirmation",
  unknown: "effect not declared: treated as a write, only with confirmation",
};

type OnChange = (allowed: string[], hashes: Record<string, string>, confirm: string[]) => void;

export function ToolPicker({ node, onChange }: { node: IRNode; onChange: OnChange }) {
  const [tools, setTools] = useState<DiscoveredTool[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  if (node.componentRef.split("@")[0] !== "toolkit.mcp-http") return null;

  const baseUrl = (node.config.baseUrl as string | undefined) ?? "";
  const allowed = new Set((node.config.allowedTools as string[] | undefined) ?? []);
  const hashes = { ...((node.config.toolSchemaHashes as Record<string, string> | undefined) ?? {}) };
  const confirm = new Set((node.config.confirmTools as string[] | undefined) ?? []);

  const load = async () => {
    if (!baseUrl) return setError("Set baseUrl first.");
    setLoading(true);
    setError(null);
    try {
      setTools((await api.discoverTools(baseUrl, node.credentialRefs.api ?? null)).items);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  };

  const toggle = (t: DiscoveredTool, on: boolean) => {
    const next = new Set(allowed);
    const nextConfirm = new Set(confirm);
    if (on) {
      next.add(t.name);
      hashes[t.name] = t.schemaHash;
      if (t.effect !== "read") nextConfirm.add(t.name);
    } else {
      next.delete(t.name);
      nextConfirm.delete(t.name);
      delete hashes[t.name];
    }
    onChange([...next].sort(), hashes, [...nextConfirm].sort());
  };

  return (
    <div className="tool-picker">
      <button onClick={() => void load()} disabled={loading} title="Ask the MCP server which tools it offers (nothing is called)">
        {loading ? "Asking server…" : "Discover tools…"}
      </button>
      {error && <p className="error small">{error}</p>}
      {tools && (
        <>
          <p className="muted small">
            {tools.length} tool{tools.length === 1 ? "" : "s"} reported by the server. A read-only tool runs when you allow it. A write tool
            can only be allowed <em>with confirmation</em>: the agent proposes the call and it runs only after the user confirms it.
          </p>
          <ul className="tool-list">
            {tools.map((t) => {
              const changed = allowed.has(t.name) && hashes[t.name] !== undefined && hashes[t.name] !== t.schemaHash;
              const write = t.effect !== "read";
              const on = allowed.has(t.name) && !changed && (!write || confirm.has(t.name));
              return (
                <li key={t.name} className={`tool ${t.effect}`}>
                  <label>
                    <input type="checkbox" checked={on} onChange={(e) => toggle(t, e.target.checked)} />
                    <code>{t.name}</code>
                    <span className={`effect ${t.effect}`}>{EFFECT_TEXT[t.effect]}</span>
                    {write && on && <span className="badge">allowed with confirmation</span>}
                  </label>
                  {t.description && <p className="muted small">{t.description}</p>}
                  {changed && <p className="warn small">The schema changed since it was allowed: review it and allow it again.</p>}
                </li>
              );
            })}
          </ul>
        </>
      )}
    </div>
  );
}
