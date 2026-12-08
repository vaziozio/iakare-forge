# 06 — Prompt for Codex / Claude Code

You are a senior product engineer implementing an additive experience expansion of the existing IAkare Forge repository.

## Mission

Introduce an optional Engineering Workspace that makes Forge feel like an AI Engineering Control Plane inspired by declarative infrastructure and internal developer platforms (Terraform, Pulumi, CUE, Backstage). The existing canvas remains exactly as it is. The new screens provide complementary architecture, resource, contracts, policies, validation and operational evidence perspectives. This is a UI/UX evolution, NOT a backend or runtime rewrite.

Read the entire plan in this directory in order. In a conflict, prioritize the preservation requirement in `03_INTEGRATION_AND_SAFETY.md` and the user's explicit instruction: **maintain everything already created exactly as it is.**

## Hard constraints

- Do not rewrite, refactor, move, rename or alter any existing implementation. Preserve existing routes, UI, canvas, state, runtime, APIs, database, auth, integrations, tests, configuration and dependencies.
- Do not overwrite changes already present in the worktree; do not use destructive git operations. No push, commit or branch creation unless requested.
- New modules, files and tests only by default. If existing routing/navigation files require edits, list the minimal diff and request explicit approval for those files. Until approved, build an isolated workspace using an existing extension point if available; otherwise deliver module and wiring instructions without silently changing the base.
- Read existing data through authorized read-only interfaces. No new writes, engine, scheduler, policy enforcement, deploy mechanism, external API calls or automatic provider actions.
- Do not invent capabilities. Distinguish `Connected`, `Derived`, `Not connected`, `Unavailable`, `Forbidden` and `Example only`. Never show fake green statuses, fabricated metrics or fictional project history as real.
- Do not expose secrets or access data outside existing permissions. Avoid sending sensitive payloads to the browser. Use explicit allowlists for view-model fields.
- Use existing design system and conventions. No global styles or new dependencies unless separately approved. Do not change landing page, existing README, logo or brand automatically.

## Execution protocol

1. Audit first, read-only: inspect repository instructions, actual framework/routes, baseline tests, design system, data sources, current canvas and auth. Record `git status --short`, baseline commit, and pre-existing changes. Do not fix unrelated issues.
2. Produce an integration map listing every planned screen, actual data source, permission boundary, and fallback. Identify extension points and candidate files for minimal wiring; distinguish verified from unknown.
3. Implement Phase 1 (Overview, Architecture, Catalog and shell) using only new files and existing supported interfaces. Use real data where safe; otherwise display accurate fallback states. Reuse existing components without changing them.
4. Add Phase 2 (Contracts, Policies, Validation) without inventing a contract validator or policy engine. Expose available evidence and gaps. Add isolated tests.
5. Add Phase 3 screens only where meaningful: Runtime, Deployments, Evaluation, Observability, Cost, Change History. If sources do not exist, use a clearly marked planned state rather than building backend services. Keep shallow concept-only screens out of the core navigation if appropriate.
6. Validate after each phase: baseline tests, new tests, read-only behavior, accessibility, no secret exposure, git diff preservation. Stop on regressions introduced by new code and fix only new code. Report pre-existing failures separately.
7. Produce delivery report including file inventory, test commands/results, screenshots if feasible, source evidence, unavailable capabilities, and exact integration blockers. Do not claim fully functional navigation when wiring is not approved or tested.

## UX priorities

The canvas is one interface, not the system's identity. Make architecture/resources/contracts/evidence the primary engineering workspace mental model. Use English labels. Keep the current application route and default UX unchanged. Provide a direct link to the existing canvas only if the target route is verified. All operations are read-only unless they are existing navigation actions; no new execution semantics.

## Acceptance checklist

- Existing experience and files preserved; approved wiring exceptions documented.
- New screens are isolated and use real sources or explicit empty states.
- Policy declaration, enforcement and test evidence are not conflated.
- Configuration views are labeled accurately (native config vs derived projection vs future manifest).
- No fake metrics, no unsafe export, no cross-project leakage, no unintended writes.
- Baseline and new tests executed where possible; limitations reported.
- No backend refactor or new platform engine.

Begin with the read-only audit. Then proceed through additive work that respects these constraints. If a step is blocked by a required modification to existing code, continue independent new-file work, document the blocker, and ask for approval only for the minimal integration diff. Do not treat the blocker as permission to alter the existing system.
