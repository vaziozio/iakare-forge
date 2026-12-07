import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";
import { memo } from "react";
import type { ResolvedPort } from "../ir/graph";
import type { ComponentManifest, IRNode, NodeState, SubgraphInstance } from "../ir/types";

export interface ComponentNodeData extends Record<string, unknown> {
  item: IRNode;
  manifest?: ComponentManifest;
  ports: ResolvedPort[];
  state?: NodeState;
  diagnostics: number;
}

export interface SubgraphNodeData extends Record<string, unknown> {
  item: SubgraphInstance;
  ports: ResolvedPort[];
  state?: NodeState;
  diagnostics: number;
  innerCount: number;
  onOpen: (id: string) => void;
}

export type ComponentFlowNode = Node<ComponentNodeData, "component">;
export type SubgraphFlowNode = Node<SubgraphNodeData, "subgraph">;

const STATE_LABEL: Record<NodeState, string> = {
  configured: "Configured",
  pending: "Pending",
  invalid: "Invalid",
  disabled: "Disabled",
};

function PortRows({ ports }: { ports: ResolvedPort[] }) {
  const inputs = ports.filter((p) => p.direction === "input");
  const outputs = ports.filter((p) => p.direction === "output");
  const rows = Math.max(inputs.length, outputs.length);
  return (
    <div className="ports">
      {Array.from({ length: rows }, (_, i) => {
        const inp = inputs[i];
        const out = outputs[i];
        return (
          <div className="port-row" key={i}>
            <div className="port in">
              {inp && (
                <>
                  <Handle
                    type="target"
                    position={Position.Left}
                    id={inp.id}
                    className={`handle kind-${inp.kind}${inp.resolved ? "" : " unresolved"}`}
                    title={`${inp.id}: ${inp.type} (${inp.kind}, ${inp.cardinality}${inp.required ? ", required" : ""})`}
                  />
                  <span>
                    {inp.id}
                    {inp.required && <b className="req">*</b>}
                  </span>
                </>
              )}
            </div>
            <div className="port out">
              {out && (
                <>
                  <span>{out.id}</span>
                  <Handle
                    type="source"
                    position={Position.Right}
                    id={out.id}
                    className={`handle kind-${out.kind}${out.resolved ? "" : " unresolved"}`}
                    title={`${out.id}: ${out.type} (${out.kind})`}
                  />
                </>
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}

function StateBadge({ state, diagnostics }: { state?: NodeState; diagnostics: number }) {
  return (
    <span className={`badge state-${state ?? "unknown"}`} title={`${diagnostics} diagnostics`}>
      {state ? STATE_LABEL[state] : "Not validated"}
    </span>
  );
}

export const ComponentNode = memo(function ComponentNode({ data, selected }: NodeProps<ComponentFlowNode>) {
  const { item, manifest, ports, state, diagnostics } = data;
  return (
    <div className={`flow-node cat-${manifest?.category ?? "unknown"} ${selected ? "selected" : ""} st-${state ?? "unknown"}`}>
      <div className="flow-node-header">
        <div className="title">{item.label || manifest?.displayName || item.componentRef}</div>
        <div className="subtitle">
          <code>{item.id}</code> · {manifest?.category ?? "unknown component"}
        </div>
        <div className="badges">
          <StateBadge state={state} diagnostics={diagnostics} />
          {manifest && !manifest.executable && (
            <span
              className="badge planned"
              title={`No runtime adapter yet${manifest.targetMilestone ? ` (target ${manifest.targetMilestone})` : ""}`}
            >
              {manifest.status}
            </span>
          )}
          <span className="badge mode">{item.deploymentMode}</span>
        </div>
      </div>
      <PortRows ports={ports} />
    </div>
  );
});

export const SubgraphNode = memo(function SubgraphNode({ data, selected }: NodeProps<SubgraphFlowNode>) {
  const { item, ports, state, diagnostics, innerCount, onOpen } = data;
  return (
    <div className={`flow-node subgraph ${selected ? "selected" : ""} st-${state ?? "unknown"}`} onDoubleClick={() => onOpen(item.id)}>
      <div className="flow-node-header">
        <div className="title">▣ {item.label || item.id}</div>
        <div className="subtitle">
          <code>{item.id}</code> · subgraph · {innerCount} components
        </div>
        <div className="badges">
          <StateBadge state={state} diagnostics={diagnostics} />
          {item.templateRef && <span className="badge mode">{item.templateRef}</span>}
        </div>
      </div>
      <PortRows ports={ports} />
      <button className="expand nodrag" onClick={() => onOpen(item.id)} title="Open subgraph (double-click)">
        Expand ▸
      </button>
    </div>
  );
});

export const nodeTypes = { component: ComponentNode, subgraph: SubgraphNode };
