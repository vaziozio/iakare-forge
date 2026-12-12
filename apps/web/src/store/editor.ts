// Editor state (ADR-0006): the IR document is the state; React Flow views are derived from it.
import { createStore } from "zustand/vanilla";
import {
  addEdge,
  checkConnection,
  emptyStack,
  getContainer,
  instantiateTemplate,
  itemIds,
  newNode,
  normalizeContainer,
  normalizeManifest,
  removeItem,
  type Registry,
} from "../ir/graph";
import type {
  ComponentManifest,
  Container,
  Endpoint,
  IRNode,
  StackSpec,
  SubgraphInstance,
  SubgraphTemplate,
  ValidationReport,
  Diagnostic,
} from "../ir/types";

export const HISTORY_LIMIT = 100;

export type Selection = { kind: "item"; id: string } | { kind: "edge"; id: string } | null;

export interface EditorState {
  registry: Registry;
  templates: SubgraphTemplate[];
  doc: StackSpec;
  path: string[];
  selection: Selection;
  past: StackSpec[];
  future: StackSpec[];
  dragOrigin: StackSpec | null;
  report: ValidationReport | null;
  extraDiagnostics: Diagnostic[];
  dirty: boolean;

  setCatalog(components: ComponentManifest[], templates: SubgraphTemplate[]): void;
  load(doc: StackSpec): void;
  /** Apply a mutation to a deep copy of the document and record it in history. */
  edit(mutator: (doc: StackSpec) => void): void;
  /** Same, scoped to the container at the current path. */
  editContainer(mutator: (c: Container) => void): void;
  undo(): void;
  redo(): void;
  setPath(path: string[]): void;
  select(sel: Selection): void;
  addComponent(ref: string, position: { x: number; y: number }): string | null;
  addTemplate(template: SubgraphTemplate, position: { x: number; y: number }): string;
  connect(source: Endpoint, target: Endpoint): string | null;
  removeItems(ids: string[]): void;
  removeEdges(ids: string[]): void;
  beginDrag(): void;
  moveItem(id: string, position: { x: number; y: number }): void;
  endDrag(): void;
  updateNode(id: string, mutator: (n: IRNode) => void): void;
  updateSubgraph(id: string, mutator: (s: SubgraphInstance) => void): void;
  setReport(report: ValidationReport | null, extra?: Diagnostic[]): void;
  markSaved(doc: StackSpec): void;
}

/** Declares the node's request port as the architecture's entrypoint when it has none yet. */
export function declareEntrypoint(doc: StackSpec, nodeId: string, manifest: ComponentManifest): void {
  if (!Array.isArray(doc.entrypoints) || doc.entrypoints.length > 0) return;
  const port = manifest.ports.find((p) => p.direction === "output" && p.type === "app.request.v1");
  if (port) doc.entrypoints.push({ id: nodeId, node: nodeId, port: port.id });
}

/** Removes the entrypoints of removed nodes, so a deleted entry component leaves no dangling reference. */
export function dropEntrypoints(doc: StackSpec, removed: Set<string>): void {
  if (Array.isArray(doc.entrypoints)) doc.entrypoints = doc.entrypoints.filter((e) => !removed.has(e.node));
}

function pushHistory(past: StackSpec[], doc: StackSpec): StackSpec[] {
  const next = [...past, doc];
  return next.length > HISTORY_LIMIT ? next.slice(next.length - HISTORY_LIMIT) : next;
}

