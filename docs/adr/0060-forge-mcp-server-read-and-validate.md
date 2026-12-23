# ADR-0060: an MCP server for the Forge that reads and validates, and changes nothing

- Status: accepted
- Date: 2026-12-23
- Closes: BACKLOG M3-24

## Context
The Forge is an MCP client: its agents call tools on MCP servers. Nothing lets a coding agent such as Claude Code work
with the Forge itself. Someone who builds a use case with one writes a small HTTP client by hand and pastes component
schemas, validation reports and evaluation results into the chat.

The API already answers these questions. What needs a decision is how much of it an outside model may reach.

## Decision
- **`apps/forge-mcp` (`iakare_mcp`)**, built with the official SDK (`mcp==2.3.0`, already in use), as a thin layer over
  the public API. It has no database access and no rules of its own; it uses the CLI's HTTP client.
- **stdio only.** The coding agent starts it as a local process. There is no port, so no inbound authentication to
  design. A remote server (claude.ai) needs public HTTPS and OAuth, and would be a separate decision.
- **Thirteen tools, all declared read-only:**

  | Subject | Tools |
  |---|---|
  | Platform | `forge_status` |
  | Registry | `list_components`, `get_component` |
  | Designs | `list_projects`, `list_designs`, `get_design`, `compare_versions`, `design_status` |
  | Validation | `validate_design` |
  | Results | `list_runs`, `get_run`, and `list_evaluations` / `get_evaluation` |

- **It cannot change anything, by construction.** The only client the tools get has two operations: GET, and
  `POST /validations` with an inline document, which the API does not store. Import, saving a version, asking an
  agent, evaluation, confirmation, approval and release are absent. An agent must not approve what it proposed, and
  evaluations cost money.
- **What it returns goes to the model provider of whoever connects it**, so it returns less than the API does:
  - left out: who asked a question, document names and contents, kept evaluation answers, golden-set cases, members,
    application keys and secret values (which no API returns);
  - included: a design's full YAML, with its instructions, because that is the thing being worked on.
    It shows `secret://` references, which are names.
- **`IAKARE_MCP_PROJECT`** limits it to one project: designs of others are refused. This prevents mistakes; it is not a
  permission. Permissions are those of the API: `IAKARE_API_TOKEN` in OIDC mode, everything in local mode.
- **`validate_design` reads a file** only when it is `.yaml`, `.yml` or `.json` and inside the directory the server was
  started in (links resolved). This spares the model from writing the whole design out as an argument.
- **Answers have a size limit** (60,000 characters). A longer one is refused with a hint, never cut silently.
- **Text from a design or a run is data.** The server's instructions say so. That lowers the risk of an instruction
  planted in a design; it does not remove it.

## Consequences
- A coding agent can check the real registry, fix a design until it validates, and read why a gate failed.
- Creating or importing a design still goes through the studio, the CLI or the API, by a person's decision.
- The `iakare-mcp` package must match the API it talks to; both live in this repository.
- Writes, if ever wanted, need a new ADR: which ones, and how a person confirms them outside the model's reach.
