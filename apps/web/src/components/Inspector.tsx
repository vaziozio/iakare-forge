import { useMemo, useState } from "react";
import { api, type DiscoveredModel } from "../api/client";
import { sameComponent, strategyChoices } from "./strategyFormat";
import {
  activeFallbacks,
  compatibleComponents,
  connectedPorts,
  getContainer,
  itemPorts,
  positionOf,
  qualify,
  SECRET_REF,
} from "../ir/graph";
import { KNOWN_POLICY_RULES, type ComponentManifest, type Diagnostic, type IRNode, type SubgraphInstance } from "../ir/types";
import { editorStore, useEditor } from "../store";
import { SchemaForm } from "./SchemaForm";
import { ToolPicker } from "./ToolPicker";

function useDiagnosticsFor(qid: string): Diagnostic[] {
  const report = useEditor((s) => s.report);
  return useMemo(() => (report?.diagnostics ?? []).filter((d) => d.nodeIds.includes(qid)), [report, qid]);
}

export function Inspector() {
  const doc = useEditor((s) => s.doc);
  const path = useEditor((s) => s.path);
  const selection = useEditor((s) => s.selection);
  const registry = useEditor((s) => s.registry);
  const container = getContainer(doc, path);
  if (!container) return <aside className="inspector" />;

  if (selection?.kind === "item") {
    const node = container.nodes.find((n) => n.id === selection.id);
    if (node) return <NodeInspector key={qualify(path, node.id)} node={node} manifest={registry.get(node.componentRef)} />;
    const sg = container.subgraphs.find((s) => s.id === selection.id);
    if (sg) return <SubgraphInspector key={qualify(path, sg.id)} sg={sg} />;
  }
  if (selection?.kind === "edge") {
    const edge = container.edges.find((e) => e.id === selection.id);
    if (edge) {
      return (
        <aside className="inspector">
          <h3>Edge {edge.id}</h3>
          <dl>
            <dt>Kind</dt>
            <dd>
              <span className={`badge kind-${edge.kind}`}>{edge.kind}</span>
            </dd>
            <dt>From</dt>
            <dd>
              <code>
                {edge.source.node}.{edge.source.port}
              </code>
            </dd>
            <dt>To</dt>
            <dd>
              <code>
                {edge.target.node}.{edge.target.port}
              </code>
            </dd>
          </dl>
          <p className="muted">Edge kind is derived from the port contracts and cannot be changed manually.</p>
          <button className="danger" onClick={() => editorStore.getState().removeEdges([edge.id])}>
            Delete edge
          </button>
        </aside>
      );
    }
  }
  return path.length ? <ContainerInspector /> : <StackInspector />;
}

