# Magi Backlog

This document tracks concrete, code-backed engineering work that remains open.
Every item must describe a current failure mode or boundary violation and have
an independently verifiable completion condition.

Product choices, speculative abstractions, permanent engineering principles,
and completed migration history do not belong here. Local decision drafts and
implementation spikes belong under `docs/dev/`; durable decisions must be
folded into the relevant source-of-truth document before implementation.

## Active Engineering

### First-run semantic search readiness and L1 status

**Open · first-run testing · batch follow-up**

On a fresh local setup, select the built-in OpenAI provider, finish onboarding
without changing the embedding mode, then chat and open Memory → Overview.
The guide gives no warning that semantic search is off. Overview correctly
reports keyword-only search but offers only a local download, even though
`text-embedding-3-small` (1536 dimensions) is already selected. The observed
run stored four L1 events, zero vectors and four failed embedding states.

[Onboarding](../frontend/src/components/onboarding/memoryModelStatus.ts) checks
the model selection and provider capability without checking the active mode.
The [onboarding save contract](product-configuration/onboarding.md) leaves
memory settings unchanged. With the default mode off, the
[L1 eligibility check](../backend/src/magi/memory/l1/lifecycle.py) still admits
work. The [publication path](../backend/src/magi/memory/l1/embeddings/events.py)
records missing results as failures. An isolated reproduction went from
`pending` to `failed` with zero provider lookups.

Verify together in the next first-run test pass:

- Onboarding and Overview distinguish a selected model from active semantic
  search. A user can find the configured remote option and the local alternative.
  Preserve explicit choices and the [recipient privacy rules](memory-system/vector-indexes.md#recipient-privacy).
- With mode off, fresh eligible events remain searchable by keyword, show
  `disabled`, and trigger no embedding requests or false failures.
- After explicitly enabling embeddings, verify indexing of new records and
  semantic retrieval of eligible earlier records after rebuild. Check that
  privacy skips and actual provider failures remain distinguishable.

## Related references

For external message and question delivery,
see the [delivery ledger](./persistence-and-migrations.md#external-message-delivery-ledger)
and [question lifecycle](./persistence-and-migrations.md#durable-questions-and-first-answer-arbitration).
