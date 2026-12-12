# ADR-0043: Long-term memory — the design decides what a fact may hold; facts sealed at rest

- Status: accepted (amends ADR-0041)
- Date: 2026-12-12

## Context
ADR-0041 hard-coded two choices in the platform:
- Every fact with a personal identifier (e-mail, phone, CPF, payment card, US SSN) was refused.
- `maxFacts` defaulted to 20.

Both are use-case decisions, and the rest of the pipeline already leaves them to the design. Data redaction is opt-in
(`security.input.redactPii`, `security.output.redactPii` with `piiAllow`), and documents are only profiled for
personal data, never blocked. A customer may want their own e-mail kept for a later operation; that was impossible.

The platform should impose a limit only where it cannot handle more. It should also keep what is unsafe for every
design: what goes into traces, and how stored data is protected.

## Decision
- **`allowedPii`** on `memory.longterm`: a list of `email`, `phone`, `cpf`, `payment_card` and `us_ssn`; empty by
  default.
  - A proposed fact is refused only for identifier kinds the design does not list.
  - The refusal names the kinds, never the text, because it goes into the trace.
  - The tool description the model sees states what this design allows. Its schema hash follows the configuration.
- **Facts sealed at rest.** With `IAKARE_SECRETS_MASTER_KEY`, every fact is sealed like a secret: a data key per
  fact, wrapped by the master key (MultiFernet, so rotation decrypts older keys). `customer_facts.text` stays empty.
  - Without a master key, facts are stored in plain text and the store reports that it does not encrypt, so no
    identifier is accepted whatever `allowedPii` says.
  - Migration 0015 adds `wrapped_key` and `ciphertext` and makes `text` nullable. Its downgrade deletes the
    sealed rows, which cannot exist without those columns.
- **Redaction still applies on the way to the model.** Stored facts go through the input guardrail's redaction, like
  passages and tool results. A design that both allows e-mail in facts and redacts input sends `[redacted email]` to
  the model. It cannot do both, so it has to choose.
- **`maxFacts`** has no default. Unset, only the platform ceiling of 100 applies. The ceiling exists because every
  stored fact of a customer is sent in each turn's prompt: 100 facts of 300 characters is about 30,000 characters,
  and there is no search over facts. The refusal says which limit was hit.
- **Validation warning `security.memory_pii`.** `allowedPii` is set but no enabled output guardrail redacts personal
  data, so stored identifiers can be repeated in answers. The remediation points to `redactPii` with `piiAllow`.
- **Unchanged from ADR-0041:**
  - writes need the customer's confirmation;
  - the subject is an HMAC;
  - evaluation runs have their own namespace;
  - access and erasure per customer, with the erasure audited without the id;
  - the TTL purge.

## Consequences
- The data controller is responsible for allowing identifiers. The design records the choice and validation shows
  the risk.
- Until the customer confirms, a proposed fact sits in the pending action's arguments in plain text, like any other
  proposed tool call. It is deleted with the conversation or by retention (168 h by default).
- `ttlDays` keeps a maximum of 730 days. That is a policy limit, not a technical one, and the field's description in
  the studio says so. The studio shows the allowed range under every numeric setting.
- Patterns detect identifiers; they do not prove a text is free of personal data. Addresses and health data are named
  in the tool description but not detected.
