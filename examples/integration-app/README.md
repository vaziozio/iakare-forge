# Integration app: a company chat outside the Forge

A small app that plays the part of a company's own system using what the team released in the Forge (ADR-0047). It
never talks to a model and holds no provider key: the Forge runs the apps.

```
browser (index.html)  ──►  this backend (server.py, :8099)  ──►  Forge  GET  /runtime/v1/apps
   menu + chat                knows who is signed in               POST /runtime/v1/apps/{id}/invoke
```

- **The menu comes from the Forge.** The backend lists the released apps; the page refreshes the list every 5 s. A
  design without a release is not listed. A version saved after the release does not change what the chat gets until
  it is released.
- **The session fields come from the design.** Each app says which session values it needs (an employee id, a
  customer's phone), read from the released version's bound tool arguments; the page shows one field per value.
  These values go to the tools, never to the model.
- **Server to server.** The browser talks only to this backend. The backend keeps the conversation's `sessionId`,
  names the signed-in user and relays Confirm/Decline on an action the agent proposed. The browser gets the answer,
  the citations and the action to confirm, never run ids, spans or token counts. The log has method and path only,
  never message text.

## Run
Standard library only (Python 3.11+). With the Forge API on `127.0.0.1:8001` in `local` auth mode:

```
python examples/integration-app/server.py          # FORGE_URL=http://127.0.0.1:8001 PORT=8099 by default
```

Open http://127.0.0.1:8099. The apps' own dependencies must be up: the booking example's MCP server for the salon, and
the expenses example's ERP and receipt parser for the expense claims (see their READMEs).

## Try it
1. In the Forge, open a design, save a version, then in **Run → Release** plan it and approve the hash. If the project
   has a release policy (ADR-0046), the version needs a passing evaluation first, or a policy in `warn` mode.
2. Within 5 s it shows up in the chat's menu ("New assistant available").
3. Choose it, check the session fields, and talk. When the agent proposes a write, Confirm or Decline it.

## Limits
- **Authentication.** The Forge has no application keys yet. The backend names the end user with the development
  header `X-Iakare-Principal`, which only a Forge in `local` auth mode accepts. With keys, `forge()` in `server.py`
  sends the key; the rest stays as it is.
- Example only: no sign-in of its own (the user is a text field), conversations live in the page, one environment
  (`local`).
