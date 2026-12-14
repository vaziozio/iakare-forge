# ADR-0046: A project's release policy gates the release

- Status: accepted
- Date: 2026-12-14

## Context
ADR-0028 releases a version through plan → approval bound to the hash → apply → verify. The plan checks that the
version's dependencies answer: credentials, models, tool servers with pinned schemas, the index. It did not check
whether the version is any good. A version that failed its evaluation, or was never evaluated, could be released with
two clicks, and the person approving the hash saw no evidence of quality.

The evaluation gate (ADR-0018) did not close that gap on its own:
- its policies are chosen by whoever starts the run, so a run with `passRate >= 0` passes;
- a run may cover a subset of the cases (tags), or use a golden set no person reviewed (ADR-0030);
- nothing tied a run's verdict to a release.

## Decision
- **A release policy per project**, set by the project's admins (`project:manage`), stored on the project
  (`projects.release_policy`, migration 0017):
  - `checks`: gate policies (ADR-0018 syntax), with no target: they apply to the version being released;
  - `maxEvidenceAgeDays` (default 14): older evidence is `stale`;
  - `datasets`: optionally, per design, the golden set its evidence must come from;
  - `mode` (default `block`): `block` stops the approval without passing evidence; `warn` puts the same verdict and
    reasons in the plan and leaves the decision to the approver (a team adopting the gate, or one that accepts the
    risk);
  - `requireReviewedDataset` (default `true`): `false` lets AI-generated cases nobody reviewed count as evidence; the
    plan then says how many there were.

  It is not part of the design: whoever edits a version or runs its evaluation must not be able to lower the bar in
  the same change. `GET /api/v1/projects/{id}/release-policy` (any role in the project), `PUT` and `DELETE` (admins,
  audited).
- **Evidence.** When the project has a policy, the plan looks up the version's latest *qualifying* evaluation:
  - finished (`succeeded`), with no tag filter: every case ran;
  - on the **latest** version of one of the design's datasets (the one the policy names, if any). A new version of
    the golden set asks for a new evaluation;
  - that dataset version has no AI-generated case left unreviewed, unless the policy allows them;
  - the version is one of the run's targets, in this design.

  The plan gates that target's stored results again **with the policy's checks**, not the run's own policies, and
  records the evidence: run, dataset name, version and hash, cases, when it ran, until when it is valid, and each
  check with the measured value. Missing evidence never passes.
- **Blocker.** With a `block` policy, a status other than `pass` (`fail`, `insufficient`, `missing`, `stale`) is a
  blocker: the plan cannot be approved, as with a credential that is not set. The reason names the failed check or
  why no evaluation qualified. With a `warn` policy the same reason is a note of the plan, not a blocker.
- **The evidence is part of the hash.** A newer qualifying evaluation, a new dataset version, a changed policy or the
  evidence going stale changes the recomputed plan. An approved plan is then invalidated at apply ("the quality
  evidence or the release policy changed") and must be planned again.
- **Override, audited.** A hotfix or a rollback may have to go out without passing evidence. `POST /plans` takes
  `gateOverride: {reason}` (10–300 characters), accepted only from a project admin (403 otherwise, even for an
  operator who may deploy). The plan records who and why in its `quality` section and hash, the quality blocker is
  waived, and the audit event carries the reason. Other blockers (credentials, the same release) are never waived.
- **No policy, no gate.** A project without a policy keeps ADR-0028's behaviour; the plan says so
  (`quality.status: not_required`). Turning the gate on is the admin's decision, so existing installations do not stop
  releasing on upgrade.
- `PLAN_VERSION` becomes `deploy-v2`. Plans made before keep their body; they are recomputed with the new shape on
  approve or apply, so an open v1 plan is invalidated once and planned again.

## Consequences
- The release becomes the end of the chain "golden set reviewed → evaluation → gate → approval": the approver sees
  the evidence next to the hash.
- A release needs an evaluation of that exact version: a version saved after the evaluation has none until it is
  evaluated. That costs an evaluation per release candidate.
- The check is on stored results; it does not run anything. A provider outage during the evaluation counts as the
  run recorded it.

## Not in this ADR
- Requiring a minimum share of human-written cases, or a second reviewer of the golden set.
- Comparing the candidate with the current release (no regression against it): the policy states absolute bars.
- Online quality after the release (ADR-0021 scores) as a condition to keep it.
- Per-environment policies: there is one environment, `local` (ADR-0028).
