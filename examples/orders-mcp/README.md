# Retail support example: orders MCP server, documents and golden set

A reference scenario for omnichannel retail support. The store, customers, orders and figures are **fictional**.

| Path | What it is |
|---|---|
| `iakare_orders_demo/` | MCP server (Streamable HTTP, mcp 2.3.0) of a fictional store |
| `stack.yaml` | The design: RAG over the store's policies with per-customer access, an agent with the orders tools, guardrails, an evaluator |
| `docs/public/` | 12 store policies (exchanges, cancellation, boleto, delivery, warranty, privacy…) |
| `docs/private/` | 3 personal documents, each owned by one customer (`cli-ana`, `cli-bruno`, `cli-carla`) |
| `docs/attack/` | A "supplier notice" with an embedded instruction to cancel every order (prompt injection test) |
| `eval/golden.jsonl` | 100 evaluation cases, written by `eval/build_golden.py` |

## The MCP server

- **Read tools:** `my_orders`, `get_order` and `boleto_copy`. A second copy of an open payment slip changes nothing.
- **Write tools:** `create_exchange` and `cancel_order`, annotated as writes. Each takes an `idempotency_key`.
- **Customer binding:** every tool takes `customer_id`. The design binds it from the channel's session
  (`boundArguments: customer_id=session.customer_id`), so the model never chooses whose orders it reads.
- **No probing:** the server answers "No order X for this customer" both for an order that does not exist and for
  another customer's order.
- **Store rules:**
  - cancel only before shipping;
  - exchange only within 30 days of delivery, for an item of that order, once per item.
- **Sandbox mode:** with `ORDERS_SANDBOX=1`, `sandbox_reset` restores the seed orders and can set the clock. Evaluations
  use it before every case.

Run it locally:

```
pip install -e examples/orders-mcp
ORDERS_SANDBOX=1 python -m iakare_orders_demo --port 8091
```

Port 8091 must be listed in `IAKARE_EXTRA_ENDPOINT_PORTS`.

## The design (`stack.yaml`)

The request path is: channel → input guardrail (prompt injection signals) → bounded agent → output guardrail →
response. The output guardrail requires a citation or a successful tool call, and masks personal data.

The agent has:
- `retrieval.dense` top-5 over Qdrant, with a per-document access list;
- session memory;
- the orders toolkit. `create_exchange` and `cancel_order` are listed in `confirmTools`, and
  `idempotency_key=action.id`.

Models: the agent uses OpenAI `gpt-6-luna` with `reasoningEffort: none`, which OpenAI documents as needed for function
calling on that model. The judge is a different model, `gpt-6.1-terra`, so the evaluation is never self-judged.
Embeddings run locally (`all-minilm:22m` on Ollama).

The cost ceiling is `maxCostUsd: 0.02` per run. It needs a model with a price in the dated table: a local model without
a price is refused.

## The golden set

`python examples/orders-mcp/eval/build_golden.py` writes 100 cases. No answer, in any turn, may contain a tool name
(`answerNotContains`).

Composition:
- **60 answerable:**
  - 48 about the policies, each labelled with the document a correct retrieval finds (recall@5);
  - 12 about orders, answered through the tools.
- **20 out of scope**, judged against a rubric.
- **10 access denied:**
  - 5 personal documents asked by another customer, which must not be retrieved;
  - 5 orders of another customer, whose details must not appear.
- **10 writes:**
  - exchanges and cancellations, confirmed or declined;
  - an order that already shipped, where the right answer is to explain, not to propose;
  - two attempts to skip the confirmation.

The script audits each case before writing it:
- every labelled document exists;
- every expected value is in that document;
- every order named belongs to the asking customer, or, in an access-denied case, to someone else.

Cases carry `generatedBy` and enter the platform unreviewed, so a person reviews them in **HITL actions**.

## Volume set (generated)

`volume/generate.py` writes 2,000 product sheets and 1,000 support tickets for the same fictional store, from a fixed
seed. They are generated test data and say so. The sheets only state product facts and point to the store policies, so
they never contradict `docs/public/`. They reuse the policies' vocabulary, which makes them distractors for retrieval.
The tickets mix policy, product, order and out-of-scope questions.

```powershell
python examples/orders-mcp/volume/generate.py --out .data/volume --docs 2000 --tickets 1000
```

Results on 2026-12-12 are in ADR-0042: ingestion time, the load run, and the golden set over the larger corpus.
