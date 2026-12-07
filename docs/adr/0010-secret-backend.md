# ADR-0010: Local secret backend with envelope encryption

- Status: accepted
- Date: 2026-12-07

## Decision
- Secrets live in the `secrets` table keyed by `(tenant_id, ref)` where `ref` is a `secret://` reference.
- Envelope encryption with `cryptography` Fernet: each secret gets its own data key; the value is encrypted with the
  data key and the data key is encrypted with the master key(s). Master keys come from `IAKARE_SECRETS_MASTER_KEY`
  (comma-separated, first one encrypts — rotation via `MultiFernet.rotate`) and never from the database.
- The API is write-only for values: `PUT` stores, `GET` lists references and timestamps only, `DELETE` removes.
  Values are never returned, logged, exported, put in prompts or in error messages.
- Without a master key the secret endpoints answer 503 and invocations needing credentials fail with
  `unauthenticated` — no plaintext fallback.

## Consequences
Good enough for self-hosted single-node use. A KMS/Vault backend can implement the same `SecretStore` interface later.
