# Memory System Design

## Purpose

This document is the long-term source-of-truth for Magi's memory system. It answers two categories of questions:

- **For product stakeholders**: What does Magi remember, what does it not, and where does each type of data live?
- **For developers**: What contracts govern layering, ingestion, retrieval, identity, idempotency, and downstream cognition?

Related root documents:

- [Project Overview](./project-overview.md)
- [Layered Agent Architecture](./layered-agent-architecture.md)
- [Task-Agent Runtime Architecture](./task-agent-runtime-architecture.md)
- [Unified Plugin Architecture](./plugin-extension-architecture.md)

If this document conflicts with the above, they should be revised together. This document refines the memory subsystem; it does not redefine project-level boundaries.

---

## Find the owner of a change

| When the user… | Start here | Focused verification |
| --- | --- | --- |
| Connects a source or writes a note | [Ingestion](memory-system/ingestion.md#how-data-enters-the-memory-system) and [manual entry ownership](memory-system/event-facts.md#manual-entry-ownership-and-recovery) | [Manual entry projection journey](../backend/tests/memory/manual_entries/test_projection_journey.py) |
| Finds an old event or opens its evidence | [Personal retrieval and live evidence](memory-system/retrieval.md#personal-retrieval-and-live-evidence) and [retained history](memory-system/retention.md#reading-retained-history) | [Original evidence after archival](../backend/tests/memory/test_cold_archive_retrieval.py) and [Chinese memory journey](../backend/tests/memory/journeys/test_chinese_memory_journey.py) |
| Corrects a relationship | [User agency](memory-system/corrections.md#user-agency-and-privacy) | [Retained evidence](../backend/tests/memory/l2/corrections/test_source_event_forgetting.py) and [edge vectors](../backend/tests/memory/l2/test_edge_vector_forgetting.py) |
| Adds evidence to a relationship, or deletes one of its sources | [Relationship writer](../backend/src/magi/memory/l2/graph/writes.py) and [evidence for a validity period](../backend/src/magi/memory/l2/graph/support.py) | [Relationship support after source deletion](../backend/tests/memory/l2/test_relationship_evidence_retraction.py) |
| Removes evidence behind a user preference | [Assertion evidence withdrawal](../backend/src/magi/memory/l2/assertions/source_event_forgetting.py) | [Independent support, user confirmation and replay in a fresh process](../backend/tests/memory/l2/test_preference_source_retraction.py) |
| Asks chat to forget a named personal fact | [Chat withdrawal](../backend/src/magi/chat/memory_withdrawal.py) resolves original user evidence across sessions and submits its IDs to durable forgetting | [Correction, withdrawal and recall after reopening the stores](../backend/tests/chat/test_parking_memory_withdrawal.py) |
| Deletes a source or chat message | [Canonical source deletion](memory-system/source-deletion.md#canonical-source-deletion) and the [forgetting runner](../backend/src/magi/memory/forgetting/runner.py) | [Durable deletion and replay barriers](../backend/tests/memory/test_durable_forgetting.py) |
| Downloads readable records after deleting a source | [Readable export visibility](./memory-data-portability.md#readable-export-visibility) and the [JSONL writer](../backend/src/magi/memory/portability/export.py) | [Exported records, lineage, and assets](../backend/tests/memory/portability/test_export_contract.py) |
| Restores a backup or restarts during replacement | [Vault contents](./memory-data-portability.md#package-contents) and [restore transaction and recovery](./memory-data-portability.md#vault-restore-transaction-and-recovery) | [Encrypted vault round trip](../backend/tests/memory/portability/test_vault_v2_roundtrip.py) and [interrupted restore](../backend/tests/memory/portability/test_restore_recovery.py) |
| Changes how long history is kept | [Retention, compression, and deletion](memory-system/retention.md#retention-compression-and-deletion) | [Cold archive retrieval and deletion](../backend/tests/memory/test_cold_archive_retrieval.py) |

See [Developer Entry Points](#developer-entry-points) for layer owners and [the contribution guide](../CONTRIBUTING.md#backend-development) for the local test setup.

## What the Memory System Solves

Magi's memory system organizes local conversations, external activities, and selected runtime results into short-term attention and retrievable, compressible, long-term memory — while keeping chat truth, runtime traces, and plugin intermediate state cleanly separated.

It is responsible for:

- Maintaining short-term attention for the current session
- Projecting selected facts into durable event memory
- Extracting structured cognition from retained events
- Compressing long histories into reviewable summaries and insights
- Distilling reusable execution experience

It is **not** responsible for:

- Serving as the source of truth for complete chat transcripts
- Serving as the source of truth for runtime spans, tool traces, or execution telemetry
- Permanently storing every raw producer payload
- Rendering persona-voiced chat UI cards; memory may provide traceable snippets,
  but chat/persona layers decide how those snippets are presented in a turn

Magi's memory model is layered by **information lifecycle**, not by functional plugin. `L0` is the disposable attention projection over accepted conversation turns; durable memory begins at `L1`:

- `L0` — Short-term attention
- `L1` — Normalized event facts
- `L2` — Structured cognition (with three product subdomains: semantic, state, episodic)
- `L3` — Reflection and summaries
- `L4` — Procedural memory

---

## Mental Model

The memory system has one short-term attention path and one durable evolution path:

```text
Accepted completed chat turn
  -> Shared post-turn understanding
  -> L0 attention delta for the next turn
  -> Optional, separately validated personality or durable-memory candidates

Source signal
  -> Normalized event contract
  -> Routing and retention policy
  -> L1
  -> Optional L2 cognition
  -> Optional L3 reflection
  -> Optional L4 attempt recording and explicit task defaults
```

Examples:

- A user chat message and its accepted assistant reply are first chat truth in `chat.db`. Once that complete turn is durable, shared post-turn understanding may update the session's `L0` attention for the next turn, while selected content is projected independently into `L1`.
- A Chrome browsing burst is aggregated into an `L1` event, which may later feed `L2` relation extraction and `L3` temporal summaries.
- A worker heartbeat is runtime telemetry and should not enter long-term user memory.
- A task completion result may be worth retaining in memory, but the detailed execution trace stays in the runtime trace store.

The memory system sits between "raw data sources" and "higher-level reasoning". It is not the raw data source itself.

Source ingestion follows the same ownership rule. `awareness/` publishes the
neutral `SourceEventEmitted` envelope; `memory/` owns the conversion from that
envelope into a `MemoryEvent`. Timeline read-model projection is owned by
`timeline/`. This keeps source capture separate from memory retention and
timeline presentation.

---

## Runtime Boundaries and Data Stores

Magi explicitly separates chat truth, runtime observations, and persistent memory into different stores.

### Chat Truth

- `~/.magi/data/chat/chat.db`

Holds:

- `chat_sessions`
- `chat_turns`
- `chat_messages`

Read here when you need complete chat transcripts, turn presentation state, or chat-domain read models.

### Runtime Observations

- `~/.magi/runtime/runtime_trace.db`

Holds:

- Turn summaries
- Tool calls
- LLM metrics
- Spans
- Live notifications
- Append-only plugin ingress events

Read here when you need execution replay, debugging, traces, or raw plugin ingress events.

Important rule: runtime observations can feed lightweight prompt-time continuity summaries, but those summaries are lossy and session-scoped. They do not promote execution telemetry into durable memory and do not replace trace inspection tools.

### Persistent Memory

- `~/.magi/data/memory/l1_events.db`
- `~/.magi/data/memory/memory.db`

Holds:

- `L1` fact events stored in `l1_events.db`
- `L0`, `L2`, `L3`, `L4` stored in `memory.db`

Read here when you need historical recall, structured cognition, summaries, long-term insights, or procedural experience.

Product reads must distinguish a successfully opened L1 store with zero matching
events from an unavailable, missing, or unreadable `l1_events.db`. Store failures
return an explicit service-unavailable error and the UI presents a retryable error
state; they must never be rendered as an empty memory history.

### Rebuildable Cache

- `~/.magi/cache/plugins/<plugin_id>/`
- `~/.magi/workspaces/<workspace_id>/cache/`
- `<workspace>/.magi/cache/`

Holds plugin-owned rebuildable intermediate state:

- In-progress source aggregation state
- Flush checkpoints
- Plugin-local computation caches
- Workspace-scoped code indexes and retrieval caches

**Cache is not memory truth.**

Workspace overlays may also hold project instructions, rules, skills, and gitignored runtime checkpoints under `<workspace>/.magi/`. These files are project context or recoverable execution state. They must not be treated as durable memory unless a memory projection pipeline explicitly promotes selected facts into `L1`.

### Memory Data Portability

A restorable vault captures the persisted memory and governance state. Readable
export applies current visibility when writing records and assets. Package
contents, snapshot rules and implementation tests live in
[Memory data portability](./memory-data-portability.md).

---

## Layer Overview

### [Events and ingestion](memory-system/ingestion.md)

Route normalized events, assign stable identities and project chat, plugin and timeline data.

- <a name="event-contract-and-routing"></a>[Event Contract and Routing](memory-system/ingestion.md#event-contract-and-routing)
- <a name="memory_domain"></a>[memory_domain](memory-system/ingestion.md#memory_domain)
- <a name="ingest_target"></a>[ingest_target](memory-system/ingestion.md#ingest_target)
- <a name="cognition_eligible"></a>[cognition_eligible](memory-system/ingestion.md#cognition_eligible)
- <a name="retention_class"></a>[retention_class](memory-system/ingestion.md#retention_class)
- <a name="event-identity-rules"></a>[Event Identity Rules](memory-system/ingestion.md#event-identity-rules)
- <a name="l1-uniqueness-rule"></a>[L1 Uniqueness Rule](memory-system/ingestion.md#l1-uniqueness-rule)
- <a name="concrete-example"></a>[Concrete Example](memory-system/ingestion.md#concrete-example)
- <a name="how-data-enters-the-memory-system"></a>[How Data Enters the Memory System](memory-system/ingestion.md#how-data-enters-the-memory-system)
- <a name="runtime-ingestion-ownership"></a>[Runtime ingestion ownership](memory-system/ingestion.md#runtime-ingestion-ownership)
- <a name="chat-projection"></a>[Chat Projection](memory-system/ingestion.md#chat-projection)
- <a name="sources-and-plugins"></a>[Sources and Plugins](memory-system/ingestion.md#sources-and-plugins)
- <a name="runtime-generated-events"></a>[Runtime-Generated Events](memory-system/ingestion.md#runtime-generated-events)
- <a name="idempotent-personality-outcomes"></a>[Idempotent personality outcomes](memory-system/ingestion.md#idempotent-personality-outcomes)
- <a name="timeline-integration"></a>[Timeline Integration](memory-system/ingestion.md#timeline-integration)

### [L0 — Short-Term Attention](memory-system/attention.md)

Follow a turn into the disposable attention state.


### [L1 facts and manual entries](memory-system/event-facts.md)

Persist source events, establish evidence authority and recover a manual entry.

- <a name="l1--normalized-event-facts"></a>[L1 — Normalized Event Facts](memory-system/event-facts.md#l1--normalized-event-facts)
- <a name="user-authored-manual-entries"></a>[User-authored Manual Entries](memory-system/event-facts.md#user-authored-manual-entries)
- <a name="manual-entry-ownership-and-recovery"></a>[Manual entry ownership and recovery](memory-system/event-facts.md#manual-entry-ownership-and-recovery)
- <a name="evidence-interpretation-and-retrieval-authority"></a>[Evidence Interpretation and Retrieval Authority](memory-system/event-facts.md#evidence-interpretation-and-retrieval-authority)
- <a name="l1-fact-event-storage"></a>[L1 Fact Event Storage](memory-system/event-facts.md#l1-fact-event-storage)
- <a name="manual-entry-application-boundary"></a>[Manual-entry application boundary](memory-system/event-facts.md#manual-entry-application-boundary)

### [L2 — Structured Cognition](memory-system/structured-cognition.md)

Locate the state, semantic and experiential subdomains and their storage owners.

- <a name="l2-product-subdomains"></a>[L2 Product Subdomains](memory-system/structured-cognition.md#l2-product-subdomains)

### [L2 Projection Pipeline](memory-system/projection.md)

Follow projection jobs, conversation understanding and extraction retries.

- <a name="durable-conversation-understanding"></a>[Durable conversation understanding](memory-system/projection.md#durable-conversation-understanding)
- <a name="durable-extraction-retry-policy"></a>[Durable extraction retry policy](memory-system/projection.md#durable-extraction-retry-policy)

### [Grounded claims and write policy](memory-system/grounded-claims.md)

Trace raw evidence through claim grounding, classification, review and semantic routing.

- <a name="evidence-classification-and-write-policy"></a>[Evidence Classification and Write Policy](memory-system/grounded-claims.md#evidence-classification-and-write-policy)
- <a name="l2-write-side-semantic-conventions"></a>[L2 Write-Side Semantic Conventions](memory-system/grounded-claims.md#l2-write-side-semantic-conventions)

### [Entity extraction and resolution](memory-system/entity-resolution.md)

Resolve catalog identities, apply the entity type system and verify extraction order.

- <a name="l2-semantic-extraction-boundary-2026-09-07"></a>[L2 Semantic Extraction Boundary (2026-09-07)](memory-system/entity-resolution.md#l2-semantic-extraction-boundary-2026-09-07)
- <a name="ordered-entity-extraction-contract-2026-09-08"></a>[Ordered entity extraction contract (2026-09-08)](memory-system/entity-resolution.md#ordered-entity-extraction-contract-2026-09-08)
- <a name="catalog-identity-resolution-2026-09-08"></a>[Catalog identity resolution (2026-09-08)](memory-system/entity-resolution.md#catalog-identity-resolution-2026-09-08)
- <a name="explicit-entity-classification-and-identity-changes-2026-09-08"></a>[Explicit entity classification and identity changes (2026-09-08)](memory-system/entity-resolution.md#explicit-entity-classification-and-identity-changes-2026-09-08)

### [Profiles and portraits](memory-system/profiles-and-portraits.md)

Build and qualify user profiles, portrait assertions and first-contact projections.


### [Imported history and authorship](memory-system/history-imports.md)

Trace Markdown, platform conversations and journal content into durable memory with source identity.


### [Embedding identities and index rebuilds](memory-system/vector-indexes.md)

Rebuild indexes, choose vector identities and inspect background progress.


### [L3 — Reflection and Summaries](memory-system/reflection.md)

Generate insights and temporal summaries, including plugin temporal features.

- <a name="insight-generation-contract"></a>[Insight Generation Contract](memory-system/reflection.md#insight-generation-contract)
- <a name="temporal-summary-generation"></a>[Temporal Summary Generation](memory-system/reflection.md#temporal-summary-generation)
- <a name="plugin-temporal-features"></a>[Plugin Temporal Features](memory-system/reflection.md#plugin-temporal-features)

### [L4 — Procedural Memory](memory-system/procedures.md)

Represent recurring procedures with bounded, evidence-backed updates.


### [Retrieval and evidence consumption](memory-system/retrieval.md)

Route L2 queries, retrieve governed records, assemble prompts and verify live source evidence.

- <a name="l2-query-side-unified-query-mode-pipeline"></a>[L2 Query-Side: Unified Query Mode Pipeline](memory-system/retrieval.md#l2-query-side-unified-query-mode-pipeline)
- <a name="portrait-availability-states"></a>[Portrait availability states](memory-system/retrieval.md#portrait-availability-states)
- <a name="retrieval-and-prompt-integration"></a>[Retrieval and Prompt Integration](memory-system/retrieval.md#retrieval-and-prompt-integration)
- <a name="unified-retrieval-pipeline"></a>[Unified Retrieval Pipeline](memory-system/retrieval.md#unified-retrieval-pipeline)
- <a name="governed-record-detail-reads"></a>[Governed record detail reads](memory-system/retrieval.md#governed-record-detail-reads)
- <a name="complete-knowledge-browsing"></a>[Complete knowledge browsing](memory-system/retrieval.md#complete-knowledge-browsing)
- <a name="semantic-assertion-lookup"></a>[Semantic assertion lookup](memory-system/retrieval.md#semantic-assertion-lookup)
- <a name="prompt-strategy"></a>[Prompt Strategy](memory-system/retrieval.md#prompt-strategy)
- <a name="personal-retrieval-and-live-evidence"></a>[Personal retrieval and live evidence](memory-system/retrieval.md#personal-retrieval-and-live-evidence)

### [Source withdrawal and chat correction](memory-system/source-deletion.md)

Remove source evidence, recalculate derived records and handle chat correction requests.

- <a name="canonical-source-deletion"></a>[Canonical Source Deletion](memory-system/source-deletion.md#canonical-source-deletion)
- <a name="chat-recall-correction-boundary"></a>[Chat Recall Correction Boundary](memory-system/source-deletion.md#chat-recall-correction-boundary)

### [Correction, review and user agency](memory-system/corrections.md)

Apply governed corrections and relationship withdrawals to derived knowledge.

- <a name="user-agency-and-privacy"></a>[User Agency and Privacy](memory-system/corrections.md#user-agency-and-privacy)
- <a name="current-relationship-withdrawal"></a>[Current relationship withdrawal](memory-system/corrections.md#current-relationship-withdrawal)
- <a name="experience-and-correction-application-boundaries"></a>[Experience and correction application boundaries](memory-system/corrections.md#experience-and-correction-application-boundaries)

### [Retention, Compression, and Deletion](memory-system/retention.md)

Read retained history, advance retention and clear data across storage layers.

- <a name="general-rules"></a>[General Rules](memory-system/retention.md#general-rules)
- <a name="reading-retained-history"></a>[Reading retained history](memory-system/retention.md#reading-retained-history)
- <a name="bounded-retention-progress"></a>[Bounded retention progress](memory-system/retention.md#bounded-retention-progress)
- <a name="destructive-full-clear-boundary"></a>[Destructive Full-Clear Boundary](memory-system/retention.md#destructive-full-clear-boundary)
- <a name="what-compression-means"></a>[What Compression Means](memory-system/retention.md#what-compression-means)

### [Memory correctness and diagnostics](memory-system/quality.md)

Inspect pending reviews, identity ambiguity, processing failures and journey evaluation.

- <a name="memory-correctness-and-consumption-contracts"></a>[Memory Correctness and Consumption Contracts](memory-system/quality.md#memory-correctness-and-consumption-contracts)
- <a name="pending-review-pagination"></a>[Pending review pagination](memory-system/quality.md#pending-review-pagination)
- <a name="entity-identity-and-ambiguous-names"></a>[Entity identity and ambiguous names](memory-system/quality.md#entity-identity-and-ambiguous-names)
- <a name="profile-worthiness-of-observed-objects"></a>[Profile-worthiness of observed objects](memory-system/quality.md#profile-worthiness-of-observed-objects)
- <a name="independent-evidence-and-confidence"></a>[Independent evidence and confidence](memory-system/quality.md#independent-evidence-and-confidence)
- <a name="readable-profile-expressions-and-provenance"></a>[Readable profile expressions and provenance](memory-system/quality.md#readable-profile-expressions-and-provenance)
- <a name="episode-processing-status-and-bounded-requests"></a>[Episode processing status and bounded requests](memory-system/quality.md#episode-processing-status-and-bounded-requests)
- <a name="memory-quality-diagnostics"></a>[Memory quality diagnostics](memory-system/quality.md#memory-quality-diagnostics)
- <a name="processing-failures-in-the-overview"></a>[Processing failures in the overview](memory-system/quality.md#processing-failures-in-the-overview)
- <a name="chinese-journey-regression-and-live-evaluation"></a>[Chinese journey regression and live evaluation](memory-system/quality.md#chinese-journey-regression-and-live-evaluation)

## Operating Rules

These rules must be followed during day-to-day development:

1. Chat transcript truth lives in `chat.db`, not in `L1`
2. Runtime trace truth lives in `runtime_trace.db`, not in `L1`
3. `L1` is the canonical fact projection layer
4. `L2`, `L3`, `L4` are all derived layers that must explain their provenance from lower layers
5. Cache is a rebuildable layer and must not become an implicit truth layer
6. `event_id` is a stable external reference, not a source identity surrogate or business dedup key
7. When `idempotency_key` is present, business uniqueness is defined by `(source, event_type, idempotency_key)`
8. Read paths needing producer-side business identifiers should prefer `source_item_id`, then `idempotency_key`, not `event_id`
9. L1 retrieval authority and L2 write policy must share evidence classification semantics
10. Raw L1 writes can tolerate evidence-classifier failure; fact promotion and L2 graph/assertion writes must not treat unknown evidence as authoritative by default
11. Fact-like retrieval modes must constrain authoritative evidence before topK selection; answer-projection filters are only a last-mile guard
12. Span-level retrieval atoms, if introduced, are derived projections that hydrate back to raw `fact_events`; they are not new raw facts
13. Classifier, policy, embedding profile, and index-version changes mark derived evidence/index records stale and rebuild them instead of mutating `fact_events.content`
14. User deletion of an L1 source must use the unified cross-layer workflow; direct L1 soft-delete helpers are maintenance internals, not product deletion APIs
15. Source tombstones are written before derivative cleanup and are checked again on L2, L3, L4, and L0 write or restore paths so replay fails closed
16. Public correction history and ordinary memory reads must redact or exclude forgotten content; only backend-governed history may expose correction details and decide revert eligibility

---

## Developer Entry Points

Main implementation entry points:

- [backend/src/magi/memory/\_\_init\_\_.py](../backend/src/magi/memory/__init__.py) — Public package entry point for the unified memory store

- [backend/src/magi/memory/unified_store.py](../backend/src/magi/memory/unified_store.py) — Unified L0-L4 memory store composition and lifecycle coordination

- [backend/src/magi/memory/store_source_event_forgetting.py](../backend/src/magi/memory/store_source_event_forgetting.py) and [backend/src/magi/memory/source_event_governance.py](../backend/src/magi/memory/source_event_governance.py) — Cross-layer source deletion and durable replay barriers

- [backend/src/magi/memory/store_corrections.py](../backend/src/magi/memory/store_corrections.py) and [backend/src/magi/memory/l2/corrections/](../backend/src/magi/memory/l2/corrections/) — Privacy-safe correction audit projection, correction lineage, future-write rules, and revert governance

- [backend/src/magi/memory/manual_entries/](../backend/src/magi/memory/manual_entries/) — User-authored source records, retry-safe L1 projection, and attachment storage

- [backend/src/magi/memory/layer_protocol.py](../backend/src/magi/memory/layer_protocol.py) and [backend/src/magi/memory/layers/](../backend/src/magi/memory/layers/) — Fan-out ingestion protocol and layer adapters for L1, L2 projection/pipeline, and L4; L0 attention is derived separately after accepted chat turns

- [backend/src/magi/memory/subscribers/memory_ingestion_subscriber.py](../backend/src/magi/memory/subscribers/memory_ingestion_subscriber.py) — Event-bus subscriber that translates domain events into normalized memory events

- [backend/src/magi/memory/event_contracts.py](../backend/src/magi/memory/event_contracts.py) — Standard event contracts and normalization logic

- [backend/src/magi/memory/l0/working_memory.py](../backend/src/magi/memory/l0/working_memory.py) — `L0` short-term attention store

- [backend/src/magi/memory/l1/event_store.py](../backend/src/magi/memory/l1/event_store.py) — `L1` fact event store, retrieval, and vector index

- [backend/src/magi/memory/l2/store.py](../backend/src/magi/memory/l2/store.py) — `L2` durable cognition store (knowledge graph, assertions, episodes, projection jobs)

- [backend/src/magi/memory/l2/pipeline/__init__.py](../backend/src/magi/memory/l2/pipeline/__init__.py) — `L2` extraction and cognition pipeline facade, durable projection job claim/batching

- [backend/src/magi/memory/l2/episode_formation.py](../backend/src/magi/memory/l2/episode_formation.py) — Streaming episode assignment and consolidation

- [backend/src/magi/memory/evidence/classifier.py](../backend/src/magi/memory/evidence/classifier.py) — Shared deterministic evidence classification used by L1 retrieval and L2 write governance

- [backend/src/magi/memory/evidence/policy.py](../backend/src/magi/memory/evidence/policy.py) — Shared rule-based policy per evidence class for L1 retrieval authority and L2 write governance

- [backend/src/magi/memory/l1/event_store.py](../backend/src/magi/memory/l1/event_store.py) — `L1EventStore.backfill_evidence_annotations` maintenance path for repairing missing or stale L1 evidence annotations

- [backend/src/magi/memory/l3/summary_store.py](../backend/src/magi/memory/l3/summary_store.py) — `L3` summaries and evidence backlinks

- [backend/src/magi/memory/l4/procedural_memory.py](../backend/src/magi/memory/l4/procedural_memory.py) — `L4` procedural memory

- [backend/src/magi/memory/l4/task_preferences.py](../backend/src/magi/memory/l4/task_preferences.py) — Explicit task-handling preferences stored as `L4` procedural memory

- [backend/src/magi/memory/hybrid_retrieval/service.py](../backend/src/magi/memory/hybrid_retrieval/service.py) — Cross-layer unified retrieval orchestrator

- [backend/src/magi/memory/hybrid_retrieval/mode_registry.py](../backend/src/magi/memory/hybrid_retrieval/mode_registry.py) — Query mode registry (9 unified modes)

- [backend/src/magi/memory/hybrid_retrieval/l2_handler.py](../backend/src/magi/memory/hybrid_retrieval/l2_handler.py) — L2-specific handler with semantic frame planning

- [backend/src/magi/memory/event_translation.py](../backend/src/magi/memory/event_translation.py) — Projections from admitted domain events to the memory contract

- [backend/src/magi/awareness/ingestion_gateway.py](../backend/src/magi/awareness/ingestion_gateway.py) — Source / plugin event publish entry point

---

## Checklist for Plugin and Feature Developers

When connecting a new memory source, answer these questions first:

1. Is it transcript truth, runtime trace, or durable memory projection?
2. Should it become durable `L1` evidence, influence the current L0 attention
   projection through a governed source reference, or remain outside memory?
3. What is the correct `memory_domain`?
4. Should it participate in downstream cognition?
5. What is the correct `retention_class`?
6. What is its source-side item identity?
7. What is its business idempotency key?

If these questions cannot be clearly answered, the feature is typically not ready to write into memory.

### Common Mistakes

- Writing raw runtime telemetry directly into `L1`
- Using `event_id` as a business source ID
- Defaulting `source_item_id` as the dedup key
- Writing mutable runtime intermediate state into the durable memory store
- Copying complete chat transcript truth into `L1`

---

## What This Document Intentionally Does Not Cover

This document does not describe:

- Phased implementation plans
- Temporary migration choreography
- Legacy schema compatibility layers
- Speculative new layers beyond `L4`

These belong in task plans, design drafts, or change notes — not in the long-term source-of-truth document.

---

## Summary

Magi's memory system is built on a simple but firm separation:

- Chat truth is not memory
- Runtime trace is not memory
- Durable memory starts from normalized `L1` facts

On this foundation:

- `L0` keeps a bounded, disposable projection of what still matters for the
  next conversational turn
- `L1` stores canonical durable facts
- `L2` provides structured cognition across three subdomains: semantic memory (entities, relations, preferences), state memory (versioned latest-truth with supersession), and episodic memory (activity episodes and explicitly confirmed experiences)
- `L3` compresses and reflects
- `L4` tracks operation reliability and explicit task defaults

The query pipeline uses a unified `query_mode` system, each mode defining its own evidence shape, reducer, and authoritative evidence scope. Retrieval is mode-adaptive, with per-mode RRF weight profiles and structured semantic frames for L2 queries.

User agency is first-class: users can confirm, correct, reject, annotate, and
forget memory artifacts. Correction changes the governed interpretation while
retaining historical evidence; source deletion removes the selected evidence and
its dependent memory across layers, with durable barriers against replay.
Privacy scope is carried on every durable L2 object.

The identity model must always be clear:

- `id` — Internal join key
- `event_id` — Stable external reference
- `source_item_id` — Source-side identity
- `idempotency_key` — Business idempotency key
