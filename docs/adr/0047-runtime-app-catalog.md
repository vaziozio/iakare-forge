# ADR-0047: The runtime lists released apps for channels

- Status: accepted
- Date: 2026-12-14

## Context
A company's own systems (a chat, a portal, a back office) call an app through
`POST /runtime/v1/apps/{id}/invoke`. To offer the apps a team builds in the Forge, such a system had to know each
app's id in advance and which session values to send. Examples are the employee in the expense example and the
customer's phone in the booking example. The only way to learn them was to read the design. Every new app meant new
code in every channel.

## Decision
- **`GET /runtime/v1/apps`** lists the apps the caller may run:
  - **only apps with a release** (ADR-0028) in active projects (ADR-0036);
  - only where the caller has `stack:run` (ADR-0031 roles), and in the caller's tenant only.

  A channel offers what was planned, approved and applied, never a draft. A version saved after the release does not
  change the listing or what the channel gets until it is released too.
- Each entry carries:
  - the id, name, project and released revision, the release status and its time (UTC);
  - the `invokeUrl`;
  - `runnable`, with the reason when the released version no longer compiles;
  - **`sessionValues`**, which the channel must send;
  - `confirmTools`, the writes the agent proposes and the user confirms.
- **`sessionValues` is read from the released version:**
  - every `session.*` source of a toolkit's `boundArguments` is required, because a bound tool call is refused
    without it;
  - the long-term memory's `subjectKey` is optional, because without it the memory is not used.

  Each value lists what uses it, so the channel can explain why it asks. The model never sees these values; the
  channel knows them (who is signed in, the customer's phone) and the platform binds them.
- Permission `tenant:read`, the same as other tenant-wide listings, filtered per project with `stack:run`.

## Consequences
- A channel builds its menu and its session fields from the catalog: a new released app shows up with no code change.
  `examples/integration-app` is such a channel, outside the Forge.
- Channels still authenticate as an end user (OIDC token, or the development header in `local` auth mode). Keys per
  application, for server-to-server integration, are still missing. The catalog is ready for them: a key would list
  the apps it is scoped to.
- One environment (`local`) is listed, as releases have only that one (ADR-0028).