export function createEditorStore() {
  return createStore<EditorState>()((set, get) => ({
    registry: new Map(),
    templates: [],
    doc: emptyStack(),
    path: [],
    selection: null,
    past: [],
    future: [],
    dragOrigin: null,
    report: null,
    extraDiagnostics: [],
    dirty: false,

    setCatalog(components, templates) {
      set({ registry: new Map(components.map((c) => [`${c.id}@${c.version}`, normalizeManifest(c)])), templates });
    },

    load(doc) {
      set({ doc: normalizeContainer(structuredClone(doc)), path: [], selection: null, past: [], future: [], dirty: false, report: null });
    },

    edit(mutator) {
      const prev = get().doc;
      const next = structuredClone(prev);
      mutator(next);
      if (JSON.stringify(next) === JSON.stringify(prev)) return;
      set({ doc: next, past: pushHistory(get().past, prev), future: [], dirty: true });
    },

    editContainer(mutator) {
      const path = get().path;
      get().edit((doc) => {
        const c = getContainer(doc, path);
        if (c) mutator(c);
      });
    },

    undo() {
      const { past, future, doc } = get();
      const prev = past[past.length - 1];
      if (!prev) return;
      const path = getContainer(prev, get().path) ? get().path : [];
      set({ doc: prev, past: past.slice(0, -1), future: [doc, ...future], dirty: true, path, selection: null });
    },

    redo() {
      const { past, future, doc } = get();
      const next = future[0];
      if (!next) return;
      const path = getContainer(next, get().path) ? get().path : [];
      set({ doc: next, past: pushHistory(past, doc), future: future.slice(1), dirty: true, path, selection: null });
    },

    setPath(path) {
      if (getContainer(get().doc, path)) set({ path, selection: null });
    },

    select(selection) {
      set({ selection });
    },

    addComponent(ref, position) {
      const manifest = get().registry.get(ref);
      if (!manifest) return null;
      let id: string | null = null;
      const atRoot = get().path.length === 0;
      get().editContainer((c) => {
        const node = newNode(manifest, itemIds(c));
        id = node.id;
        c.nodes.push(node);
        c.layout[node.id] = { x: Math.round(position.x), y: Math.round(position.y) };
        // The first entrypoint component of an architecture becomes its entrypoint: without one the saved version
        // cannot run, and the canvas offers no other place to declare it.
        if (atRoot && manifest.category === "entrypoint") declareEntrypoint(c as StackSpec, node.id, manifest);
      });
      if (id) set({ selection: { kind: "item", id } });
      return id;
    },

    addTemplate(template, position) {
      let id = "";
      get().editContainer((c) => {
        const inst = instantiateTemplate(template, itemIds(c));
        id = inst.id;
        c.subgraphs.push(inst);
        c.layout[inst.id] = { x: Math.round(position.x), y: Math.round(position.y), collapsed: true };
      });
      set({ selection: { kind: "item", id } });
      return id;
    },

    connect(source, target) {
      const container = getContainer(get().doc, get().path);
      if (!container) return null;
      const check = checkConnection(container, get().registry, source, target);
      if (!check.ok || !check.kind) return null;
      let id: string | null = null;
      get().editContainer((c) => {
        id = addEdge(c, source, target, check.kind!).id;
      });
      return id;
    },

    removeItems(ids) {
      if (!ids.length) return;
      const atRoot = get().path.length === 0;
      get().editContainer((c) => {
        ids.forEach((id) => removeItem(c, id));
        if (atRoot) dropEntrypoints(c as StackSpec, new Set(ids));
      });
      set({ selection: null });
    },

    removeEdges(ids) {
      if (!ids.length) return;
      const drop = new Set(ids);
      get().editContainer((c) => {
        c.edges = c.edges.filter((e) => !drop.has(e.id));
      });
      set({ selection: null });
    },

    beginDrag() {
      if (!get().dragOrigin) set({ dragOrigin: get().doc });
    },

    moveItem(id, position) {
      // Live drag updates bypass history; endDrag records one entry.
      const doc = structuredClone(get().doc);
      const c = getContainer(doc, get().path);
      if (!c) return;
      const prev = c.layout[id];
      c.layout[id] = { ...prev, x: Math.round(position.x), y: Math.round(position.y) };
      set({ doc, dirty: true });
    },

    endDrag() {
      const origin = get().dragOrigin;
      if (origin && JSON.stringify(origin) !== JSON.stringify(get().doc)) {
        set({ past: pushHistory(get().past, origin), future: [] });
      }
      set({ dragOrigin: null });
    },

    updateNode(id, mutator) {
      get().editContainer((c) => {
        const n = c.nodes.find((x) => x.id === id);
        if (n) mutator(n);
      });
    },

    updateSubgraph(id, mutator) {
      get().editContainer((c) => {
        const s = c.subgraphs.find((x) => x.id === id);
        if (s) mutator(s);
      });
    },

    setReport(report, extra = []) {
      set({ report, extraDiagnostics: extra });
    },

    markSaved(doc) {
      // Keep local history; adopt server-normalized identity fields only.
      set({ doc: { ...get().doc, metadata: { ...get().doc.metadata, ...doc.metadata } }, dirty: false });
    },
  }));
}

export type EditorStore = ReturnType<typeof createEditorStore>;
