# ADR-0039: Model fallback on the bounded agent

- Status: accepted
- Date: 2026-12-12

## Context
A run fails when its one model fails:
- a provider timeout,
- a 429 from a rate limit,
- a 5xx or a dropped connection.

The executor already retries once (ADR-0026 era). That helps with a blip, not with a provider that is down or
throttling for minutes. Support assistants need to keep answering when one provider has a bad hour. That must not cost
the guarantees the agent has today: the deadline, the money budget, no side effects from a model call, and no provider
data sent to another provider.

## Decision
- **Port and config.** `agent.bounded` gets an optional input port `fallback` (`inference.service.v1`, many) and two
  config keys:
  - `fallbackOrder`: node ids, at most 3.
  - `fallbackOn`: the triggers, default `timeout`, `rate_limited` and `unavailable`.

  Edges have no order, so with two or more fallbacks `fallbackOrder` is required and must list exactly the connected
  models. Anything else blocks compilation with a reason; the order is never guessed. A fallback is a normal model
  node, with its own provider, credential reference, `modelId`, `timeoutMs`, temperature and `maxOutputTokens`.
  Connecting the main model to its own fallback port is refused.
- **Triggers.** Only the `fallbackOn` failures (the codes provider adapters already map from HTTP 408 and 504, 429,
  5xx and connection errors) move to the next model. These do not:
  - an invalid request;
  - a refused credential;
  - a blocked endpoint;
  - the agent's own deadline (`agent_deadline`).

  Each of those fails the run as before, because another provider would not fix them.
- **Order and stickiness.** Models are tried in order: the main model, then `fallbackOrder`. A model that is not last
  hands over at once, with no same-model retry; that is faster, which is why a fallback was configured. The last
  model keeps the single retry. Once a fallback answers, it serves the rest of the run's steps, so a down provider is
  not called again on every step.
- **Deadline.** No fallback starts with less than 1 s before the agent's deadline (`FALLBACK_MIN_S`). Each call's
  timeout is `min(node timeoutMs, time left)`. A main model whose `timeoutMs` is as long as the deadline therefore
  leaves no room for a fallback after a timeout. Give it a shorter `timeoutMs` (documented in the field help).
- **Streaming.** A fallback runs only when no text has been streamed to the user. A failure after streaming has
  started fails the run, as before, so the user never sees two half-answers.
- **No provider data crosses providers.** `ChatMessage.raw` (Gemini thought signatures, Anthropic content blocks) is
  cleared from the history before a model of another provider kind is called, and from then on.
- **Budget.** With `maxCostUsd` set, every model in the chain must be priced or the run is refused before any call
  (as for the main model since ADR-0026). Each `model.generate` span now records its `provider`, so a run that
  switched providers is priced call by call. A failed call that reported no tokens (timeout, 429, 5xx) cannot be
  priced. It is left out of the estimate, and the estimate's note says how many such calls there were; the run's
  cost is no longer `null` just because one call failed.
- **Trace.** Every attempt is its own `model.generate` span on its own node, with its status. The failed span names
  `fallbackTo`, the next names `fallbackFrom`. The run's `model` is the model that answered.
- **Deploy.** Fallback models are model dependencies of the deploy plan and are probed like the main one.

## Consequences
- Designs without a `fallback` edge behave exactly as before, including the single retry.
- A fallback to a different provider sends that provider the conversation. The design names it, the inspector shows it,
  and the data-handling review covers the fallback node like any other model node.
- The answer may differ in style between models. Offline evaluation can compare a design with and without fallback
  like any other revision.
- Not done:
  - Load balancing or hedged requests (calling two models at once): they double cost and side effects on budgets.
  - A circuit breaker shared across runs. Each run starts from the main model, so the provider's recovery is
    noticed at once. A shared breaker would need state across workers; it may come with the volume work.
