# ADR-0048: A project's quality screen, and golden-set versions set aside instead of deleted

- Status: accepted
- Date: 2026-12-14

## Context
ADR-0046 made a passing evaluation on a reviewed golden set the condition of a release. The facts behind that decision
were stored, but scattered and partly unreadable in the studio:
- the golden sets lived per design, in a dropdown of the Run panel;
- an approved golden set left the review queue (ADR-0034), and nothing opened it again;
- a run listed its failed cases only;
- who saved a version and who started a run was only in the audit log, which the studio does not show.

Golden-set versions are immutable and never deleted (ADR-0018); every evaluation run and its per-case results are kept.
A team that outgrows a version (wrong expectations, a superseded policy) had no way to set it aside except uploading
another version over it.

## Decision
- **`GET /api/v1/projects/{id}/quality`** (any role in the project; read only) returns:
  - the release policy;
  - per design, its release, with who approved it, the quality status and the evidence its plan carried (or the
    override and its reason);
  - every golden set of the project with **every version**: status, cases, review state, who saved it and when (from
    the audit log), status changes with their reason, and how many evaluations used it;
  - the project's evaluation runs, newest first (up to 200): golden-set version, versions tested with cases passed,
    the run's own gate, who started it, and the releases that relied on it.

  Case contents and per-case results come from the existing dataset and run routes.
- **A golden-set version is `active` or `inactive`** (`eval_datasets.status`, migration 0018). `PATCH
  …/eval/datasets/{id}` `{status, reason?}` changes it; it is audited (`eval.dataset.status`). An inactive version:
  - is kept and readable, and can be exported;
  - cannot be evaluated: starting a run on it answers 409;
  - is never release evidence: the plan uses the newest **active** version of each golden set;
  - leaves the review queue.

  Nothing is ever deleted, and `active` brings a version back.
- **Project admins only** (`project:manage`). Setting the newest version aside makes an older one the release bar,
  which is a change of the bar: the same people who set the release policy (ADR-0046) decide it. An approved plan
  whose evidence changes this way is invalidated, as for any change of evidence.
- **The Quality screen** (home, editor menu, `#quality`) shows the above:
  - per golden set: its versions, with "View cases" and the admin's "Set aside" or "Make active";
  - its evaluations: every case of a run with ✓ or ✕ and the reasons, and the gate checks;
  - the releases and their evidence.

  The Evaluate dropdown lists active versions only.

## Consequences
- What an approver relied on can be read back: the golden-set version, the evaluation, who reviewed and saved it, and
  who approved the release.
- "Saved by" is the person whose upload created the version. A reviewed version is saved by the reviewer, through the
  review screen; the case-level `reviewed` flag still does not say who reviewed each case.
- Not covered: deployment approvals and audit events beyond these, which still have no screen of their own.
