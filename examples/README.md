# Examples v2
`stack.yaml` is the target integrated RAG + MCP + agent + evaluation graph; `stack-v1-legacy.yaml` is the previous evaluation-only fixture for migration tests. `component.json` illustrates the original manifest format; extend with v2 capabilities and port definitions per 04/13. Component refs, model IDs and endpoints are illustrative; implement registry manifests and validate all ports before claiming executable. No credentials or live integrations included. YAML/JSON syntax and graph references checked; semantic schema validation and execution are implementation tasks.

`planner-eval/` is a fixed set of 12 invented descriptions (English and Portuguese) with the answers they state, and
`run.py`, which measures the wizard planner against a running API: accuracy per sample and after consensus, and
stability across runs (ADR-0016). It sends the descriptions to the chosen provider only with `--consent`.

`booking-mcp/` is the reference scenario for an agent with actions (BACKLOG M3-14, ADR-0017): an MCP server for a
**fictional** nail salon (services, staff, opening hours in America/Sao_Paulo, bookings in SQLite). Read tools
`list_services`, `find_slots`, `my_bookings`; write tools `book` and `cancel`, annotated as writes, with idempotency keys
and double-booking prevention in the server. Run it with Compose (`docker compose --profile booking up`, reachable
from the API at `http://booking:8080/mcp`) or locally (`pip install -e examples/booking-mcp`, then
`BOOKING_DB=booking.sqlite3 python -m iakare_booking_demo`; on a port other than 80/443/8000/8080 add it to
`IAKARE_EXTRA_ENDPOINT_PORTS`). In a support-agent design, set the toolkit's `baseUrl`, **Discover tools**, allow the
read tools and allow `book`/`cancel` "with confirmation" (`confirmTools`), and bind the arguments the model must not
choose: `customer_phone=session.customer_phone`, `customer_name=session.customer_name`, `idempotency_key=action.id`.
Give the agent `instructions` and `timezone: America/Sao_Paulo`, upload `docs/salon-faq.txt`, and fill the session values
in the Run panel. Every booking waits for Confirm or a "sim".

`orders-mcp/` is the reference scenario for omnichannel retail support (see `orders-mcp/README.md`). It has:
- an MCP server for a **fictional** store, with read tools for orders and boleto copies and two write tools that need
  confirmation, exchange and cancellation, bound to the customer of the session;
- the design (`stack.yaml`);
- 12 policies, 3 personal documents and one poisoned document;
- a 100-case golden set (`eval/build_golden.py` writes it and audits it against the documents and the orders).

`integration-app/` is a company chat **outside the Forge** (see `integration-app/README.md`). It lists the released apps
from `GET /runtime/v1/apps`, asks for the session values each one needs and talks to the chosen one, server to server.

`docs/` holds **fictional** sample documents (invented businesses; all figures made up) used for the live demo:
upload `sample-travel-policy.txt` as visible to everyone and `sample-salary-bands.txt` as private to show access control;
`salon-faq.txt` goes with the booking example.
