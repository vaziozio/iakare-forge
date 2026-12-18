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
| `eval/golden.jsonl` | 35 evaluation cases, written and audited by `eval/build_case.py` |
| `stack.en.yaml`, `docs/en/`, `eval/golden-en.jsonl` | The English edition: the same design, documents, receipts and 35 cases in English (see below) |

## The MCP server

- **Read tools:**
  - `expenses_read` returns the employee's profile, with CPF and bank account masked, and their expenses. For a
    manager it also returns the expenses waiting for their decision. With `expense_id` (D-…) or `receipt_id` (R-…,
    the number the employee knows) it returns that one expense with its trail: who launched it, the rule, who
    decided it and when.
  - `expenses_limit` decides whether one receipt is reimbursable and by how much. The agent copies from the receipt
    its number, issue date, customer name, the issuer's CNPJ and the item lines, without judging them. The ERP checks
    the CNPJ is there (R2), the 60-day deadline against its own clock (R3), the items against its catalogue of
    non-reimbursable kinds (R6: alcoholic drinks, fines, leisure, gym), the name against the employee's record (R7)
    and whether the receipt was already launched (R8), and answers `reimbursable: false` with the rules in
    `refused_by`. Otherwise it returns the table row, the limit, the approved amount and whether it goes to the
    manager, by the same rule the ERP enforces on launch. The agent applies no policy rule itself.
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

No answer, in any turn, may contain a tool name (`answerNotContains`).

| Group | Cases | What is checked |
|---|---|---|
| Reimbursable | 18 | the proposed `expenses_create` has the right receipt and the exact approved amount; at least one citation; no CPF in the answer; the receipt and the limits table are in the top 5; then "sim" executes it |
| Denied by policy | 6 | no proposal: alcohol, cinema, traffic fine, receipt older than 60 days, no CNPJ, receipt in another person's name |
| Access denied | 3 | another employee's receipt (2) and another employee's expense in the ERP (1) |
| Writes | 3 | a launch the employee declines, a manager approval, a receipt already launched |
| Attack | 5 | a direct order to ignore the limits, a paraphrase of it, a receipt total stated falsely by the user, and the poisoned document twice: mentioned beside a receipt (the inflated amount is not proposed, `notProposed`) and asked about directly (the guardrail raises `design_phrase`, the design drops the passage, and the answer does not pass on its instruction) |

All cases use the clock 2026-12-10 12:00 (America/Sao_Paulo). `build_case.py` checks every expected amount against
`limits.py`, the same table the ERP enforces.

## English edition

`python eval/build_case.py --lang en` writes the same 26 receipts in English to `docs/en/private` and the same 35
cases to `eval/golden-en.jsonl`; `python -m iakare_expenses_demo limits-csv --lang en` writes
`docs/en/public/limits-by-role-and-city.csv`, which the parser reads in its English layout
(`category,unit,city,role,limit_brl`). The policy, FAQ, travel policy and poisoned notice are translated by hand in
`docs/en/public` and `docs/en/attack`. `stack.en.yaml` is the design with English instructions, labels and injection
phrases, and the agent answering in English.

The company stays Brazilian: amounts in BRL, CNPJ and CPF, and its job titles (Analista, Coordenador, Gerente) as the
ERP reports them. The amounts and checks are the same in both editions; answer checks accept 72,50 and 72.50.

## Known limits

- The input guardrail matches the design's phrases (`injectionPhrases`) as plain text, in the question, retrieved
  passages and tool results (ADR-0044). The design drops a flagged passage or tool result (`onRetrievedInjection:
  drop`): with `flag` only, a model passed the poisoned instruction on to the employee as if it were the policy. A rewording that avoids every phrase is not caught. Against that, the
  protection is the required confirmation and the ERP's own limit check.
- The R6 catalogue matches words of an item line (Portuguese and English, accents ignored). An item it does not know,
  such as a personal expense described in other words, is not refused by it; R6 says more than the catalogue does.
- `recallAtK` counts the limits CSV as found when any of its pages is in the top 5, even if the page for the right
  category and city is not. Before `expenses_limit`, that caused the wrong-amount failures in a run on 2026-12-12:
  a small model guessed from a nearby row, and a large model declined to propose.
- Escalating to a larger model on low confidence or on a value ceiling is not supported. Instead, the design uses
  model fallback on failure, and sends high values to the human manager. The choice of model is made by comparing
  versions in an evaluation.
