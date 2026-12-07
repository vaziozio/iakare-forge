# ADR-0004: Subgraph instances carry their internal graph

- Status: accepted
- Date: 2026-12-07

## Context
Spec 13: subgraph instances reference a pinned template, but the user must be able to expand and edit internal nodes.

## Decision
- A `SubgraphInstance` contains `id`, optional `templateRef` (`name@version`, provenance only), `publicPorts`,
  `parameters`, `parameterBindings`, inline `nodes`, `edges`, nested `subgraphs` and its own `layout`.
- Templates are registry data (`registry/templates/*.json`) and are copied into the stack on instantiation; the stack
  stays self-contained and reproducible without the registry template.
- Outer edges target `{node: <subgraphId>, port: <publicPortId>}`.
- Flattening qualifies inner IDs as `<subgraph>/<inner>` and keeps a source map. Input public ports may fan out to
  several inner ports; output public ports map to exactly one.
- Parameter binding values are written into inner node config at flatten time; a different explicit inner value is a
  warning (`subgraph.parameter_override_conflict`), binding wins.
- Nesting depth is capped (8) and cycles are impossible structurally (inline tree); duplicate IDs are rejected.

## Consequences
Template upgrades are explicit (future "upgrade instance" diff). Expanded/collapsed is UI-only state in `layout`.
