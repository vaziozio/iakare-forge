// Pure IR helpers used by the editor. The server validator remains authoritative (ADR-0006).
import type {
  ComponentManifest,
  Container,
  EdgeKind,
  Endpoint,
  IREdge,
  IRNode,
  PortSpec,
  StackSpec,
  SubgraphInstance,
  SubgraphTemplate,
} from "./types";

export type Registry = Map<string, ComponentManifest>;

export function emptyStack(name = "untitled"): StackSpec {
  return {
    apiVersion: "iakare-forge/v2alpha1",
    kind: "StackSpec",
    metadata: { name, environment: "development", revision: 0 },
    requirements: {},
    nodes: [],
    edges: [],
    subgraphs: [],
    entrypoints: [],
    policies: [],
    runtime: {},
    layout: {},
    provenance: { origin: "manual", notes: [] },
  };
}

/** Fill defaults the server may omit, so containers can be treated uniformly. */
export function normalizeContainer<T extends Partial<Container>>(c: T): T & Container {
  const out = c as T & Container;
  out.nodes ??= [];
  out.edges ??= [];
  out.subgraphs ??= [];
  out.layout ??= {};
  for (const n of out.nodes) {
    n.config ??= {};
    n.credentialRefs ??= {};
    n.enabled ??= true;
    n.deploymentMode ??= "local";
  }
  for (const e of out.edges) e.kind ??= "data";
  for (const sg of out.subgraphs) {
    sg.publicPorts ??= [];
    sg.parameters ??= {};
    sg.parameterBindings ??= [];
    sg.requiredCapabilities ??= [];
    normalizeContainer(sg);
  }
  return out;
}

export function getContainer(doc: StackSpec, path: string[]): Container | undefined {
  let current: Container = doc;
  for (const id of path) {
    const next = current.subgraphs.find((s) => s.id === id);
    if (!next) return undefined;
    current = next;
  }
  return current;
}

export function qualify(path: string[], id: string): string {
  return [...path, id].join("/");
}

/** Split a qualified id ("a/b/c") into container path and local id. */
export function unqualify(qid: string): { path: string[]; id: string } {
  const parts = qid.split("/");
  const id = parts.pop() ?? "";
  return { path: parts, id };
}

export interface ResolvedPort extends PortSpec {
  /** Unresolved public port (mapping broken) has no type information. */
  resolved: boolean;
}

function resolveEndpointPort(container: Container, ep: Endpoint, registry: Registry, depth = 0): PortSpec | undefined {
  if (depth > 8) return undefined;
  const node = container.nodes.find((n) => n.id === ep.node);
  if (node) return registry.get(node.componentRef)?.ports.find((p) => p.id === ep.port);
  const sg = container.subgraphs.find((s) => s.id === ep.node);
  if (!sg) return undefined;
  const pp = sg.publicPorts.find((p) => p.id === ep.port);
  const first = pp?.targets[0];
  if (!pp || !first) return undefined;
  const inner = resolveEndpointPort(sg, first, registry, depth + 1);
  return inner ? { ...inner, id: pp.id, direction: pp.direction } : undefined;
}

export function subgraphPorts(sg: SubgraphInstance, registry: Registry): ResolvedPort[] {
  return sg.publicPorts.map((pp) => {
    const first = pp.targets[0];
    const inner = first ? resolveEndpointPort(sg, first, registry) : undefined;
    return inner
      ? { ...inner, id: pp.id, direction: pp.direction, required: inner.required, resolved: true }
      : { id: pp.id, direction: pp.direction, type: "unknown.v0", kind: "data", cardinality: "many", required: false, resolved: false };
  });
}

export function itemPorts(container: Container, itemId: string, registry: Registry): ResolvedPort[] {
  const node = container.nodes.find((n) => n.id === itemId);
  if (node) return (registry.get(node.componentRef)?.ports ?? []).map((p) => ({ ...p, resolved: true }));
  const sg = container.subgraphs.find((s) => s.id === itemId);
  return sg ? subgraphPorts(sg, registry) : [];
}

export interface ConnectionCheck {
  ok: boolean;
  reason?: string;
  kind?: EdgeKind;
}