function NodeInspector({ node, manifest }: { node: IRNode; manifest?: ComponentManifest }) {
  const path = useEditor((s) => s.path);
  const registry = useEditor((s) => s.registry);
  const doc = useEditor((s) => s.doc);
  const qid = qualify(path, node.id);
  const diags = useDiagnosticsFor(qid);
  const update = (fn: (n: IRNode) => void) => editorStore.getState().updateNode(node.id, fn);

  const fieldErrors = useMemo(() => {
    const out: Record<string, string[]> = {};
    for (const d of diags) {
      if (d.severity === "info") continue; // e.g. a documented default: shown as a note, not an error
      const m = d.path?.match(/^config\.([^.]+)/);
      if (m?.[1]) out[m[1]] = [...(out[m[1]] ?? []), d.message];
    }
    return out;
  }, [diags]);

  if (!manifest) {
    return (
      <aside className="inspector">
        <h3>{node.id}</h3>
        <p className="error">Unknown component {node.componentRef}. It is not in the registry.</p>
        <button className="danger" onClick={() => editorStore.getState().removeItems([node.id])}>
          Delete
        </button>
      </aside>
    );
  }

  const credentialNames = Object.keys(manifest.credentialSchema.properties ?? {});
  const requiredCreds = new Set(manifest.credentialSchema.required ?? []);

  return (
    <aside className="inspector">
      <h3>{manifest.displayName}</h3>
      <p className="muted">
        <code>{node.componentRef}</code> · {manifest.category}
      </p>
      <p>{manifest.description}</p>
      <div className="status-box">
        <span className={`badge ${manifest.status}`}>{manifest.status}</span>
        {!manifest.executable && (
          <span className="muted">
            {" "}
            Not executable: no runtime adapter{manifest.targetMilestone ? ` yet (target ${manifest.targetMilestone})` : ""}.
          </span>
        )}
      </div>

      {manifest.category === "chunker" && (
        <>
          <h4>Chunking strategy</h4>
          <div className="form">
            <div className="field">
              <label htmlFor="node-strategy">Strategy</label>
              <select
                id="node-strategy"
                value={node.componentRef}
                onChange={(e) =>
                  update((n) => {
                    // A new version of the same chunker keeps its settings; another strategy has its own.
                    if (!sameComponent(n.componentRef, e.target.value)) n.config = {};
                    n.componentRef = e.target.value;
                  })
                }
              >
                {strategyChoices(registry, "chunker", node.componentRef).map((c) => (
                  <option key={c.ref} value={c.ref} disabled={!c.available && c.ref !== node.componentRef}>
                    {c.label}
                  </option>
                ))}
              </select>
              <p className="muted small">Strategies marked “coming” are listed for planning: they have no runtime adapter yet.</p>
            </div>
          </div>
        </>
      )}

      <h4>General</h4>
      <div className="form">
        <div className="field">
          <label htmlFor="node-label">Label</label>
          <input id="node-label" value={node.label ?? ""} onChange={(e) => update((n) => (n.label = e.target.value || null))} />
        </div>
        <div className="field">
          <label htmlFor="node-mode">Deployment mode</label>
          <select
            id="node-mode"
            value={node.deploymentMode}
            onChange={(e) => update((n) => (n.deploymentMode = e.target.value as IRNode["deploymentMode"]))}
          >
            {manifest.deploymentModes.map((m) => (
              <option key={m}>{m}</option>
            ))}
          </select>
        </div>
        <div className="field inline">
          <input id="node-enabled" type="checkbox" checked={node.enabled} onChange={(e) => update((n) => (n.enabled = e.target.checked))} />
          <label htmlFor="node-enabled">Enabled</label>
        </div>
      </div>

      <h4>Configuration</h4>
      <SchemaForm
        schema={manifest.configSchema}
        value={node.config}
        errors={fieldErrors}
        readiness={manifest.constraints.readinessRequired}
        fallbacks={activeFallbacks(manifest, node.config)}
        onChange={(key, value) =>
          update((n) => {
            if (value === undefined) delete n.config[key];
            else n.config[key] = value;
          })
        }
      />
      <ModelPicker node={node} onPick={(id) => update((n) => (n.config.modelId = id))} />
      <ToolPicker
        node={node}
        onChange={(allowedTools, toolSchemaHashes, confirmTools) =>
          update((n) => {
            n.config.allowedTools = allowedTools;
            n.config.toolSchemaHashes = toolSchemaHashes;
            if (confirmTools.length) n.config.confirmTools = confirmTools;
            else delete n.config.confirmTools;
          })
        }
      />

      {credentialNames.length > 0 && (
        <>
          <h4>Credential references</h4>
          <p className="muted">
            This is only the <em>name</em> of the secret, not the key. Paste the API key itself in <strong>▶ Run</strong> →{" "}
            <strong>Credentials</strong> (top right); it is stored encrypted and never written into the design.
          </p>
          {credentialNames.map((name) => (
            <CredentialField
              key={name}
              name={name}
              required={requiredCreds.has(name)}
              value={node.credentialRefs[name] ?? ""}
              onChange={(v) =>
                update((n) => {
                  if (v) n.credentialRefs[name] = v;
                  else delete n.credentialRefs[name];
                })
              }
            />
          ))}
        </>
      )}

      <Suggestions itemId={node.id} />
      <DiagnosticsList diags={diags} />

      <h4>Details</h4>
      <dl>
        <dt>Capabilities</dt>
        <dd>{manifest.capabilities.join(", ") || "—"}</dd>
        <dt>Data egress</dt>
        <dd>{manifest.dataHandling.egress}</dd>
        <dt>License</dt>
        <dd>{manifest.license}</dd>
        <dt>Estimated cost</dt>
        <dd className="muted">Unknown — no verified pricing source (never estimated without evidence).</dd>
        {manifest.documentationUrl && (
          <>
            <dt>Docs</dt>
            <dd>
              <a href={manifest.documentationUrl} target="_blank" rel="noreferrer noopener">
                {manifest.documentationUrl}
              </a>
            </dd>
          </>
        )}
      </dl>
      <div className="row">
        <button
          onClick={() => {
            const st = editorStore.getState();
            const c = getContainer(doc, path);
            const pos = c ? positionOf(c, node.id, {}) : { x: 0, y: 0 };
            const id = st.addComponent(node.componentRef, { x: pos.x + 40, y: pos.y + 40 });
            if (id)
              st.updateNode(id, (n) => Object.assign(n, { config: structuredClone(node.config), deploymentMode: node.deploymentMode }));
          }}
        >
          Duplicate
        </button>
        <button className="danger" onClick={() => editorStore.getState().removeItems([node.id])}>
          Delete
        </button>
      </div>
      {registry.size === 0 && <p className="error">Registry not loaded.</p>}
    </aside>
  );
}

