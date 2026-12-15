# ADR-0056: Tenant switch in the studio

- Status: accepted
- Date: 2026-12-15
- Completes: ADR-0032 phase A4 (with ADR-0054 sign-in and ADR-0055 members)

## Context
A person may have roles in several tenants (for example, a consultant serving two clients on one installation). The API
already serves them: every request may name its tenant in `X-Iakare-Tenant`. It is checked against the person's
memberships on every request: 403 when they have no role there, 400 when they have several tenants and name none. The
studio, however, always sent the first tenant in alphabetical order, so the others were out of reach.

## Decision
- **No server-side tenant in the session.**
  - The browser session (ADR-0054) stays the person's. Each request names its tenant, exactly as for bearer tokens, and
    the API keeps checking it against memberships on every request.
  - Nothing new has to be kept in step when a role is removed. A request naming a tenant the person has left gets 403.
- **`GET /auth/me`** honours `X-Iakare-Tenant`: it answers with that tenant and that tenant's roles, or falls back to
  the first one when the person has no role there. It adds `tenantNames` (id → display name), limited to the person's
  own tenants.
- **Studio.**
  - The account bar shows a tenant selector when the person has more than one tenant.
  - Choosing one stores it in this browser, keyed by the person's user id, so another person on the same browser
    starts at their own first tenant. Then the studio reloads at home, because projects, designs, runs and keys all
    belong to one tenant. Unsaved edits are confirmed first and stay in the local autosave.
  - On load, the studio asks `/auth/me` once and, if a remembered tenant is still one of the person's, asks again with
    it. A remembered tenant they no longer belong to is forgotten.
  - Every later request carries the chosen tenant.
- **Empty tenant.** A person whose role cannot create projects (viewer, operator) in a tenant with no project now sees
  "No projects here yet", and who can create the first one. Before, the studio's attempt to create a default project
  failed with 403, shown as "Cannot reach the API". A 401 or 403 at start-up is now titled "No access", not a network
  error.

## Consequences
- A person in several tenants works in each one from the same session. The audit log records each action in the tenant
  it was taken in, as before.
- Two browser tabs may be in different tenants only until either reloads. The choice is per browser, not per tab.
- Local mode is unchanged: one tenant, no selector.
