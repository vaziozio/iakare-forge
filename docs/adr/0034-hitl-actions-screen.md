# ADR-0034: HITL actions: one screen for work that waits on a person (golden-set review first)

- Status: accepted
- Date: 2026-12-11

## Context
ADR-0030 keeps generated golden-set cases labelled *AI · not reviewed* until a person edits or approves them, and an
evaluation run records how many unreviewed cases it used. The review itself happens inside the golden-set editor:
Run panel → Evaluate → Golden set, one stack at a time, and only while generating or importing. A dataset that was
saved unreviewed has no place where someone is asked to review it. The IMDb case saved 23 generated cases and ran
three evaluations on them with no review (evidence LOG, step 20).

Other work also waits on a person:
- deployment plan approval (ADR-0028);
- confirmations of write tools (ADR-0017);
- later, human handoff (BACKLOG M5-3).

Each of these lives where it happens, which is right for the person doing that task. Nobody sees all of them in one
place, though.

## Decision
A screen of its own, **HITL actions**, opened from the home screen and from the editor's *More* menu (deep link
`#hitl`). It is independent of the canvas: it lists work across every project and stack of the tenant, and nothing
on it runs anything.

### Queue
`GET /api/v1/review/queue` returns the items that wait on a person. The first kind is `golden_set`: the latest version
of each dataset (per stack and name) that still has generated, unreviewed cases. Each item carries:
- project, stack and dataset (name, version);
- the number of cases and how many are unreviewed.

Older versions are not listed: a newer version supersedes them.

### Review
- `GET /api/v1/review/golden-sets/{datasetId}` returns the cases with the stack and project they belong to.
- Each case can be approved, edited (question, expected answer, relevant documents, asked by) or rejected. Editing
  counts as a review, as in ADR-0030; the same helpers are used, so the two screens agree.
- **Source check.** `GET /api/v1/review/golden-sets/{datasetId}/sources?caseId=` returns the passages of the case's
  relevant documents that contain its expected text (`answerContains`, otherwise the expected answer). Rules:
  - Only documents the reviewer's principal may read are searched; the rest are counted, never shown.
  - The search is plain case-insensitive matching on the indexed chunks. No model is called and nothing leaves the
    platform.
  - When no passage contains the expected text, the screen says so. That is the signal of a wrong label that this
    screen exists to catch.

### Saving
- Datasets stay immutable (ADR-0018). *Save as vN+1* writes the reviewed cases as a new version under the same name,
  through the existing upload route (`POST /stacks/{id}/eval/datasets?format=json`). That route validates the cases,
  audits `eval.dataset` and keeps the content hash.
- Rejected cases are left out of the new version.
- The previous version and the runs that used it are unchanged.

### Out of scope (listed on the screen as not yet included)
- Deployment approvals and tool confirmations stay where they are today. Each would join the queue as a new kind, with
  its own binding rules: a plan hash, or arguments plus a principal.
- Assignment, comments and due dates: there is no user model until M5-A2.

## Consequences
- Reviewing a saved dataset no longer requires opening the editor that generated it.
- The queue is read-only and computed from the datasets: no new table and no migration.
- The reviewer's principal is still the trusted `X-Iakare-Principal` header (M2-F1). Until M5-A2, *reviewed* means
  "someone with access to this studio approved it". The case does not record who approved it.
- The source check finds exact text only. A label that is right but worded differently from every passage is flagged,
  and the reviewer decides.
