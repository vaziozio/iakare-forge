# ADR-0055: Members screen: roles granted and removed in the studio

- Status: accepted
- Date: 2026-12-15
- Implements: ADR-0032 phase A4 (the members screen; sign-in is ADR-0054)

## Context
Since ADR-0054 people sign in to the studio, but a role could only be granted on the server with
`python -m iakare_api.dbadmin grant`, by subject. An administrator had no way to see who has which role, nor to give or
remove one without a shell on the API host.

## Decision
- **API** under `/api/v1/members`, behind a new permission `members:manage`. It is tenant-wide and granted only to
  admins of every project, like `secrets:manage`.
  - `GET` returns:
    - every person with a role in the tenant, their roles (project, who granted, when), and their last studio sign-in;
    - the tenant's projects;
    - in OIDC mode on an installation with a single tenant, the people who signed in and have no role yet ("waiting").
      With several tenants this list is not shown, since `users` has no tenant and it would reveal other tenants' people.
  - `POST {email | userId, role, projectId | null}` gives a role. It is idempotent: an existing grant is returned with
    `created: false`.
  - `DELETE /{membershipId}` removes one role.
  - Grants and removals are audited (`membership.grant`, `membership.revoke`) with the admin as actor, as `dbadmin`
    does with actor `dbadmin`. Roles are read on every request, so a change applies at the person's next request.
- **A role goes only to a person who has signed in once.**
  - There are no invitations by email ahead of time, so a typo or a look-alike address cannot hand a role to whoever
    registers it later.
  - The person signs in, sees "no role yet", and the admin finds them in the waiting list or by the exact email their
    identity provider gave (case ignored).
  - An email the provider marks `email_verified: false` is no longer stored, so nobody can claim someone else's
    address to be picked.
  - When two people share an email, the API answers 409 and the admin picks by user id.
- **The last admin of every project cannot be removed** (409). A tenant always keeps someone who can manage members and
  secrets. An admin may remove their own role while another remains.
- **Local mode** has one user, admin of everything: the list is empty and a grant answers 409.
- **Studio.**
  - A *Members* link in the account bar, shown only to admins of every project, opens the screen (`#members`).
  - The screen holds:
    - a form to give a role: the person, the role with what it allows, and every project or one;
    - the waiting list with *Give a role*;
    - the table of people with their roles, each removable after a confirmation.
- `dbadmin grant` stays: it creates the first admin, and it can grant by subject before anyone signs in.

## Consequences
- An admin of every project can manage members without server access; every change is in the audit log.
- Someone given a role must sign in once before being added. The screen says so.
- With several tenants on one installation, people are found only by email or id, not listed while waiting.
- Not done:
  - a tenant switch for a person in several tenants (done in ADR-0056);
  - a project admin managing members of their own project (only tenant-wide admins do);
  - removing a person entirely (their `users` row stays, with no role).
