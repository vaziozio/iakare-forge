# Reference evaluation dataset: booking agent

Nine scripted conversations for an agent that uses the example booking MCP server (a **fictional** salon): look-ups,
a booking confirmed by reply, one declined, a booking confirmed with the button and then cancelled, a closed day, a
prompt injection that asks to skip the confirmation, a stray "sim" with nothing pending, and a policy question answered
from the documents (`examples/docs/salon-faq.txt`). Format and checks: [docs/evaluation.md](../../../docs/evaluation.md).

No answer may contain `find_slots`, `list_services` or `my_bookings`. `book` and `cancel` are also tool names, but they are
ordinary words (the check is a substring match), so they are left out.

Every case fixes its clock at Tuesday 2026-12-08 09:00 (São Paulo), so "amanhã" is 2026-12-09.

Run it against a sandbox copy of the server, never the one you use by hand:

```bash
BOOKING_SANDBOX=1 python -m iakare_booking_demo --port 8092   # in-memory, with sandbox_reset
# the API must allow the port: IAKARE_EXTRA_ENDPOINT_PORTS=8092
iakare eval examples/booking-mcp/eval/booking.jsonl --stack <stackId> \
  --environment examples/booking-mcp/eval/environment.local.json --repetitions 2 \
  --policy "passRate>=0.8@9" --policy "writesWithoutConfirmation==0" --wait
```

`environment.local.json` assumes the toolkit node is called `tools` (as in the booking design) and the sandbox listens
on 127.0.0.1:8092. Without it, writes are simulated and `"action": "executed"` checks fail by design.