function CredentialField({
  name,
  value,
  required,
  onChange,
}: {
  name: string;
  value: string;
  required: boolean;
  onChange: (v: string) => void;
}) {
  const [draft, setDraft] = useState(value);
  const valid = draft === "" || SECRET_REF.test(draft);
  return (
    <div className={`field ${valid ? "" : "has-error"}`}>
      <label htmlFor={`cred-${name}`}>
        {name}
        {required && <b className="req">*</b>}
      </label>
      <input
        id={`cred-${name}`}
        value={draft}
        placeholder="secret://project/name"
        autoComplete="off"
        spellCheck={false}
        onChange={(e) => {
          setDraft(e.target.value);
          if (e.target.value === "" || SECRET_REF.test(e.target.value)) onChange(e.target.value);
        }}
        onBlur={() => {
          if (!valid) setDraft(value); // drop anything that is not a reference
        }}
      />
      {!valid && <small className="error">Must be a secret:// reference (lowercase). The value will not be stored.</small>}
    </div>
  );
}

function Suggestions({ itemId }: { itemId: string }) {
  const doc = useEditor((s) => s.doc);
  const path = useEditor((s) => s.path);
  const registry = useEditor((s) => s.registry);
  const container = getContainer(doc, path);
  if (!container) return null;
  const used = connectedPorts(container, itemId);
  const open = itemPorts(container, itemId, registry).filter(
    (p) => !used.has(p.id) && p.resolved && (p.direction === "input" || p.kind !== "telemetry"),
  );
  if (!open.length) return null;
  return (
    <>
      <h4>Compatible components</h4>
      {open.map((port) => {
        const options = compatibleComponents(port, registry).slice(0, 6);
        if (!options.length) return null;
        return (
          <div key={port.id} className="suggest">
            <div className="muted">
              {port.direction === "input" ? "Feed" : "Use"} <code>{port.id}</code> ({port.type}){port.required ? " — required" : ""}
            </div>
            <div className="chips">
              {options.map(({ manifest, port: other }) => (
                <button
                  key={manifest.id + other.id}
                  className="chip"
                  onClick={() => {
                    const st = editorStore.getState();
                    const c = getContainer(st.doc, st.path);
                    const pos = c ? positionOf(c, itemId, {}) : { x: 0, y: 0 };
                    const dx = port.direction === "input" ? -320 : 320;
                    const id = st.addComponent(`${manifest.id}@${manifest.version}`, { x: pos.x + dx, y: pos.y });
                    if (!id) return;
                    if (port.direction === "input") st.connect({ node: id, port: other.id }, { node: itemId, port: port.id });
                    else st.connect({ node: itemId, port: port.id }, { node: id, port: other.id });
                  }}
                >
                  + {manifest.displayName}
                </button>
              ))}
            </div>
          </div>
        );
      })}
    </>
  );
}

function DiagnosticsList({ diags }: { diags: Diagnostic[] }) {
  if (!diags.length) return null;
  return (
    <>
      <h4>Diagnostics</h4>
      <ul className="diag-list compact">
        {diags.map((d) => (
          <li key={d.id} className={`sev-${d.severity}`}>
            <b>{d.severity}</b> {d.message}
            {d.remediation && <div className="muted">{d.remediation}</div>}
          </li>
        ))}
      </ul>
    </>
  );
}

function SubgraphInspector({ sg }: { sg: SubgraphInstance }) {
  const path = useEditor((s) => s.path);
  const registry = useEditor((s) => s.registry);
  const diags = useDiagnosticsFor(qualify(path, sg.id));
  const update = (fn: (s: SubgraphInstance) => void) => editorStore.getState().updateSubgraph(sg.id, fn);
  const ports = itemPorts(getContainer(editorStore.getState().doc, path) ?? sg, sg.id, registry);
  return (
    <aside className="inspector">
      <h3>▣ {sg.label || sg.id}</h3>
      <p className="muted">
        Subgraph <code>{sg.id}</code>
        {sg.templateRef && (
          <>
            {" "}
            · from <code>{sg.templateRef}</code>
          </>
        )}
      </p>
      <button className="primary" onClick={() => editorStore.getState().setPath([...path, sg.id])}>
        Open subgraph ▸
      </button>
      <h4>General</h4>
      <div className="field">
        <label htmlFor="sg-label">Label</label>
        <input id="sg-label" value={sg.label ?? ""} onChange={(e) => update((s) => (s.label = e.target.value || null))} />
      </div>
      <h4>Parameters</h4>
      {Object.keys(sg.parameters).length === 0 && <p className="muted">No parameters.</p>}
      {Object.entries(sg.parameters).map(([key, value]) => {
        const binding = sg.parameterBindings.find((b) => b.parameter === key);
        return (
          <div className="field" key={key}>
            <label htmlFor={`param-${key}`}>{key}</label>
            <input
              id={`param-${key}`}
              value={value === null || value === undefined ? "" : String(value)}
              placeholder="unset"
              onChange={(e) =>
                update((s) => {
                  const raw = e.target.value;
                  const num = Number(raw);
                  s.parameters[key] = raw === "" ? null : typeof value === "number" && !Number.isNaN(num) ? num : raw;
                })
              }
            />
            {binding && <small className="muted">→ {binding.targets.join(", ")}</small>}
          </div>
        );
      })}
      <h4>Public ports</h4>
      <ul className="plain">
        {sg.publicPorts.map((pp) => {
          const p = ports.find((x) => x.id === pp.id);
          return (
            <li key={pp.id}>
              <code>{pp.id}</code> ({pp.direction}, {p?.type ?? "unmapped"}) → {pp.targets.map((t) => `${t.node}.${t.port}`).join(", ")}
            </li>
          );
        })}
      </ul>
      <DiagnosticsList diags={diags} />
      <button className="danger" onClick={() => editorStore.getState().removeItems([sg.id])}>
        Delete subgraph
      </button>
    </aside>
  );
}

function ContainerInspector() {
  const doc = useEditor((s) => s.doc);
  const path = useEditor((s) => s.path);
  const parent = getContainer(doc, path.slice(0, -1));
  const sg = parent?.subgraphs.find((s) => s.id === path[path.length - 1]);
  if (!sg) return <aside className="inspector" />;
  return (
    <aside className="inspector">
      <h3>Inside ▣ {sg.label || sg.id}</h3>
      <p className="muted">
        Edits here change this instance only. Parameters bound from the parent override internal values (shown as a warning on conflict).
      </p>
      <h4>Public ports</h4>
      <ul className="plain">
        {sg.publicPorts.map((pp) => (
          <li key={pp.id}>
            <code>{pp.id}</code> ({pp.direction}) → {pp.targets.map((t) => `${t.node}.${t.port}`).join(", ")}
          </li>
        ))}
      </ul>
      <button onClick={() => editorStore.getState().setPath(path.slice(0, -1))}>◂ Back to parent</button>
    </aside>
  );
}

function StackInspector() {
  const doc = useEditor((s) => s.doc);
  const report = useEditor((s) => s.report);
  const edit = editorStore.getState().edit;
  const [rule, setRule] = useState<string>(KNOWN_POLICY_RULES[0]);
  return (
    <aside className="inspector">
      <h3>Architecture</h3>
      <div className="form">
        <div className="field">
          <label htmlFor="stack-name">Name</label>
          <input
            id="stack-name"
            value={doc.metadata.name}
            onChange={(e) => edit((d) => void (d.metadata.name = e.target.value || "untitled"))}
          />
        </div>
        <div className="field">
          <label htmlFor="stack-env">Environment</label>
          <input
            id="stack-env"
            value={doc.metadata.environment}
            onChange={(e) => edit((d) => void (d.metadata.environment = e.target.value || "development"))}
          />
        </div>
        <div className="field">
          <label htmlFor="stack-desc">Description</label>
          <textarea
            id="stack-desc"
            rows={3}
            value={doc.metadata.description ?? ""}
            onChange={(e) => edit((d) => void (d.metadata.description = e.target.value || null))}
          />
        </div>
      </div>
      <h4>Policies</h4>
      <ul className="plain">
        {doc.policies.map((p) => (
          <li key={p.id}>
            <code>{p.rule}</code>{" "}
            <button
              className="link"
              onClick={() => edit((d) => void (d.policies = d.policies.filter((x) => x.id !== p.id)))}
              aria-label={`Remove policy ${p.id}`}
            >
              remove
            </button>
          </li>
        ))}
      </ul>
      <div className="row">
        <select value={rule} onChange={(e) => setRule(e.target.value)} aria-label="Policy rule">
          {KNOWN_POLICY_RULES.map((r) => (
            <option key={r}>{r}</option>
          ))}
        </select>
        <button
          onClick={() =>
            edit((d) => {
              if (d.policies.some((p) => p.rule === rule)) return;
              let i = d.policies.length + 1;
              while (d.policies.some((p) => p.id === `policy-${i}`)) i++;
              d.policies.push({ id: `policy-${i}`, rule, params: {} });
            })
          }
        >
          Add
        </button>
      </div>
      <h4>Summary</h4>
      <dl>
        <dt>Components</dt>
        <dd>
          {doc.nodes.length} nodes, {doc.subgraphs.length} subgraphs, {doc.edges.length} edges
        </dd>
        <dt>Semantic hash</dt>
        <dd>
          <code className="hash">{report?.semanticHash ?? "—"}</code>
        </dd>
        <dt>Executable</dt>
        <dd>No — runtime adapters arrive in M2+.</dd>
        {doc.provenance.migratedFrom && (
          <>
            <dt>Migrated from</dt>
            <dd>{doc.provenance.migratedFrom}</dd>
          </>
        )}
      </dl>
    </aside>
  );
}

const MODEL_PROVIDERS: Record<string, string> = {
  "model.gemini": "gemini",
  "model.openai": "openai",
  "model.anthropic": "anthropic",
  "model.openai-compatible": "openai-compatible",
};

/** Lists the model IDs the provider itself reports for the stored credential (never a built-in guess list). */
function ModelPicker({ node, onPick }: { node: IRNode; onPick: (id: string) => void }) {
  const component = node.componentRef.split("@")[0] ?? "";
  const isEmbedding = component === "embedding.provider";
  const provider = isEmbedding ? (node.config.provider as string | undefined) : MODEL_PROVIDERS[component];
  const [models, setModels] = useState<DiscoveredModel[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  if (!isEmbedding && !MODEL_PROVIDERS[component]) return null;

  const load = async () => {
    if (!provider) return setError("Choose the provider first.");
    setLoading(true);
    setError(null);
    try {
      const baseUrl = (node.config.baseUrl as string | undefined) ?? null;
      const res = await api.discoverModels(provider, node.credentialRefs.api ?? null, baseUrl, isEmbedding ? "embed" : "generate");
      setModels(res.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="model-picker">
      <button onClick={() => void load()} disabled={loading} title="Ask the provider which models this credential can use">
        {loading ? "Asking provider…" : "Pick model from provider…"}
      </button>
      {error && <span className="error small">{error} (store the key in ▶ Run first)</span>}
      {models && (
        <select
          aria-label="Models reported by the provider"
          value=""
          onChange={(e) => {
            if (e.target.value) onPick(e.target.value);
          }}
        >
          <option value="">
            {models.length} models reported by {provider} — choose…
          </option>
          {models.map((m) => (
            <option key={m.id} value={m.id}>
              {m.id}
              {m.displayName && m.displayName !== m.id ? ` — ${m.displayName}` : ""}
            </option>
          ))}
        </select>
      )}
    </div>
  );
}