/** Client-side mirror of the server edge rules: direction, type, kind, cardinality, self-loop, duplicates. */
export function checkConnection(container: Container, registry: Registry, source: Endpoint, target: Endpoint): ConnectionCheck {
  if (source.node === target.node) return { ok: false, reason: "A component cannot connect to itself" };
  const sp = itemPorts(container, source.node, registry).find((p) => p.id === source.port);
  const tp = itemPorts(container, target.node, registry).find((p) => p.id === target.port);
  if (!sp || !tp) return { ok: false, reason: "Unknown port" };
  if (!sp.resolved || !tp.resolved) return { ok: false, reason: "Subgraph public port is not mapped" };
  if (sp.direction !== "output" || tp.direction !== "input") return { ok: false, reason: "Connect an output to an input" };
  if (sp.type !== tp.type) return { ok: false, reason: `${sp.type} is not compatible with ${tp.type}` };
  if (sp.kind !== tp.kind) return { ok: false, reason: `Edge kind ${sp.kind} does not match ${tp.kind}` };
  const incoming = container.edges.filter((e) => e.target.node === target.node && e.target.port === target.port);
  if (incoming.some((e) => e.source.node === source.node && e.source.port === source.port)) {
    return { ok: false, reason: "Already connected" };
  }
  if (tp.cardinality === "one" && incoming.length > 0) return { ok: false, reason: `${target.port} accepts a single connection` };
  return { ok: true, kind: sp.kind };
}

export function itemIds(container: Container): Set<string> {
  return new Set([...container.nodes.map((n) => n.id), ...container.subgraphs.map((s) => s.id)]);
}

export function uniqueId(base: string, taken: Set<string>): string {
  let clean = base.replace(/[^A-Za-z0-9_-]/g, "-").replace(/^[^A-Za-z]+/, "");
  if (!clean) clean = "item";
  clean = clean.slice(0, 56);
  if (!taken.has(clean)) return clean;
  for (let i = 2; ; i++) {
    const candidate = `${clean}-${i}`;
    if (!taken.has(candidate)) return candidate;
  }
}

export function nextEdgeId(container: Container): string {
  const taken = new Set(container.edges.map((e) => e.id));
  let n = container.edges.length + 1;
  while (taken.has(`e${n}`)) n++;
  return `e${n}`;
}

export function newNode(manifest: ComponentManifest, taken: Set<string>): IRNode {
  const short = manifest.id.split(".").slice(-1)[0] ?? manifest.id;
  const config: Record<string, unknown> = {};
  for (const [key, schema] of Object.entries(manifest.configSchema.properties ?? {})) {
    if (schema.default !== undefined) config[key] = schema.default;
    else if (manifest.constraints.readinessRequired.includes(key)) config[key] = null;
  }
  return {
    id: uniqueId(short, taken),
    componentRef: `${manifest.id}@${manifest.version}`,
    deploymentMode: manifest.deploymentModes[0] ?? "local",
    config,
    credentialRefs: {},
    enabled: true,
  };
}

export function instantiateTemplate(template: SubgraphTemplate, taken: Set<string>): SubgraphInstance {
  const body = structuredClone(template.body);
  const short = template.id.split(".").slice(-1)[0] ?? "subgraph";
  const parameters: Record<string, unknown> = {};
  for (const p of template.parameters) parameters[p.id] = p.default;
  return normalizeContainer({
    ...body,
    id: uniqueId(short, taken),
    label: template.displayName,
    templateRef: `${template.id}@${template.version}`,
    parameters,
    publicPorts: body.publicPorts ?? [],
    parameterBindings: body.parameterBindings ?? [],
    requiredCapabilities: body.requiredCapabilities ?? [],
  } as SubgraphInstance);
}

/** Remove an item (node or subgraph) and every edge touching it. */
export function removeItem(container: Container, id: string): void {
  container.nodes = container.nodes.filter((n) => n.id !== id);
  container.subgraphs = container.subgraphs.filter((s) => s.id !== id);
  container.edges = container.edges.filter((e) => e.source.node !== id && e.target.node !== id);
  delete container.layout[id];
}

/** Deterministic layered layout for items without stored positions (layout is non-semantic). */
export function autoLayout(container: Container): Record<string, { x: number; y: number }> {
  const ids = [...itemIds(container)].sort();
  const preds = new Map<string, string[]>(ids.map((id) => [id, []]));
  for (const e of container.edges) {
    if (e.kind === "telemetry") continue;
    preds.get(e.target.node)?.push(e.source.node);
  }
  const rank = new Map<string, number>();
  const visiting = new Set<string>();
  const depth = (id: string): number => {
    const known = rank.get(id);
    if (known !== undefined) return known;
    if (visiting.has(id)) return 0; // cycle: the validator reports it
    visiting.add(id);
    const r = Math.max(-1, ...(preds.get(id) ?? []).filter((p) => preds.has(p)).map(depth)) + 1;
    visiting.delete(id);
    rank.set(id, r);
    return r;
  };
  const columns = new Map<number, string[]>();
  for (const id of ids) {
    const r = depth(id);
    columns.set(r, [...(columns.get(r) ?? []), id]);
  }
  const out: Record<string, { x: number; y: number }> = {};
  for (const [r, members] of columns) {
    members.forEach((id, i) => {
      out[id] = { x: r * 300, y: i * 170 };
    });
  }
  return out;
}

