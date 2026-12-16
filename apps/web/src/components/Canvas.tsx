import {
  Background,
  BackgroundVariant,
  Controls,
  MarkerType,
  ReactFlow,
  useReactFlow,
  type Connection,
  type Edge,
  type EdgeChange,
  type IsValidConnection,
  type NodeChange,
} from "@xyflow/react";
import { useCallback, useEffect, useMemo, useState, type DragEvent } from "react";
import { autoLayout, checkConnection, getContainer, itemPorts, positionOf, qualify } from "../ir/graph";
import type { EdgeKind } from "../ir/types";
import { editorStore, useEditor } from "../store";
import { readTheme } from "../theme";
import { nodeTypes, type ComponentFlowNode, type SubgraphFlowNode } from "./nodes";

export const DND_COMPONENT = "application/x-iakare-component";
export const DND_TEMPLATE = "application/x-iakare-template";

const EDGE_STYLE: Record<EdgeKind, React.CSSProperties> = {
  data: { stroke: "#4f8cff", strokeWidth: 2 },
  dependency: { stroke: "#a78bfa", strokeWidth: 1.8, strokeDasharray: "6 4" },
  control: { stroke: "#f59e0b", strokeWidth: 1.8, strokeDasharray: "2 4" },
  telemetry: { stroke: "#94a3b8", strokeWidth: 1.2 },
};

