# Known issues and limitations

Status as of 2026-12-07 (M0 + M1).

## Product limitations (by design at this milestone)
- **Nothing executes.** All 27 registry components are `planned`; no runtime adapter exists. The UI shows this on every node
  and the validator emits `node.not_executable`. Plan/Apply buttons are disabled.
- **Wizard is rule-based** (ADR-0007): no LLM planner yet (M3). No planner model is called anywhere. The wizard does
  not estimate cost, latency or capacity.
- **Cost / capacity**: no estimates are shown. Pricing is "unknown" by design until a verified, dated price source exists.
- **Validation is structural only**: it is not evidence of runtime behaviour, latency, quality or cost.

## Security
- **No authentication in local mode.** Single tenant `local`. Compose binds ports to `127.0.0.1` only. Do not expose the
  API on a network until OIDC/RBAC (M5). Tenant scoping exists in every query and is tested at API level, not with RLS.
- Secret detection (inline secrets) is heuristic (key names + common token formats); it is a guard, not a guarantee.
- No secret backend yet: credential references (`secret://…`) are stored but never resolved.

## Technical debt
- TypeScript IR types are hand-maintained (`apps/web/src/ir/types.ts`) — BACKLOG M1-D1.
- Subgraph public ports / parameter bindings are not editable in the UI (YAML only) — M1-D2.
- No Playwright E2E in CI yet; UI flows were verified manually in a browser (see PROGRESS.md) — M1-D5.
- No Idempotency-Key handling on POST endpoints — M1-D6.
- Semantic hash does not inject schema defaults: `{}` and `{"x": <default>}` hash differently (ADR-0002).
- `window.prompt`/`confirm` are used for revision message and new-stack name.
- Auto-layout is a simple layered layout; large graphs place many sources in one column.
- `LICENSE` file not added yet: packages declare Apache-2.0 per the spec suggestion; the owner must confirm before release.

## Environment notes
- Local Node 24.11 is below jsdom 31's engine range; web tests run in the Node environment (pure logic), so jsdom is not used.
- `typescript` pinned to 6.0.3 (typescript-eslint 8.74 does not support TS 7 yet).