export function positionOf(container: Container, id: string, fallback: Record<string, { x: number; y: number }>) {
  const l = container.layout[id];
  return l ? { x: l.x, y: l.y } : (fallback[id] ?? { x: 0, y: 0 });
}

/** Components that can connect to a given port, for "compatible component" suggestions. */
export function compatibleComponents(port: PortSpec, registry: Registry): { manifest: ComponentManifest; port: PortSpec }[] {
  const wanted = port.direction === "input" ? "output" : "input";
  const out: { manifest: ComponentManifest; port: PortSpec }[] = [];
  for (const m of registry.values()) {
    const p = m.ports.find((q) => q.direction === wanted && q.type === port.type && q.kind === port.kind);
    if (p) out.push({ manifest: m, port: p });
  }
  return out.sort((a, b) => a.manifest.displayName.localeCompare(b.manifest.displayName));
}

export function connectedPorts(container: Container, itemId: string): Set<string> {
  const s = new Set<string>();
  for (const e of container.edges) {
    if (e.source.node === itemId) s.add(e.source.port);
    if (e.target.node === itemId) s.add(e.target.port);
  }
  return s;
}

export function addEdge(container: Container, source: Endpoint, target: Endpoint, kind: EdgeKind): IREdge {
  const edge: IREdge = { id: nextEdgeId(container), source, target, kind };
  container.edges.push(edge);
  return edge;
}

const SECRET_KEY =
  /^(api[_-]?key|apikey|secret|client[_-]?secret|password|passwd|access[_-]?token|auth[_-]?token|bearer[_-]?token|token|private[_-]?key|secret[_-]?key|signing[_-]?key)$/i;
const SECRET_VALUE = [
  /sk-[A-Za-z0-9_-]{20,}/,
  /AIza[0-9A-Za-z_-]{35}/,
  /gh[pousr]_[A-Za-z0-9]{36,}/,
  /AKIA[0-9A-Z]{16}/,
  /-----BEGIN [A-Z ]*PRIVATE KEY-----/,
];

/** Mirror of iakare_core.security.secrets: block obvious secrets before they leave the browser state. */
export function looksLikeSecret(key: string, value: unknown): boolean {
  if (typeof value !== "string" || !value) return false;
  if (value.startsWith("secret://")) return false;
  return SECRET_KEY.test(key) || SECRET_VALUE.some((r) => r.test(value));
}

export const SECRET_REF = /^secret:\/\/[a-z0-9][a-z0-9._/-]{0,199}$/;

/** Fill manifest defaults (mirrors the Pydantic defaults) so UI code never meets undefined fields. */
export function normalizeManifest(m: ComponentManifest): ComponentManifest {
  return {
    ...m,
    capabilities: m.capabilities ?? [],
    ports: (m.ports ?? []).map((p) => ({
      ...p,
      kind: p.kind ?? "data",
      cardinality: p.cardinality ?? "many",
      required: p.required ?? false,
    })),
    configSchema: m.configSchema ?? { type: "object" },
    credentialSchema: m.credentialSchema ?? { type: "object", properties: {} },
    constraints: {
      requiresAnyInput: m.constraints?.requiresAnyInput ?? [],
      requiredExampleFields: m.constraints?.requiredExampleFields ?? [],
      readinessRequired: m.constraints?.readinessRequired ?? [],
      fallbacks: m.constraints?.fallbacks ?? [],
    },
    dataHandling: {
      egress: m.dataHandling?.egress ?? "none",
      requiresEgressConsent: m.dataHandling?.requiresEgressConsent ?? false,
      maySendToJudge: m.dataHandling?.maySendToJudge ?? [],
    },
    status: m.status ?? "planned",
    executable: m.executable ?? false,
  };
}

/** Fallback values that apply to this config right now (key -> value), mirroring the server's resolver. */
export function activeFallbacks(manifest: ComponentManifest, config: Record<string, unknown>): Record<string, string> {
  const out: Record<string, string> = {};
  for (const fb of manifest.constraints.fallbacks) {
    const current = config[fb.key];
    if (current !== null && current !== undefined && current !== "") continue;
    if (fb.whenProvider && fb.whenProvider !== config.provider) continue;
    if (!(fb.key in out)) out[fb.key] = String(fb.value);
  }
  return out;
}
