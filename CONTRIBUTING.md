# Contributing

Thanks for your interest. Iakare Forge is pre-alpha; issues and small, focused pull requests are welcome.

## Ground rules (from [AGENTS.md](AGENTS.md))
- The Architecture IR is the single source of truth. Canvas, wizard, YAML and API operate on the same structure.
- Do not present mocks as real. A component becomes `implemented` only with a tested adapter.
- Never invent metrics, prices, quotas or load results.
- No secrets in code, YAML, logs, fixtures or commits. Use `secret://` references.
- Pinned dependency versions with compatible licences, checked against official documentation.

## Development
Setup and commands: [docs/getting-started.md](docs/getting-started.md).

Before opening a PR, run the same gates as CI:
```bash
ruff check packages apps tests && ruff format --check packages apps tests && mypy && pytest
cd apps/web && npm run lint && npm test && npm run build
```

## Pull requests
- One concern per PR, linked to a backlog item or issue, with acceptance criteria.
- Code + tests + docs. Reversible Alembic migration when the schema changes. ADR for architectural decisions.
- Logs must not contain request bodies or secrets.
- Unsupported provider operations are marked `unsupported` with an explicit alternative, never faked.

## AI-assisted contributions
Allowed and welcome, under the rules above. You are responsible for every line you submit: understand it, test it,
and disclose substantial AI assistance in the PR description (a `Co-Authored-By` trailer is fine).
