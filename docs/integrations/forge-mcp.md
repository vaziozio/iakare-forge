# Connect a coding agent to the Forge (MCP)

`iakare-mcp` lets a coding agent such as Claude Code read the Forge's components, designs, runs and evaluations, and
validate a design. It changes nothing: importing, running, evaluating, approving and releasing stay with you
([ADR-0060](../adr/0060-forge-mcp-server-read-and-validate.md)).

**What the agent reads goes to its model provider**, including a design's full YAML with its instructions. Who asked a
question, document names, kept answers, golden-set cases and secret values are never returned; the YAML shows
`secret://` references, which are names.

## Connect Claude Code

The API must be running. `pip install -r requirements-dev.txt` installs the `iakare-mcp` command in the repository's
`.venv`. In the folder where you use Claude Code:

```bash
claude mcp add iakare-forge -e IAKARE_API_URL=http://127.0.0.1:8001 -- C:/path/to/repo/.venv/Scripts/iakare-mcp.exe
```

On Linux and macOS the command is `.venv/bin/iakare-mcp`. `/mcp` in Claude Code shows whether it connected.

| Variable | Meaning |
|---|---|
| `IAKARE_API_URL` | The API (default `http://127.0.0.1:8000`) |
| `IAKARE_MCP_PROJECT` | Limit the server to one project id. Prevents mistakes; it is not a permission |
| `IAKARE_API_TOKEN` | Bearer token, for an API in OIDC mode. Sent only over https or to this machine |
| `IAKARE_API_TENANT` | The tenant, when the user belongs to several |

## Tools

| Tool | Answers |
|---|---|
| `forge_status` | Does the API answer? Which registry version? |
| `list_components`, `get_component` | Which components exist, which can run, and their exact configuration fields |
| `list_projects`, `list_designs`, `get_design`, `compare_versions` | Designs, as YAML, and what changed between two versions |
| `design_status` | Can the latest version run, and why not? What is released? |
| `validate_design` | A file in the working directory, a text, or a design in the Forge. Stores nothing |
| `list_runs`, `get_run` | Status, latency, tokens, estimated cost and steps |
| `list_evaluations`, `get_evaluation` | The gate, cases passed per version and tag, and which checks failed |

## Limits

- Local only (stdio). claude.ai would need a server on public HTTPS with OAuth, which does not exist.
- `validate_design` with `path` reads only `.yaml`, `.yml` and `.json` inside the folder the server was started in.
- An answer over 60,000 characters is refused, not cut.
- A design can contain text written to mislead an agent. The server says such text is data, which is not a guarantee.
