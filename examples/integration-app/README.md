# Integration app: a company chat outside the Forge

A small app that plays the part of a company's own system using what the team released in the Forge (ADR-0047). It
never talks to a model and holds no provider key: the Forge runs the apps.

```
browser (index.html)  ──►  this backend (server.py, :8099)  ──►  Forge  GET  /runtime/v1/apps
   menu + chat                knows who is signed in               POST /runtime/v1/apps/{id}/invoke
                                                                  PUT  /runtime/v1/apps/{id}/runs/{runId}/feedback
```

- **The menu comes from the Forge.** The backend lists the released apps; the page refreshes the list every 5 s. A
  design without a release is not listed. A version saved after the release does not change what the chat gets until
  it is released.
- **The session fields come from the design.** Each app says which session values it needs (an employee id, a
  customer's phone), read from the released version's bound tool arguments; the page shows one field per value.
  These values go to the tools, never to the model.
- **The conversation apart from its details.** The chat shows the answer without the `[1]` markers and lists its
  sources below it. The **Details** panel shows how the selected answer was produced: version, model, outcome,
  latency, estimated cost, each cited passage with its file and page, each tool call with its status and time, the
  action proposed or run, and the guardrails that acted. The markers stay in the Forge's answer, because the
  citations are derived from them; hiding them is the channel's choice, and the Forge writes each marker after the
  claim so the sentence reads the same without it.
- **Server to server.** The browser talks only to this backend. The backend keeps the conversation's `sessionId`,
  names the signed-in user, and relays Confirm/Decline on an action the agent proposed and the user's 👍 or 👎 on an
  answer (ADR-0062). For the vote the browser holds a random id of its own answer, not the run id. The browser gets what the chat
  and the details panel show, never run ids, spans or token counts. The log has method and path only,
  never message text.

## Run
Standard library only (Python 3.11+). With the Forge API on `127.0.0.1:8001`:

```
python examples/integration-app/server.py          # FORGE_URL=http://127.0.0.1:8001 PORT=8099 by default
```

**With application keys (ADR-0051)**, the way a real application calls the Forge:
1. For each app, in the studio: **Run → Release → Application keys** → name it, tick *may name the end user* (this
   backend says who the user is), **Create key**, and copy it. It is shown once.
2. Give the keys to this backend, comma-separated, in the environment of the process that runs it (PowerShell):

   ```powershell
   $env:IAKARE_APP_KEYS = "iak_…,iak_…"; python examples/integration-app/server.py
   ```

   Each key lists only its own app: the menu shows the apps of the keys given. A revoked or expired key drops its
   app from the menu.
3. Keys stay in this backend: not sent to the browser, not logged. A key created without *may name the end user*
   runs every request as the anonymous principal (shared documents only), and the page says so.

Without `IAKARE_APP_KEYS` it uses the development path: no key, the user in `X-Iakare-Principal`, accepted only by a
Forge in `local` auth mode on this machine.

Open http://127.0.0.1:8099. The apps' own dependencies must be up: the booking example's MCP server for the salon, and
the expenses example's ERP and receipt parser for the expense claims (see their READMEs).

## Try it
1. In the Forge, open a design, save a version, then in **Run → Release** plan it and approve the hash. If the project
   has a release policy (ADR-0046), the version needs a passing evaluation first, or a policy in `warn` mode.
2. Within 5 s it shows up in the chat's menu ("New assistant available").
3. Choose it, check the session fields, and talk. When the agent proposes a write, Confirm or Decline it. Click an
   answer to see its details.

## Limits
- **Authentication.** With keys, the Forge trusts this backend's word on who the user is (*may name the end user*).
  A real backend takes the user from its own sign-in, never from a text field as this example does.
- Example only: no sign-in of its own (the user is a text field), conversations live in the page, one environment
  (`local`).
