# ADR-0036: Inactive projects: hidden, never deleted

- Status: accepted
- Date: 2026-12-12

## Context
Trial runs leave projects behind: rehearsals of a demo, a recording started again, a scenario tried with another
model. They clutter the project list, the home page and the review queue. Deleting them is the wrong default:
- their runs, evaluations and audit events are evidence of what was measured;
- a deletion cannot be undone, and a project's stacks are referenced by runs, datasets and documents;
- the platform has no delete route today, and deleting rows by hand bypasses the audit log.

## Decision
A project has a `status`: `active` (the default) or `inactive`.

- **Hidden.** `GET /api/v1/projects` lists active projects only; `?includeInactive=true` lists all of them, each with
  its status. The home page and the review queue (HITL actions) build on these lists, so an inactive project and
  its golden sets disappear from both.
- **Nothing deleted.** Designs, revisions, documents, runs, datasets, evaluations and audit events stay. Direct
  links to a design (`#stack=<id>`) and the stack routes keep working.
- **Reversible.** `PATCH /api/v1/projects/{id}` with `{"status": "inactive" | "active"}`. It needs the new
  permission `project:manage`, held by an admin of the project. Each change writes an audit event,
  `project.deactivate` or `project.activate`.
- **Storage.** Migration 0012 adds `projects.status`, not null, default `active`. On PostgreSQL a check constraint
  limits the values; SQLite cannot add one to an existing table, so there the API's validation is the guard.

## Consequences
- Going forward, trial projects are made inactive instead of deleted.
- An inactive project still runs if called through the runtime: inactive is about visibility, not access. Blocking
  execution would be a separate decision (a "suspended" state).
- The web app has no button for it yet; the API is the way to change the status.
- Deleting a project, with its vectors in Qdrant, remains unsupported.
