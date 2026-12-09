# ADR-0028: Deployment plan, approval bound to its hash, and a local release

- Status: accepted
- Date: 2026-12-08

## Context
Specs 02, 03, 06, 14 and 18 ask for this flow: validate → plan → explicit approval of the exact plan hash → apply →
verify.

AGENTS.md: "Apply exige aprovação explícita vinculada ao hash do plano; nenhuma operação cloud implícita." Spec 06
adds three constraints for the MVP:
- operations are typed and ordered;
- nothing is deleted by default;
- the web server never gets the Docker socket.

Until now there was no "deployed" state: the runtime served the latest saved version of a stack, or one named in
the request. Saving a version changed what real users got, with no plan, no approval and no check that its
credentials, tool servers and index were reachable.

## Decision
**A release.** Each stack has one environment for now, `local`, and that environment has an *active release*: a
saved version that was planned, approved, applied and verified.
- A request that names no version is served by the active release.
- A stack that never had a release keeps the old behaviour (the latest saved version), and the runtime status says
  it is *unreleased*.
- Naming a version explicitly (the Run panel, evaluations) still works. A release changes the default, not what
  may be run.

**The plan** is a pure function in the core (`iakare_core.deploy`): from a saved version, the registry and the
observed context, it produces a `DeploymentPlan`.
- *Inputs:*
  - the version number and its semantic hash;
  - a snapshot hash of the registry manifests used;
  - the current release;
  - which credential references are set (presence only, never values);
  - the operator's trace export.
- *Typed operations, in order:*
  1. `connect_existing`, one per external dependency: the model, the embedding provider, the vector index, each
     MCP toolkit with its allowed tools and pinned schemas. Each has preconditions, for example "credential
     `secret://…` is set". These are checks: nothing is created.
  2. `configure_local`: make version N the active release of `local`. The plan records what it replaces (version
     M, or none). This is the only change applied.
  3. `verify`: probes after the switch.
- *Impact, shown before approval:*
  - what changes for requests;
  - which providers receive data;
  - write tools allowed with confirmation;
  - budgets;
  - the cost estimate, honestly ("not estimated before traffic"; per-run limits if set).
- *Hash:* SHA-256 of the canonical JSON of all of the above. A plan has no `delete` operation.

**Approval** is bound to the hash:
- `POST /plans/{id}/approve` must carry the hash shown. It records who approved and expires after one hour.
- At approval and again at apply, the plan is recomputed from the current state. If the hash differs (a new
  version, a credential removed, a toolkit changed, the release moved), the plan is **invalidated** and must be
  planned again, with the reasons listed.
- Approving or applying an invalidated, expired or already applied plan is refused.

**Apply** runs in the API process:
- Every step is recorded on an operation, with its outcome.
- Probes run first (`connect_existing`): credentials set, the model provider answers its model list (free), each
  MCP server lists the allowed tools with the pinned schema hashes, and the vector store answers.
- If a probe fails, the release is not switched and the operation is `failed`.
- Then the release switches.
- Then `verify`, which repeats the probes. A smoke request runs only if the user asks for one, because it calls
  the model and costs money. The result is `applied` (verified) or `degraded`; a degraded release stays active
  and shows what failed.
- Only one operation per stack and environment runs at a time.
- Applying the same approved plan again returns the same operation (idempotent).

**Rollback** is a new plan for the previous version, never automatic. The docs say external effects are not
reverted.

**CLI:**
- `iakare plan` prints the operations and the hash.
- `iakare apply --plan ID --hash H` approves that exact hash and applies it.
- `iakare verify --operation ID` repeats the checks.
- Exit codes: 0 applied, 1 failed or degraded, 2 usage error or a refused plan.

**Studio:** a Deploy panel shows the active release and the plan with its operations, impact and hash. It has
separate Approve and Apply steps, and shows the operation's steps.

## Not in this ADR
- Generating Docker Compose or OpenTofu to start services. Spec 06 places that in an isolated executor (V1),
  never in the API.
- More than one environment.
- Signed approvals. Approvals are tied to the acting principal, which is not authenticated until login (M5).

## Implementation notes (2026-12-08)
- Core: `iakare_core/deploy.py` (`build`, `plan_hash`, `changes`); API: `apps/api/iakare_api/runtime/deploy.py`,
  routes in `routers/deployments.py`; migration `0009` (tables `deployment_plans`, `deployment_operations`,
  `releases`); CLI `iakare plan | apply | verify` (`iakare_core/deploy_cli.py`).
- Differences from the decision above:
  - The studio has one action, *Approve and apply*. It is enabled only once the full plan hash has been typed,
    and the typed hash is what the approval sends. The API keeps approve and apply as two calls.
  - The smoke request is not offered yet: `verify` runs the probes only, and the plan says so.
  - "One operation at a time per stack and environment" is a check before the operation row is written, not a
    database lock. Two applies of two different plans that start in the same instant could both pass it; the
    unique `(stack_id, environment)` release row still leaves one release. Recorded in KNOWN_ISSUES.
- Probes use the version's own node configuration (credentials, base URL, allowed and pinned tools). A model that
  the provider does not list is a warning (some providers list only part of their catalogue), not a failure.
- Evaluations and plans still default to the latest saved version; the Run panel names the latest version
  explicitly and shows the release next to it.
