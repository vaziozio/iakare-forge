# ADR-0041: Long-term memory per customer, confirmed writes, TTL and erasure

- Status: accepted; the identifier refusal and the `maxFacts` default are amended by ADR-0043
- Date: 2026-12-12

## Context
`memory.session` keeps one conversation's turns for hours. Support assistants also need what a customer said they
want to be remembered next week, for example "deliveries after 2 pm".

Durable memory about a person is personal data under the LGPD, and storing it raises four questions:
- Who decides what is stored? A model that writes freely can store guesses, injected text or sensitive data.
- Whose memory is it? The model must never choose the customer.
- How long is it kept?
- How is it shown and erased on the data subject's request?

## Decision
- **A new component, `memory.longterm@0.1.0`, on a new agent port `longterm`.** Its config:
  - `subjectKey` (default `customer_id`): the session value that identifies the customer. It is given by the
    channel, never by the model.
  - `ttlDays` (default 180, at most 730).
  - `maxFacts` (default 20).

  With no such session value in a conversation, the memory is not used: the trace records `used=false`, no facts are
  read and the tool is not offered.
- **Writes are proposals.**
  - The agent gets one platform tool, `remember_customer_fact {fact}`, with a fact of 3 to 300 characters. It is a
    write, so it goes through the pending-action flow of ADR-0017: it is proposed, the user confirms by reply or
    button, then it is stored. A decline stores nothing.
  - Before a proposal, facts with personal identifiers (e-mail, phone, CPF, card, SSN, by the output guardrail's
    patterns) are refused, and so are proposals beyond `maxFacts`.
  - Refusal reasons name the rule, never the rejected text.
  - Evaluations without a sandbox simulate the write, as for any tool (ADR-0018). The writes-without-confirmation
    metric covers it.
- **Reads are data.** Unexpired facts are added to the system prompt as quoted strings, marked as data and possibly
  out of date. The prompt says to acknowledge a relevant one without promising what the sources or tools do not
  support, and to believe the customer over a stored fact. The trace records the number of facts, never their text.
- **Storage.** The `customer_facts` table (migration 0013) is tenant-isolated with row-level security on PostgreSQL
  (ADR-0031). The customer is stored as `subject_hash`, an HMAC-SHA256 of design, namespace and customer id. The key
  is derived from `IAKARE_SECRETS_MASTER_KEY`; without one, a plain SHA-256 is used and the id is still never stored.
  Evaluation runs use the namespace `eval`, so a golden case that names a real customer id never reads or writes
  that customer's facts.
- **TTL.** Reads skip expired facts at once. The worker's retention purge deletes them, with the session purge.
- **Data subject rights**, all with the `stack:run` permission of the channel or back office that serves the
  customer:
  - `GET /runtime/v1/apps/{id}/customers/{customer}/facts` (access, LGPD art. 18 II);
  - `DELETE` of the same path, which erases every fact (art. 18 VI);
  - `DELETE …/facts/{factId}`, which erases one.

  Erasures are audited (`memory.erase`) with a prefix of the hash or the fact id, never the customer id. Deleting a
  conversation does not erase long-term memory: only the customer's erasure does.

## Consequences
- Verified on 2026-12-12 with the retail example (`gpt-6-luna`, revision 8):
  - Asked to remember a delivery preference, the agent proposed one sentence. It was stored only after "sim".
  - In a new conversation for the same customer, the answer acknowledged the preference and said that a delivery
    time cannot be guaranteed.
  - Another customer's answer did not mention it.
  - The erasure removed it.
- Changing `subjectKey` or the master key makes existing facts unreadable. They expire by TTL. Rotating the master
  key needs a re-key step, which is not built yet.
- Not done:
  - Facts are not editable: the customer erases and states again.
  - There is no semantic search over facts; all of a customer's facts are read, bounded by `maxFacts`.
  - There is no UI. The API is the channel's or back office's integration point.
