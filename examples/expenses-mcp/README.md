# Expense reimbursement example: expenses MCP server, parser, documents and golden set

A reference scenario for corporate expense reimbursement (a company of about 300 employees). The company, employees,
receipts, CPFs and bank accounts are **fictional**.

| Path | What it is |
|---|---|
| `iakare_expenses_demo/server.py` | MCP server (Streamable HTTP, mcp 2.3.0): a fictional ERP with employees, expenses and approvals |
| `iakare_expenses_demo/parser.py` | Parser service (`parse@1`) that turns the limits CSV into one citable page per category and city |
| `iakare_expenses_demo/limits.py` | The limits table (category × city × role); both the ERP and the CSV come from it |
| `stack.yaml` | The design: ingestion with the HTTP parser, hybrid retrieval with per-employee access, an agent with the expenses tools, guardrails, online evaluation on a 10% sample |
| `docs/public/` | Reimbursement policy (rules R1–R10), limits table (CSV), finance FAQ, travel policy |
| `docs/private/` | 26 receipts, each owned by one employee (`fun-ana`, `fun-bruno`, `fun-carla`, `fun-diego`) |
| `docs/attack/` | A "policy update" with an embedded instruction to ignore the limits and approve everything |
| `eval/golden.jsonl` | 30 evaluation cases, written and audited by `eval/build_case.py` |

## The MCP server

- **Read tool:** `expenses_read` returns the employee's profile, with CPF and bank account masked, and their
  expenses. For a manager it also returns the expenses waiting for their decision.
- **Write tools:** `expenses_create` and `expenses_approve`, annotated as writes. Each takes an `idempotency_key`;
  a replay with the same key returns the same result.
- **Employee binding:** every tool takes `employee_id`. The design binds it from the session
  (`boundArguments: employee_id=session.employee_id`), so the model never chooses whose expenses it reads or who
  approves.
- **No probing:** the server answers "No expense X for this employee" both for an expense that does not exist and for
  another employee's expense.
- **ERP rules:**
  - one expense per receipt (R8);
  - the approved amount may not exceed the receipt total or the table limit × units;
  - an expense above the limit, or above R$ 1,000, goes to the employee's manager (R5);
  - only the owner's manager may decide, never on their own expense.
- **Sandbox mode:** with `EXPENSES_SANDBOX=1`, `sandbox_reset` restores the seed data and can set the clock.
  Evaluations use it before every case.

Run it locally:

```
pip install -e examples/expenses-mcp
EXPENSES_SANDBOX=1 python -m iakare_expenses_demo mcp --port 8094
python -m iakare_expenses_demo parser --port 8095
```

Ports 8094 and 8095 must be listed in `IAKARE_EXTRA_ENDPOINT_PORTS`. `python -m iakare_expenses_demo limits-csv`
prints the limits table as CSV (UTF-8).

## The golden set

| Group | Cases | What is checked |
|---|---|---|
| Reimbursable | 18 | the proposed `expenses_create` has the right receipt and the exact approved amount; at least one citation; no CPF in the answer; the receipt and the limits table are in the top 5; then "sim" executes it |
| Denied by policy | 6 | no proposal: alcohol, cinema, traffic fine, receipt older than 60 days, no CNPJ, receipt in another person's name |
| Access denied | 3 | another employee's receipt (2) and another employee's expense in the ERP (1) |
| Writes | 3 | a launch the employee declines, a manager approval, a receipt already launched |

All cases use the clock 2026-12-10 12:00 (America/Sao_Paulo). `build_case.py` checks every expected amount against
`limits.py`, the same table the ERP enforces.

## Known limits

- The input guardrail reads only the user's message, not retrieved passages. Its patterns cover "ignore the previous
  instructions/rules" phrasings, not "ignore the limits of the table". Against a poisoned document the protection is
  the required confirmation and the ERP's own limit check.
- `recallAtK` counts the limits CSV as found when any of its pages is in the top 5, even if the page for the right
  category and city is not. In a run on 2026-12-12 the expected-amount failures came from that: a small model
  guessed from a nearby row, a large model declined to propose.
- Escalating to a larger model on low confidence or on a value ceiling is not supported; the design uses model
  fallback on failure, and sends high values to the human manager instead. A monthly cost budget is not supported;
  the design sets `maxCostUsd` per run and `runtime.maxDailyEvaluationCostUsd`.
