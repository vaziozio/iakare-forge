"""Deterministic flattening of nested subgraphs with a source map (spec 13, ADR-0004)."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field

from evalmesh_core.harness.diagnostics import Diagnostic, make_diagnostic
from evalmesh_core.ir.models import Edge, EdgeKind, Node, PublicPort, StackSpec, SubgraphInstance

MAX_DEPTH = 8
SEP = "/"


@dataclass(frozen=True)
class FlatEndpoint:
    node: str  # qualified node id
    port: str


@dataclass
class FlatNode:
    qid: str
    node: Node
    path: tuple[str, ...]


@dataclass
class FlatEdge:
    qid: str
    source: FlatEndpoint
    target: FlatEndpoint
    kind: EdgeKind
    origin_edge: str  # qualified id of the authored edge


@dataclass
class FlatPublicPort:
    subgraph: str  # qualified subgraph id
    port: PublicPort
    endpoints: list[FlatEndpoint]


@dataclass
class FlatGraph:
    nodes: dict[str, FlatNode] = field(default_factory=dict)
    edges: list[FlatEdge] = field(default_factory=list)
    public_ports: list[FlatPublicPort] = field(default_factory=list)
    subgraphs: dict[str, SubgraphInstance] = field(default_factory=dict)
    diagnostics: list[Diagnostic] = field(default_factory=list)


def _q(prefix: str, local: str) -> str:
    return f"{prefix}{local}"


class _Flattener:
    def __init__(self) -> None:
        self.g = FlatGraph()

    def run(self, nodes: list[Node], edges: list[Edge], subgraphs: list[SubgraphInstance]) -> FlatGraph:
        self._level(nodes, edges, subgraphs, prefix="", path=(), depth=0)
        self.g.edges.sort(key=lambda e: e.qid)
        return self.g

    # Returns map: public port id -> (direction, endpoints) for the subgraph just flattened.
    def _level(
        self,
        nodes: list[Node],
        edges: list[Edge],
        subgraphs: list[SubgraphInstance],
        prefix: str,
        path: tuple[str, ...],
        depth: int,
    ) -> dict[str, dict[str, tuple[str, list[FlatEndpoint]]]]:
        seen: set[str] = set()
        for item_id in [n.id for n in nodes] + [s.id for s in subgraphs]:
            if item_id in seen:
                self.g.diagnostics.append(
                    make_diagnostic("graph.duplicate_id", f"Duplicate id '{_q(prefix, item_id)}'", node_ids=[_q(prefix, item_id)])
                )
            seen.add(item_id)
        edge_ids: set[str] = set()
        for e in edges:
            if e.id in edge_ids:
                self.g.diagnostics.append(
                    make_diagnostic("graph.duplicate_id", f"Duplicate edge id '{_q(prefix, e.id)}'", edge_ids=[_q(prefix, e.id)])
                )
            edge_ids.add(e.id)

        local_nodes = {n.id: n for n in nodes}
        for n in nodes:
            qid = _q(prefix, n.id)
            if qid not in self.g.nodes:
                self.g.nodes[qid] = FlatNode(qid=qid, node=n.model_copy(deep=True), path=path)

        # Flatten nested subgraphs first so their public ports can be resolved.
        sg_ports: dict[str, dict[str, tuple[str, list[FlatEndpoint]]]] = {}
        for sg in subgraphs:
            sg_qid = _q(prefix, sg.id)
            self.g.subgraphs[sg_qid] = sg
            if depth + 1 > MAX_DEPTH:
                self.g.diagnostics.append(
                    make_diagnostic("subgraph.depth", f"Subgraph '{sg_qid}' exceeds max depth {MAX_DEPTH}", node_ids=[sg_qid])
                )
                continue
            inner_prefix = sg_qid + SEP
            inner_ports = self._level(sg.nodes, sg.edges, sg.subgraphs, inner_prefix, (*path, sg.id), depth + 1)
            self._apply_bindings(sg, sg_qid, inner_prefix)
            sg_ports[sg.id] = self._public_ports(sg, sg_qid, inner_prefix, inner_ports)

        for e in edges:
            eq = _q(prefix, e.id)
            sources = self._resolve(e.source.node, e.source.port, "output", prefix, local_nodes, sg_ports, eq)
            targets = self._resolve(e.target.node, e.target.port, "input", prefix, local_nodes, sg_ports, eq)
            if sources is None or targets is None:
                continue
            multi = len(sources) * len(targets) > 1
            i = 0
            for s in sources:
                for t in targets:
                    qid = f"{eq}#{i}" if multi else eq
                    self.g.edges.append(FlatEdge(qid=qid, source=s, target=t, kind=e.kind, origin_edge=eq))
                    i += 1
        return sg_ports

    def _resolve(
        self,
        local_id: str,
        port: str,
        expected_dir: str,
        prefix: str,
        local_nodes: dict[str, Node],
        sg_ports: dict[str, dict[str, tuple[str, list[FlatEndpoint]]]],
        edge_qid: str,
    ) -> list[FlatEndpoint] | None:
        if local_id in local_nodes:
            return [FlatEndpoint(_q(prefix, local_id), port)]
        if local_id in sg_ports:
            mapping = sg_ports[local_id].get(port)
            if mapping is None:
                self.g.diagnostics.append(
                    make_diagnostic(
                        "edge.unknown_endpoint",
                        f"Edge '{edge_qid}' references unknown public port '{port}' of subgraph '{_q(prefix, local_id)}'",
                        edge_ids=[edge_qid],
                        node_ids=[_q(prefix, local_id)],
                    )
                )
                return None
            direction, endpoints = mapping
            if direction != expected_dir:
                self.g.diagnostics.append(
                    make_diagnostic(
                        "edge.direction",
                        f"Edge '{edge_qid}' uses {direction} public port '{port}' as {expected_dir}",
                        edge_ids=[edge_qid],
                        node_ids=[_q(prefix, local_id)],
                    )
                )
                return None
            return endpoints
        self.g.diagnostics.append(
            make_diagnostic(
                "edge.unknown_endpoint",
                f"Edge '{edge_qid}' references unknown node '{_q(prefix, local_id)}'",
                edge_ids=[edge_qid],
            )
        )
        return None

    def _public_ports(
        self,
        sg: SubgraphInstance,
        sg_qid: str,
        inner_prefix: str,
        inner_ports: dict[str, dict[str, tuple[str, list[FlatEndpoint]]]],
    ) -> dict[str, tuple[str, list[FlatEndpoint]]]:
        result: dict[str, tuple[str, list[FlatEndpoint]]] = {}
        inner_nodes = {n.id for n in sg.nodes}
        for pp in sg.publicPorts:
            if pp.id in result:
                self.g.diagnostics.append(
                    make_diagnostic("subgraph.public_port", f"Duplicate public port '{pp.id}' on '{sg_qid}'", node_ids=[sg_qid])
                )
                continue
            if pp.direction == "output" and len(pp.targets) != 1:
                self.g.diagnostics.append(
                    make_diagnostic(
                        "subgraph.public_port",
                        f"Output public port '{pp.id}' on '{sg_qid}' must map to exactly one internal port",
                        node_ids=[sg_qid],
                    )
                )
                continue
            endpoints: list[FlatEndpoint] = []
            ok = True
            for t in pp.targets:
                if t.node in inner_nodes:
                    endpoints.append(FlatEndpoint(_q(inner_prefix, t.node), t.port))
                elif t.node in inner_ports and t.port in inner_ports[t.node]:
                    nested_dir, nested_eps = inner_ports[t.node][t.port]
                    if nested_dir != pp.direction:
                        ok = False
                    endpoints.extend(nested_eps)
                else:
                    ok = False
                if not ok:
                    self.g.diagnostics.append(
                        make_diagnostic(
                            "subgraph.public_port",
                            f"Public port '{pp.id}' on '{sg_qid}' maps to unknown internal '{t.node}.{t.port}'",
                            node_ids=[sg_qid],
                        )
                    )
                    break
            if ok:
                result[pp.id] = (pp.direction, endpoints)
                self.g.public_ports.append(FlatPublicPort(subgraph=sg_qid, port=pp, endpoints=endpoints))
        return result

    def _apply_bindings(self, sg: SubgraphInstance, sg_qid: str, inner_prefix: str) -> None:
        for binding in sg.parameterBindings:
            if binding.parameter not in sg.parameters:
                self.g.diagnostics.append(
                    make_diagnostic(
                        "subgraph.binding",
                        f"Binding on '{sg_qid}' references undefined parameter '{binding.parameter}'",
                        node_ids=[sg_qid],
                    )
                )
                continue
            value = sg.parameters[binding.parameter]
            for target in binding.targets:
                node_id, key = target.split(".", 1)
                flat = self.g.nodes.get(_q(inner_prefix, node_id))
                if flat is None or flat.path[-1:] != (sg.id,):
                    self.g.diagnostics.append(
                        make_diagnostic(
                            "subgraph.binding",
                            f"Binding '{binding.parameter}' on '{sg_qid}' targets unknown node '{node_id}'",
                            node_ids=[sg_qid],
                        )
                    )
                    continue
                if value is None:
                    continue
                current = flat.node.config.get(key)
                if current is not None and current != value:
                    self.g.diagnostics.append(
                        make_diagnostic(
                            "subgraph.parameter_override_conflict",
                            f"Parameter '{binding.parameter}' overrides {flat.qid}.{key}",
                            node_ids=[flat.qid, sg_qid],
                        )
                    )
                flat.node.config[key] = copy.deepcopy(value)


def flatten(stack: StackSpec) -> FlatGraph:
    """Flatten a stack into qualified nodes/edges. Pure and deterministic."""
    return _Flattener().run(stack.nodes, stack.edges, stack.subgraphs)
