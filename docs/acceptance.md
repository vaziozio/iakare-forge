# Acceptance against spec 18

How each step of the integrated demo and each row of the acceptance matrix (`docs/spec/18-acceptance-demo.md`) is
evidenced today, and what is still missing.

Status, 2026-12-09: **not accepted as a whole.** Most rows have real evidence; the gaps below block a claim of full
acceptance.

## The sequence, in CI

`tests/integration/test_acceptance_spec18.py` runs steps 1–7 as one flow through the API, on SQLite and on
PostgreSQL 17 (`IAKARE_TEST_DATABASE_URL`):
- **real:** the API and its database, the worker, ingestion, an in-memory Qdrant, the demo MCP server (fictional
  orders), validation, offline evaluation and the online scorer, the gate, and the deployment plan and probes;
- **TEST-ONLY:** the model provider and the judge. They replay scripted completions, and the test file says so.

| Step | What the test does |
|---|---|
| 1 | `/health/ready`; the wizard returns three candidates from rules |
| 2 | A wrong edge is blocked; YAML export carries the key reference, never the value; import gives the same semantic hash |
| 3 | PDF and TXT ingested; an allowed question cites `policy.pdf` page 1; a private document of another user is never retrieved or sent |
| 4 | MCP discovery (read vs write); a read-only call runs; a write is refused before the network; the step limit stops a looping agent |
| 5 | The run's spans include retrieval, inference and the tool; the runs table has trace ids; the dashboard counts the runs; the design's evaluator samples every run and the judge scores it after the response (faithfulness, answer relevance, with the judge model and source); the online summary shows them, and the scores survive the restart |
| 6 | A fixed dataset with labels passes the gate; an intentional regression (a model that tries to cancel) fails it; too few cases are `insufficient` |
| 7 | Plan → approve the exact hash → apply (probes) → release; releasing another version invalidates a pending plan, with the reason; after a restart on the same database, the release, the plans and the runs are still there |

A spec edit makes a new immutable version, so it cannot change a plan already made for an older one. What
invalidates an approval is a change in the plan's inputs: the release moved, a credential, the registry, or a
dependency (ADR-0028).

## The stack, from a fresh clone

2026-12-09: `git clone` of commit 302a135 → a new `.env` (generated password and secret-store key) →
`docker compose -p iakare-accept … --profile booking --profile tracing up --build -d`. All seven services healthy
(postgres, qdrant, mcp-demo, booking, jaeger, api, web). A smoke script through nginx, with no API key stored, passed
15/15:
- the SPA and the API through nginx; the wizard's three candidates;
- import of `examples/stack.yaml` with validation, an immutable revision, an export with the key reference only;
- MCP discovery from the API container of both demo servers over the Compose network (read and write tools told
  apart); the SSRF guard refusing the metadata address;
- the runtime status says why the example cannot run; no plan for a design with open decisions (409 with reasons);
  a runnable design's plan lists the missing credentials as blockers, and its approval is refused;
- an Excel golden set previewed and stored inside the container (openpyxl and defusedxml present).

After restarting the API container: ready, the data still there, Alembic at 0009, the API runs as uid 10001, and its
logs have no error line and no secret. Model calls were not part of this run (no key in the fresh stack); they are
covered by the live runs on the development stack (PROGRESS).

## The matrix

| Area | Evidence | Where |
|---|---|---|
| IR/canvas | Round-trip and semantic hash, subgraph expansion, invalid ports; canvas undo/redo, YAML import/export | `tests/unit`, `test_api.py`, Playwright `e2e/`, PROGRESS M0/M1 |
| Wizard/harness | Closed-schema planner output, one repair, keyword fallback, consensus, unknowns; planner eval set | ADR-0014–0016, `examples/planner-eval`, PROGRESS |
| RAG | Real indexing and query, citations with page, ACL, deletion, index versions and reindex | `test_runtime_api.py`, live Gemini/OpenAI runs (PROGRESS) |
| MCP | Real discovery and invoke, schema pins, forbidden writes, confirmed writes once with idempotency keys | `test_tools_api.py`, `test_actions_api.py`, booking example live (PROGRESS) |
| Runtime | Real endpoint, bounded loop (steps, tool calls, deadline, cost), streaming, release isolation (ADR-0028) | `test_executor.py`, `test_deploy_api.py`, acceptance test |
| Models | Contract tests per provider (fixtures labelled); live opt-in probe; live runs with Gemini and OpenAI | `test_provider_contracts.py`, `test_tool_calling_contracts.py`, `tests/live`, PROGRESS |
| Evals | Versioned datasets with labels, metric provenance, online sampling and dedup, failing CI gate, golden set (ADR-0030) | `test_evaluation_api.py`, `test_online_eval.py`, `test_golden_set_api.py`, live runs |
| Ops | Approval bound to the plan hash, local release, health checks, failure handling, no secrets in exports | `test_deploy_api.py`, acceptance test, the fresh-clone Compose smoke above |
| Security | SSRF guard, parser limits, tool-result injection signals, no unauthorized egress (consent for planner and golden set), secret scanning; tenant isolation through the API on both databases and PostgreSQL row-level security as a non-owner role (ADR-0032 A1) | `tests/runtime/test_security.py`, `tests/runtime/test_ingest.py`, `test_guardrails.py`, `test_tenancy.py`, gitleaks in CI |

## Gaps (why this is not accepted yet)
- **Authenticated users and roles** (ADR-0032 A2–A5): the tenant still comes from the installation's settings and the
  end-user principal from a trusted header. Tenant isolation at the database level (RLS) is done (A1).
- **Langfuse** is not configured; traces go to any OTLP backend (Jaeger tested). Datadog is M5 (optional in spec 18).
- **The fresh-clone stack has not answered with a real model**: no key was stored there. A live question,
  evaluation and release on the Compose stack (rather than the development servers) is still to record.
- **Measured benchmark** (hardware, configuration, date) and a recorded **video** of the sequence: not produced.
