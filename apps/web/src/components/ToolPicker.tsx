// Discover the tools an MCP server reports and choose which ones the agent may call.
// Only tools the server declares read-only can be allowed: writes need human approval, which is not supported yet.
// Allowing a tool also pins its schema hash, so a changed schema blocks it until it is reviewed again.
import { useState } from "react";
import { api, type DiscoveredTool } from "../api/client";
import type { IRNode } from "../ir/types";

const EFFECT_TEXT: Record<DiscoveredTool["effect"], string> = {
  read: "read-only (declared by the server)",
  write: "writes or is destructive: blocked",
  unknown: "effect not declared: treated as a write, blocked",
};

export function ToolPicker({ node, onChange }: { node: IRNode; onChange: (allowed: string[], hashes: Record<string, string>) => void }) {
  const [tools, setTools] = useState<DiscoveredTool[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  if (node.componentRef.split("@")[0] !== "toolkit.mcp-http") return null;

  const baseUrl = (node.config.baseUrl as string | undefined) ?? "";
  const allowed = new Set((node.config.allowedTools as string[] | undefined) ?? []);
  const hashes = { ...((node.config.toolSchemaHashes as Record<string, string> | undefined) ?? {}) };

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
    if (on) {
      next.add(t.name);
      hashes[t.name] = t.schemaHash;
    } else {
      next.delete(t.name);
      delete hashes[t.name];
    }
    onChange([...next].sort(), hashes);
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
            {tools.length} tool{tools.length === 1 ? "" : "s"} reported by the server. A tool runs only if you allow it here <em>and</em>{" "}
            the server declares it read-only.
          </p>
          <ul className="tool-list">
            {tools.map((t) => {
              const changed = allowed.has(t.name) && hashes[t.name] !== undefined && hashes[t.name] !== t.schemaHash;
              return (
                <li key={t.name} className={`tool ${t.effect}`}>
                  <label>
                    <input
                      type="checkbox"
                      disabled={t.effect !== "read"}
                      checked={allowed.has(t.name) && t.effect === "read" && !changed}
                      onChange={(e) => toggle(t, e.target.checked)}
                    />
                    <code>{t.name}</code>
                    <span className={`effect ${t.effect}`}>{EFFECT_TEXT[t.effect]}</span>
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