export function Canvas() {
  const doc = useEditor((s) => s.doc);
  const path = useEditor((s) => s.path);
  const registry = useEditor((s) => s.registry);
  const report = useEditor((s) => s.report);
  const selection = useEditor((s) => s.selection);
  const { screenToFlowPosition, fitView } = useReactFlow();
  const [hint, setHint] = useState<string | null>(null);
  // Controlled nodes must carry their measured size (minimap, fitView, selection box).
  const [measured, setMeasured] = useState<Record<string, { width: number; height: number }>>({});

  const container = getContainer(doc, path);
  const pathKey = path.join("/");

  // Entering or leaving a subgraph shows a different graph: re-fit once its nodes are measured.
  useEffect(() => {
    const t = setTimeout(() => void fitView({ padding: 0.2, duration: 200 }), 60);
    return () => clearTimeout(t);
  }, [pathKey, fitView]);

  const diagCount = useMemo(() => {
    const counts = new Map<string, number>();
    for (const d of report?.diagnostics ?? []) {
      if (d.severity === "info") continue;
      for (const n of d.nodeIds) counts.set(n, (counts.get(n) ?? 0) + 1);
    }
    return counts;
  }, [report]);

  const openSubgraph = useCallback((id: string) => editorStore.getState().setPath([...editorStore.getState().path, id]), []);

  const nodes = useMemo(() => {
    if (!container) return [];
    const fallback = autoLayout(container);
    const out: (ComponentFlowNode | SubgraphFlowNode)[] = [];
    for (const n of container.nodes) {
      const qid = qualify(path, n.id);
      out.push({
        id: n.id,
        type: "component",
        position: positionOf(container, n.id, fallback),
        measured: measured[qid],
        selected: selection?.kind === "item" && selection.id === n.id,
        data: {
          item: n,
          manifest: registry.get(n.componentRef),
          ports: itemPorts(container, n.id, registry),
          state: report?.nodeStates[qid],
          diagnostics: diagCount.get(qid) ?? 0,
        },
      });
    }
    for (const s of container.subgraphs) {
      const qid = qualify(path, s.id);
      out.push({
        id: s.id,
        type: "subgraph",
        position: positionOf(container, s.id, fallback),
        measured: measured[qid],
        selected: selection?.kind === "item" && selection.id === s.id,
        data: {
          item: s,
          ports: itemPorts(container, s.id, registry),
          state: report?.nodeStates[qid],
          diagnostics: diagCount.get(qid) ?? 0,
          innerCount: s.nodes.length + s.subgraphs.length,
          onOpen: openSubgraph,
        },
      });
    }
    return out;
  }, [container, path, registry, report, selection, diagCount, openSubgraph, measured]);

  const edges: Edge[] = useMemo(() => {
    if (!container) return [];
    const invalid = new Set((report?.diagnostics ?? []).filter((d) => d.severity === "blocker").flatMap((d) => d.edgeIds));
    return container.edges.map((e) => {
      const bad = invalid.has(qualify(path, e.id));
      return {
        id: e.id,
        source: e.source.node,
        sourceHandle: e.source.port,
        target: e.target.node,
        targetHandle: e.target.port,
        animated: e.kind === "telemetry",
        selected: selection?.kind === "edge" && selection.id === e.id,
        className: `edge-${e.kind}${bad ? " edge-invalid" : ""}`,
        style: bad ? { ...EDGE_STYLE[e.kind], stroke: "#ef4444" } : EDGE_STYLE[e.kind],
        markerEnd: { type: MarkerType.ArrowClosed, color: bad ? "#ef4444" : (EDGE_STYLE[e.kind].stroke as string) },
        label: e.kind === "data" ? undefined : e.kind,
        labelStyle: { fontSize: 10, fill: "#64748b" },
        labelBgStyle: { fill: "transparent" },
      };
    });
  }, [container, path, report, selection]);

  const onNodesChange = useCallback((changes: NodeChange[]) => {
    const st = editorStore.getState();
    const removed: string[] = [];
    const sizes: Record<string, { width: number; height: number }> = {};
    for (const ch of changes) {
      if (ch.type === "dimensions" && ch.dimensions) {
        sizes[qualify(st.path, ch.id)] = ch.dimensions;
      } else if (ch.type === "position") {
        if (ch.position) {
          if (ch.dragging) st.beginDrag();
          st.moveItem(ch.id, ch.position);
        }
        if (ch.dragging === false) st.endDrag();
      } else if (ch.type === "select" && ch.selected) {
        st.select({ kind: "item", id: ch.id });
      } else if (ch.type === "remove") {
        removed.push(ch.id);
      }
    }
    if (removed.length) st.removeItems(removed);
    if (Object.keys(sizes).length) setMeasured((m) => ({ ...m, ...sizes }));
  }, []);

  const onEdgesChange = useCallback((changes: EdgeChange[]) => {
    const st = editorStore.getState();
    const removed = changes.flatMap((c) => (c.type === "remove" ? [c.id] : []));
    if (removed.length) st.removeEdges(removed);
    const sel = changes.find((c) => c.type === "select" && c.selected);
    if (sel && sel.type === "select") st.select({ kind: "edge", id: sel.id });
  }, []);

  const isValidConnection: IsValidConnection = useCallback(
    (c) => {
      if (!container || !c.sourceHandle || !c.targetHandle) return false;
      return checkConnection(container, registry, { node: c.source, port: c.sourceHandle }, { node: c.target, port: c.targetHandle }).ok;
    },
    [container, registry],
  );

  const onConnect = useCallback(
    (c: Connection) => {
      if (!container || !c.sourceHandle || !c.targetHandle) return;
      const src = { node: c.source, port: c.sourceHandle };
      const tgt = { node: c.target, port: c.targetHandle };
      const check = checkConnection(container, registry, src, tgt);
      if (!check.ok) {
        setHint(check.reason ?? "Invalid connection");
        return;
      }
      editorStore.getState().connect(src, tgt);
      setHint(null);
    },
    [container, registry],
  );

  const onConnectEnd = useCallback(
    (
      _: unknown,
      state: {
        isValid: boolean | null;
        fromHandle: { nodeId: string; id?: string | null; type: string } | null;
        toHandle: { nodeId: string; id?: string | null } | null;
      },
    ) => {
      if (!container || state.isValid || !state.fromHandle || !state.toHandle?.id || !state.fromHandle.id) return;
      const from = { node: state.fromHandle.nodeId, port: state.fromHandle.id };
      const to = { node: state.toHandle.nodeId, port: state.toHandle.id };
      const [src, tgt] = state.fromHandle.type === "source" ? [from, to] : [to, from];
      const check = checkConnection(container, registry, src, tgt);
      if (!check.ok) setHint(`Connection rejected: ${check.reason}`);
    },
    [container, registry],
  );

  const onDrop = useCallback(
    (event: DragEvent) => {
      event.preventDefault();
      const position = screenToFlowPosition({ x: event.clientX, y: event.clientY });
      const ref = event.dataTransfer.getData(DND_COMPONENT);
      const tpl = event.dataTransfer.getData(DND_TEMPLATE);
      const st = editorStore.getState();
      if (ref) st.addComponent(ref, position);
      else if (tpl) {
        const template = st.templates.find((t) => `${t.id}@${t.version}` === tpl);
        if (template) st.addTemplate(template, position);
      }
    },
    [screenToFlowPosition],
  );

  return (
    <div className="canvas" onDragOver={(e) => e.preventDefault()} onDrop={onDrop}>
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onConnect={onConnect}
        onConnectEnd={onConnectEnd as never}
        isValidConnection={isValidConnection}
        onNodeDragStop={() => editorStore.getState().endDrag()}
        onPaneClick={() => editorStore.getState().select(null)}
        deleteKeyCode={["Delete", "Backspace"]}
        snapToGrid
        snapGrid={[10, 10]}
        minZoom={0.1}
        maxZoom={2.5}
        fitView
        colorMode={readTheme()}
      >
        <Background variant={BackgroundVariant.Dots} gap={20} size={1} />
        <Controls />
      </ReactFlow>
      {hint && (
        <div className="canvas-hint" role="status" onClick={() => setHint(null)}>
          {hint}
        </div>
      )}
      <Legend />
    </div>
  );
}

function Legend() {
  return (
    <div className="legend" aria-label="Edge legend">
      {(Object.keys(EDGE_STYLE) as EdgeKind[]).map((k) => (
        <span key={k}>
          <svg width="28" height="8">
            <line x1="0" y1="4" x2="28" y2="4" style={EDGE_STYLE[k]} />
          </svg>
          {k}
        </span>
      ))}
    </div>
  );
}
