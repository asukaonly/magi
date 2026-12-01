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
| Connects a source or writes a note | [Ingestion](#how-data-enters-the-memory-system) and [manual entry ownership](#manual-entry-ownership-and-recovery) | [Manual entry projection journey](../backend/tests/memory/manual_entries/test_projection_journey.py) |
| Finds an old event or opens its evidence | [Personal retrieval and live evidence](#personal-retrieval-and-live-evidence) and [retained history](#reading-retained-history) | [Original evidence after archival](../backend/tests/memory/test_cold_archive_retrieval.py) and [Chinese memory journey](../backend/tests/memory/journeys/test_chinese_memory_journey.py) |
| Corrects a relationship | [User agency](#user-agency-and-privacy) | [Retained evidence](../backend/tests/memory/l2/corrections/test_source_event_forgetting.py) and [edge vectors](../backend/tests/memory/l2/test_edge_vector_forgetting.py) |
| Adds evidence to a relationship, or deletes one of its sources | [Relationship writer](../backend/src/magi/memory/l2/graph/writes.py) and [evidence for a validity period](../backend/src/magi/memory/l2/graph/support.py) | [Relationship support after source deletion](../backend/tests/memory/l2/test_relationship_evidence_retraction.py) |
| Removes evidence behind a user preference | [Assertion evidence withdrawal](../backend/src/magi/memory/l2/assertions/source_event_forgetting.py) | [Independent support, user confirmation and replay in a fresh process](../backend/tests/memory/l2/test_preference_source_retraction.py) |
| Asks chat to forget a named personal fact | [Chat withdrawal](../backend/src/magi/chat/memory_withdrawal.py) resolves original user evidence across sessions and submits its IDs to durable forgetting | [Correction, withdrawal and recall after reopening the stores](../backend/tests/chat/test_parking_memory_withdrawal.py) |
| Deletes a source or chat message | [Canonical source deletion](#canonical-source-deletion) and the [forgetting runner](../backend/src/magi/memory/forgetting/runner.py) | [Durable deletion and replay barriers](../backend/tests/memory/test_durable_forgetting.py) |
| Downloads readable records after deleting a source | [Readable export visibility](./memory-data-portability.md#readable-export-visibility) and the [JSONL writer](../backend/src/magi/memory/portability/export.py) | [Exported records, lineage, and assets](../backend/tests/memory/portability/test_export_contract.py) |
| Restores a backup or restarts during replacement | [Vault contents](./memory-data-portability.md#package-contents) and [restore transaction and recovery](./memory-data-portability.md#vault-restore-transaction-and-recovery) | [Encrypted vault round trip](../backend/tests/memory/portability/test_vault_v2_roundtrip.py) and [interrupted restore](../backend/tests/memory/portability/test_restore_recovery.py) |
| Changes how long history is kept | [Retention, compression, and deletion](#retention-compression-and-deletion) | [Cold archive retrieval and deletion](../backend/tests/memory/test_cold_archive_retrieval.py) |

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
  -> Optional L4 experience distillation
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

### L0 — Short-Term Attention

`L0` is the bounded, disposable attention state for the current conversation.
It answers one question: what must Magi still keep in mind to receive the next
turn naturally? Its current production source is accepted complete chat turns.
It is not a new source of truth and not a smaller long-term memory store.

It may hold:

- Current topics, concerns, and the user's immediate intent
- Explicit, time-bounded parts of the user's current situation
- Open loops such as unanswered questions, deferred threads, and promises;
  an executable task is one possible subtype, not the organizing center
- Active people, places, media, projects, or other objects, together with why
  each one matters in the current conversation
- Local constraints, recent decisions, and shared understanding that must
  continue to shape the next reply

Each attention item carries a compact neutral summary, source turn or event
references, whether it was explicit or inferred, confidence and salience,
first-seen and last-reinforced timestamps, and a lifecycle state such as
`active`, `background`, `resolved`, or `superseded`. An inferred item must never be
presented as a user-confirmed fact. Repeated evidence reinforces an item;
answers and explicit closure resolve it; corrections supersede it; a topic
shift lowers its salience. Those semantic updates can retire or background an
item before its fixed deadline; when no later update arrives, time-based
expiry is the safety fallback.

The storage and forgetting contracts reserve both turn and event provenance so
future governed producers can participate without weakening deletion rules.
No source or generic event-ingest path currently creates L0 attention.
Accepted chat outcomes produce semantic attention deltas, while durable
background-task attempt and terminal notifications directly reopen or close
only the task-linked open loop. Those lifecycle notifications never create
personality or durable-memory observations.

L0 is generated only from accepted, complete turns. The user message and the
accepted assistant outcome must already be durable in `chat.db`, and the exact
delivery attempt must be terminal, before the turn can enter attention
analysis. The current user message is therefore never copied into L0 before
answering that same message. Failed, cancelled, stale, superseded, internal
tool-only, or partially persisted turns do not enter the L0 analysis batch or
advance its last-processed marker.

Post-turn understanding is shared rather than duplicated across memory and
personality features. One bounded analysis batch may emit an L0 attention
delta, personality or relationship observations, and candidates for durable
memory. Those outputs remain separate contracts: each owner validates and
stores only its own projection, and no L0 inference becomes durable merely
because it was produced in the same model call.

The default attention-update policy is:

- Update after three newly accepted complete turns for the session
- Flush after 30 seconds of conversational idle time
- Enforce a 90-second maximum delay from the first pending accepted turn, even
  if later activity keeps resetting the idle timer

These values are configurable as
`attention_update_turn_threshold`,
`attention_update_idle_seconds`, and
`attention_update_max_delay_seconds`. Explicit correction, topic closure,
important current-state change, a new local constraint, or a promise that must
be carried forward may trigger an immediate update instead of waiting for the
batch when it matches the scheduler's conservative message patterns or one of
the explicitly urgent fact kinds. Unmatched wording follows the ordinary batch
timers. Repeated enqueue attempts for the same turn are suppressed while the
same scheduler instance still remembers that turn. There is currently no
separate semantic pre-filter that guarantees acknowledgement-only turns never
join a later analysis batch.

Attention updates run asynchronously and never delay display or delivery of an
accepted reply. One runtime-scoped service schedules bounded analysis while the
chat-owned outbox retains accepted work durably. Updates for one session are
serialized and at most two model analyses run across distinct sessions. Stable
accepted-outcome identity is distinct from source-turn identity, so separate
durable deliveries are not collapsed. Background identity also includes its
attempt. Each model request contains at most twenty turns. The in-memory queue
holds at most sixty turns per session; eviction or a shutdown does not settle the
durable outcome. Recovery can admit it again after capacity becomes available.

Batch membership and model analysis are frozen before applying effects. A failed
attempt uses durable exponential backoff with five attempts, after which the
unfinished batch remains visible for manual retry. An L0 revision conflict can
refresh only the attention patch against the latest frame while retaining frozen
personality observations. Each destination commits its receipt with its own effect
and the outbox acknowledges those destinations separately. A restart between an
effect and its acknowledgement therefore cannot duplicate the update. The stores
do not form one cross-database transaction; partial completion is recoverable.

Durable and runtime forgetting barriers are checked before and after analysis,
before L0 writes and before each personality or observation write. Source mutation
or removal revokes its batch and frozen analysis; surviving outcomes are regrouped
without the removed evidence. Durable clear markers also block work before physical
source deletion finishes. Completed-effect receipts remain authoritative during
recovery and explicit retries.

Each queued turn therefore carries the durable accepted response's own commit
time, not the later time at which its detached enqueue task happened to run.
Every activated durable forget request advances the runtime memory epoch and
establishes a conservative post-turn boundary. Prepared chat intents do not
take effect until their runtime deletion barrier is activated. Exact raw chat
turns discovered by deletion pages receive a shared per-turn cutoff. A late
write is governed by the source turn's accepted time rather than by the later
time at which analysis happened, including when L0 is disabled and only
personality processing is active. Permanent event and session barriers remain
separate from temporal turn cutoffs. A genuinely new accepted outcome after a
temporal cutoff may form new attention unless its durable source identity was
permanently forgotten.

Removing or replacing one chat-agent instance does not stop the shared service.
Runtime shutdown gives the scheduler a bounded flush window, then cancels remaining
work. Cancellation retains durable work and an abrupt process exit leaves a fenced
lease that can be recovered after expiry. Startup restores checkpointed attention
and recovers the outbox references; it does not scan historical transcripts to
create new work retroactively. Ordinary prompt assembly continues to use the
canonical Model Context ownership described in the runtime architecture.

Active items that pass the confidence and salience thresholds are injected
directly as a small, explicitly labelled short-term-context block. Background or
low-salience items are not injected on every turn. Prompt assembly includes a
trustworthy background item only when its compact summary, linked entity, or
linked task shares normalized terms with the current message. It remains
labelled as reference-only background and is explicitly not a new instruction;
selection does not change its stored status back to `active`. Otherwise it
stays out of the prompt. L0 may help resolve references and shape an
explicit long-term-memory query, but L0 itself does not enter the L1-L4
retrieval index.

All L0 state is optional and disposable. Expiry or eviction changes only what
short-term guidance may be supplied to a later prompt; it never cancels,
retries, resumes, or recovers chat work. Live runs, pending interruptions,
cancellation controls, tool results, and execution checkpoints remain owned by
the chat/runtime domains. Chat owns the full transcript and rolling
conversation summaries. `L1` and `L2` own durable evidence and current durable
facts, while personality owns relationship depth and Magi's dynamic persona
state.

The attention-update schedule and the checkpoint schedule are distinct.
Attention-update settings decide when accepted turns are understood; the
checkpoint interval decides how quickly an already changed L0 projection is
persisted. A dirty-state checkpoint remains debounced. Successful commits
acknowledge the dirty version captured under the checkpoint lock, coalescing
changes that arrived while the writer was waiting. Later mutations remain dirty
for another pass, and transient failures retain pending work for retry. Normal
shutdown flushes changed live sessions. Restart restore keeps only valid,
still-relevant bounded items and discards malformed rows individually.

Expiry is based on the attention item's meaning, not the chat transcript's
retention. The current defaults are six hours for `situation`, 24 hours for
`focus`, `active_object`, `constraint`, and `consensus`, and 72 hours for
`open_loop`. Reinforcement refreshes the kind-specific deadline. Resolved and
superseded items are retained for one hour for inspection but are not injected
into prompts. Expiry is enforced when attention is read or restored; periodic
maintenance removes an idle L0 session only after its remaining attention has
also expired. A row may therefore remain physically present until a read,
checkpoint, or maintenance pass, even though it is already logically
ineligible for prompt use.

L0 may compose chat-owned information in its expert workbench view without
becoming its owner. In particular, context-window usage belongs to the accepted
chat outcome in `chat.db`: it must survive L0 expiry, restore after restart, and
follow visible-answer deletion semantics. Prompts and the chat meter read the
durable chat record.

Attention items that depend on source turns or events retain those references.
When a source is forgotten, affected items are removed or recomputed in live
state and checkpoints. Prompt reads and restart restore recheck source
tombstones, per-turn cutoffs, entity projection blocks, and governed time
ranges so incomplete cleanup cannot re-expose an item. Task attempt and
completion updates change lifecycle state without replacing the original
evidence time. This prevents a later task notification from making old evidence
look newer than its deletion cutoff. Shared per-turn cutoffs survive an
ordinary L0 clear and are removed only by full-memory clear. Full-memory clear
removes dormant rows and vector content from every persisted memory layer even
when that optional layer is disabled in the current runtime.
Normal expiry and checkpoint maintenance never weaken these barriers.

### L1 — Normalized Event Facts

`L1` is the durable fact layer and the factual foundation of the entire memory system.

It stores normalized events that are stable enough to participate in downstream processes:

- Recall
- Search
- Cognition
- Reflection
- Audit and debugging of memory projection pipelines

If a fact will later affect the system's understanding, review, or reasoning, it typically enters `L1` first.

Key properties:

- Durable fact events
- Unified source-normalized contract
- Explicit domain / retention / cognition policies
- Supports vector retrieval and keyword retrieval
- Preserves source-side identity and business idempotency
- Maintains rebuildable source-facet indexes for exact structured recall over
  source-owned fields such as photo locations/counts, browser domains/visit
  counts, and music tracks/artists/play counts
- Vector index uses `event` as the parent object and `chunk` as the retrieval unit: long texts are split into overlapping chunks for vector indexing, then collapsed back to the parent event during retrieval
- `L1` / `L3` / `L4` hybrid retrieval passes through a unified reranker stage after RRF; heuristic reranking is always active
- L1 compares each eligible event's best chunk distance within the heuristic reranking window. If distances separate the candidates, the stronger of semantic relevance and token overlap contributes to the score, and recency scales the evidence for that match. Equal or unavailable distances leave the lexical scoring path in effect.
- L1 quoted-title matching compares the same normalized token representation for the query and event text, so stemming or stop-word removal cannot hide a title that the event actually contains.
- An optional local cross-encoder reranker can add semantic relevance scoring on top of the heuristic stage
- The cross-encoder reranker is driven by `agent.memory.reranker.cross_encoder` and loads a managed ONNX model by `managed_model_id`; if it is disabled or the model files are unavailable, retrieval falls back to heuristic reranking without interruption

Examples:

- User-authored content
- Chat projection memory facts
- Chrome history bursts
- Hourly app usage summaries

Counter-examples:

- Complete chat transcript truth
- Heartbeat noise
- Step-by-step execution traces
- Exact tool arguments, latencies, and raw tool outputs from a specific turn

#### User-authored Manual Entries

The `manual_entries` row is the product's editable source record; its immutable
L1 projection is the canonical input to recall, timeline assembly, episodes,
experiences, mood aggregation, and later summaries. Editing projected content
does not rewrite the previous L1 event. The mutation path uses the same governed
write boundary as durable forgetting: it checks the replacement occurrence,
atomically stores the complete replacement source snapshot and deterministic
reservation, and writes the replacement L1 event before releasing that
boundary. The pending source stays hidden while the old projection is cleaned
and the new link is completed. A failed or ambiguously committed step therefore
leaves a discoverable recovery identity rather than an unowned L1 event.
Mutations for one entry are serialized, and retries resolve the same replacement
identity instead of producing duplicate source rows.

Creation preserves the user's source row even if its initial L1 projection
temporarily fails. The API returns the saved entry with `memory_status=pending`;
the product closes the editor and tells the user that related memory will finish
later. A later repair completes the same deterministic projection. Startup
recovery pages lightweight identities and checks linked L1 states in batches,
then periodically revisits only durable unfinished rows and exact identities
whose prior batch check failed.

Deletion first closes source mutation and projection completion with a durable
request marker, then governs the linked, reserved, and deterministically
reconstructable event identities across every memory layer. External event or
time-range forgetting uses the same source-owner boundary: selecting the
entry's current occurrence gates and finalizes the source in that forget
operation, while selecting an obsolete projection version removes only that
old event and does not delete the current entry. A time-range rejection before
an edit reservation preserves the old entry so the user can change the time and
retry; a source-identity rejection, or forgetting that wins after the
replacement write, terminalizes the old entry and requires a new identity.
If an initial projection has not reached L1 yet, the durable time-range barrier
still removes the covered source from manual-entry lists and attachment access
as soon as forgetting returns; recovery then completes source deletion without
re-exposing it.
Public list, timeline, and attachment reads exclude pending-deletion and deleted
entries.

Uploaded manual-entry assets are content-addressed but not public by possession
of the reference. The timeline asset route serves an asset only while it is
referenced by an active manual entry, a non-invalidated experience, an experience
draft, or a saved timeline cover. Removing the final user-visible owner makes a
previously known asset reference unreadable without requiring immediate file
garbage collection. Product copy must therefore describe deletion as removing
access to the attachment, not as immediate physical file erasure, unless
owner-aware garbage collection has confirmed that the stored bytes were removed.
An `asset_ref` is a durable resource identity, not an access credential. Desktop
rendering additionally requires a short-lived gateway ticket, but ticket
issuance never bypasses the active-owner and deletion checks described above.
Tickets are not stored in memory records, timeline projections, experience
drafts, chat payloads, or plugin state.

##### Manual entry ownership and recovery

Manual entries are authored by the canonical local user. Their immutable L1
projection carries that identity before the durable cognition handoff; downstream
extraction must never guess the author from first-person wording. Startup recovery
checks both linked-event visibility and canonical ownership in bounded pages. An
active projection with invalid ownership is replaced through the ordinary governed
replacement workflow, invalidating the old derivations and retaining retry safety.
Deleted or forget-blocked entries remain deleted. Saving source text does not imply
that extraction has produced a portrait fact or a pending review.
The first-use portrait includes the manual entry action. Save feedback distinguishes
accepted source text from pending cognition. Retrying an unchanged draft reuses its
entry identity, so a lost response cannot create a duplicate source entry.

#### Evidence Interpretation and Retrieval Authority

`L1` raw events and retrieval authority are separate concerns. The raw event row records what happened; evidence interpretation records how that event is allowed to participate in fact recall, episode recall, audit views, and downstream cognition.

Evidence interpretation is shared memory governance, not an `L2`-only helper:

- Classification answers what the evidence is: user assertion, user question, user request, assistant freeform answer, assistant quote, tool result, external observation, runtime signal, or other explicit class.
- Policy answers what the evidence can do: enter fact-like retrieval, remain episode/audit-only, write L2 graph/assertions, affect snapshots, count as new evidence, or require a source backlink.
- L2 may admit user prose for semantic extraction without upgrading that event's L1 retrieval authority. Claim evidence records the model's assertion mode, the host-verified source author, and the original event class; this is Claim provenance, not a new L1 span index.
- The baseline durable annotation is event-level. Span-level retrieval atoms are optional derived projections for mixed or long events once they are justified by measured retrieval pollution, not the default raw-memory shape.
- If span-level atoms are introduced, they must hydrate back to the parent `fact_events` row and be protected by immutable source text or content-hash validation.

Fact-like retrieval must constrain the searchable evidence pool before ranking and topK selection. It must not depend on broad L1 recall followed by answer-projection filtering as the primary defense. Assistant memory answers, user recall questions, runtime artifacts, and ungrounded assistant text can remain retrievable in conversation, episode, audit, or debug contexts, but they are not authoritative evidence for new user facts.

Raw `fact_events` content is not rewritten to fix retrieval behavior. Classifier, policy, embedding profile, and index changes mark derived evidence/index records stale and trigger rebuilds; they do not mutate the original L1 fact.

L2 resolves each admitted event's evidence body once when building its extraction
window. A source event uses its capture-time `l1_event_payload` text when present
and nonempty, otherwise its raw event content. Imported Markdown documents already
own their complete normalized content in the event row. Extraction never rereads a
live source file. Payload-storage read errors fail the attempt for ordinary queue
retry; they must not silently complete extraction from a summary.

`L2BatchEvent.content` is that resolved body. Window texts are derived from those
events, including empty entries, rather than maintained in a separate positional
list. Phase 1 prompts, entity and profile-signal validation, Claim grounding, and
supporting-evidence locators all consume this same body. Raw L1 content,
classification, independent-evidence grouping, and source projection permissions
retain their existing ownership.

Claim grounding and evidence location share one occurrence matcher. It preserves
the source's authorship rules, including personal-document author-prose spans and
the exclusion of explicit quote/code blocks in user messages. Case, Unicode, and
whitespace normalization may assist matching, but stored `start`/`end` offsets are
zero-based Python Unicode character offsets into the unchanged evidence body,
with an exclusive end. Supporting locators record `content_source`
(`event_content` or `pinned_payload`), the SHA-256 `content_hash` of that UTF-8 body,
and the existing `quote_hash`. A repeated quote in a code/quote block cannot steal
the location of a later authored occurrence.

The same-note ingress regression exercises source-event projection and confirmed
Markdown import through durable L1 storage, the real Phase 1 prompt/validation
path, and persisted Claim locators. It checks body-only facts, rejected quotations,
and unchanged source restrictions. Its scripted model responses establish host
pipeline correctness, not production model extraction quality.

Source-facet indexes are `L1` retrieval infrastructure, not `L2` cognition.
They preserve source-owned exact fields needed for coverage-sensitive queries
where top-K text/vector recall is insufficient, for example "how many photos at
this place", "how many visits to this domain", or "how many plays by this
artist". Plugins may provide these fields through `domain_payload.source_facets`;
`L1` may also rebuild facets from older persisted metadata when the source facts
are still present. A structured recall result may claim total coverage only
inside the explicit source/facet/time/user scope used to query that index.

#### Canonical Source Deletion

Manual-entry edits carry the original authored-content `revision`. The single
center writer checks it inside the entry mutation lock, which also owns the
cross-store projection workflow. Weather and projection progress do not change
this revision. A stale edit with different requested content returns 409; a
retry whose requested fields already match the source returns the existing
receipt and can finish its pending projection without rewriting content. Missing
versions return 428. The editor preserves conflicting drafts until an explicit
reload of `GET /manual-entries/{entry_id}`; this read excludes deletion and
unconfirmed replacement states. Delete and clear-weather remain explicit,
idempotent commands rather than whole-entry snapshot replacement.

Deleting an L1 source event is a cross-layer governance operation, not a direct
soft-delete of one row. The unified workflow separates permanent replay
barriers from broader derivative-cleanup references. Permanent barriers include
the canonical event identity, an optional source-owned item identity, and the
source + event-type + idempotency identity. A linked chat turn may still be used
to clean older coarse-grained derivatives, but it is not permanently blocked by
a single-event or single-message deletion. Turn and session identities become
permanent barriers only when the user deletes that whole turn or session.
Internal source replacement, such as editing a manual entry, blocks the old
event and idempotency identity without blocking the reusable source item. A
paged bulk deletion completes the permanent barrier phase for the selected set
before it starts removing individual rows. This prevents a concurrent
projection, source replay, or later resynchronization from recreating memory
while cleanup is in progress without poisoning an unrelated replacement.

Chat deletion enters this workflow through the Python runtime even in the
desktop build. A session delete first proves that the active session belongs to
the requesting user; an unknown session or wrong owner creates no barrier. A
single-message delete selects L1 rows by both session and message identity,
leaves sibling L1 messages from the same turn visible, and permanently blocks
that source-owned message from being projected again. Turn-linked derivatives
that cannot be attributed more precisely are removed conservatively, without
turn-wide replay blocking. The L1 session preview is rebuilt from surviving
events after a message delete and scrubbed when the whole session is deleted.
After memory cleanup succeeds, single-message deletion first commits an
inaccessible redacted row, removes its public attachment metadata, invalidates
session boundary summaries, clears the complete session Model Context Log and
Surface, clears reply previews that point to it, and rebuilds the visible
session preview. Clearing the complete model context is conservative and
necessary because surviving tool results or summaries may still derive from the
deleted message; the visible transcript is never used to reconstruct a partial
prompt history. A user message also owns the execution boundary for
its turn, so deleting that message removes its delivery copy and linked turn
trace. Deleting a completed assistant message preserves the originating user
turn's trace and delivery row; if its reply is still unfinished, the runtime
closes that delivery so the deleted assistant response cannot be regenerated. A
managed attachment or derived file is deleted only when no other visible
message in an active session still owns that same asset. The redacted message
and its private asset-retry references are physically removed only after the
required trace and file cleanup succeeds. Transcript-snapshot and whole-session
deletion use the same two-phase ordering; a deleted session keeps only its
scrubbed session tombstone after its messages and turns are finalized. These
chat changes start only after memory cleanup succeeds, so a failed memory
request remains visible and retryable. If later physical cleanup fails, the
content is already inaccessible and durable recovery can safely finish it.

Private code-delegation evidence follows the same ownership rule. The tool
registers the exact session, turn, delegation, and workspace before it creates
local artifacts; a committed assistant message then adds its visible ownership
reference. Deleting a message, transcript, session, or all conversations removes
an unshared delegation's logs, diffs, temporary worktree, and private branch.
If another visible message in an active session still references the same
delegation, those artifacts remain available. Edits already applied to the
user's main workspace are not chat-owned evidence and are never reverted.
Cleanup failure leaves the redacted transcript inaccessible and retains only
the private registry required to retry safely.

Committed assistant replies reach L1 through a durable chat-owned projection
queue rather than a best-effort call in response post-processing. Deleting a
message, session, or chat history first activates the durable forget intent;
only then may the matching pending or claimed projection row be cancelled.
This ordering matters for an already claimed worker: the permanent source
barrier rejects any late `AIResponse` ingestion, while lease ownership prevents
that worker from completing or re-creating cancelled work. Startup recovery
uses the same ordering, so a crash cannot make a deleted assistant answer
return to memory.

Each layer owns removal of its own derivatives:

- L2 removes the forgotten occurrence from assertion and relationship evidence,
  entity mentions and facets, episode and experience membership, experience
  seeds and drafts, mood aggregates, correction effects, and derived profile or
  insight dependencies. Claims with independent evidence are recomputed; claims
  with no trustworthy evidence are archived. Entities with remaining evidence
  are rebuilt, while source-only aliases, catalog entries, search rows, and
  vectors are removed. Daily mood projections persist every contributing event
  identity and recheck source deletion or governed time-range barriers in the
  same write transaction; legacy mood rows without attributable sources are
  discarded during schema upgrade.
- L3 removes the source link and search/vector material. A summary with remaining
  evidence becomes stale for regeneration; one with no trustworthy evidence is
  retired.
- L0 removes or recomputes attention items linked by a deleted turn, event, or
  governed time range, then rechecks the same governance on new writes, prompt
  reads, and restart restore.
  Deleting one user chat message removes its execution-owned state without
  clearing unrelated working state. A newer run continues only when the target
  is still unconsumed; if its context may contain the deleted message, that run
  is cancelled and terminalized. Admitted turns that have not established a
  run are recorded in the first durable delete intent, stopped before deletion,
  and replayed only after the remaining context is rebuilt.
  Deleting a completed assistant message preserves the originating user turn's
  execution root, although an unfinished run may still be cancelled by the
  runtime privacy boundary. Deleting a session or all chat history still clears
  the complete L0 session.
- L4 retires a procedural skill when the deleted source contributed to its
  learned aggregate, removes its searchable/vector and L4 trace material, and
  refuses future learning from a deleted or time-range-governed event.
- L1 hides the complete selected source set as soon as the durable replay
  barriers are committed, before slower downstream cleanup begins. This keeps
  a partially completed deletion out of recall while recovery is still running.

When a time-range action retains L1, the raw occurrence remains available for
timeline and audit use, but every event selected for the range is still passed
through the same L0/L2/L3/L4 derivative cleanup. The durable range barrier is
stored independently from the events known when deletion runs. A source that is
connected or backfilled later is checked against the canonical occurrence time
before its first L1 write. Matching events are rejected entirely when the action
also deletes L1; otherwise an event-specific derivative barrier is committed
before the retained raw L1 row is written. L0, L2, L3, L4, and episode writes
recheck either that event barrier or their own canonical observation time, so
late sync and direct derivative writes cannot recreate the forgotten period.
An ordinary episode-removal barrier remains scoped to episode formation and
does not globally suppress the event's unrelated derivatives.

The operation and its cleanup progress are durable and deliberately retryable.
A failed attempt leaves the source hidden and the replay barriers in place, but
does not report a successful user deletion; repeating the same request or
startup recovery resumes the remaining cleanup without reviving or duplicating
state. A competing worker must hold the current operation lease before it can
advance progress, so an expired worker cannot later mark a newer recovery run as
complete.

Correction audit projections derived from the forgotten evidence are governed
by the same deletion. Default user-facing episode and experience lists do not
offer invalidated records, and stale or rejected experience seeds cannot be
promoted into new memories. Public reads of a stale seed expose only lifecycle
metadata. A later review action cannot change its status or reveal its
previous title, description or evidence.

Older databases may not retain complete provenance for names and procedural
skills created before source governance existed. Upgrade is intentionally
fail-closed: unattributable legacy names are not treated as independently
user-authored, and pre-governance procedural skills whose recorded attempt count
exceeds their recoverable source links are retired and rebuilt from newly
observed, fully linked evidence. This may discard rebuildable legacy learning,
but it prevents an old untracked source from surviving a later user deletion.

#### Chat Recall Correction Boundary

Feedback on a memory-grounded chat answer is a chat-turn correction before it
is a memory mutation. The visible user message stays natural language, while a
structured turn payload identifies the assistant message being rechecked and,
for item-level feedback, the stable finding reference being excluded. Runtime
routing must use that structured relation and must never infer correction intent
by parsing localized UI copy.

The correction turn reuses the exact compact evidence snapshot that was shown
with the targeted answer. `answer_evidence_mismatch` re-evaluates the conclusion
from that snapshot. `item_irrelevant` removes the selected finding from that
snapshot before prompt assembly. The correction path does not run implicit
memory retrieval from the correction wording, does not reconstruct a removed
finding, and must state when the remaining evidence is insufficient. The new
assistant message links back to the answer it corrects; the previous answer
remains in the transcript for conversational continuity and auditability.

This feedback is local to the question and answer pair. It does not change
global retrieval scores, L1 evidence authority, L2 assertion confidence, graph
state, or portrait material. The visible correction message is retained as
conversation-only interaction history and is never eligible for cognitive
projection. A claim that the stored record itself is wrong is a different
operation and must use the governed L2 assertion or relation feedback path with
explicit user confirmation.

Prompt continuity note:

- The chat runtime may carry a compact `Recent Tool State` summary across nearby turns so the LLM can reuse recent tool outcomes or handles without replaying full tool transcripts.
- This summary is not itself an `L1` fact, `L2` cognition artifact, or durable memory record.
- If the user asks for exact execution details, the system should read `runtime_trace.db` through trace read APIs or the builtin `trace_query` tool instead of searching memory layers.

### L2 — Structured Cognition

`L2` stores structured understanding derived from `L1` events. It is organized into three product subdomains:

- **Semantic memory** — Durable entities, relations, preferences, long-term structure
- **State memory** — Latest truth, current status, versioned facts with supersession
- **Episodic memory** — Bounded historical experiences derived from L1 events

Together, these subdomains let Magi answer "who am I / what am I doing / what happened" with evidence, and feed the timeline, profile, and proactive features from one consistent memory substrate.

L2 holds:

- Entity mentions and canonical entities
- Knowledge graph edges (with `fact_kind`, temporal validity, privacy scope)
- Entity facets (sidecar structured attributes)
- Grounded Claim ledger with normalized evidence links, host-owned temporal fields, and exhaustive semantic-route and projection outcomes
- Governed pending-memory reviews for Claim groups that are meaningful but cannot yet be materialized safely
- ToM trait assertions (versioned, with lifecycle states and supersession)
- ToM snapshots (periodically refreshed entity portraits)
- Episodes (bounded activity and theme segments formed from L1 events)
- Experiences (product-grade, evidence-backed narrative memories promoted from episodes and events)
- Durable projection job queue

Source-derived relation candidates reach the L2 knowledge graph through the awareness-owned knowledge graph write queue. That queue is the backpressure boundary for bursty source catch-up runs: it batches edge writes before calling the unified memory facade, while the memory layer remains the owner of graph schema, conflict resolution, evidence merging, and embedding status updates.

Optional entity-scoped semantic edges connect events that share an entity and
meet the embedding-similarity threshold. The per-event edge budget bounds
successful entity-pair writes across all selected siblings, not just the
number of sibling events. Higher-similarity siblings are considered first;
entity pairs within a sibling use stable identity order.

The public `L2CognitionStore` composes repositories for claims, entity facets,
episodes, experiences, assertions, relationships, snapshots, and edge embeddings.
They share a database path and lazy initialization. Reconciliation, snapshot
materialization, feedback, and source withdrawal declare their own dependencies.
The graph conflict repository owns the rule matrix, its lock, and rule updates.
Projection jobs pass their open transaction to the claim repository to record
terminal failures and to the entity-link outbox to publish completed links.
A rollback therefore covers both the queue transition and its dependent writes.

Entity-domain code lives under `memory/l2/entities/`. The catalog owns
canonical entities and aliases, maintenance handles offline cleanup, and
`facets.py` owns sidecar entity attributes.

For user-authored chat, durable self-descriptive profile facts such as identity,
birthday, preferred language, and addressing preferences should land in L2
semantic/state assertions, not in bootstrap-only state. Explicit identity facts
use `identity_profile` assertions such as `identity.real_name`,
`identity.birth_date`, `identity.birth_year`, and `identity.age.stated`.
Communication preferences use `communication_profile` assertions such as
`communication.address.preferred`, `communication.address.disallowed`, and
`communication.response_style.preferred`.
Phase 1 extraction may use profile-signal predicates such as `REAL_NAME`,
`BIRTH_DATE`, `BIRTH_YEAR`, `STATED_AGE`, `PREFERRED_FORM_OF_ADDRESS`,
`DISALLOWED_FORM_OF_ADDRESS`, and
`PREFERRED_COMMUNICATION_STYLE` to keep those facts explicit for deterministic
host routing and Assertion materialization, but
these predicates are not graph relations and must never be persisted as knowledge
graph edges.
Profile-signal claims must be grounded in current user-authored text before they
can produce profile assertions; assistant persona text, recalled history, and
one-off task phrasing are not sufficient evidence for durable identity or
communication-profile fields.
Phase 1 `temporal_cue` records only explicit time wording in the supporting
quote; it does not decide retention by itself. The model owns this linguistic
judgment. A missing or invalid cue rejects that candidate; a valid typed cue is
not reinterpreted using temporal phrase lists. `raw_time_expression` must still
be copied from the evidence, and the host alone resolves calendar timestamps.
The grounded predicate, assertion family, source strength, and any explicit
one-off or recent wording determine the host-owned retention horizon. Therefore
an explicit profile instruction such as a preferred form of address can remain
durable until corrected even when its source sentence has no lexical time cue.
Same-session dialogue context is a bounded interpretation frame, not free-form
evidence. The frame contains at most the three closest messages that precede
the current event by session sequence; future messages are excluded. Direct
claims remain fully grounded in the current quote. A short reply may use
`clarification` only when it cites the nearest user statement and intervening
assistant question, or `confirmation` only when the current user gives an
unambiguous confirmation of the immediately preceding assistant proposition.
The model must label weak acknowledgements as `uncertain`; the host does not
maintain a whitelist of confirmation words. It validates the bounded antecedent
identities and current user authorship. Older context cannot authorize a claim. Contextual
claims keep the current user quote as their evidence, carry antecedent event IDs
separately, and receive a lower confidence cap.
Post-turn observers may submit explicit profile candidates from chat, but they
must not write portrait projections directly. The host validates that the
candidate is grounded in the user's own text, persists it as an L2 assertion
candidate, and lets normal assertion state, conflict handling, review, and
portrait projection decide how it appears to the user.

Post-turn observers may also submit explicit task-handling preferences when the
user states how future work should be handled. These preferences belong to L4
procedural memory, not persona behavior evolution or L2 profile facts, because
they describe reusable execution guidance rather than identity traits.

L2 keeps a semi-open graph predicate model so source-specific relationships can
be captured before the core ontology knows every useful verb. That openness is
bounded by a quality gate: custom predicates must describe stable, reusable
facts, while dialogue/query activity such as asking about, mentioning, looking
at, or wanting help with an object belongs in short-lived interaction context,
not the durable knowledge graph. Entity extraction follows the same boundary:
pronouns and vague placeholders such as “那个”, “他”, generic “app”, or generic
“PDF” may help resolve references, but should not become canonical L2 entities
unless they resolve to a concrete named entity or asset.

Preference Claims follow the same stability boundary. The host normalizes a
single-experience evaluation to an `explicit_fact` with a `one_off` cue, retaining
the event/Claim evidence without treating it as a reusable profile preference.
A direct general preference remains eligible for profile interpretation; an
explicit recent preference retains a bounded horizon. Graph projection also
enforces the semantic route contract's independent exclusion of `one_off`
preference edges. User-correction authority remains independent of extraction.

Phase 1 must choose the most specific evidence-supported type from the canonical
entity registry. Named collectives belong to `group`, named creative works belong
to `media`, and abstract qualities or styles belong to `concept`. `other` is a
last-resort classification for a concrete entity that does not fit any available
type; unfamiliarity alone is not a reason to use it. The host still validates the
type against the registry, but it does not guess a replacement type from an entity
name when the evidence cannot support that semantic decision.

Reusable concept IDs use a stable fingerprint of the complete Unicode-normalized
name and entity type. Concrete entities use a source-owned key or an unresolved
mention's evidence scope, so matching display names do not establish identity.
Display slugs never determine identity. Replay keeps the same identity; changing
a catalog name requires explicit rename authority and must preserve that identity.
Ingestion cannot overwrite an existing identity with an unrelated name.

Knowledge graph endpoints must resolve through the entity catalog before they are
persisted. The LLM is not an authority for inventing `entity_id` values. Every
semantic route declares its projection targets explicitly: graph, assertion, or
both. A graph projection is eligible only after its endpoints resolve to catalog
IDs produced by Phase 1 entity resolution or source-owned structured hints that
have first been registered in the catalog. An assertion route may remain eligible
when its meaning is grounded but the graph endpoint is unresolved. In particular,
an explicit `one_off` `LIKES` or `DISLIKES` Claim remains event/Claim evidence and
does not create a reusable preference relationship. All other preference and
interest routes derive a stable semantic target from either the
catalog entity ID or the complete normalized evidence text; display truncation is
never used as identity. Graph storage and
internal retrieval continue to use stable catalog IDs, while product-facing
relationship read models must batch-hydrate endpoint names from the entity
catalog. A client may cache catalog entities for reuse, but it must not infer a
user-visible name from an ID prefix such as `concept:` or `other:`; an unresolved
opaque endpoint is presented as unknown instead.
Evidence-derived entity text and model-generated summaries have
different language contracts. The configured user language guides host-rendered
natural-language summaries, but it is interpretation context only in Phase 1 and
never authorizes translation of imported evidence. Phase 1 protocol keys and enum
values remain English, while entity surfaces, normalized names, evidence-derived
object references, evidence quotes, and raw time expressions retain the current
evidence language. Phase 1 protocol prose and JSON schemas are instructions, not
candidate evidence. Prompt guidance should express extraction rules structurally
instead of embedding reusable, user-like entity values, and the host must reject
any emitted entity or Claim value that is not grounded in eligible current
evidence.
Before typed validation or persistence, the host detects the current evidence
scripts, requires every entity surface to occur in eligible current evidence,
restores a normalized name to that surface when it drops any source letter script,
and rewrites the matching claim reference when the mapping is unambiguous. The
same rule applies to activities, concepts, topics, and other abstract entities,
not only proper nouns. Same-script spelling, spacing, and punctuation
normalization remains allowed. Non-Latin entity names therefore keep their
original script in catalog names; ASCII slugs are storage identifiers only and
must not replace the source-language name in user-facing evidence.

Phase 1 alias signals are provenance-bearing names, not a place for speculative
translations. An alias may be persisted only when that exact alternate name also
occurs in eligible current evidence; existing catalog aliases may participate in
matching without being copied into new event provenance. A normalized alias that
equals the entity's normalized canonical name is not an alias and must not be
stored as a duplicate catalog row. Exact entity resolution searches canonical
names and aliases as separate first-class namespaces, so canonical lookup must
not depend on that duplicate row. Imported Markdown uses
the same host-owned authorship classifier as claim grounding, so text found only
inside blockquotes, code, or pasted dialogue cannot create an entity or alias.
Governance surfaces present aliases as entity metadata in record details, never
as the record summary or as source-evidence references.

The extraction runtime keeps Phase 1 admission, batch preparation, entity
resolution, evidence grounding, host semantic routing, and deterministic graph
and Assertion projection separate. `pipeline/projection_flow.py` owns the
projection orchestration; the existing stores retain lifecycle and transaction
ownership. There is no Phase 2 wording model call. Assertion summaries are
rendered from grounded facts at materialization, so wording cannot propose
records, families, routes, conflicts, lifecycle fields, or persistence actions.
Extraction profiles no longer expose `summary_instructions`; L3 narrative
generation and its source hooks retain their separate ownership.

Extraction output budgets are purpose limits, not model capacity metadata. L2
JSON extraction defaults to 32,768 tokens, capped by the selected model. L3
prose/repair uses 16,384 and structure uses 32,768; L4 strategy extraction uses
8,192. The provider bridge reserves reasoning allowance when the selected model
cannot turn thinking off, and rejects truncated responses before persistence.
Short classifiers otherwise keep their bounded budgets. General context
summaries use the shared 4,096–32,768 profile, still bounded by destination
capacity, writer capacity and cumulative-merge space. Raising a ceiling does
not require the model to consume it or relax source/contract validation.

Literal objects follow the same source-provenance boundary as entity names.
The complete literal value must occur in the current evidence quote or an
already validated immediate confirmation/clarification antecedent. A matching
quote alone cannot authorize an unrelated extracted name, goal, or preference.
Typed birth dates may use deterministic numeric date normalization, while
`object_surface` retains the exact original date span. Numeric ages and years
require a complete number boundary. This is source grounding, not proof of
semantic entailment; authorship and proposition checks still apply.

Claim extraction contract v7 separates the raw object reference from source
wording. `object_value` retains the emitted entity reference or literal value;
`object_surface` holds an exact grounded name, or is absent. Evidence locators
record host-verified `reference_surfaces` on the supporting or antecedent event
that supplied the name. Canonical catalog names are not substituted into these
immutable evidence fields. The predicate's semantic object role distinguishes
entity references from literal names, dates, communication values and complete
goal action text; entity type alone cannot make that distinction.

`claim_text.py` batch-loads active Claim entity references and their authoritative
catalog names into `ResolvedClaimText`. Materialization, durable Claim reload,
tentative portrait lines and bounded summary recovery use this same owner.
The renderer never concatenates raw entity references. A resolved identity with
no readable name remains incomplete; an unresolved object may use a source name
only with retained name provenance. Historical entity references remain identities
even after invalidation or catalog removal, and a changed subject reference cannot
borrow the former subject's name. Only the Claim's own user identity receives the
self label; other people and organizations keep their resolved names. Literal
values are never looked up as entities merely because they resemble an ID.
Name resolution changes wording only: polarity, evidence attribution, temporal
cue, raw time expression, confidence and promotion policy retain their owners.
Route contract v9 records host-verified source wording and actual reference
versions in new append-only route receipts. Its slot identity and promotion rules
are unchanged. A catalog rename updates display wording without changing a
same-version route receipt. Projection retries consume the latest valid entity
enrichment, including identities rekeyed by a merge, instead of attempting to
restore an invalidated version-one reference.

The grounded Claim is the durable handoff between extraction and downstream
projections. Phase 1 emits a `raw_time_expression` copied verbatim from the
current evidence quote and an optional closed `calendar_expression` judgment.
The judgment selects an absolute period, relative period, weekday, month window,
or observation anchor; it cannot supply epochs, a timezone, or source-time
provenance. Invalid judgments remain unresolved. The host classifies every
supporting event through a closed source-time policy before Claim persistence. `timestamp_quality` has exactly five meanings:
`exact`, `calendar_anchor`, `approximate_recorded`, `derived_order`, and `low`.
Only `exact` and `calendar_anchor` may prove currentness or anchor relative
expressions. File modification, sync, capture, and import timestamps are
`approximate_recorded`; file or message order without a timestamp is
`derived_order`. Neither can activate a current Goal, calculate recency, or
anchor decay. Unknown sources are `low` even if arbitrary plugin metadata claims
to be exact. Live chat/channel message timestamps, declared calendar sources,
manual-entry event times, and host-owned history-import provenance are the only
initial trusted policies. Claim evidence stores both the normalized quality and
the accepted `timestamp_anchor_source` for audit.

New L1 writes attach the validated IANA calendar timezone captured at ingestion
when the host can resolve one. History imports capture that timezone before
parsing source-local timestamps and persist it with the source record, so a
later worker or process-timezone change cannot reinterpret the imported wall
clock. Phase 1 renders each event time in its captured timezone with an explicit
UTC offset instead of formatting every event in UTC or in the worker's current
timezone. Calendar-sensitive Claim resolution requires that persisted timezone
and resolves relative expressions only against trusted supporting-event
timestamps. The host executes the finite calendar operations using civil date
math; no natural-language phrase table selects their meaning. Model judgments
can represent seasons and half-years as month windows only when the evidence
supplies their year reference. Ambiguous wording remains `unresolved_text`;
the host never chooses an unspecified year or the next occurrence. Month
windows may cross the civil year boundary. An explicit `at_observation` judgment
means the fact holds at a trusted source observation; it records that provenance
without inventing a real onset or turning “now” into a one-day validity window.
It cannot supply a future-intent target window. Missing timezone provenance,
conflicting resolved ranges, or a non-positive civil interval fail closed. A
supporting timestamp beyond the bounded future clock-skew window is invalid as a
relative-time anchor even when its quality is trusted; an absolute grounded
calendar expression does not depend on that event-time anchor. Equivalent IANA
aliases may converge only when they produce the same actual calendar range.
Non-intent Claims populate fact-validity fields, while `future_intent` Claims
populate a separate target window. Ambiguous or low-quality relative anchors
preserve the raw expression without inventing a numeric range.

The immutable Claim identity includes the grounded raw expression, typed calendar
operation, temporal kind, and resolution class, but excludes the host-derived epoch projection and
the complete audit payload. The first durable Claim projection remains
authoritative during replay, so changing the process timezone cannot mutate the
Claim or its downstream target. The persisted frame retains both the numeric
range and an auditable civil descriptor (`timezone_id`, precision, civil start,
exclusive civil end, operator, and anchor event IDs). Knowledge-graph
`valid_from` / `valid_to` use fact validity only; target windows are assertion
routing inputs and must never be written as graph fact validity. A `recent` Claim
without trustworthy time provenance is review-only, while `stable` or
`unspecified` Claims are not rejected merely because their evidence lacks an
exact timestamp.

A concrete `PLANS_TO` Claim with `fact_kind = future_intent` is routed to
`goal_profile` / `goal.intent`, never to the knowledge graph. Its object is the
complete grounded action text, not an entity endpoint. Nested people, projects,
places, and concepts may still be extracted as entities for other claims, but
the goal itself must not be converted into a synthetic `concept` or `other`
node merely to satisfy graph shape.

Only direct user evidence may become a current goal assertion. The host derives
its literal user-facing value from the complete Claim object text rather than
model synthesis or an internal entity ID. Goal slot identity is based on the
subject and normalized goal meaning; its target window is mutable state, not
identity. The assertion stores an opaque `semantic_lineage_key` for deterministic
renewal and a separate `target_window` envelope containing the resolved bounds,
raw expression, resolution, and calendar provenance. Rephrasing or rescheduling
the same goal can therefore update one lineage without creating a new identity
for every date expression. A trusted current goal is bounded recent context whose
expiry follows the resolved target end, or a host-owned fallback when no schedule
was stated; ambiguous or low-confidence timing produces a review outcome, and an
elapsed target produces an expired outcome without creating a current assertion.

Pending review is durable pre-materialization truth, not a tentative Assertion
status and not a model-authored decision. One active review is keyed by subject,
review kind, semantic slot, and value fingerprint; its exact decision identity
also includes the supporting Claim set, host proposal, route contract, evidence
rule, and memory clear generation. Creating or merging the review and appending
its Claim receipts is one fenced transaction, so a projection retry cannot leave
an orphan work item or complete the Claim without its review provenance. An
identical retry is a timestamp no-op.

Review resolution is an optimistically versioned command. The host reloads the
active Claim receipts and current policy versions while holding an immediate
write transaction. Rejecting closes only the review. Confirming, or confirming
with an edit to the literal value or user-facing summary, writes the authoritative
user-feedback Assertion, invalidates pending receipts, appends the resolution and
Assertion receipts, and records the audit identity atomically. Clients cannot
choose the actor or semantic routing fields. A stale version, cleared generation,
changed Claim set, or changed policy returns a conflict instead of applying an
old decision. Pending reviews never enter portrait or chat prompt facts; they are
exposed only as a governance task until resolved.

Semantic-route maintenance is host-owned. Maintenance callers provide only a
Claim identity and a bounded pass size; the host derives the current route
contract, resolution-aware attempt identity, and route decision from durable
Claim state. The highest non-invalidated contract version is the current route,
even if an older outcome has a later wall-clock timestamp after clock rollback.
Reprojection appends the current route and reconciles that Claim's assertion,
relationship, and pending-review receipts in one immediate transaction. Semantically unchanged
targets receive a current-contract receipt, while changed targets lose only the
retired Claim provenance. Reconciliation coalesces duplicate active receipts per
canonical target, preserves an already-current receipt, and maps an
`entity_merged` receipt to the rekeyed target identity before revalidation. A
target is archived only when no other active Claim still authorizes it and it
has no independent correction or non-Claim authority; otherwise its Claim-backed
evidence is recomputed from the remaining valid ledger support. A pending review
similarly updates its exact Claim/evidence set while shared support remains and
closes when its final authority disappears or the route no longer authorizes an
Assertion target. Outcome
invalidation and replacement receipts retain the audit trail, while archived
targets disappear immediately at governed assertion, relationship, and portrait
read boundaries. Portrait tentative-Claim deduplication is scoped to the route
slot and value recorded by an assertion's source attempt, never to the Claim ID
alone, so a later route/value can become visible without reviving the old value.
Only assertions already visible in portrait `world` or `recent` suppress the same
tentative Claim line. A current Assertion that remains in portrait `review` keeps
its grounded self-report Claim eligible for the explicitly uncertain prompt path;
all current assertion values still participate in slot-conflict quarantine.
Portrait freshness recomputes the current eligible top-two tentative selection
with the same deterministic renderer used by the builder, even when the cached
portrait contains no tentative line. It compares both rendered lines and explicit
selected Claim/event provenance, so a same-text fallback cannot retain evidence
for an expired Claim. Validity-window transitions, conflict resolution, prompt
limits, and protected communication and Goal lines therefore cannot leave a stale hidden or newly
visible self-report indefinitely cached.
The persisted portrait also records exact highwaters for portrait-eligible
Assertions, portrait-eligible Claim and tombstone changes, governed review
mutations, and the profile projection it consumed. Source revision and memory
clear generation remain independent fences. Freshness reads must distinguish a
successful empty result from an unavailable or failed dependency: a failed read
is never converted to an empty collection or a fresh verdict. Pending reviews
invalidate the portrait read model for governance consistency, but their proposed
content is not injected as a current user fact.
Host conflict discovery is exhaustive over the current slot and does not depend
on model wording. The host alone defines the comparison set and
authorizes conflict side effects. `HAS_METRIC` remains explicitly unrouted with
`typed_metric_contract_required` until the host can derive metric name, value,
unit, and value identity without free-form model output.

`user_profile_projection` in `memory.db` is the product-facing read model for the
local user profile. It is rebuilt from current L2 profile assertions, records
field sources/conflicts, and derives deterministic fields such as `birth_year`
and `age_years` from `identity.birth_date`. Settings writes are user-authored
evidence: they create an L1 audit event, write confirmed L2 profile assertions,
and then refresh the profile projection and self-portrait projection together.
`natural_summary` is reserved for retained factual descriptions or grounded user
wording, including time and conditions. Settings producers leave it empty when
the structured field already carries the fact; operational diagnostics never
belong in this field. Pending-review edits accept only the semantic value and
reject externally supplied summaries. A changed value invalidates its derived
wording, while an unchanged value preserves it.
Product code and prompt assembly should read the projection first and fall back
to raw L2 assertions only when the projection does not yet exist.
The profile row persists the newest consumed Assertion timestamp and the exact
Assertion IDs used by selected fields and conflicts. Reads compare those inputs,
the subject revision, and the memory clear generation before reusing the row;
ordinary Assertion writes therefore do not depend on a correction revision bump
to invalidate the profile. Assertion-driven refresh always rebuilds Profile
before Portrait so the portrait cannot consume a known-stale profile row.

`user_portrait_projection` is the product-facing self-portrait read model for
the local user. It is not an authority over L2 facts. It packages L2 assertions,
explicit profile fields, and governed Assertion review state into a stable `world/review/recent`
page model plus a short `prompt_summary` for main-chat context injection. Raw
graph edges and ToM snapshots do not enter this projection directly because they
lack the assertion-level retention decision. Prompt assembly must use that
human-readable summary when available and must not dump
raw preference dictionaries, internal assertion keys, source tiers, or affinity
metadata into the main model prompt. Clearing L2 cognition artifacts must also
clear profile and portrait projections so local re-imports do not keep stale
user-understanding caches. The four-line prompt budget reserves the admitted
work/communication summary and up to two current Goal lines before filling the
remaining space with other portrait facts. Qualified communication preferences
and explicit addressing prohibitions therefore survive a busy profile with two
active goals. This priority changes the portrait prompt contract and invalidates
older cached summaries; it does not loosen assertion admission rules.
Assertion lists, dashboard candidates, pre-materialization review proposals,
public recall results, correction results/history, and assertion-backed portraits
share the host-owned fact display read model in `l2/assertion_display.py`.
The desktop gateway forwards assertion and relationship lists, snapshot lists,
and individual ToM snapshot reads to their Python read models over authenticated
IPC. It has no native SQLite implementation for these paths: full fact projection,
canonical endpoint names, visibility filtering, and snapshot revision/generation
invalidation must reach the product through the same owner.
`render_assertion_fact` returns a typed description and its completeness, without
UI placeholders or a prompt-admission decision. The owning read boundary chooses
`SummaryPolicy.RETAINED` or `STRUCTURED_ONLY`; correction history explicitly
chooses the latter instead of erasing an input field to signal privacy policy.
Permitted retained wording preserves the factual description or grounded original
words. When it is absent, deterministic rendering uses the existing semantic route descriptors and
batched authoritative entity names. Missing subjects or targets are stated as
unresolved, and unsupported incomplete facts receive an explicit unavailable
description. Entity IDs are never converted into guessed names. Scoped or recent
wording remains part of the fact, independent of lifecycle or confidence labels.
The display operation is read-only and makes no model calls.
Retained wording that contains an explicitly linked subject or entity-object ID
is unavailable rather than complete. This check follows reference roles, not ID
prefixes or regular expressions, and does not reject a legitimate literal value.
Invalid retained wording is not replaced with a sentence derived from retention
scope: a `recent` lifecycle does not prove that the source said "recently".
The controlled summary recovery procedure in Persistence & Migrations regenerates
affected wording from immutable Claims without rerunning extraction or promotion.
Literal value decoding follows the owning field contract: disallowed forms of
address permit a single Claim literal or the string list written by Personal
Profile. Other literal text is not interpreted as JSON based on its appearance.
This read conversion never changes the canonical value submitted by an editor.

The API retains `trait_value`, target identity, evidence, temporal scope and
lifecycle unchanged. The required `display_text` and `display_status`
(`complete`, `partial`, or `unavailable`) distinguish an incomplete fact from a
missing projection contract; completeness is not confidence or confirmation.
The frontend rejects absent, empty or invalid projection fields instead of
falling back to a raw summary or value. `entity_name`, `target_entity_name`, and
`value_options` are presentation fields. The frontend shares one fact adapter
across lists, details, pending lanes and correction surfaces; it does not rebuild
sentences from enum values. Portrait items retain `correction_value`,
`correction_trait_name` and `correction_value_options` separately from their text.
Distinct assertions keep their own identity even when their semantic value or
unresolved description is identical. Correction history renders each immutable
version from its permitted structured fields and the existing forgetting filters;
it never re-exposes historical free-text summaries or borrows the currently
selected record's description. Assertion list search and its matching count also
resolve authoritative subject and target names, so a corrected fact remains
findable by its object when its previous summary has been invalidated.
This display rule does not make review Assertions prompt
facts: only their independently grounded Claim may use the tentative path above.
Profile-conflict notifications use this same structured fact renderer. Their
read projection rebuilds both sides from the retained assertions, so previously
stored enum-based titles and bodies do not bypass the display contract. Missing,
expired or forgotten sides remain unavailable; copied source summaries are not
restored through notifications. Notification resolution payloads and suppression
rules retain their existing ownership. The dismissed-suggestion read projection
uses the localized review title for profile conflicts, including already stored
dismissals, so the restore list does not expose an old internal trait name.
L2 retrieval owns both the retained-reference lookup and maintenance scan for
shadow conflicts. These operations share the same live-side and slot-pairing
rules, including expiry and forgetting, and read both sides in one transaction.
The notification projection consumes those pairs with an explicit
`STRUCTURED_ONLY` summary policy; neither it nor notification creation owns a
second SQL query or lifecycle exclusion list. Stored references are resolved
exactly, while new scans select the latest live authority in the existing slot.
Portrait wording and prompt selection are deterministic host logic. There is no
optional portrait LLM post-processor in the runtime path. Product items and prompt
inputs are separate projections of the same admitted facts. Prompt inputs carry
only complete descriptions, never UI items or unavailable/unresolved display
messages; the existing source ordering, line budgets, scope and tentative-Claim
admission rules still apply. A transient freshness,
input, or rebuild failure retains the last successfully persisted projection and
marks the product response stale; when no successful row exists, the product
returns unavailable/omits prompt context and does not persist an empty projection.
Prompt fallback additionally requires the current persisted prompt contract, so
an older cache cannot inject sentences assembled from UI placeholders. A valid
current-contract cache keeps the same last-good behavior on transient failures.
Prompt contract v2 additionally excludes unverified entity reference text. Every
assertion-backed world, review and recent item carries a signature of its shared
fact description and completeness. Freshness compares all of these signatures,
including items outside the prompt line budget, so a stale page description
cannot survive merely because the prompt omitted that item.
Only a successful dependency read whose real result is empty may materialize an
empty profile or portrait. Projection failures are logged with projection kind,
stage, cache-retention decision, user ID, and error type without evidence text.

Portrait projection is a qualification layer above raw assertions. Assertion
promotion owns evidence thresholds and retention; portrait projection consumes
that decision instead of reimplementing source-specific thresholds. Assertions
with `stable` or `persistent` temporal scope may enter `world` when their family
and trait semantics match. Assertions with short-lived or `recent` temporal
scope enter `recent`, while unresolved durable candidates enter `review`. Tool,
device, app, browser, and place names are inventory signals by default: they can
support a higher-level project,
preference, or collaboration-style assertion, but they must not enter the
portrait world as raw profile items. Assertions that fail this gate can remain
L2 facts, review material, or recent clues, but they must not enter `world` or
`prompt_summary`.
The product-facing portrait world uses four stable groups: identity facts,
long-running work, preferences/interests, and collaboration style. Graph
relationships become visible only after graph-to-assertion promotion has produced
a governed recent or durable assertion.
`goal_profile` is always recent context, never portrait world or ToM core-trait
material. The portrait renders a current goal from its literal Claim target as
`近期计划：<target>` and may carry that deterministic line into the bounded
prompt summary without allowing model wording to replace it. When the assertion
expires or disappears, or when a newer Claim route or projection outcome changes
its eligibility, the cached portrait is stale and must rebuild so an obsolete
plan is not retained.
Historical goals whose source time cannot establish currentness remain governed
pending reviews. The product may let the user select and confirm several such
plans together, but each selection resolves through the ordinary versioned
review contract and becomes user-feedback authority. Unselected plans remain
pending for later; omission from a batch is never interpreted as rejection.
The self-portrait API returns this grouped projection directly. It does not
return a second raw-observation shape, and the frontend must not reclassify
assertions or graph material with its own policy.
The materialized portrait has one current shape and no compatibility reader.
Its persisted `prompt_contract_version` records whether prompt generation met
the current fact-input contract. A mismatched version invalidates the cache and
requires rebuilding; it never selects an older rendering path. Migration marks
existing rows unqualified without altering their source assertions or evidence.
Materialized portrait rows are cacheable, not permanently authoritative: reads
and prompt assembly must rebuild them when newer profile or assertion inputs
exist. User feedback or correction on a user assertion
should enqueue a debounced portrait projection refresh after the assertion
update succeeds. The delay is controlled by
`agent.memory.l2.portrait_projection_refresh_delay_seconds`, and multiple
assertion changes for the same user within that window are coalesced.

Bootstrap is only responsible for injecting the first assistant opening for a
persona. After that opening is persisted, all profile extraction returns to the
normal chat -> L1 -> L2 pipeline; bootstrap must not own a separate user-profile
extraction path. The first opening may use only the governed portrait prompt
summary; it must not sample raw imported L1 events or source summaries directly.
If onboarding begins the first real chat with a user-authored answer instead,
that answer is persisted as an ordinary chat message and follows the same L1 and
L2 pipeline. Its first-context marker may select narrower extraction guidance,
batch it promptly, suppress one-turn episode or relationship derivation, and
consume the persona's one-shot opening state, but it must not create a parallel
profile write path. Empty or low-signal extraction is a valid outcome and must
not be presented as a successful durable memory.
Recent portrait lines remain tentative, while durable lines have already passed
the normal assertion promotion boundary. A completed source backfill triggers
the L2 derive task, and successful derived-profile writes explicitly enqueue the
same debounced portrait refresh used by ordinary assertion changes. This keeps
cold-start personalization timely without creating a second profile pipeline.

Historical imports use the same memory pipeline with an additional source
boundary. After explicit authorship or participant confirmation, a bounded slice
may enter L1 immediately so onboarding can finish without claiming that durable
understanding already exists. The full import persists normalized source records
separately from per-job work state. For host-owned Markdown, a file fingerprint
hashes its normalized relative source name and bytes, and the source-record key
hashes that identity with parsed session key, sequence, speaker, and content.
For platform adapters, source-record identity instead uses the importer package,
importer format version, stable session key, and stable message key. Re-exporting
an expanded archive therefore reuses existing event identities and adds only new
messages; an archive-file fingerprint may deduplicate an identical preview job but
must never define message identity.

After a platform session has been confirmed into L1, its imported stable-message
sequence is append-only. The host rejects an incremental archive that changes the
existing message-key prefix and requires replacement through delete plus complete
re-import. This avoids rewriting sequence metadata on already projected evidence.
Before a preview is persisted, the host also runs the parser outside the memory
clear barrier and off the service event loop; asynchronous parsers receive a
private event loop inside the worker thread. The service admits at most two
parser workers, and the fixed preview deadline includes time spent waiting for a
worker slot. A timed-out or cancelled request abandons its result but retains the
slot until the underlying worker actually returns, so repeated timeouts cannot
create an unbounded parser backlog. Parser output is copied through the declared
schema and checked against source, record, warning, and total-text budgets inside
that same worker before deep Pydantic validation; an oversized constructed model
therefore cannot make the service loop materialize its complete object graph
before rejection. Runtime shutdown closes importer-preview admission and advances
a service generation before giving active workers a bounded drain period. A late
thread result cannot persist through that generation fence, although terminating
an uncooperative Python thread still requires a future process-isolated importer
host. The host then compares full input fingerprints before and after parsing and
rechecks the memory-clear epoch inside the governed operation.

The host Markdown importer treats each file as exactly one user-authored
document. It does not infer chat messages, speakers, sessions, or timestamps from
Markdown syntax or prose. Its complete-selection fingerprint includes a parser
policy version so previews made under an older structural interpretation are not
silently reused. Chat-shaped text remains content inside the document; quoted or
attributed spans still pass through the document authorship gate below rather
than inheriting user authority.

An unconfirmed Markdown preview may be extended transactionally. Existing job
memberships and per-source inclusion choices remain authoritative, newly added
sources receive new memberships and default to included, and records already
attached to that job are skipped by stable source-record identity. Appending is
forbidden after scope confirmation or any import work begins. A Markdown source
name reused with different content is a conflict rather than an in-place update;
the user must rename the file or clear the unconfirmed preview and select the
complete set again. This preview mutation does not apply to platform archives,
whose append-only session rules remain importer-specific.

`history_import_source_records` owns stable source/session/message identity,
explicit source kind, host-namespaced speaker identity, immutable source-declared
`source_role` and separately confirmed `speaker_role`,
optional parent-message identity, content,
event time semantics (including the parser-declared confidence/anchor and
captured IANA timezone), and the stable event ID.
For platform imports, `exact` and `inferred` records carry the parser's
`occurred_at`, while `source_order` and `unknown` records carry no source time.
The host creates an internal ordering anchor only for those untimed records and
retains their original confidence. Reader-facing previews may label inferred
time as approximate and untimed records as missing, but must not present either
as an exact timestamp. For platform chat, the maximum event time in a session is
only a session-selection anchor: quick ingestion chooses newer sessions first,
while background handoff can progress from older sessions. Within each selected
session, source order becomes the canonical `session_seq` and governs the quick
prefix, remaining raw handoff, projection handoff, and L2 batch presentation
even when provider timestamps regress. Document imports retain event-time order.
Event timestamps never override declared order inside a chat session.
Platform `role_hint` is persisted as `source_role`. Participants with any assistant
or other-role record in the selected sources cannot be selected as self; the
transactional scope write enforces the same restriction. Assistant records remain
assistant context in L1, with cognition disabled, and cannot supply standalone
user evidence. Unknown roles still require explicit participant confirmation;
display names never establish a role. Reimports cannot change a stored source
role for the same message identity. Migration v58 leaves previously discarded
roles unknown instead of guessing from display labels or content; it does not
reclassify existing L1 events or rebuild existing portraits.
`history_import_job_records` owns only membership and that job's raw/projection
progress. Its key derives from the job and source-record keys, and the pair is
unique. The versioned complete selected-file fingerprint still identifies an
identical preview job for fast reuse. Shared source records retain one consistent
document-author interpretation across active jobs.

User-authored documents are submitted to ordinary L2 work. Approximate document
timestamps may support ordering but must not be presented as exact history.
Document extraction evaluates author-prose spans across the whole document and
does not treat headings, dialogue-shaped text, or requests as live chat speech
acts.

Confirmation durably commits the selected sources and self-participant scope
before the bounded quick import advances. The quick stage is service-owned work:
the confirming API may wait for its `quick_ready` boundary, but disconnecting or
canceling that request does not cancel the import. Startup resumes jobs whose
scope was committed while `quick_ready` was still false, and an explicit retry
can restart the same stage after failure. Recovery selects only ledger records
whose raw state is still pending, so an interrupted quick pass does not rewrite
records already acknowledged in L1.

History-import completion describes the importer boundary, not completed
cognition. Reader-facing counters distinguish source records durably stored in
L1 from records accepted by the durable L2 projection queue. A duplicate enqueue
is successful when the same stable event already has a projection job. Records
that were stored but could not be handed to that queue remain visibly retryable;
the import does not wait for assertion, graph, or portrait derivation before the
user can continue.

Platform-specific chat importers reuse the normalized history store and memory
handoff only after they supply explicit stable source, session, message, speaker,
source-order, parent-message, and timestamp semantics. The user identifies their
own participant identity in the host-owned confirmation UI; display names are not
identity keys. Counterpart turns remain non-cognitive L1 context, while confirmed
user turns follow the ordinary L2 assertion/graph/portrait pipeline. Historical
questions and requests are archive evidence rather than live instructions, and
counterpart turns may provide bounded conversation context without receiving user
authority. An LLM may analyze normalized messages after import, but it must not
invent structural identities or decide who the user is.
Adapter speaker IDs are source-scoped by default before they become persisted
host participant IDs. Export-global scope is accepted only as an explicit
importer-format guarantee; host-reserved document identities are never accepted
from platform adapters.
Deleting one job forgets an event only when no other active, selected membership
with a committed authorship or participant scope references that source record;
an unconfirmed preview may retain its own preview text but never retains L1 or
derived memory for another job. Deleting the final confirmed membership triggers
governed cross-layer cleanup, removes that job's membership rows, deletes source
plaintext with no remaining preview or job membership, and redacts the job to a
minimal content-free deletion tombstone. A history-import deletion intentionally
uses the reimportable source-event cleanup policy: the host has already stopped
the only passive producer, so the completed cleanup does not retain exact-event,
source-item, or idempotency replay barriers and a later explicit complete import
may restore the same stable event identity. Explicit reimport cleanup also
removes that event's completed L2 projection identity and only its event-scoped
L2 forget evidence when no permanent replay tombstone protects the event; a
mixed rule keeps any evidence belonging to other events.
Upgrade repair resets an affected active import ledger to `pending`/`ready` so
the service re-enqueues real L2 work instead of reporting a stale projection as
complete. Every such deletion creates a new forget operation so a
delete-import-delete cycle cannot reuse an earlier cleanup.
Ordinary source, entity, chat, and user-requested forgetting keep their permanent
replay barriers unchanged. A global memory clear removes source records, job
memberships, and job state under the same import boundary.

Personal notes from `local_documents` and `obsidian_vault`, native
`manual_entry.note` diaries, and imported Markdown documents share the host's
document attribution policy. Their extraction context asks for explicit
self-reports about identity, communication preferences, interests, preferences,
routines, situations and goals. The note plugins allow the full host ontology
and assertion families for semantic extraction; deterministic wikilink/tag hints
remain restricted to concept/topic `REFERENCES`. Search-only folders keep
`cognition_eligible=false` and do not enter this pipeline. The host's document
policy adds instructions and evidence checks without overriding a source profile's
write permissions.

Document-level authorship applies to ordinary author prose, not every byte in a
file. Claim grounding, entity mentions and persisted evidence locators share the
same full evidence body and document structure filter. Frontmatter, blockquotes,
fenced/indented/inline code, explicit pasted dialogue and forwarded mail cannot
serve as author-prose evidence, even if the model incorrectly marks them asserted.
If the same text also appears in author prose, the locator selects that occurrence.
Linguistic attribution inside ordinary prose remains a model responsibility:
third-party propositions retain their actual subject, and quoted, hypothetical,
conditional or uncertain statements carry a non-asserted `assertion_mode`. Only
asserted propositions pass the Claim gate; profile families additionally require
the user as subject. Headings, colon labels and quotation punctuation alone are
not deterministic linguistic classifiers.

Native rich-text diaries freeze a separate evidence payload that preserves quote
and code boundaries from `body_doc`; raw `body` remains unchanged for L1 and the
editor. Text leaves must account for the saved body in order, allowing only
whitespace separators. The serialized payload is checked against the same
structural parser so literal Markdown cannot expose a protected quote. Unsupported,
inconsistent or structurally ambiguous rich-text documents remain saved but are ineligible for cognition rather than falling back to flattened
prose. `body_doc` changes, including format-only edits and explicit clearing,
replace the immutable L1 projection and retire facts derived from the old one
through the existing source-replacement workflow.

These self-reports use ordinary Claim routing, promotion and portrait rules.
A single eligible fact can appear as a qualified tentative self-report before
confirmation; it does not automatically become an established long-term fact.
Negation is preserved, and old plans retain currentness review. File modification
and sync timestamps never upgrade document time confidence. No automatic replay
of previously processed notes is performed by a profile change. Scripted pipeline
tests prove storage, filtering and projection behavior; they do not measure a
live model's attribution accuracy.

User turns from live chat, imported AI conversations and local coding-agent
history use the same structural author-prose filter for Claim grounding, entity
mentions and exact evidence locators. A user message envelope does not confer
authorship on pasted assistant replies, role-labeled transcripts, code or quotes.
Ordinary prose attribution remains semantic: third-party facts keep their subject,
and non-asserted statements are rejected. Explicit unambiguous contextual
confirmation keeps its separate user evidence and bounded assistant antecedent;
weak acknowledgements do not authorize a fact.

The coding-history plugins open semantic extraction to the full host ontology,
including identity, address preferences, likes/dislikes and goals, while keeping
structured hints restricted to their existing work/tool predicates. Their parsers
retain only source-declared user messages and typed text blocks, exclude assistant
and synthetic tool-result messages, preserve Markdown whitespace, and pin labeled
user-turn sections. A response whose assistant context was not imported cannot
adopt that absent context. These changes affect newly processed source evidence;
they do not automatically replay historical sessions or alter promotion rules.

`L2` embedding uses a shared embedding pipeline across all layers; each layer defines its own text builder, chunk strategy, parent-table status writeback, and retrieval collapse logic. The entity catalog uses single-entity-single-vector without chunking. All L2 parent tables record unified embedding observation fields (`embedding_status`, `embedding_profile_id`, `last_embedded_at`); `knowledge_graph` also records these fields for relation-edge vectors. Runtime settings expose a persistent vector rebuild job for `L1`, `L2` entities, `L2` edges, `L3`, and `L4`.

Vector rebuilds are online refreshes, not destructive clear-and-refill jobs. Each
layer captures a fixed parent-row high-water mark and scans it with a stable,
monotonic row key, so concurrent retirement or deletion cannot shift the next
page. The rebuild does not globally clear existing vectors or chunk metadata.
Each item is embedded, checked again against its current parent, and then
published under the layer's normal embedding-write guard. Vector rows and parent
metadata use separate database transactions, so this is not a per-item atomic
swap; retrieval still requires a current parent or chunk mapping, and stale
late results remove only the identity they just wrote. This keeps same-identity
maintenance rebuilds searchable while preserving an older usable identity when
a hard-switch result becomes stale.

After a hard embedding-identity change, old vectors remain stored for safe
recovery but are not queried with the incompatible new model; coverage for the
new identity grows as the online rebuild advances. A normal write or delete that
reaches the index after the rebuild starts takes precedence over an older
rebuild result for the same parent. Failure or cancellation never performs a
global rollback and must not erase the sole usable copy; already published
current results and already pruned true orphans may remain. A successful rebuild
prunes vectors without a valid current parent or chunk and removes superseded
model copies only for parents it actually refreshed. Configuration saves that
change vector execution first pause new rebuild starts and cancel and await the
active rebuild before refreshing the runtime. The same boundary advances a
process-local execution generation around the save and refresh; every shared
embedding pipeline captures that generation before model work and checks it
again at the serialized vector-publication gate. A result from an older
configuration is discarded instead of being published as a newer normal write,
and published parent metadata keeps the exact vector identity stamped at that
gate. Independent identity checks still fail a job if its embedding identity
changes through another runtime path. The coordinator is process-local under
the current single Python sidecar model; a future multi-process runtime must
replace it with a database lease and durable generation before allowing
concurrent rebuild owners.

An atomic cutover between incompatible embedding identities would require a
complete shadow index, write replay or dual-write coverage, and roughly double
the temporary vector storage. It is intentionally outside the current rebuild
contract; do not describe a hard model switch as having zero search-coverage
transition time.

Local embedding pooling respects the tokenizer attention mask. Last-token
pooling selects the rightmost valid token for each row, including shorter rows
with left padding; a token count is not a position. Normalization preserves the
selected vector direction. CLS and mean pooling retain their own token-selection
rules.

The background status endpoint counts L1 events and L3 summaries as pending
from enqueue through completion of the embedding write. Items a worker has
dequeued count as active while it waits for the rest of a batch. Canceled and
failed batches release their active count. Check per-source embedding status
and indexed vectors when measuring coverage.

Vector indexes must separate incompatible embeddings by hard identity. Remote embedding identity is `model + dimension + text_builder_version`; provider ID, base URL, API format, and provider type are provenance and may produce a soft warning but not a forced table split. Local embedding identity is `model_file_hash + dimension + text_builder_version`, where `model_file_hash` is derived from the ONNX model and tokenizer/config sidecar files. The sqlite-vec registry stores the hard index identity, so changing models or text-builder versions does not silently query stale vectors. When operators intentionally change embedding identity, Settings warns before saving and the rebuild job can regenerate all layer vectors in the background.

`L2` is the "evidence-backed interpretation layer", not the raw truth layer.

Key properties:

- Derived from `L1`, not independently produced
- All artifacts carry evidence references
- Confidence-scored
- Supports conflict handling and subsequent correction
- Has exactly one extraction ingress: durable projection jobs written from `L1`
- Does not accept runtime-only events or maintain an in-memory event staging path
- Manual flushing claims pending durable projection rows; it never fabricates unleased extract jobs
- Routes every grounded Claim to explicit graph/assertion projection targets before downstream materialization

#### L2 Product Subdomains

**State Memory** stores versioned latest-truth about entities. Assertions follow a lifecycle:

- Status values: `tentative` → `corroborated` → `stable`; can transition to `superseded`, `expired`, `archived`, or `user_rejected`
- Supersession: When a fact changes (e.g. "I moved from Hangzhou to Shanghai"), the old assertion is marked `superseded` with `superseded_by` / `superseded_at` linking to the new one. This is a normal lifecycle transition, not a contradiction.
- Decay policies: `session_decay`, `fast_decay`, `time_window`, `evidence_only`, `none`
- Memory subdomain tag: `memory_subdomain` distinguishes `'state'` (mood, stress, engagement) from `'semantic'` (preferences, long-term facts) within assertions
- Reconciliation: the cognition store's `reconcile_entity()` re-derives confidence and stability from evidence counts and time spans. This is the sole reconciliation path; LLM services do not infer lifecycle state or select winning trait values. Writes compare the source snapshot with current storage, including feedback and evidence membership; a stale computation neither overwrites a newer confirmation/evidence update nor publishes an outcome to downstream insights. A later pass recomputes from the new state.
- Snapshot evolution: `refresh_entity_snapshot()` rebuilds from reconciled assertions + graph edges, maintaining `core_traits_history`, `preferences_history`, `relationship_history`, `mood_trajectory`, and `emerging_signals`

Assertion family semantics are centralized in `backend/src/magi/memory/l2/assertion_family_policy.py`. The canonical families are `stress`, `mood`, `engagement`, `trigger`, `relationship_shift`, `group_atmosphere`, `public_sentiment`, `identity_profile`, `communication_profile`, `preference_profile`, `interest_profile`, `project_profile`, `goal_profile`, `routine_profile`, and `state_profile`. Families describe meaning, not retention: `preference_profile` is reserved for actual likes and dislikes, `interest_profile` describes grounded attention or interest without claiming affinity, `project_profile` describes active project work, `goal_profile` represents a concrete near-term intention and is always bounded recent context rather than durable identity or snapshot core-trait material, and `routine_profile` owns repeated behavior rhythms and habits. Each family policy defines its durable description, baseline lifecycle defaults, snapshot bucket, and value-localization expectation. Runtime confidence and TTL tuning lives under `agent.memory.l2.assertion`, and host materialization plus assertion reconciliation read those config-backed values rather than maintaining separate TTL or state-threshold constants. These policies drive host validation, materialization defaults, decay, and snapshot placement; they are not model prompt instructions.

Profile assertion confidence and profile assertion horizon are separate decisions. Validation state answers how well supported a judgement is; the host-owned promotion evaluator answers whether the same grounded material remains event-only, is useful as recent context, or is durable enough for long-term profile use. Event-only profile candidates are not persisted as assertions. Recent profile assertions use a bounded time window and may be renewed by new evidence. Durable assertions use evidence-governed lifetime and are not downgraded merely because no new event arrived. User confirmation changes confidence but does not by itself turn recent context into a durable trait.

Claim-backed promotion recomputes both occurrence statistics and policy metadata from the complete active Claim/evidence ledger for the routed slot and canonical value. Fact kind, predicate, temporal cue, evidence class, source strength, and durable permission do not come from the event currently being processed. Direct user self-report has authority over weaker replay evidence; without it, whitelisted sustained-engagement predicates outrank passive external exposure, and unknown or conflicting metadata falls back conservatively. Removing the stronger evidence may legitimately recompute a weaker horizon, but processing order and restart must not change the result for the same ledger.

Source-event forgetting captures the affected route/value identities before it
redacts Claim receipts, then recomputes materialized assertion and pending-review evidence,
validation state, confidence, retention horizon, expiry, and portrait/snapshot
invalidation from the surviving active ledger in the same immediate
transaction. Ordinary writes remain monotonic and cannot shorten a stronger
horizon; explicit forget governance may downgrade, archive, expire, or later
reactivate a `forget:event` assertion when a subsequent deletion changes the
remaining conservative policy. A preliminary source tombstone excludes any
Claim linked through supporting or antecedent evidence from occurrence statistics
and performs this reconciliation before readable Claim state is destroyed, so a
crash between admission and full cleanup cannot leave an authoritative stale
assertion.
Pending reviews participate in the same Claim-authority retirement before
readable Claim data is scrubbed: shared reviews retain only surviving support,
and the last removed support closes the review in the forget transaction.

Forgetting also deletes every affected materialized user snapshot and its
dependency rows inside the forget transaction, before the subject revision is
advanced. The privacy rebuild therefore starts without the previous snapshot as
an evolution baseline; if the rebuild fails, the deleted snapshot stays hidden.
When a snapshot remains materializable, ordinary situation changes and
corrections may retain the prior snapshot as an evolution baseline. Forgotten
material, however, may never survive as a historical location, transition, or
explanatory sentence in that history.

Claim-backed promotion statistics retain the evidence IDs whose wording selected
an aggregated recent policy, and those policy-defining events must have trusted
calendar provenance. A recent assertion's validation, decay, and TTL anchor is
the latest trusted time in the complete ledger, not whichever event happens to
trigger the current projection attempt. A delayed replay therefore cannot
shorten a recent assertion behind newer trusted evidence.

Family choice shapes downstream handling but does not by itself decide trust. Conflict decisions are primarily source-tier and active-key based: user-authored assertions remain authoritative over behavioral or plugin-derived inference unless the user explicitly corrects or rejects them. Family policy determines whether a value behaves like short-lived state, durable semantic profile, preference snapshot content, or core-trait context after it has passed source-tier and evidence gates.

Assertion API rows expose family metadata, including `trait_value_i18n`, for
structured editors and labels. Complete fact text comes from the shared host
display contract; the frontend must not reconstruct it from controlled or literal
values. Editor submissions preserve the canonical semantic value independently
of the text shown to the user.

**Episodic Memory** stores bounded historical activity, episode, and experience structure:

- Three tables: `episodes`, `episode_events`, `episodes_fts` (FTS5)
- Episode types: `activity`, `visit`, `session`, `conversation` (each with different time-gap thresholds)
- Streaming formation: `assign_events_to_episode()` hooks into L2 pipeline extract workers; uses time-gap detection and entity/topic overlap for theme continuity
- Status lifecycle: `candidate` → `active` (promotion), then terminal
  `merged` (explicit curation merge into a survivor episode) or `invalidated`
- Promotion reports newly-active episode IDs to callers; L2 formation stays
  L2-only, while runtime callers that hold L1/L2/L3 handles (periodic L2
  maintenance and manual reconsolidation) generate missing L3 episodic summaries
  for those episodes or for active backfill scope
- Product episode lists default to `status='active'`; episode detail reads join
  event memberships with live L2 assertions whose `evidence_events` intersect
  those events; confirmation uses the lightweight assertion feedback path,
  while rejection and editing use the governed correction surface
- Backend add/remove event curation operates on system-suggested nearby candidate
  events, not a global event search. Merge curation chooses a suggested active
  episode and folds it into the current survivor. Split curation uses a
  chronological breakpoint between member events, creates two active child
  episodes, invalidates the source episode, and regenerates child recaps.
- Explicit merges move event memberships to the survivor, mark the absorbed
  episode `merged`, and recompute the survivor `source_event_count` from
  `episode_events`
- User agency fields: `user_label`, `user_note`, `user_pinned`
- Full-text search via FTS5 over `summary`, `label`, `user_label`
- Episodes can overlap and nest via `parent_episode_id`
- Each episode carries `primary_entity_ids`, `primary_place_ids`, `primary_topic_keys`, `continuity_signals`, `dominant_mode`

Episodes are the L2 episodic substrate, not necessarily the final
user-facing memory object. They organize L1 evidence into bounded activity or
theme segments such as browsing bursts, search sessions, debugging windows, or
conversation spans. They may be useful evidence even when they are too shallow,
generic, or source-driven to feel like a meaningful life/work experience.
Default L2 retrieval must not surface episodes as top-level user results.
`experience_recall` returns promoted experiences, with source episodes attached
only as evidence on those experiences. `episode_recall` is reserved for explicit
activity-span recall, but episodes must not be surfaced or ranked as user-facing
hits; any episode use in that path should only narrow an evidence window before
returning L1 events or promoted experiences.

The frontend review routes use the Experience index, draft editor, and detail
surface. Source episodes remain readable through the episode detail API for
draft evidence expansion. Timeline pin/hide actions and operator reconsolidation
keep their episode APIs; no separate episode card, recap editor, or boundary
curation dialogs are mounted in the product UI.

**Experiences** are the product-grade episodic object surfaced in the review
page and timeline. An experience is promoted only when one or more substrate
episodes/events form a narratable memory with a clear theme, evidence boundary,
user involvement, and some change, outcome, decision, discovery, or unresolved
thread worth revisiting. L2 owns the experience identity, membership, lifecycle,
curation state, user-selected cover asset reference, and evidence backlinks. L3
owns the natural-language review and Magi interpretation attached to that
experience. Timeline and review surfaces consume experiences; they do not define
or persist them.

Experience membership must remain evidence anchored. The durable model should
allow membership rows to reference source episodes first and direct L1 events
when finer curation is needed. The source episode remains a supporting segment;
it does not become a new fact source. Any user/profile claim inferred from an
experience must enter the normal assertion pipeline with source policy,
confidence, and evidence links instead of being treated as true because an
experience summary said it.

Experience promotion is a second-stage process over active episodes:

- Build candidates from a single strong episode, adjacent same-theme episodes,
  or repeated cross-day themes.
- Score candidates for narrative quality: theme coherence, user involvement,
  boundary clarity, outcome or turning point, long-term relevance, and duplicate
  overlap with existing experiences.
- The V1 promotion gate applies deterministic quality checks before persistence:
  source/tool-only clusters, technical artifacts, weak boundaries, and candidates
  without user-action signals are rejected at seed level with a recorded reason,
  while user-accepted manual seeds remain promotable.
- Promote only candidates that can be expressed as a concrete natural-language
  memory, not merely as a source/app cluster.
- Generate the L3 experience review after promotion so the prose is attached to
  a stable L2 object with traceable evidence.
- Experience reviews use an experience-specific review prompt rather than the
  shorter episode recap prompt. The review stores a longer narrative plus
  generated intent/outcome metadata; non-fallback reviews refresh generated L2
  title/body fields so review pages and recall use the same prose, while
  user-owned labels and notes stay independent.
- Trigger promotion from both the manual `l2/episodes/reconsolidate` catch-up
  endpoint and the periodic L2 consolidation job, so the review page can refresh
  from the same evidence pipeline instead of relying on frontend-only filters.

User-guided creation follows the same evidence boundary without exposing the
episode substrate as a flat picker. The user starts with a natural-language
description and optional time range. The first retrieval pass uses that request
unchanged against L1, resolves matching events to active episode evidence, and
lets a validated selector include, exclude, or leave candidate evidence as
possibly related. The result is saved as a resumable draft, not an active
experience. The default draft surface is selection-first: it previews the
proposed title and recap, lets the user include or exclude evidence-backed
memory segments, and reveals their event evidence on demand. Editing generated
prose and time bounds is a secondary action rather than the primary review
surface. Draft changes are autosaved. Only explicit user confirmation creates
the active L2 experience and its durable chapter structure; generated text
cannot introduce evidence identifiers that were not retrieved from L1/L2. A
user-selected draft cover is stored in the same local media asset system as an
active experience cover and is carried into the created experience, including
retry reconciliation after a partially completed create operation. Draft and
active review surfaces share the same cover-hero presentation while keeping
their editing actions and lifecycle behavior separate.

Draft text edits, cover uploads, and final creation require the displayed
`expected_updated_at` version. Edits return their committed snapshot; missing
versions return 428 and stale versions return 409. The client serializes text
and cover writes, advances its baseline only from its own receipts, and pauses
autosave on conflict while preserving the draft. Explicit reload discards the
local edits. Read-only center refreshes update pristine drafts; event-count
hydration is a response projection and does not rewrite draft storage. Creation
commits the approved draft, experience, memberships, chapters, distinct counts,
and completion receipt in one SQLite transaction. Failure rolls all of them
back; concurrent or delayed retries return the deterministic existing experience
without changing later annotations or recreating a forgotten experience.
Active experience annotation and cover writes use `annotation_revision`, a
snapshot of the user label, note, cover, pin, identity and status. Generated recap
and count updates do not invalidate a user's edit. SQLite checks the original
revision and returns the saved annotation snapshot in one transaction; missing
versions return 428 and concurrent changes return 409. Editors capture this
version when opened, preserve rejected drafts, and require explicit discard and
reload after a conflict. Background reads started before a successful edit
cannot replace its receipt. Hide and regenerate remain explicit domain commands;
regeneration changes generated fields without replacing user overrides.

**Semantic Memory** stores durable entities, relations, and preferences:

- Knowledge graph edges carry `fact_kind` (`explicit_fact`, `public_topology`, `interaction_evidence`, `stable_preference`) for admission policy enforcement
- Temporal validity: `valid_from` / `valid_to` on edges
- Privacy scope: `privacy_scope` on edges, facets, assertions, episodes, and experiences
- Synonym-aware edge dedup prevents predicate drift
- Confidence accumulation uses noisy-OR: `1 - (1-old)(1-new)`, capped at `agent.memory.l2.confidence.accumulation_cap` (default 0.99)

#### L2 Projection Pipeline

The default execution model:

1. The `L1` fact and its content-free cognition handoff obligation commit together in `l1_events.db` when cognition is eligible
2. Synchronous rule evidence classification and policy resolution run on the stored event when available
3. If `cognition_eligible=true` and evidence policy allows cognition, an `l2_projection_jobs` record is created in `memory.db`
4. If evidence classification is unavailable or inconclusive, raw L1 storage remains successful, but fact promotion and L2 graph/assertion writes wait for evidence resolution rather than treating the event as authoritative by default
5. In the runtime worker, the pipeline's `ProjectionJobConsumer` owns a consumer identity and uses the projection job repository to recover foreign attempts at startup and claim ready jobs. The claimed jobs become `queued`.
6. `ProjectionBatchBuilder` groups the claimed L1 events by batch owner, session and user, honoring durable single-record retry overrides. Before work enters
   the extract worker, the queue atomically binds every member to one canonical
   batch descriptor and attempt key derived from the complete canonical lease set;
   only that exact descriptor may mark the jobs `running` or write results.
7. The consumer renews running leases during extraction and follow-up work. It completes exactly the bound lease set after writeback. A lost lease fences completion, and cancelling the worker during heartbeat shutdown leaves the attempt eligible for recovery. Failures use the durable retry policy to return the attempt to `pending` or mark it `failed`.
8. Model output must be a JSON object matching the stage's required top-level fields and field types. Repairable structural metadata is normalized before validation. In Phase 1, a missing or invalid `temporal_cue` rejects that candidate; valid typed semantics are not replaced by phrase matching. An invalid Phase 1 claim is rejected individually so one bad candidate cannot discard valid peers or fail the projection job. Invalid top-level JSON or stage structure still receives one stricter format retry. Repeated failure of the required Phase 1 extraction marks the projection job `failed`; failure of optional entity disambiguation leaves those mentions unresolved and completes with an explicit degraded-stage marker. Non-model infrastructure failures may still requeue to `pending`.

The flush poller survives SQLite `BUSY`/`LOCKED` failures while claiming work.
It releases the operation guard and retries on the next polling interval;
durable pending jobs and stale-lease recovery remain the source of truth.
Other database errors still propagate so broken schemas are not hidden.

Graceful L2 shutdown stops the flush poller, drains accepted extraction work,
then drains reconciliation, and finally drains snapshot refreshes. Each stage
can enqueue work for the next stage, so downstream consumers remain alive until
their producers have exited. Destructive memory clear uses the separate abort
path and discards queued work instead of completing it. Unified store shutdown
then closes the L2 entity catalog's entity and edge vector connections after
their workers stop, including indexes opened lazily by source-event cleanup.

`l1_cognition_handoffs` closes the gap between an accepted L1 write and a
durable L2 projection job. The existing L2 flush worker (and manual flush)
retries these obligations under the memory clear barrier and write lock. It
acknowledges only an existing durable job or an explicit current policy/forget
disposition; classifier or policy failures remain pending with bounded backoff.
Source deletion removes its obligation in the L1 transaction, and replay still
checks the original source and time-range forget barriers. The L1 migration
backfills obligations for retained eligible events; existing completed L2 jobs
are acknowledged without requesting extraction replay.
Ordinary chat startup recovery checks durable memory confirmation without a
per-message wait and schedules unfinished obligations for retry. First-context
acceptance retains its bounded confirmation wait. A missing receipt remains
unconfirmed; nonblocking recovery must not mark projection complete.

Batch policy:

- Plugins provide `l2_batch_policy()` with advisory batching info: `max_events`, `min_ready_events`, `max_estimated_tokens`, `max_wait_seconds`
- For high-throughput sources, plugins can provide `catch_up_owner` for coarser-grained catch-up shards
- The pipeline switches between `catch_up` (throughput-focused) and `steady_state` (latency-focused) modes based on backlog
- Durable claim is subject to runtime backpressure
- Plugin sync cursors only track "synced to L1", not L2 progress. A source item
  may advance that cursor only after the memory-owned source commit boundary
  returns an explicit L1 confirmation (new write, idempotent duplicate, or an
  intentional forget-governance rejection). Transient write failures and
  memory-clear races fail the source job and retain the previous cursor.
- The `runtime_worker` registers `memory_l1_maintenance` as a periodic task for L1 retention cleanup, including compressible L1 events that are already covered by L3 summaries and pinned-payload pruning.
- The `runtime_worker` registers `memory_l2_maintenance` as a periodic task for offline entity catalog / knowledge graph maintenance, including ghost references, mergeable types, orphan entities, assertion reconciliation, edge embedding refresh, predicate consolidation, and promotion-counter pruning.
- The `runtime_worker` registers `memory_l2_consolidate` as a separate periodic task for episode promotion/merge/invalidations, experience promotion, and missing episodic/experience summary generation.
- L2 experience consolidation caps LLM-backed seed selection per run, then falls back to local selection for remaining seeds so daily maintenance cannot spend unbounded time waiting on model calls.
- Episode and experience summary backfills each attempt at most eight generations per call, including failures and empty results. Existing valid summaries do not consume this allowance. Scheduled consolidation revisits its latest 500 active episodes and experiences even when no new records were promoted; generated, attempted, and deferred counts remain distinct. Work outside this recent window is not covered by this backfill. Manual reconsolidation uses the same generation caps, and invalidated records are excluded before generation.
- The `runtime_worker` registers `memory_l3_maintenance` as a periodic task for L3 summary retention cleanup.
- The `runtime_worker` registers `runtime_operational_gc` as a periodic task for non-layer cleanup such as L0 session expiry/checkpointing, runtime operational garbage collection, and chat asset garbage collection.
- `MaintenanceDaemon` remains only for lightweight process-local checks such as health checks and log-size warnings; it does not own data-retention cleanup.
- Manual `/l2/episodes/reconsolidate` uses the same scheduler target lock as `memory_l2_consolidate`; if consolidation is already running, the endpoint returns HTTP 409 instead of competing with scheduled episode consolidation.

Extraction flow:

- Durable L2 projection batches are owner-isolated. Session events stay session-scoped; events without a session are separated by source, optional plugin batch owner, and user. Structured hints are admitted and written per event under that event's evidence policy rather than inheriting the last event's batch context.
- A claimed row is not yet an executable attempt. Final worker batching persists
  the exact descriptor on every member, and batch-state/result writes verify the
  descriptor, bound event set, lease tokens, and attempt counts. Derivation,
  outbox, and clear-boundary paths additionally verify the subject revision or
  clear generation they own. Migration or crash recovery returns unbound/partial
  queued work to `pending`; a subset of leases can never complete the whole batch.
- Phase 1 extracts current-batch entities, facts, and candidate observations from admitted events, using source-owned hints and extraction-profile instructions as anchors. Each fact includes a grounded linguistic temporal cue (`one_off`, `recent`, `recurring`, `stable`, or `unspecified`) that reflects explicit source wording only; it never owns retention policy. The host then assigns each retained fact a deterministic claim reference and verifies its current quote, evidence mode, and bounded antecedent IDs. Missing, out-of-batch, context-only, or unmatchable support rejects that candidate without retrying the full response and without expanding evidence to the whole batch.
- Phase 1 entity candidates are admitted only when their exact surface occurs in eligible current evidence. Cross-script translated normalized names are restored to that surface before typed entity resolution, and alias signals absent from the same evidence are discarded. Imported Markdown occurrence checks exclude blockquotes, code, and pasted dialogue. Extracted entity mentions are then attributed only to events that literally contain the surface or retained normalized name. A context-only entity may be used transiently only for a validated contextual claim when its exact catalog ID and canonical name already exist, but it cannot create catalog records, aliases, event-entity links, or mention evidence for the current event. Underspecified entities are not registered.
- Grounded Phase 1 claims receive a deterministic semantic route before projection. The graph projector consumes that same route decision, including graph-only relationship and derived-rule routes. Predicate/fact-kind mismatches authorize neither target. `INTERESTED_IN` accepts an explicit stated interest classified as either `explicit_fact` or `stable_preference`. Only routes that explicitly target the graph and have resolved catalog endpoints become graph candidates; independently eligible assertion routes are not discarded merely because an optional graph endpoint is unresolved. The graph store owns merge, corroboration, exclusivity, and opposite-predicate handling; facts are projected only from their grounded Claims.
- Entity disambiguation is an optional enrichment. If it exhausts its model/JSON retries, affected mentions remain unresolved and no fallback entity is created. Independently eligible Assertions, reviews, and terminal outcomes still persist with an explicit degraded-stage marker.
- Host materialization reads the complete active Claim/evidence ledger required for occurrence, currentness, conflict, and lifecycle decisions. This host-owned retrieval does not call an LLM and is never truncated to fit a model prompt.
- Phase 1 resolved entities may be used to fetch directly linked L1 event text through the event-entity index; this is preferred over asking the model to rediscover history. External source events without a session must not fall back to arbitrary same-user recent chat context.
- The host derives family, evidence, confidence, horizon, volatility, lifecycle, review eligibility, and safe conflict actions from routed Claims and the complete active ledger. A deterministic renderer produces the user-facing factual description without a second model call.
- Passive observations remain graph or episode evidence. They never enter the direct Assertion write path. A graph-derived rule may independently promote aggregated observations into expiring recent context after its own observation, distinct-day, time-span, and recency thresholds; durable profile conclusions additionally require a plugin-declared non-passive signal preset and explicit durable permission.

##### Durable conversation understanding

Only completed user interactions and eligible background deliveries create
post-turn intent; bootstrap openings remain chat truth without personality or
understanding admission. The chat database records the intent atomically with
visible assistant acceptance. It owns frozen batch membership, model analysis, fenced leases and
per-destination acknowledgements. Recovery reads at most two existing batches
and twenty new outcomes at a time; batches contain at most twenty outcomes.
Source text is resolved from still-visible chat records instead of copied into
another transcript. Source mutation, deletion and clear revoke the retained work.
L0 attention and L2/L4 observation writes commit their outcome receipts alongside
their effects, complementing the personality transaction receipts. Retries reuse
frozen personality analysis; a stale attention base can refresh only its L0 patch.
Transient failures retry with bounded backoff, becoming failed after five attempts.
Content-free processing status separates pending, claimed and failed conversation
outcomes from L2 extraction. Explicit bounded recovery preserves completed effects.

##### Durable extraction retry policy

Provider connection failures, timeouts, rate limits and server errors retain typed
retryability and use the durable projection queue's bounded exponential backoff
(default five attempts). Restarting the runtime preserves pending retry deadlines.
Authentication, invalid parameters, invalid output and missing-model configuration
remain terminal until repaired and explicitly replayed. Persisted diagnostics
contain the error kind, HTTP status and exception class without provider payloads.
L2 call failures also retain a diagnostic request ID. Provider response details
are logged once at the shared LLM bridge, subject to the diagnostics content
setting; L2 extraction logs link the request to its batch and preserve retry decisions
without duplicating the provider traceback.
Terminal extraction failures keep background status non-idle in both the native
gateway and Python API, even when no job is currently running. The bounded
`POST /api/memory/l2/retry-failed` recovery action resets at most 100
eligible failed jobs atomically; pending and active jobs are not duplicated. Source
tombstones and projection blocks remain effective, and full-memory clear shares
the operation guard. An optional `event_ids` selection contains 1–100 exact,
nonempty string identifiers; duplicates are removed, empty or null selections
are rejected, and omitted selections retain the default bounded recovery.
Content rejections remain terminal during automatic processing, but explicit
recovery retries each affected event as a separate request: a batch rejection
does not establish that every member is invalid. The queue atomically persists
`max_events = 1` and `min_ready_events = 1` before clearing the failure diagnostic.
Final batch construction honors that single-event limit ahead of session,
source-owner and catch-up grouping, including after restart or transient retries.
The selection never resets pending, running or completed work. `remaining_count`
always counts all still-eligible failed jobs, including those outside the selection.
User-facing feedback distinguishes queued recovery from a
completed understanding update and leaves a failed request retryable.

#### Evidence Classification and Write Policy

L2 ingestion uses shared evidence classification before LLM extraction. The implementation lives in the shared `magi.memory.evidence` package and is consumed by L1 retrieval annotation, fact-like retrieval scoping, and L2 write governance.

Classifier and policy responsibilities:

- Active classifier outputs: `user_self_report`, `user_question`, `user_request`, `assistant_tool_grounded`, `assistant_freeform`, `assistant_runtime_derivation`, `system_runtime`, `external_observation`
- `assistant_quote` remains a reserved provenance class; ordinary assistant quote-like text classifies as `assistant_freeform` unless upstream marks it more specifically
- Each class maps to a `PolicyDecision` controlling `allow_graph_write`, `allow_assertion_write`, `evidence_weight`, etc.
- Event policy uses exact capability booleans rather than an assertion-family scope. L2 extraction admission is separate from projection authority: authored user questions/requests may be interpreted, while their L1 fact-retrieval and direct-write permissions remain closed. An independently grounded `asserted` Claim can carry `user_self_report` authority, recorded in its evidence ledger alongside the original event class. Assertion admission and graph source metadata use the Claim evidence rather than the last event in a batch. `external_observation` may extract entities and write Graph facts, while higher-level promotion remains owned by derived rules with their own thresholds.
- Whether a user-authored Claim describes the user or another subject is Claim-level route semantics, not a second event-level evidence class
- `public_topology` requires explicit or structured extraction sources. A grounded `stable_preference` also qualifies when its evidence is a user self-report; an LLM extraction method is not itself a reason to downgrade it. Passive source observations retain their lower-authority graph evidence and cannot claim direct self-report authority.
- A question or task request without an asserted self fact, assistant memory answers, and assistant freeform text must not become new user-profile facts. Mixed messages and requested communication preferences are interpreted at the Claim boundary; this does not promote the entire event to fact-authoritative L1 recall.
- Unknown evidence can be retained as raw L1 and episode/audit material, but must not be promoted into fact-like retrieval or L2 graph/assertion state without an explicit policy decision
- Existing L1 rows with missing, stale, or failed evidence annotations are repaired through `L1EventStore.backfill_evidence_annotations`, which reuses the same shared classifier and policy resolver

#### L2 Write-Side Semantic Conventions

Source integrations enrich events before L2 processing:

- Source integrations pass `structured_entity_hints` via `MemoryEvent.metadata_json`
- Source integrations pass `fact_hints` as the preferred source-owned structured-fact path
- Legacy `relation_candidates` may still feed older timeline/relation projections, but should not be the primary L2 cognition path for new plugins

Core principle: whoever best understands the raw data produces the high-confidence structural facts. `L2` is responsible for unified integration, conflict handling, persistence, and residual LLM extraction.

Write pipeline:

```text
Plugin / Source / Host integration
  -> source-owned semantic enrichment
  -> MemoryEvent.metadata_json
  -> Ingestion gateway normalization + admission
  -> L2 pipeline merge / conflict handling / persistence
```

**Enrichment ownership** is split by who understands the data:

- **Source-owned enrichers** — For browser history, calendar, maps, photo library, git activity, etc.
- **Modality-owned enrichers** — For images, PDFs, links; extract EXIF, OCR, titles, canonical URLs
- **Residual LLM extraction** — For free-form chat text or low-structure sources; fills remaining semantics

**Fact kinds** distinguish object structure from user evidence:

- `public_topology` — Stable object structure (e.g. account belongs to platform, place located in city)
- `interaction_evidence` — User interactions (e.g. visited, viewed, followed, used)
- `stable_preference` — Explicitly expressed preferences or high-confidence configuration exports

"Like" should not be simplified to a single graph predicate at write time. For most passive sources, the more appropriate durable representation is to write interaction evidence first, then let the query side perform affinity aggregation.

Tags, categories, and weak co-occurrence are not fact evidence. They may help search, grouping, or source-local summaries, but they must not become L2 user preferences without an explicit fact source or a host-owned derived rule over accumulated graph evidence.

**Admission rules** — Runtime decides whether a source-owned fact enters the durable graph, based on `fact_kind`, `predicate`, and `origin_mode` (`source_explicit`, `source_structured`, `heuristic`, `llm_inferred`):

- `public_topology` — Only facts from `source_explicit` or high-confidence `source_structured` can directly form rule candidates
- `interaction_evidence` — Real events (`VISITED`, `VIEWED`, `USES`) can typically form rule candidates directly
- `stable_preference` — Passive sources cannot directly write; only explicit self-description, configuration exports, favorites/subscription lists qualify

`FOLLOWS` requires stronger signals than single content page visits; account pages, profile pages, follow lists, or explicit subscription lists are acceptable.

**Plugin and ingestion responsibilities**:

- Source integrations produce: entity hints, fact hints, optional tags/batch hints
- Ingestion gateway handles: schema validation, canonical/local ref normalization, writing hints into `MemoryEvent.metadata_json`, generating rule-backed graph candidates per admission policy
- `L2Pipeline` handles: using source-owned hints as structural anchors, persisting grounded Claims, host semantic routing, graph projection, deterministic Assertion materialization and wording, governed persistence, and snapshot refresh

**Graph-derived assertions** convert accumulated graph evidence into inferred profile assertions only through host-owned rules. Built-in interest aggregation and plugin-contributed `derived_assertion_specs` both compile into validated `GraphDerivedAssertionRule` instances. Plugins declare the semantic family, a domain signal preset (`passive_exposure`, `sustained_engagement`, `deliberate_choice`, or `structured_source`), recent observation/day thresholds, and whether durable promotion is meaningful. The host reads the original L1 occurrence timestamps for the predicate-bound evidence IDs, calculates exact evidence count, distinct days, span, and recency without an LLM, and then owns the final recent-versus-durable decision. Plugin thresholds may be stricter than the host safety floors but cannot weaken them. Passive exposure can produce only an expiring recent assertion; durable promotion requires an explicitly permitted non-passive preset and higher host floors. All writes use the normal assertion lifecycle and preserve source-tier conflict protection so user-authored assertions are never overwritten by behavioral inference.

Rules may constrain allowed graph object types so broad passive objects such as individual web pages, generic software names, or implementation artifacts do not become user-profile traits unless the source explicitly marks them as suitable profile evidence. Host-owned quality gates also reject low-level object labels such as raw URLs, domains, file paths, coordinates, and hash-like identifiers before they can become profile assertions; those details may remain graph evidence but should not appear as portrait traits. The host fallback interest rule emits `interest_profile` recent context only after repeated activity on multiple original occurrence days. Source-specific rules are appropriate for repeated behavioral domains such as repository work, GitHub project activity, terminal tool usage, foreground app usage, music listening, game play, and browser content interests; single observations from those sources remain graph evidence.

Plugins may strengthen extraction and presentation quality by declaring structured hints, graph relation candidates, extraction profiles, source-specific Phase 1 instructions and typed `DerivedAssertionRuleSpec` rules. The host routes every grounded Claim and exclusively chooses Assertion family, trait, slot, target, value, promotion horizon, lifecycle, and governance action. Host-rendered summaries never create, suppress, merge, or change an Assertion. Plugins do not own the final assertion ontology or bypass source-tier governance.

**Ontology** uses one closed canonical entity registry for both extraction and
structured hints. The Phase 1 prompt defines every registered type and the host
validates profile-specific allowlists without collapsing types into a smaller
second ontology. Existing catalog IDs retain their stored type.

- Choose the most specific evidence-supported registered type.
- `concept` represents an abstract idea, quality, style, or preference.
- `other` represents a concrete reusable entity that fits no more specific type;
  unfamiliarity is not sufficient reason to use it.
- New catalog names must identify reusable referents. Phase 1 declares
  `referent_kind=entity` for these, `proposition` for a whole statement or plan,
  and `unknown` for unresolved references. Only concrete `entity` candidates
  proceed. This semantic judgment belongs to the model; the host validates exact
  source surfaces, registered types, nonempty single-line names of at most 200
  characters, and catalog identity. It does not use action-verb patterns, name
  length heuristics, or platform-name lists to decide what the name means.
  Acronyms, numeric titles, short names, and titles phrased as sentences remain
  eligible. Alias signals require source evidence and cannot take a different
  existing catalog entity's canonical name or unambiguous alias.
- Internal topology identities such as `presence` are normally supplied by
  source-owned structured hints rather than invented as free-form graph facts.
- Internal topology predicates: `PRESENCE_OF`, `ON_PLATFORM`, `LOCATED_IN`
- Behavioral/preference predicates: `FOLLOWS`, `VISITED`, `VIEWED`, `USES`, `LIKES`, `DISLIKES`, `INTERESTED_IN`

Key constraints:

- Platforms use `software`, not a separate `platform` type
- Creator identity uses `person` / `group` / `organization`
- Venues and cities use `place`
- `category` is not a registered general graph entity type; handle it as a query/topology facet first
- Extraction profiles distinguish model-extraction allowlists from structured-hint allowlists
- `HAS_CATEGORY` does not enter the main graph; classification values are carried in facets/structured hints

**Graph storage** persists `fact_kind` on knowledge graph edges; rule-backed and LLM candidates are unified to the same schema before insertion.

#### L2 Query-Side: Unified Query Mode Pipeline

L2 retrieval uses a unified `query_mode` system (replacing the legacy `recall_intent` + `query_mode` dual system).

**Ten unified modes** are registered in the mode registry:

| Mode | Primary Layer | Evidence Shape | Reducer |
|------|--------------|---------------|---------|
| `event_stream` | L1 | passthrough | passthrough |
| `exact_fact` | L2 | fact_card | span_select |
| `current_state` | L2 | state_card | latest_version |
| `episode_recall` | L2 + L1 | episode_bundle | narrative |
| `experience_recall` | L2 + L1 | episode_bundle | narrative |
| `cross_session` | L2 + L1 | grouped_list | enumerate |
| `temporal_compare` | L2 + L1 | comparison_frame | anchor_compare |
| `summary` | L3 | passthrough | passthrough |
| `activity_summary` | L3 | activity_digest | time_window_aggregate |
| `strategy` | L4 | passthrough | passthrough |

Each mode defines a `QueryModePlan` with:

- Layer weights for mode-adaptive RRF
- Primary and secondary layer preferences
- Evidence assembler type and reducer type

The evidence assembler and reducer fields are the mode contract, not a guarantee that every named reducer has a dedicated implementation today. If a named assembler or reducer is not registered, the hybrid retrieval service still returns normal layer payloads and answer-facing findings for that mode. In the current implementation, `activity_summary` is exposed through the mode registry and `memory_query` tool; its `activity_digest` / `time_window_aggregate` entries describe the intended reduced evidence shape while the answer-facing path prioritizes L3 summary findings and falls back to L1 activity evidence.

**Fallback / auto routing**: Tool callers should pass an explicit `query_mode` when the answer shape is clear. Product-facing search surfaces and uncertain tool callers may omit `query_mode` to request auto routing. The existing query-only intent request returns a validated mode and requested recall shape. The host maps that mode to registered plans and preserves explicit caller constraints. If the model is absent, fails, or returns an unknown mode, routing defaults to `exact_fact`; words appearing in a negated instruction cannot select a mode. Unknown evidence focus adds no class restriction: the query family alone does not establish whether the user wants declared or observed evidence. Governance and evidence-basis labels still apply. Requested exhaustive coverage never implies that the source actually supports a total. The workbench trace exposes the requested mode, resolved mode, executed layers, and per-layer result counts.

**Query time**: The same query-only intent call returns either unknown, an explicit
no-time judgment, a grounded calendar operation with a declared boundary, or a
bounded rolling-window operation. The host verifies the exact query span and
executes it against the request's frozen time and IANA timezone. It does not
re-parse query prose through date keyword tables. Explicit caller time constraints
take precedence; malformed caller constraints cannot trigger a prose fallback.
Unknown meaning remains unresolved rather than inventing a date. Calendar
exclusive endpoints are translated explicitly to the inclusive retrieval API.

A request for the last recorded observation of a specific subject and property
uses the `latest_observation` recall shape. The existing grounding pass selects
comparable observations, and the memory tool orders visible originals by their
occurrence time. The answer is scoped to the retrieved records. Tied latest
times, undated comparisons, or unavailable grounding leave the order unresolved.
This operation does not require a date window or establish present live state.

On a single named subject's fact lookup, an L1 original can anchor the subject
through its name in the original or an event link to the uniquely resolved
catalog entity. The answer projection checks only the records released on the
current page. A latest value also requires subject evidence on the newest
returned reading itself. When the required subject evidence is missing, it
returns the originals as context with partial answerability and an explicit
uncertainty summary. An unregistered alias or a pending entity projection can
leave the subject unresolved. Evidence that names the subject still needs to
address the property the user asked about.
Historical reads by event ID retain their own scope and correction labels.

**Legacy mode aliases**: Old `query_mode` names (`detail`, `experience`, `graph`) are mapped to unified modes via `normalize_query_mode()`. The older `recall_intent` contract is no longer accepted by the retrieval query builder; callers should pass `query_mode` or omit it for auto routing.

**Semantic frame**: The `L2SemanticFrame` expresses structured query slots:

- `query_family` — affinity, relationship, profile, activity, lookup
- `subject_scope` — self, explicit, multi, none
- `subject_mode` — self, single, multi, none
- `relation_shape` — single_fact, shared_fact, between_people, comparison, two_hop, unknown
- `relation_direction` — outgoing, incoming, both, unknown; unknown permits both directions
- `subject_mentions` / `object_mentions` — role-specific query mentions, used before generic entity order
- `answer_kind` — creator, place, topic, person, software, media, unknown
- `entity_mentions` — raw entity names or mentions extracted from the query for resolution
- `constraints` — controlled constraint list, not arbitrary graph queries

The semantic frame is the authoritative L2 role contract. Only explicit `object_mentions` authorize exact object-id constraints. Free-text catalog matches and category mentions are identity candidates, not proof that the query asks about that exact object. Top-level `entities`, `subject_hint`, and `predicate_family` are derived from it for older execution helpers rather than treated as a separate LLM contract. Explicit-subject grounding must bind the resolved subject entity before graph retrieval. If the semantic frame says the query is about a single explicit entity, the first matching `subject_mentions` entry is the graph subject and matching `object_mentions` entries remain object candidates. Collective multi-person queries that ask for shared, common, or mutual facts use `subject_mode=multi` / `relation_shape=shared_fact` and seed retrieval from every matching subject rather than forcing one person. L2 relationship results must also be scoped back through their `L1` evidence event IDs to the current memory owner; an edge that cannot be verified against the caller's L1 scope must not answer a fact-like query.

An explicit affinity semantic-frame answer kind constrains relationship object types;
multiple admitted types are alternatives (for example, creator results may be
presences or people). Inferred answer kinds do not turn generic preferences into
a type restriction. Target-scoped platform and location constraints are checked against graph
containment after channel merging, so vector or structured results cannot bypass
the topology constraint. Platform checks may follow a person's `PRESENCE_OF`
links to verify an `ON_PLATFORM` relation. Unproven targets are excluded.

**Query execution pipeline** conceptually follows this shape:

```text
Natural language
  -> SemanticFrame (extract stable semantic slots)
  -> ResolvedFrame (resolve constraints to executable form)
  -> CandidateSet + EvidenceSet (topology/facet → candidates, then evidence)
  -> RankedAnswer (aggregate and rank by query semantics)
```

**Candidates first, then evidence aggregation**: For `affinity` queries, platform/place/category constraints find candidate objects first, then user-candidate edges are used to compute affinity. Object eligibility and affinity strength are determined by separate mechanisms.

Assertion recall pages all eligible semantic slots through the existing governed
read boundary before relevance ranking. Each page includes every version needed
to choose the governed winner of its slots; a global recent-row cap cannot hide
older relevant facts. Ranking retains only the requested global top results.
Memory use is bounded by each slot page and retained results, with the history of
an individual slot still potentially large. This is a scan, not a semantic index.

Confidence is not query relevance. The configured local ONNX cross-encoder ranks
complete facts; its current 0.5 acceptance floor is explicitly uncalibrated. When
disabled, unavailable, or failed, lexical ranking requires overlap with the
answer-bearing target or scalar value, rather than subject names or relation
words. Zero relevance abstains. This conservative fallback can miss semantic
paraphrases and category membership. Trace records pages, candidate count,
selected count, degradation, and relevance-gate calibration. No additional
external model call is introduced.

Targets are hydrated only after an Assertion passes governance, using catalog
identity or active Claim evidence, current routes, valid target receipts, and
compatible intervals. Raw Claims cannot propose an extra answer. A user
correction captures a trusted literal target inside the correction transaction;
its replacement may reuse that target only through the active owning correction
and unchanged structured identity. This authority is independent of the original
source, and reverting the correction removes that replacement authority.

The post-retrieval grounding filter must not infer hard person-ownership constraints from capitalization or other surface word shapes. Verified upstream entity and evidence scopes remain authoritative; dialogue speakers are supplied to the semantic filter as evidence. A filter response is applicable only when every `keep` member is an integer inside the candidate window. Malformed responses preserve the original candidates and record degradation; only a valid empty selection means that no candidate is relevant. Duplicate indices never duplicate evidence.

Exact non-vector identities may become hard constraints only in the roles
explicitly declared by the semantic frame. Similar names, vector candidates, and
catalog matches outside those roles cannot substitute for a named person or
object. Every declared subject in a multi-subject query must resolve uniquely;
partial resolution cannot silently become a single-person query. An unresolved
required subject or object stops the fact channels and records
`fact_abstention_reason`, while independent event/episode retrieval may continue.
Direction and collective meaning come from typed fields, without query-word
exceptions or first-candidate identity guesses.

**Affinity is read-time aggregation, not a single predicate**. For different answer kinds, strong evidence differs:

- Creator: `FOLLOWS`, explicit `LIKES`, `INTERESTED_IN`, repeated consumption
- Place: explicit `LIKES`, repeated `VISITED`
- Software: `USES`, explicit `LIKES` / `DISLIKES`
- Topic: `INTERESTED_IN`, explicit `LIKES`, repeated consumption

Scoring model: positive and negative evidence aggregate separately; direct evidence outweighs lifted evidence; multiple weak evidences use saturating aggregation; yes/no decisions model positive and negative evidence independently.

**Constraint scopes**:

- `target` — Modifies the answer object itself (e.g. "UP hosts on Bilibili", "cafes in Hangzhou")
- `interaction` — Modifies the interaction context (e.g. "places I frequent when in Hangzhou", "who I watch when using Bilibili")

Controlled facets: `platform`, `located_in`, `category`. Parsed constraints are either entity-backed (resolvable to graph entities) or facet-backed (carried in `entity_facets` sidecar).

**Strategy-style execution helpers**: Query execution templates are selected by `(query_family, answer_kind)` combinations. The current implementation dispatches affinity plans through `L2SemanticRelationshipMixin` and semantic-frame helper functions rather than a standalone registry object. Extending should still be done by adding focused constraint handlers, evidence collectors, grouping/scoring helpers, or new strategy modules instead of adding large query branches.

**`presence` in queries**: Creator affinity candidates are based on `presence`; `presence -> ON_PLATFORM -> software`, `presence -> PRESENCE_OF -> person/group/organization`. Default answers aggregate by identity; only explicit account/channel queries output by `presence`.

**L1 and L2 collaboration**:

- `L2` handles stable structural constraints and long-term affinity
- `L1` handles strong time windows, single experiences, sequence, and count-based evidence
- Hybrid queries combine L2 candidates with L1 time-sliced evidence
- For `exact_fact` recall, answer-facing results should retain direct `L1` evidence for non-enumeration fact questions when available; time-anchored queries should preserve the strongest `L1` evidence first. `L2` may summarize or disambiguate, but should not replace the underlying fact text outright

**Governed answer reads**: every answer-facing assertion or relationship read
uses the same correction-aware view before ranking. This includes structured
graph lookup, topology traversal, vector-candidate hydration, graph spreading,
fallback plans, and query expansion. Administrative memory pages may still use
raw lifecycle reads because users need to inspect and correct inactive records;
those raw reads must not be reused for chat answers.

The governed view applies lifecycle, validity interval, and matching correction
scope together. A query without a time constraint reads current state. `as_of`
reads one historical point, while bounded or open time windows return only the
claim versions that win during some part of that window. A more specific scope
masks a broader claim only while that scoped version is valid. Relationship
history is reconstructed only from complete immutable snapshots written by
governed writes and corrections; relationship versions that cannot prove their
full evidence, scope, and validity state are not exposed as historical facts.

A later trusted observation may start a new graph period after an ordinary edge
was closed or deprecated. The immutable old period keeps its evidence and closure;
the mutable head starts with the new period's evidence. Opposing ordinary facts
close at source occurrence time, not arrival time. Evidence refreshes within one
period do not detach its closure from earlier snapshots. User correction and
forget authority continue to govern admission before this transition.
Retention archival without a fact-validity closure changes availability only;
admitted new evidence may warm that same period through the existing merge path.
It does not turn an explicitly closed or forgotten fact into an unbroken period.
Graph history currently has bounded late-evidence support: evidence that belongs
to an available closed period may corroborate that history. A late input requiring
reordering immutable graph periods records `historical_graph_projection_deferred`
and leaves the current edge unchanged. Its Claim and evidence remain available,
but no automatic graph-history reconstruction job is promised. The Claim-backed
Assertion timeline has a separate event-time reducer for unordered observations.

**Observability**: Execution traces include the generated `SemanticFrame`, `ResolvedFrame`, selected strategy key, active providers/collectors, matched constraints, and top-contributing evidence items.

##### Portrait availability states

Chat portrait loading, background computation, request failure and confirmed empty
memory are separate states. A failed refresh keeps any prior snapshot visible with
an error and an immediate retry action. Snapshots are owned by the session, user
and persona tuple; switching that tuple hides the old portrait before the next
request completes. Missing prompt fields never authorize a claim that memory does
not exist; chat queries each unsupported requested personal detail before answering.

#### User Agency and Privacy

Retrieval treats the answer model and each auxiliary adapter as separate recipients.
Cloud-bound intent, query expansion, assertion selection, manifest ranking and grounding
apply egress policy before the provider call. When a ranker cannot see a candidate,
retrieval keeps its local ranking. The answer model still receives only the evidence
permitted for its own endpoint. Recent-activity summaries require readable original
evidence for the current user and recipient. Structured statistics filter source rows
before counting or rendering details. The retrieval trace and governed claim scopes
retain the canonical context IDs resolved for the request. Free text and source
metadata still pass through the normal cloud masking rules.

Users can interact with L2 artifacts directly:

- **Pending-memory decision**: confirm, reject, or confirm with a literal-value/summary edit through the versioned review command; the host creates any resulting authoritative Assertion atomically.
- **Assertion confirmation**: `apply_user_feedback(assertion_id, "confirmed")` strengthens the current evidence-backed interpretation without creating a correction.
- **Assertion or relationship correction**: the unified correction service records `record_error`, `situation_changed`, or `scope_refinement` and applies the same governance rules regardless of whether the caller is About You, Manage Memory, or a future chat flow.
- **Correction history and revert**: the correction action and safe immutable versions remain queryable; forgotten content is redacted rather than exposed through history. Revert eligibility is computed by the backend, and only the latest applicable correction can be reverted. If a future-dated correction is made irrelevant by an explicit forget action, it remains visible as cancelled history and is never activated or offered for revert.
- **Episode annotation**: `update_episode()` supports `user_label`, `user_note`, `user_pinned` fields
- **Episode review curation**: active episodes can regenerate their L3 recap,
  add or remove suggested member events, merge with a suggested active episode,
  or split into two chronological child episodes by event breakpoint. User-facing
  episode review surfaces should default to curated chapter-like episodes and
  keep raw L1 event identifiers in evidence/debug paths rather than primary
  reading views.
- **Experience review curation**: active experiences can be renamed, annotated,
  assigned a local media cover, hidden, regenerated, merged, split, and
  eventually curated at either source episode or direct event granularity.
  Experience edits update the L2 experience object and its membership; the L3
  review is regenerated or superseded from the updated evidence boundary.
- **Forget entity**: `forget_entity(entity_id)` — cascade soft-delete across KG edges, assertions, facets, episodes, retained relationship history, and dependent projections
- **Forget time range**: `forget_time_range(start, end)` — invalidates overlapping episodes and removes only assertion/relationship evidence whose original occurrence falls in the range; a claim remains current when independent evidence remains
- **Forget episode**: `forget_episode(episode_id)` — invalidates the episode, optionally returns member event IDs

Forgetting a time range removes that occurrence; it does not declare that the
same fact can never become true again. A later explicit user correction may
establish a new validity segment without restoring evidence from the forgotten
period. Forgetting an entity remains a durable barrier against passive replay of
the forgotten claims, including replay under a different context scope. Events
already known to support that entity receive a full derivative barrier. Older
unfinished projection jobs receive a narrower entity-candidate barrier instead:
they may still produce unrelated memories, but assertions, relationships,
catalog entries, facets, and episode memberships for the forgotten entity are
rejected. This keeps a large projection backlog usable without allowing an old
in-flight task to recreate the deleted entity. Immediately before catalog
deletion, the final canonical name and alias set is copied atomically onto every
full and candidate event barrier, so a name added while selection is paging
cannot let an older job recreate the same entity under a different identifier.
Entity forgetting also waits for the current L2 projection batch to finish and
holds that boundary through selection and cleanup; queued unrelated jobs resume
afterward under the narrower candidate rules.

For normal observations, the [L2 store](../backend/src/magi/memory/l2/store.py)
delegates single writes, batches and corroboration to the
[relationship writer](../backend/src/magi/memory/l2/graph/writes.py).
The writer receives the conflict rules and evidence timestamp reader from the store.
It commits the relationship, evidence and version history together. A batch
uses one transaction. A failure while writing a later version rolls back the
earlier observations in that batch.

The [L2 source-forget operation](../backend/src/magi/memory/l2/governance/source_event_forgetting.py)
owns the transaction across graph, assertion, entity, and experience updates.
Both paths use the [graph support rules](../backend/src/magi/memory/l2/graph/support.py)
to distinguish the full evidence for a validity period from the IDs shown on
the relationship. The graph looks up deleted event IDs in the evidence ledger and includes links
from relationship snapshots and user corrections. For each affected relationship
period it counts distinct supporting event IDs before and after removal.
If confidence was `p` and `r` of `n` events remain, confidence becomes
`1 - (1 - p) ** (r / n)`. A relationship supported by 100 events therefore
uses 99/100 after one is removed, even when its displayed evidence list holds
only 50 IDs. Multiple IDs can come from one observation. The observation count
can decrease on withdrawal and is capped by the remaining support. Removing the
last support archives the relationship. A repeated deletion leaves its version
and confidence intact. [Graph retraction](../backend/src/magi/memory/l2/graph/source_event_forgetting.py)
and [SQLite regressions](../backend/tests/memory/l2/test_relationship_evidence_retraction.py).

The [assertion writer](../backend/src/magi/memory/l2/assertions/write.py)
owns candidate writes, including preference assertions. The L2 store supplies
the L1 evidence clock and independent-source counter. For Claim projections,
the assertion, supporting evidence and Claim outcome commit together. When a
user confirms a pending review, the writer uses the review transaction's
connection so a failed receipt rolls back the assertion and review together.

For user preferences, the source-forget operation starts with the deleted event IDs.
It locates the assertion rows that admitted those events, their user corrections,
and any grounded Claims that depended on them. Each affected preference is
reevaluated using its surviving independent sources. Multiple imports of the
same content contribute one group as long as any copy survives. A preference
with 100 independent sources therefore retains 99 after one is removed, even
when its evidence preview shows only 50 IDs. Directly written preferences use
the active L1 evidence keys. Claim-backed preferences use the supporting
evidence of active Claims for the same value and validity period. Periodic
reconciliation reads the same support after restart.

When the last source is deleted, an inferred preference is archived. A
preference the user explicitly confirmed remains confirmed, with the deleted
evidence removed. If the deleted event was itself the source of a user
correction, the existing correction-withdrawal rules apply. Replaying a
completed deletion preserves both the preference state and its update time.
See the [retraction implementation](../backend/src/magi/memory/l2/assertions/source_event_forgetting.py)
and [SQLite regressions](../backend/tests/memory/l2/test_preference_source_retraction.py).

[Entity evidence reconciliation](../backend/src/magi/memory/l2/entities/source_event_forgetting.py)
uses that same connection to remove unsupported mentions, names, aliases, and
facets. If a canonical name loses its source, the entity keeps an independently
assigned name or uses surviving evidence. Vector cleanup and view refresh
follow the commit. Forgetting and relationship corrections mark retired graph
edges as pending until the vector index confirms deletion, so maintenance can
resume after an interruption. Forgetting removes existing entity and relationship
vectors even with L2 embedding turned off. Relationship cleanup shares the
embedding publisher's lock and checks the current edge state before deletion.

[Experience evidence retraction](../backend/src/magi/memory/l2/experiences/source_event_forgetting.py)
uses the same transaction. It resolves event-to-episode links before removing
dependent drafts, detaches the forgotten members from chapters and seeds, and
retires outdated recaps. Source-event and episode forgetting share the rule
that recounts surviving members and marks the affected experience invalid.
Independent events and drafts backed solely by them remain available.

Forget governance is stored independently from the mutable assertion or
relationship row. Claim barriers, forgotten evidence identities, and correction
lineage barriers therefore survive archival, maintenance purges, source replay,
and correction reverts. The claim-to-evidence ledger is unbounded and separate
from the small evidence list kept on the visible L2 row. When L1 is available,
each evidence item uses its canonical L1 occurrence time, even when one L2 write
contains evidence from several moments. Historical relationship reads apply the
same barriers and remove forgotten evidence before returning a version.

If a forget action removes a future replacement before it takes effect, the
scheduled correction is cancelled atomically: its rules are disabled, the
original current value is restored when that value was not itself forgotten,
and the scheduler will not activate the cancelled transition later. After any
forget operation, affected snapshots, profile and portrait projections, and L3
insights are hidden and rebuilt from the remaining sources under the new subject
revision. A failed rebuild never exposes the stale projection.

Database upgrades conservatively recover legacy forget markers and historical
relationship evidence. Old archived assertion rows that match the former forget
shape are protected from replay rather than risk reviving content the user had
already removed.

The product exposes this agency through three complementary surfaces. The
**Pending** workspace and memory Overview consume one discriminated pending-memory
read model that combines pre-materialization reviews, tentative or contradicted
Assertions, and reviewable memory stories. They share the same visual decision
lane while dispatching each item to its owning governed command. A
pre-materialization review offers confirm, reject, and edit-then-confirm. Its edit
form shows the complete fact as read-only context and edits a separate literal or
controlled semantic value. It submits only that value, never an unchanged summary
that may describe the previous meaning. Controlled values use localized choices;
the request retains the corresponding canonical value.
**About You**
keeps its grouped summaries read-only and lets the user open the exact source
behind a long-term understanding or a review item. Assertion-backed items use the
governed correction flow, while profile-backed items open Personal Profile because
that is their authoritative source. Confirmation remains a quick action; rejection
and editing open the same governed correction flow. **Manage Memory** provides the
complete assertion and relationship flow, including the
three user meanings (the record was wrong, the situation changed, or the claim
only applies in a specific context), an impact explanation before saving,
immutable history, and revert for the latest active correction. Superseded and
user-rejected records remain discoverable there so their history and valid revert
actions are not lost. The **Knowledge** workspace follows the same boundary:
confirmation remains lightweight, while rejection and editing open the shared
governed correction flow instead of writing assertion rows directly. Snapshots,
portrait summaries, and L3 summaries remain read-only projections; users correct
their supporting assertions or relationships instead of editing derived output.
Raw L1 events are historical evidence and are deleted or forgotten through their
own explicit controls, never "corrected" as if the captured event had not happened.

Durable correction is separate from chat answer rechecking. The public correction
surface is `POST /api/memory/l2/corrections`, with history at
`GET /api/memory/l2/corrections` and revert at
`POST /api/memory/l2/corrections/{correction_id}/revert`. Lightweight assertion
confirmation remains available through
`PATCH /api/memory/l2/assertions/{assertion_id}/feedback`, and that endpoint only
accepts `confirmed`. Rejection and editing of assertions or relationships always
use the governed correction surface; there are no separate public assertion-edit
or relationship-reject shortcuts. The desktop gateway does not implement these
mutations; it forwards them to the Python runtime so desktop and browser callers
share the same governance rules.

Each correction persists the previous claim, the user's reason, any replacement,
its time or scope, and an executable rule that guards future writes. An incorrect
claim is blocked from becoming current again when old events are replayed or a
source is resynchronized. A changed situation closes the previous time range;
a scoped refinement is only current when the query scope matches. Replacement
claims do not inherit evidence that supported the rejected value. Time-bounded
rules are evaluated against when the candidate evidence was observed, so evidence
from before a scheduled change cannot be governed as though the change had already
happened.

Corrections form a lineage over the current claim rather than independent undo
buttons. In an `A -> B -> C` sequence, the correction that produced `C` is the
only immediately revertible action; reverting it returns to the state owned by
the preceding step without overwriting evidence or changes created afterward.
The older correction becomes eligible only when no newer active correction still
depends on it. The API owns `can_revert`; clients must not infer eligibility from
timestamps, visible status, or the presence of a replacement.

The request identity used for retries is stored separately from mutable claim
identities in the same transaction as the correction. Entity repair and identity
merges never rewrite it. A retry therefore remains the same operation after a
claim moves, while reuse of that request identity with different content is
rejected. Corrections created before this immutable identity existed are not
assigned a guessed identity during migration; an unverifiable legacy retry fails
closed instead of being mistaken for a different operation.

Apply, retry, and revert responses all expose the claim that is current at the
response read snapshot. They never return an archived replacement merely because
that row was created by the requested correction, and a retry follows later
corrections or identity merges to the actual current descendant. For a scheduled
change, the current claim remains the committed claim until activation; callers
that need to address the future segment use the correction's explicit replacement
target instead of treating it as current.

Correction scopes use stable local context identities rather than free-text
labels. The stored contract is an `all_of` list of typed context IDs; an empty
retrieval context matches global claims only. The ordinary product currently
exposes only projects that are bound to real chat workspaces. Activity, place,
person, and legacy time identities remain internal until each has an equally
trustworthy user-selectable registry. Retrieval resolves the current context once
at the shared entry point without an LLM or network request. A durably bound
workspace is authoritative for the project dimension; a project name mentioned
in ordinary message text cannot switch recall away from that workspace. Text
aliases are considered only when no trusted workspace is available.

Workspace identities are claimed only after chat persistence commits a real
workspace association. Listing or reading workspaces never creates local state,
and an unclaimed or unreadable workspace remains global rather than receiving an
invented project scope. Copies, path reuse, and ordinary session path changes get
new identities even when the old path has disappeared; the runtime does not infer
that a move occurred from filesystem state alone. A future move operation may
preserve identity only when the user expresses that intent explicitly.

Corrections that change or remove content inherit the exact scope of the source
claim. Only `scope_refinement` may choose a different scope, and it preserves the
claim itself rather than combining a content edit with a scope change. The service rejects
unchanged replacements, unchanged refinements, unknown replacement fields, and
caller-supplied governance identities. Relationships with identical subject,
predicate, and object values may coexist in different project scopes; conflict
resolution, replay protection, correction history, and revert eligibility are
evaluated independently in each scope.

Relationship corrections use the graph's conflict rules within that exact
scope. Every relationship suppressed by a correction is recorded with the
state it had immediately before suppression. Revert restores only effects that
are still owned by that correction, so new evidence written while the
correction is active is preserved. A future-dated correction leaves current
relationships untouched until its effective time, applies all conflict effects
atomically when it activates, and retains evidence that was waiting before the
transition. Periodic recovery applies any activation missed while the runtime
was offline. Existing databases reconstruct missing conflict ownership in
historical order so a chain of corrections can still be reverted one step at a
time. Because legacy L3 dependency records may be incomplete, that one-time
reconciliation invalidates every registered L3 insight for an affected subject
and queues a rebuild; normal runtime corrections remain scoped to exact
dependencies. User-authoritative relationships and future-dated segments are
exempt from automatic stale-record cleanup.

When relationship identities or conflict rules change, stored relationships,
corrections, versions, and recorded correction effects are updated together.
Changing a conflict rule also converges existing relationships immediately. If
that convergence would leave more than one distinct active user-authoritative
relationship in the same conflict set, the rule update is rejected as a whole.

Legacy free-text scopes are migrated to isolated identities, and malformed
legacy scopes must never be widened to global memory. When relationship identity
changes during migration or entity maintenance, every correction, version,
dependency, and derived reference must move with it. If legacy aliases collapse
multiple current claims into one scope, the migration chooses one current winner,
retires incompatible rules, and invalidates derived views for rebuilding rather
than publishing stale references.

Entity catalog merges and ghost-identity repair follow the same governance rule
for both assertions and relationships. Rekeying moves immutable versions,
correction targets and replacements, conflict effects, forget rules, complete
evidence ledgers, and derivation dependencies with the surviving identity; it
does not merely rewrite the current graph row. Forgotten evidence is filtered
before colliding records are combined. Existing snapshots for both identities
are removed inside the rekey transaction and the survivor is rebuilt afterward,
so a failed refresh leaves no stale pre-merge portrait visible.

Identity maintenance keeps relationship and assertion rewrites as separate
connection-scoped operations. The relationship coordinator owns graph identity,
relationship versions, conflict effects, and relationship-shaped derived
references. The assertion coordinator owns assertion slots, assertion
collisions, assertion correction payloads, and snapshot invalidation. They share
only the established correction-governance primitives; neither is a generic
claim-rewrite framework. The caller must already hold the write transaction,
and the coordinators never commit or roll back it themselves. This makes an
entity merge, ghost repair, or predicate consolidation one atomic unit:
failure restores the complete pre-rekey state, while repeating a completed
rewrite converges on the same surviving identity without duplicating evidence.

One exception keeps a rejected duplicate from contaminating an independent
survivor. If a correction removed a claim without a replacement and identity
repair later proves that rejected branch identical to a separately supported
current claim, the old correction is resolved as no longer distinguishable and
its active rules are disabled. Evidence from the rejected branch remains on its
old claim identity; it is not moved into the survivor's evidence ledger or
reintroduced by later deletion recovery. Public history presents this outcome
as resolved by the merge rather than as an ordinary user revert.

If independently corrected identities collapse into the same assertion or
relationship slot, their pre-merge undo lineages are no longer assumed to be
interchangeable. Only an explicit forward handoff such as `A -> B -> C` joins
two corrections into one undo lineage. Multiple disconnected lineages in the
same scope are kept visible but marked non-revertible; databases upgrading with
an existing collision receive the same durable protection. The user can still
correct the surviving current claim. This block survives restarts and identity
maintenance retries, so an old revert cannot silently overwrite the winner
chosen by the merge.

The same protection applies when a correction replacement converges on an
independently supported current claim in the original slot and scope: the
correction remains effective, but its old revert is durably blocked because
restoring the former value would displace independent evidence. A
`scope_refinement` whose original and replacement scopes remain distinct is not
blocked by this rule and can still be reverted safely.

When the same relationship becomes true again after an intervening state, it
reuses the relationship identity but starts a new, non-overlapping validity
segment. Immutable snapshots retain every segment, and later evidence can update
only the segment whose validity interval covers when that evidence was observed.
Reverting a correction restores evidence from the matching segment without
mixing evidence from a later recurrence.

A correction by itself preserves raw L1 evidence for audit and narrative
history, but that evidence does not bypass the correction. Explicit source
deletion follows the stronger cross-layer deletion rules above. For
fact-authoritative modes, an L1 event that
supports an active assertion or relationship correction is removed before
answer fusion and before structured totals are calculated. If the correction
index cannot be read, fact recall fails closed instead of returning possibly
rejected evidence. `event_stream`, episode, and experience modes may retain the
event as a historical record and mark it as later corrected; prompt rendering
must not restate it as current truth. This policy is intentionally event-level
until span-level evidence atoms have a measured need and a verifiable parent
contract.

Correction-sensitive derived views use a monotonically increasing subject
revision. Snapshots, profile projections, portrait projections, and dependent L3
insights are hidden as soon as their source revision is stale, then rebuilt by
durable retryable jobs. A view fenced by a known revision or clear-generation
change remains hidden, while an unrelated transient dependency failure may retain
the last successfully fenced Profile or Portrait as explicitly stale instead of
overwriting it with an empty result. A future-dated situation change stores its time
range immediately but advances the subject revision only when that time arrives.
The pending transition is durable and idempotent; the scheduler keeps the earliest
activation time while the periodic sweep recovers missed wakeups. Page-originated
corrections also create a durable, generic L1 audit marker with
`cognition_eligible=false`; a chat-originated correction points to its existing
L1 source event instead. The audit marker records only the correction identity
and action type. It does not copy the previous value, replacement, or free-text
reason, and its `audit_only` retrieval scope keeps it out of ordinary L1 lists,
timeline context, stories, and recall. Sensitive details are available only from
the governed correction-history API. If a related source or claim is forgotten,
that API removes affected versions, redacts affected values and reasons, and
returns `can_revert=false`. Source-event deletion also forgets any audit marker
that was derived from the deleted source evidence; a generic marker for the
forget action itself may remain because it contains no forgotten content.

Privacy scope (`privacy_scope`) is a day-1 architecture concern carried on every durable L2 object (assertions, edges, facets, episodes, experiences).

The default memory UI starts from a product overview rather than a raw layer
workbench. That overview aggregates L1 source coverage, L2 reviewable
assertions, L3 reviewable insights, storage usage, and recent memory formation.
Its compact summary shows current memory totals plus live same-day formation
deltas from L1 event creation, L2 assertion inference, and L3 summary creation;
storage remains a current usage value until a durable daily snapshot exists.
A dedicated Sources page expands the overview's source coverage with a
first-source onboarding state, then a user-facing ledger with per-source status,
recent intake, and full-page source detail views for recent raw items and source
actions. Raw L1 events, L2 graph
inspection, and L4 skill memory remain available from Manage as
operator/developer surfaces, not as the default mental model for ordinary
memory review.
The memory story feed is a backend-assembled read model over L3 insight and
temporal summary records. The API owns story grouping, summary-page visibility,
featured ordering hints, display timestamps, preview text, detail lead text, and
summary statistics. Frontend story surfaces may translate labels and choose
visual treatment, but they should not reclassify raw `summary_category` values
or recompute story-feed statistics from the raw records. Story previews must
remain concise even for legacy summaries without `essence_prose`; full summary
content belongs to the detail reading surface rather than the feed card.
The About You page presents the user-facing self portrait as an ordered
world model: first a grouped view of identity, long-running projects,
preferences, and working style; then reviewable items that need
user judgment; then recent state observations. Personal-profile fields are
strong inputs to this portrait, not a second visible portrait surface. It should
translate L2 assertion metadata into readable groups and review actions instead
of exposing raw assertion/family/status names as primary UI copy.
During cold start, the page must not render the four empty portrait groups or a
zero-count world shell. It should explain what will form here and provide direct
paths to conversation and source connection. Once understanding exists, only
groups with user-facing content are shown; spacing and typography establish the
hierarchy without a synthetic root card or nested world-map containers.
`GET /api/memory/portrait/self` returns this as a backend-assembled `self_view`
with `world`, `review`, and `recent` sections. The legacy flat `observations`
list is diagnostic support for the endpoint; page classification belongs in the
backend read model. The frontend may translate section, temporary-signal, and
source labels, but it should not infer grouping from keywords, source names, or
raw text.
When a materialized `user_portrait_projection` exists, the endpoint may return
that page model directly only when it is fresh; otherwise it must rebuild it
from current profile and assertion inputs. If no materialized row exists, it
assembles the same shape from the current profile projection and assertion set.
The fallback path must use the same
portrait qualification policy as the materialized projection so weak passive
assertions do not leak into the page before the cache is refreshed.
The chat portrait rail is a separate surface: it may retrieve memory snippets
and render them in the active persona's voice for the current conversation, but
that presentation is not the product-facing self portrait and must not own
memory-layer projection rules.

##### Current relationship withdrawal

Route contract v12 extends the reversible exclusion path to catalog-declared
current-state relationships: LIVES_IN, WORKS_AT, MEMBER_OF, OWNS, WORKS_WITH,
USES, FOLLOWS and PROFICIENT_IN. Only asserted direct self-reports with a
resolved compatible target, explicit-fact semantics and trusted unbounded
occurrence time close an earlier current edge for the same predicate and target.
Closure retains evidence and immutable history without inventing an opposite fact.
Reaffirmation starts a new period without erasing the gap. Replay, source forgetting
and explicit correction reuse the fenced exclusion ledger and correction authority.
Historical activity, topology, third-party, conditional and unresolved denials remain
deferred. Contradictory positive and negative statements at the same occurrence
cannot authorize a positive edge. Older denials cannot override newer affirmation;
arbitrary out-of-order graph history reconstruction is outside this path.

If entity resolution replaces an extractor-proposed reference, a Claim may bind
its host-grounded source surface to the independently resolved mention from the
same supporting or antecedent evidence. Binding requires a unique resolved
identity and matching entity type; unresolved or ambiguous mentions stay deferred.
The immutable extracted reference remains unchanged. This does not infer identity
from ID spelling or use a catalog name alone to authorize a withdrawal.
Extraction interprets the temporal scope of the proposition, not the number of
state transitions: a current relationship ending once is not a single-occasion
claim. Explicit present-time wording uses the typed observation anchor. The host
still rejects `one_off`, bounded past/future windows and unsupported time meaning;
it does not override model time fields using phrase matching.

### L3 — Reflection and Summaries

`L3` stores time-windowed or topic-compressed reflective memory.

Its purpose is to reduce cost for:

- Historical review
- Periodic summarization
- Pattern recognition
- Reflection-oriented prompt assembly

Typical outputs:

- Temporal summaries
- Topic summaries
- State-change summaries
- Trend-shift summaries
- Task reflections

`L3` should be more readable and searchable than raw `L1` event sequences, while always being traceable back to supporting evidence events.

`L3` vector index uses `summary` as the parent object and `chunk` as the retrieval unit.

The summary list applies text, type, and category filters before pagination.
Its total counts the same filtered, active population as the returned page.

#### Insight Generation Contract

Insight-style L3 records are produced from structured lower-layer outcomes, not from an open-ended LLM decision. The owning service first builds a typed candidate from L2 reconciliation, contradiction, trend, or task-outcome packets. A deterministic gate decides whether the candidate has user-facing value; only accepted candidates are persisted. `ReconciledTraitOutcome.fact_completeness` is required: reconciliation and correction replay attach the shared host-resolved fact description, and every insight consumer requires a complete description. Missing subject or object names cannot be replaced with trait codes or raw interest values.

The gate must be rule-based and inspect structured state such as:

- assertion lifecycle status (`tentative`, `corroborated`, `stable`, `contradicted`, `superseded`)
- normalized trait/value changes
- evidence event count and time span
- insight category policy, such as state change vs. trend shift

LLMs may rewrite accepted insight content for readability, but must not decide whether an insight exists, what confidence/status it has, or which evidence supports it. Template text must remain available as a fallback.

Each recurring insight carries a stable `insight_key`. State-change and trend-shift keys are scoped to the entity and reviewable trait group, not to every currently observed value or every exact low-level trait in the packet, so an accumulating preference signal updates one reviewable card instead of creating a new row every time another value or adjacent preference facet appears. Writes are upserts by that key: repeated reconciliation of the same state updates evidence metadata or returns the existing record instead of creating another row. User-review fields such as `review_state` and `insight_metadata` belong to the L3 record so the frontend can present insights as reviewable cards rather than raw debug logs.

Insight-style L3 records also register the exact L2 assertions or relationships
they depend on. A correction immediately marks only those dependent insights
stale and removes them from list, search, and embedding rebuild inputs. The
correction worker rebuilds an insight from the new current claim when possible,
or retires it when no valid replacement exists. Temporal summaries, episodes,
experiences, and unrelated insights are not rewritten merely because one L2
interpretation changed.

Initial insight publication, correction rebuild, and retirement all validate
the complete dependency set and the memory-clear generation in the same write
transaction. A late job may publish only if the stale record it scanned is still
the same record version. Replacing or retiring an insight detaches its old search
and vector entries before the new state becomes visible; embedding computation
may run outside the mutation lock, but its result is written only after the
parent content and version are checked again. Pre-governance insights whose
evidence cannot be verified stay quarantined rather than being treated as
current merely because they predate the dependency ledger.

Trend-shift insights are reserved for durable long-span signals. Sparse or volatile outcomes should remain L2 evidence and should not become L3 trend cards until they have enough evidence, enough elapsed time, and a non-volatile stability kind.

#### Temporal Summary Generation

Temporal L3 summaries are generated by the host memory runtime, not by individual plugins. The runtime scheduler currently registers core interval targets for `hour`, `day`, `week`, and `month`. Source-specific activity schedules are registered from merged plugin summary profiles when their requested windows are in the scheduler interval catalog, and they may request a narrower `source_filter`; they still write normal L3 summary records through the same store. The temporal summary store and LLM service also understand `quarter` and `year` summary categories for explicit callers or future schedules that provide appropriate windows.

L3 summary generation and L3 retention maintenance are separate scheduler targets. `memory_l3_summary` creates or updates summaries; `memory_l3_maintenance` ages out old summaries according to the configured memory history behavior.

L3 does not expose a generic summary-interval setting. Core generation cadence belongs to the scheduler period catalog; `maintenance_interval_seconds` controls retention cleanup only. Settings API requests reject unknown L3 fields instead of silently accepting ineffective options.

There is no separate digest layer or digest-specific scheduler. A digest-style view is just a temporal L3 summary with a time window, evidence links, and normal L3 retrieval behavior.

L3 summary LLM calls use the optional `memory_summarizer` runtime scenario. This scenario is intentionally not a required normal-settings choice: when it is absent, the scenario pool falls back to `core`, so users are not forced to understand or configure a separate summary model. Operators may still define `memory_summarizer` explicitly in configuration when summary generation should use a different model profile.

The readable recap serves future personal recall: select concrete events,
meaningful changes, explicit decisions and distinctive experiences, then write
only as much as those facts warrant. Day/week/month policies provide reading
budgets, not mandatory headings or minimum bullet counts. Weekly recaps group
observations by topic and use current events to establish any claimed sequence
or change across sessions. A short period may
need only one sentence. The writer must distinguish browsing, requests, plans
and completed actions, and must not infer life priorities, mood, productivity
or unresolved tasks from missing records or activity counts. Retrieval metadata
is optional and must not dictate a report outline. Multi-topic recaps use one
subject per short paragraph (usually one to three sentences), separated by blank
lines; brief independent items may use bullets. Initial generation and evidence
repair share this layout rule, so correcting a claim must not collapse the body
into one block. The story detail body preserves visible paragraph spacing instead
of inheriting the compact card renderer's zero margins. Short single-topic recaps
do not need artificial paragraph breaks.

Temporal LLM generation places the current window's evidence and citation IDs
first so drafting, review and repair can reuse the same prompt prefix. Drafting
and repair append previous and child summaries in a separate background section.
Historical transitive event and summary IDs stay in the host dependency ledger
for invalidation and forgetting.
The first call produces the user-facing draft. The second checks its factual
claims with previous/child summaries excluded, so old interpretations cannot
corroborate the draft. It selects an exact `essence_prose` excerpt and topic labels;
the compact review does not require timelines, entity lists or trend metadata.
Review calls have an 8,192-token output ceiling (prose calls use 4,096) to avoid
truncating factual issues behind optional report fields. Unsupported claims must
resolve to an exact draft span (omitted inline Markdown markers may be restored)
and reference
only supplied event IDs. When a review flags an overclaim, the repair prompt
asks for edits confined to the quoted passages. The runtime allows one repair
and one fresh review, for at most four calls. A still-flagged repair,
an unavailable second review, or a malformed claim review produces an internal
rule fallback rather than publishing the suspect draft. This model review is
a bounded quality check, not proof that every claim is true.

A valid review is required before a temporal draft can be published. Missing,
unparseable or unavailable review responses are not an implicit pass. After
a successful review, failed optional metadata extraction still preserves prose.
This separates editorial correctness from optional card/retrieval fields;
the former best-effort structure-only rule could publish unreviewed overclaims
when the provider returned invalid JSON. Rule-backed summaries remain an internal fallback and
retry/debug lower bound; they are not normal Summary-page content unless a
UI-specific quality gate explicitly allows them.

Thematic topic summaries and episodic/experience summaries also generate prose
before optional structure; their structure-only failures preserve accepted
prose. Temporal summaries additionally require the evidence review described
above. L3 insight renderers apply a display-quality gate: incomplete host fact
descriptions and text that still looks like a raw machine signal are skipped.
The renderer never fabricates a replacement from a trait family or enum value.

Generation starts from `L1` facts that are eligible for cognition and excludes runtime telemetry and disposable events. The store does not load every matching event into the prompt. Instead, [evidence_selector.py](../backend/src/magi/memory/l3/evidence_selector.py) performs source-aware compaction:

1. Query lightweight per-source counts for the requested time window.
2. Allocate a bounded raw-evidence quota across sources using a per-source floor plus square-root weighted remainder.
3. Fetch a larger per-source feature pool for plugin-local aggregation.
4. Select representative raw events using a mix of recency, importance, and time spread.
5. Attach coverage metadata to the evidence pack so the model knows what was selected and what was omitted.

The default policy is `source_aware_compaction_v1`:

- raw events selected for the LLM evidence pack: up to `120`
- feature events exposed to each source plugin: up to `240` per source
- quota strategy: `per_source_floor_plus_sqrt_weighted_remainder`
- representative strategy: `recent_plus_importance_plus_time_spread`

The temporal evidence pack records:

- `window_event_count` — total eligible L1 events in the window
- `source_event_count` — selected raw events in the prompt evidence pack
- `omitted_event_count` — eligible events not represented as raw prompt events
- `source_distribution` — per-source total, selected, feature-pool, omission, and importance stats
- `selection_policy` — policy version and quota parameters
- `previous_period_summaries` — compact same-category summaries ending before this window, used only for comparison
- `child_period_summaries` — compact lower-granularity summaries inside this window, such as week summaries inside a month

Each selected event also carries its source, authorship, source-object identity
and observed activity facets. Transcript sources retain cleaned user turns in
canonical L1 narration; a compact timeline preview is never a substitute for
that evidence. User requests and quoted material must not be promoted into
completed work or personal beliefs. A session timestamp does not date every
turn in a cumulative transcript, and repeated revisions are not independent
observations. Existing first-line-only records need explicit source replay;
changing the generator does not repair historical evidence or overwrite old
summaries automatically.

Raw event text has a per-event ceiling of 6,000 characters and a combined
60,000-character budget. When necessary, bounded head/tail excerpts preserve
both opening context and recent corrections, with an omission marker and a
`content_truncated` flag. These are input limits, not a claim of full coverage.
The deterministic hints include descriptive terms and source frequencies only;
first/last keyword differences and repeated constraint words are not emitted
as candidate focus shifts or personal constraints.

This metadata is part of the prompt contract. The temporal summarizer must treat selected raw events as representative evidence, not as an exhaustive list of everything that happened in the window.

Previous and child period summaries are fallible navigation context, not new evidence or a mandatory narrative skeleton. They can locate a relevant subject, but their claims must be checked against current source evidence. Repeated summary interpretations do not corroborate a claim. By default, `hour` and `day` summaries receive one previous same-period summary; `week` and `month` summaries receive up to three previous same-period summaries; `quarter` and `year` summaries receive up to two previous same-period summaries. Child context uses the next lower timeline scale: day summaries may include hour summaries, week summaries may include day summaries, month summaries may include week summaries, quarter summaries may include month summaries, and year summaries may include quarter summaries.

Temporal summary generation must honor the user's configured language preference even when running from scheduler contexts that do not carry an HTTP language header. The temporal summarizer passes the target language in both system and user prompts and rejects model outputs whose narrative fields clearly violate the target language. Retrieval topic labels may preserve original product or project names; an English proper name must not discard an otherwise valid Chinese card preview.

Temporal LLM calls use period-specific generation profiles by default:

- `hour` windows get up to `180` seconds per call, keep thinking disabled, and recall a specific activity or question.
- `day` windows get up to `300` seconds per call, enable thinking, and select a few concrete details that distinguish the day.
- `week` windows get up to `600` seconds per call, enable thinking, and connect supported developments in the same subject across the week.
- `month`, `quarter`, and `year` windows get up to `600` seconds per call, enable thinking, and select meaningful changes, decisions and experiences rather than concatenating shorter reports or imposing a growth narrative.

The legacy flat `temporal_llm_timeout_seconds` setting remains an explicit override for testing or operator tuning; the previous default value `3.0` is treated as "use the period profile" so it does not force production summaries through a three-second budget.

Rule fallback is a user-facing lower bound, not a debug dump. It should describe the dominant sources or themes first, then add compact source-specific signals such as focus domains or repeated sites when available. Raw event counts, internal event type names, and compression counters belong in summary metadata rather than in the summary body unless they materially change interpretation.

Temporal summaries preserve the specific names and details needed to recognize
an experience later, while omitting routine noise and repeated observations.
The optional temporal `essence_prose` must be an exact excerpt of accepted prose.
A model-written paraphrase is discarded without losing the reviewed body or
topics; the story projection then derives its preview from the body. This avoids
silently upgrading observation verbs in a second piece of prose. The store and
retrieval contract can still carry `change_and_pattern` from other summary
producers; the temporal review no longer asks the model to fill its categories.
L3 FTS and vector text include readable content and available structured anchors
without requiring all retrieval detail to appear in the visible recap.

#### Plugin Temporal Features

Plugins may provide compact source-local features for temporal summaries through `build_temporal_summary_features`. The host passes the plugin a bounded event pool and a `TemporalSummaryFeatureBudget` that reports total, available, selected, and omitted counts for that source.

Plugin outputs should be structured evidence, not final cross-source summaries. Good outputs include:

- top domains, apps, artists, calendars, repositories, tags, or places
- coverage counts and coverage ratio
- time buckets or source-native session counts
- representative event ids
- short source-local `summary_lines` grounded in the provided event pool

The host attaches returned features to `TemporalEvidencePack.plugin_summary_features` and still performs the final L3 generation centrally. This keeps source-specific aggregation close to the source while preserving one cross-source summary model, one L3 persistence contract, and one retrieval surface.

Important boundary: if a source's events are stored in L1 with `cognition_eligible=false`, they will not participate in generic L3 temporal generation unless the selection policy or the source's memory policy is explicitly changed. A plugin hook alone does not override event admission policy.

### L4 — Procedural Memory

`L4` distills "how to do things better next time" execution experience.

It answers:

- What approach usually works best here?
- Which workflows frequently fail?
- Which workflow should be prioritized next time?
- Which tools or strategies should be avoided?

`L4` does not recount historical facts; it distills future execution guidelines.

Authoritative tool execution truth lives in `runtime_trace.trace_tools`. Exact tool attempts, provider challenges, errors, latency, and success counts should be read from runtime trace when a surface needs auditable execution facts. The current L4 store also maintains denormalized procedural rollups such as `total_attempts`, `success_rate`, bounded `l4_execution_traces`, circuit-breaker state, strategy hints, and context affinity for skill learning and fast advisory reads. Treat those L4 fields as cached procedural overlays that must be reconcilable with runtime trace, not as the canonical source for execution-history inspection.

Every source-backed L4 update records an unbounded skill-to-event link in
addition to the bounded source list on the visible skill row. Because a learned
aggregate cannot safely subtract one contributor after the fact, forgetting any
linked source conservatively retires the affected skill and removes its L4
search, vector, and trace projections. The durable source tombstone prevents the
same event from recreating or updating procedural state. This does not rewrite
the separate authoritative runtime trace; retention and deletion of runtime
execution truth remain governed by the runtime-trace domain.

`L4` vector index uses `skill` as the parent object and `chunk` as the retrieval unit.

`L1` / `L2` / `L3` / `L4` vector write pipelines share a common embedding pipeline; each layer defines only its own text builder, chunk strategy, parent-table status writeback, and retrieval collapse logic.

Examples:

- Common workflow templates
- Circuit-breaker states for unstable tools
- Successful strategy templates for task categories
- Context-dependent execution preferences
- Explicit task-handling preferences stated by the user

---

## Event Contract and Routing

All data entering durable memory is normalized into the `MemoryEvent` defined in [backend/src/magi/memory/event_contracts.py](../backend/src/magi/memory/event_contracts.py).

A fully normalized durable `MemoryEvent` carries these required fields, either supplied by the producer or derived during normalization:

- `event_id`
- `correlation_id`
- `event_type`
- `source`
- `timestamp`
- `created_at`
- `content`
- `memory_domain`
- `ingest_target`
- `cognition_eligible`
- `tom_depth`
- `retention_class`
- `author_type`
- `content_type`
- `importance_score`
- `level`

Optional identity, payload, embedding, and observability fields include:

- `source_item_id`, `idempotency_key`, `media_path`, `metadata_json`
- `session_id`, `turn_id`, `user_id`, `task_id`
- `embedding_status`, `embedding_profile_id`
- `causation_id`, `trace_id`, `span_id`, `parent_span_id`

### memory_domain

Expresses what semantic category the event belongs to.

Canonical domains:

- `user_authored`
- `interaction`
- `external_activity`
- `runtime_telemetry`
- `system_control`

This is the foundational field for isolating user experience, external activity, and runtime noise.

### ingest_target

Expresses where the event should initially land.

Canonical targets:

- `runtime_only`
- `l1_only`

This separates runtime-only signals from durable memory facts. L0 attention is
derived after accepted conversation turns and is not an event-ingest target.

### cognition_eligible

A coarse-grained boolean switch controlling whether an event can enter higher-level cognition.

- `true` — Allowed to participate in cognition and summarization
- `false` — Can enter `L1` but defaults to not participating in cognition

Durable storage and higher-level reasoning are not the same thing.

### retention_class

Expresses lifecycle policy:

- `permanent`
- `compressible`
- `disposable`

Retention policy must be an explicit contract, not implicit post-processing.

---

## Event Identity Rules

`L1` explicitly distinguishes internal primary key, stable external reference, source-side identity, and business idempotency key. These are strong constraints.

1. **`id`** — SQLite internal primary key. Used only for internal joins, sorting, and local relationship efficiency.

2. **`event_id`** — Stable external event identifier. Used for timeline references, `L2`/`L3` evidence backlinks, API responses, and logging.

3. **`source_item_id`** — Source-side item identity. Represents the producer's own business item identifier.

4. **`idempotency_key`** — Business idempotency key. Answers "is this the same business event?", not "is this the same database row?".

### L1 Uniqueness Rule

When `idempotency_key` is present, `L1` deduplicates by:

```sql
CREATE UNIQUE INDEX idx_fact_events_business_idempotency
  ON fact_events(source, event_type, idempotency_key);
```

This means:

- `event_id` is not the business dedup key
- `source_item_id` does not default to the business dedup key
- Internal `id` must never be reused as `event_id`

### Concrete Example

A Chrome history burst might look like:

- `id = 128431`
- `event_id = "evt_01JQ..."`
- `source = "chrome_history"`
- `event_type = "SOURCE_EVENT"`
- `source_item_id = "181979-181982"`
- `idempotency_key = "default:181979-181982"`

The system uses:

- `event_id` as the cross-layer stable reference
- `id` for internal joins
- `source_item_id` to display or echo source-side identity
- `(source, event_type, idempotency_key)` for business idempotency

---

## L1 Fact Event Storage

The `L1` canonical store is at [backend/src/magi/memory/l1/event_store.py](../backend/src/magi/memory/l1/event_store.py).

The `fact_events` core schema:

```sql
CREATE TABLE fact_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    timestamp REAL NOT NULL,
    created_at REAL NOT NULL,
    event_type TEXT NOT NULL,
    source TEXT NOT NULL,
    source_item_id TEXT,
    idempotency_key TEXT,
    memory_domain INTEGER NOT NULL,
    cognition_eligible INTEGER NOT NULL DEFAULT 0,
    retention_class INTEGER NOT NULL DEFAULT 2,
    session_id TEXT,
    turn_id TEXT,
    session_seq INTEGER,
    user_id TEXT,
    content TEXT NOT NULL,
    author_type INTEGER NOT NULL,
    content_type INTEGER NOT NULL,
    importance_score REAL NOT NULL DEFAULT 0.5,
    media_path TEXT,
    metadata_json TEXT,
    deleted_at REAL,
    evidence_status INTEGER NOT NULL DEFAULT 1,
    evidence_class INTEGER NOT NULL DEFAULT 1,
    evidence_rule_version INTEGER NOT NULL DEFAULT 1,
    l1_retrieval_scope INTEGER NOT NULL DEFAULT 1
);

CREATE UNIQUE INDEX idx_fact_events_business_idempotency
    ON fact_events(source, event_type, idempotency_key);

CREATE TABLE l1_session_sequences (
    session_id TEXT PRIMARY KEY,
    next_seq INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL DEFAULT 0
);

CREATE TABLE l1_event_embedding_state (
    event_id TEXT PRIMARY KEY,
    embedding_status INTEGER NOT NULL DEFAULT 1,
    embedding_profile_id TEXT,
    embedding_chunk_count INTEGER NOT NULL DEFAULT 0,
    last_embedded_at REAL,
    updated_at REAL NOT NULL
);
```

Key notes:

- `event_id` is the external stable reference key
- `id` is the internal relationship key
- `session_seq` is the stable event order within a session; local context windows, evidence bundles, and same-session L2 batches should use it instead of depending on `turn_id` naming conventions or assuming provider timestamps are monotonic
- `metadata_json` carries structured event payloads
- `author_type`, `content_type`, evidence fields, retrieval scope, and embedding status are stored as compact integer codes and decoded to labels at runtime/API boundaries
- Canonical `l1_retrieval_scope` labels are `none`, `fact_authoritative`, `conversation_only`, `audit_only`, and `source_backlink_only`
- Evidence columns describe L1 retrieval authority for the event; L2 graph/assertion policy remains a runtime decision and is not duplicated into `fact_events`
- Unknown or failed evidence annotations default to `l1_retrieval_scope='none'`
- Versioned evidence annotations can be backfilled in place without rewriting raw event content
- Embedding observation fields live in `l1_event_embedding_state`; `fact_events` remains the durable event truth table
- Durable events support soft deletion via `deleted_at`
- Schema evolution is migration-backed for current local databases; very old pre-Alembic development databases may still need a rebuild

---

## How Data Enters the Memory System

Producers are diverse, but all converge on the same memory contract.

### Runtime ingestion ownership

`UnifiedMemoryStore.ingest_event()` is the single event-ingestion entry point.
Layer switches belong to the store configuration; `MemoryIntegrationConfig`
only selects message-bus subscriptions. Integration statistics report processing
counters and subscription count without duplicating layer configuration.
The worker always binds the message bus before starting memory subscriptions.
Pending full-clear recovery holds ingestion and projection workers until recovery
completes; there is no separate API-only memory lifecycle.

### Chat Projection

Chat truth is first written to `chat.db`. A subset is then projected as `L1` canonical facts. This projection is intentionally lossy: it retains what memory needs, not a full transcript copy.

### Sources and Plugins

Sources run in the awareness layer and produce `SourceOutput`. The `SourceIngestionGateway` projects these outputs into memory.

The contribution is identified by `source_id`, including in output provenance.
`source_type` is its semantic data category; `connection_id` identifies the
account or configured instance. Host ingestion binds accepted items to that
connection and contribution before memory persistence. The neutral event
envelope is `SourceEventEmitted`, published through `EventTypes.SOURCE_EVENT_EMITTED`, and
the default memory classification is `SOURCE_EVENT`.

For external activity sources, `SourceOutput` is not the final `L1` string. It is a source-truth envelope with:

- `activity`: structured source/action semantics owned by the plugin
- `narration`: factual body/title owned by the plugin

The host runtime then materializes that truth into durable memory projections:

- `content`: canonical persisted `L1` text
- `metadata_json.activity`: minimal stable retrieval facets (`source_code`, `action_code`, optional `object_code`, optional `qualifiers`)
- `metadata_json.projection`: host-owned projection metadata such as `renderer_version` and optional `embedding_head`

This keeps external activity memory consistent across plugins while avoiding per-plugin free-form `L1` sentence formats.

Gateway-side normalization rules:

- External source events are written as durable memory with a stable owner `user_id` taken from `SourceOutput.provenance`, then `domain_payload`, and finally `identity.defaults.CANONICAL_LOCAL_USER` as fallback.
- External source events remain session-independent by default: `session_id` and `turn_id` are not inherited from the current chat runtime.
- The host, not the plugin, decides the final `L1` sentence shape and embedding text shape for external activity events.

This is the primary path for:

- Browser history
- App usage
- Terminal / Git activity
- Other external activity plugins

### Runtime-Generated Events

Some runtime events may be normalized into memory when worth auditing or future learning. But runtime observations and durable memory are two systems. Default principle: high-frequency execution telemetry does not enter long-term memory.

#### Idempotent personality outcomes

Accepted post-turn personality updates carry stable outcome and persona identities.
Growth commits interaction counts, trust, statistics, milestones and an effect receipt
in one transaction; emotion commits its state, event and receipt in one transaction.
Each database can be safely retried after another destination succeeds, including
after restart. Observer relationship signals use an outcome-scoped effect identity.
Relationships are keyed by persona and user, and retained work targets its original
persona. Receipts contain identifiers only and are removed with learned state during
full clear. Durable admission and checkpoint delivery are owned by the chat post-turn
handoff, separately from these per-destination transaction guarantees.


---

## Retrieval and Prompt Integration

The memory layer handles recall, retrieval, ranking, and cross-layer evidence organization. The context layer handles prompt shaping and final injection strategy.

This is a deliberate boundary:

- Memory decides "what was found"
- Context decides "which results should actually enter the prompt"

Not all retrievable memories should be implicitly injected into ordinary conversation.

### Unified Retrieval Pipeline

The `HybridRetrievalService` orchestrates cross-layer retrieval with mode-aware behavior:

- Each `query_mode` defines a `QueryModePlan` with layer weight profiles
- Each fact-like mode defines which L1 evidence scopes are authoritative for that mode; BM25, vector, and keyword retrieval must apply those scopes before topK whenever scoped indexes are available
- Fact-authoritative L1 candidates are also checked against active correction evidence before fusion. Missing correction governance, lookup failure, and missing event identity fail closed. Historical event, episode, and experience modes retain the record with explicit historical semantics instead of silently presenting it as current.
- L1 searches and original-record reads consult the persisted correction ledger even when L2 cognition is disabled. After a restart, an unrelated original remains available and a corrected original can still be read as a labeled historical record.
- Answer-facing L2 candidates always cross the governed current/history/scope view before ranking. Vector and graph expansion may propose candidates, but neither may publish raw lifecycle rows. Edge-vector candidates sort by ascending distance; zero is a valid exact match and must rank ahead of positive distances.
- Mode-adaptive RRF adjusts per-layer weights based on the query mode
- Evidence assemblers shape raw retrieval results into per-mode evidence formats (fact cards, state cards, episode bundles, comparison frames, grouped lists)
- Reducers produce final answering material (span selection, latest version, narrative, anchor comparison, enumeration)
- Assertion findings preserve the complete fact across projection and prompt compaction: subject, predicate, scalar or polarity value, target, validity interval, context scope, and source references. A value such as `like` is not a complete preference without its object. Distinct targets or validity intervals must not collapse into one finding.
- `memory_query` does not inherit the current chat session unless the caller explicitly provides `session_id`
- Unconstrained `L2` lookups must not degrade into a global "recent relationships" / "recent assertions" scan
- LLM-facing memory tool payloads keep human-readable findings and actionable `memory_ref` read handles; internal scoring and unrelated opaque ids stay in debug/observability channels
- the answer-facing `recall` contract may additionally expose compact `entity_refs` and `asset_refs` for reply-turn continuity and source-owned follow-up resolution, but raw local paths remain outside prompt context
- plugins may optionally enrich these refs through a recall-artifact projection hook keyed by `source_type`; memory still owns the final query contract and chat still owns attachment import/display
- For fact-like recall modes, answer-facing projection treats chat-derived assistant freeform replies and chat-derived user question prompts as non-authoritative artifacts. This projection hygiene is a last-mile defense; the primary defense is authoritative evidence scoping before retrieval ranking. These artifacts may remain in `L1` for audit or conversation replay, but they must not become factual `recall.findings` unless the caller explicitly asks for chat-source evidence or uses a conversation-recall mode.
- Conversation recall (`episode_recall`, `experience_recall`, `event_stream`) preserves governed user questions/requests and assistant replies as historical records. Findings retain the speaker and evidence class, and summaries and tool context keep speaker attribution; identical text in separate conversation turns must not collapse into one statement. An assistant proposal can explain a later user acceptance, but is not itself a user decision or a new profile fact. Continuing a plan uses the latest explicit user changes and completed steps. This reuses L1 and `memory_query`; it does not add a separate cross-session state store or relax L2 write policy.
- Generic topK recall is representative evidence, not an exhaustive count surface. Queries that ask for counts, totals, or full enumeration need an explicit coverage contract. When a source-backed structured recall provider can answer exhaustively, it must set `coverage.can_claim_total=true`; otherwise downstream prompts and UI must treat returned findings as samples, avoid total-count claims, and keep qualitative summaries bounded to patterns directly supported by the returned findings instead of inferring broader habits, preferences, diversity, or frequency.
- Structured source-facet recall applies the same correction evidence blocklist before computing totals or claiming coverage. The answer path has no live L1 co-occurrence fallback that can synthesize ungoverned relationship claims.

Layer contributions:

Candidate over-fetch and reranker work limits are independent of the requested
answer limit. Projection uses the requested limit as the total finding budget;
mode layer quotas are weights, not hard ceilings. Empty layers release their
slots, and unused fusion token allocations can fund evidence in another layer.
Within L1, token-budget selection and answer projection keep reranked hits
ahead of candidates that only carry their original reciprocal-rank score.
Session coverage can still reserve space for an event from another session.
Archive and context supplements retain their own score-based positions.
The tool-message character budget remains the final delivery cap. Projection
trace records candidate/selected counts; the prompt reports delivery omissions.

- `L1` — Primary event fact recall
- `L2` — Structured evidence (graph edges, assertions, episodes, entity facets)
- `L3` — Compressed summary context
- `L4` — Execution experience and reusable strategies

### Governed record detail reads

Assertion and relationship list routes accept exact `assertion_id` and `triple_id`
filters for evidence and correction detail reads. The ID condition applies to both
items and totals alongside existing visibility, search, type and status filters.
`include_inactive` exposes retained history without bypassing forget governance.
Evidence references and `updated_at` remain the stored record's values for
subsequent version-checked operations.

### Complete knowledge browsing

Knowledge browsing applies query, entity type and fact-status filters in storage
before pagination and uses identical predicates for items and totals. Assertions,
relationships and entities load independent pages of 50 with explicit pending,
failure and retry states. Entity catalog entries have no assertion lifecycle status;
their pane applies query and type only. Historical inactive rows remain visible on
demand, while forget-governed records remain excluded. Relation names are hydrated
per page, and catalog aliases are read only for the selected entity page.

### Semantic assertion lookup

The existing intent decision selects an optional `assertion_query` from registered
canonical assertion predicates. An `any` value scope requests a known slot without
requiring the question to contain its unknown answer, including translated profile
questions; it does not prove that the chosen slot answers the question. Governed current
views, temporal scope, explicit correction and forgetting filter candidates before
slot matching. The intent call receives the public slot catalog, not stored fact
values. For both `any` and `constrained` slots, the configured model judges a compact shortlist
of governed trait values and targets against the original question, including
category inference such as music to jazz. Existing local relevance ranks candidates
across all pages before a 64-candidate cap; stable identities break ties without a
recent-record cutoff. At most two batches of 32 share the configured intent timeout,
capped at 10 seconds. Raw source evidence and identifiers are not sent in this step.
The host accepts only validated candidate indices and rechecks current governance
after the model returns. Unavailable models, errors or timeouts fall back only to
strict local answer-value matches against the original question, never unchecked
slot membership or a matching trait label. Unknown answers require successful
semantic confirmation, so a mistaken name slot cannot answer a residence query.
Omitted candidates, unavailable judgments and changed governance mark answer-facing
coverage as partial; an empty incomplete result cannot claim that no memory exists.

### Prompt Strategy

Memory tool delivery packs complete rendered evidence units into the remaining
serialized tool-message budget (including JSON escaping). It records delivered
and omitted counts, keeps attribution and coverage guidance, and never applies
generic string truncation to a rendered recall. Omitted evidence cannot justify
exhaustive claims. If governance metadata cannot fit, delivery explicitly reports
unavailable evidence instead of silently stripping those controls.

`memory_query` returns bounded ranked pages with `pagination.next_offset`.
Continue with `page_offset` and the same query/source restrictions. Pagination
requeries current authority over at most 100 candidates; it is not a durable
snapshot or proof of exhaustive memory coverage. The final formatter moves the
continuation back to the first omitted finding when the page exceeds its budget,
and includes bounded omitted read handles. Candidate retrieval, projection and
model delivery counts therefore describe distinct stages.

`read_event_id=memory_ref` reads the retained original using the current principal,
visible L1 scope and correction governance. It returns up to 6,000 original
characters plus governed neighbors; `read_offset=read.next_offset` continues a
long record. Historical reads label corrected evidence and do not claim current
truth. Source-owned original reads still use `source_scope.object_id/thread_id`.
Neither operation revives forgotten data or adds a persistent copy of it.

Selected L1 findings carry their governed session neighbors and chronological
navigation into the same evidence unit. Expanded rows must pass user, source,
domain, time, visibility and correction checks before projection. Historical
conversation modes label corrected records; fact modes exclude them. Raw debug
bundles are never prompt input, and source/account restrictions discard unproven
bundles. Projection follows the resolved retrieval mode when the caller uses auto.

Current implicit injection remains conservative:

- Only the bounded active subset of `L0` that passes confidence and salience
  thresholds is default implicit context
- Background attention may be included as labelled reference-only context when
  its summary or linked identity matches the current message; prompt selection
  does not reactivate its stored lifecycle state
- L0 may help shape an explicit long-term-memory query, but L0 is not searched
  through the L1-L4 retrieval index
- Higher-layer memories require explicit justification for injection
- Explicit historical recall and implicit prompt injection are separate decisions

This prevents stale, weakly-relevant, or noisy memories from being over-injected into ordinary conversation.

---

## Timeline Integration

The timeline module (`backend/src/magi/timeline/`) is a **read model** that consumes memory products. It does not own canonical truth.

Key integration points:

- **Episode-aware clustering**: At `day` and `week` scales, the timeline cluster builder prefers durable L2 episodes over transient re-clustering. Events not covered by any episode are clustered transiently to fill gaps. At `hour` and `month` scales, transient clustering is used exclusively.
- **State bands**: The state band builder derives `valence`, `stress_level`, and `engagement` from L3 summaries, L2 assertions, and ToM snapshots. Assertions with `superseded`, `archived`, `expired`, or `user_rejected` status are excluded.
- **State transitions**: The viewport builder extracts state transitions from superseded assertion chains, producing `{trait_name, old_value, new_value, changed_at}` records.
- **Episode context bundles**: When an anchor has an `episode_id`, the context bundle builder loads member events from `episode_events` instead of scanning by `representative_event_ids`. Bundles include `user_label` and `user_note`.
- **Viewport payload**: At `day`/`week` scales, the viewport includes `episodes`, `state_transitions`, `state_bands`, `clusters`, and `reflections`.
- **Activity previews**: L1 metadata may carry an `activity_snapshot` block for
  source title, summary, tags, entities, provenance, and asset references. This
  is a neutral memory snapshot; timeline owns the final read-model payload and
  should not require memory metadata to store a `timeline`-named structure.

---

## Retention, Compression, and Deletion

Retention policies are defined per event type and purpose, not as a global rule.

### General Rules

- User-authored durable memory defaults to stronger retention
- External activity is typically `compressible`
- Runtime telemetry is strictly limited or excluded by default
- Summaries and procedural memory must retain evidence backlink capability
- L1 retention uses `agent.memory.l1.retention_days`; L3 summary retention uses
  `agent.memory.l3.retention_days`. The legacy top-level
  `agent.memory.retention_days` is not the owner of scheduled L1/L3 cleanup.
- The settings UI exposes the layer-specific retention knobs that scheduled
  cleanup actually reads: L1 event retention, L3 summary retention, and L4
  inactive-skill retention.
- L1 cleanup may only delete compressible events that are already covered by L3
  summaries and are not still referenced by active L2 episodes, experiences,
  experience seeds, graph edges, assertions, or entity facets.
- L3 cleanup may age out ordinary hot-path summaries, but it must preserve
  reviewable/user-confirmed insights and episodic summaries attached to stable
  L2 episode or experience objects.

### Reading retained history

The chat memory tool can open an archived L1 hit using the same event reference
and chunk offsets as an active record. Archived candidates retain the event
owner, session, evidence scope, source identity and egress policy. Recall filters
these before selecting the archive page. The archive browsing response exposes
only its historical display fields.

For an undated L1 search, a recent hit that mentions only part of the question
can leave the original fact unanswered. When no eligible active hit covers all
the query's substantive terms, recall also looks for a retained original that
covers them. This supplementary lookup checks up to 1,024 L1 rows across the
eight most recent archive batch files. The budget uses archival order, so an old
event archived recently can still be found. The archive reader screens the text
in its SQLite worker. The normal L1 ranker scores authorized matches
alongside active results. An active hit with full term coverage avoids this
additional read. A date window or an explicit event reference still works
independently of this lexical fallback.

Before ranking an active or archived L3 summary for chat, retrieval verifies
every original named by its lineage. The lookup checks active events by ID
and uses indexed exact-ID reads for retained originals. Each event must pass
the principal, session, source, domain, evidence-scope and provider checks.
A missing or restricted source withholds the complete summary, including when
its other sources remain readable.

Memory Recall exposes retained L1 source text and L3 historical summaries through
`GET /api/memory/archives/search` with typed query parameters. The read method
does not publish a mutation notification or trigger a refresh of its own results.
This explicit read-only surface returns original
identifiers, source, time and evidence references with `archived=true`. It never
rehydrates active memory or injects archived text into current facts. Search streams
rows in bounded batches and returns paginated substring matches (limit up to 100,
offset up to 10,000). Current source/session/business tombstones, projection blocks,
claim forgetting, correction evidence, fail-closed rules and forgotten time ranges
filter every result. The memory-operation guard and epoch fence discard in-flight
results when clear or forget starts. Archive errors return partial status and
aggregated issues without filesystem paths; unavailable governance returns no
content and HTTP 503. UI distinguishes historical source text and historical
summaries from current conclusions.
Evidence views resolve missing active L1 sources with bounded exact `event_ids`
filters on the same endpoint. Exact matches retain all live governance checks,
return only L1 originals, and display as read-only historical records with their
source, occurrence time and archive time. A failed active read does not trigger
this fallback; incomplete archive reads remain explicitly retryable.

### Bounded retention progress

Scheduled L1 and L3 retention scan at most 10,000 candidates per pass. Each layer
persists an indexed keyset cursor ordered by event timestamp and ID or summary
period end and ID, retaining one fixed cutoff throughout a scan. Completed scans
wrap to revisit evidence after protection changes. Progress advances only after a
successful page, survives restarts, and resets on full-memory clear. Existing L3
coverage and live-evidence protections still gate deletion; L1 protection is
rechecked under the write lock immediately before deletion. These operational
cursors are excluded from portable snapshots so restored memories start a fresh scan.

### Destructive Full-Clear Boundary

A full user-memory clear is one runtime-wide boundary, not a collection of
independent table deletes.

- Before the desktop asks the backend to mutate data, the desktop host writes
  and syncs a content-free pending marker under `~/.magi/runtime/`. The marker
  contains only a format version and an opaque, unique, content-free
  transaction ID. The backend records that same ID as pending in
  `message_queue.db` before the first
  destructive step. If either process exits at any later point, the host
  forwards the same ID on the next launch and the backend adopts it before
  recovering any previously claimed command. A running backend is restarted
  before replay so it cannot bypass this startup fence. A backend pending row
  without its matching desktop owner marker fails startup instead of exposing
  a partially recovered product.
- Marker publication uses a transaction-named temporary file. If a crash
  leaves exactly one temporary marker with a valid content-free transaction
  name, the host can reconstruct its canonical marker even when the payload is
  empty or only partly written. Invalid names, multiple temporary markers, or
  a complete payload that conflicts with its filename fail closed.
- User-message dispatch holds a shared ingress boundary from attachment
  preparation through chat persistence, L1 projection, runtime-command enqueue,
  and the successful dispatch result.
- Full clear takes the matching exclusive ingress boundary before it takes the
  memory store's exclusive operation boundary. This lock order is mandatory.
- After active chat and embedding work is stopped, clear advances a durable
  clear generation shared by `USER_MESSAGE`, `SOURCE_SYNC`, and
  `SOURCE_STATE_FLUSH`. Every command of those types present at that boundary
  is deleted from the runtime queue in every state, including claimed,
  completed, and failed rows. Runtime-only configuration and channel refresh
  commands are preserved.
- Runtime-command processing holds a shared full-clear boundary from claim
  through handler completion and acknowledgement or requeue. Full clear takes
  the exclusive side first, stops new claims, and waits for in-flight message,
  manual source-sync, and source-state-flush handlers to exit. Source command
  enqueue uses the same boundary, so an enqueue racing clear is either deleted
  as pre-clear work or admitted afterward with the new generation. A stale
  manual backfill or state flush can therefore neither run nor recreate user
  data after clear.
- The generation travels with the command through the local message bus,
  `SourceHub`, router fact, and task-agent admission. It also remains attached to
  user-derived Explore orchestration state, worker updates, and the final
  dossier returned to Chat. A missing required generation or any mismatch is
  rejected once generation governance is active, which prevents a pre-clear
  message or descendant result already held by an in-memory queue from
  recreating chat or memory after clear completes.
- Separately, the in-process message bus snapshots the current process-local
  memory epoch onto every event when the publisher hands it to the bus. Both
  event-to-memory subscribers require that reserved snapshot and pass it into
  the guarded ingestion call. Clear advances the epoch before deleting memory, so any
  pre-clear bus backlog is rejected even when its handler runs after clear.
  The bus overwrites caller-provided values, does not persist this epoch, and
  starts from the new store's epoch after process restart.
- Chat transcripts, session summaries, session-bound runtime traces,
  orchestration payloads, channel conversation mappings, delivery receipts,
  channel notification cursors, queued proactive outreach and its delivery
  log, L0-L4 stores, manual-entry assets and location lookup caches, chat
  portrait caches, learned persona behavior/emotion/relationship state,
  pending personality-generation jobs and their generated reference material,
  plugin ingress payloads, and rebuildable memory projections are cleared
  within the same boundary. Personality generation admission stays closed until
  the clear finishes, and a cancelled pre-clear job cannot publish a late
  result. Notifications derived from memory conflicts and persisted user
  notifications are cleared with their source claims. Channel
  installation, account authentication, enablement, binding preferences, and
  persona definitions are configuration rather than remembered user content
  and are preserved.
- The request stops and removes all active `CHAT` and `EXPLORE` task-agent work
  under one admission boundary, and pauses proactive outreach and external ask
  delivery while it clears conversation-owned channel state. Only the core Chat
  instance is recreated after the boundary resumes. A late worker update cannot
  recreate Explore, and a late Explore completion cannot recreate Chat.
  Proactive external delivery and ask fanout also fail closed while the
  persistent chat clear marker exists. This keeps active replies and
  notifications from racing the cross-store cleanup.
- The same boundary seals the control transcript projector before clearing
  in-memory plan, todo, ask, and pending-permission state. Pending ask and
  permission waiters are rejected rather than resumed with stale answers.
  Control generations and identity checks invalidate operations that started
  before clear, while the existing control services reopen for new sessions
  after the boundary exits.
- Message, session, history, and full-memory deletion also open the matching
  background admission boundary before cancelling existing foreground and
  background work. The boundary rejects matching enqueue and retry until
  memory and chat-surface cleanup finishes, and waits through terminal
  background listeners before taking the final chat snapshot. Exact-message
  deletion applies that boundary to the complete logical replacement chain;
  unrelated sibling work remains admissible. A cancellation completion
  therefore cannot arrive after the transcript has already been removed and
  recreate a user-visible result.
- Full clear deletes terminal task rows, event history, and completion intents
  while global background admission remains sealed. Ordinary task dismissal
  and retention still govern this audit store outside a full clear, but a
  product-wide user-data clear leaves no task goal, result, or error behind.
- Chat clear first commits a persistent global-clear intent together with
  public transcript redaction, then removes traces and managed files, and only
  then deletes the remaining private attachment/code-delegation retry records
  and chat rows. Code-delegation cleanup removes Magi-owned logs, diffs,
  temporary worktrees, and branches but preserves changes already applied to a
  main workspace. The intent deliberately remains after `chat.db` is empty. It
  is removed only after channel conversation state and persisted orchestration
  payloads have also been cleared.
- Chat's internal recovery remains two-stage. Chat cleanup first finishes local
  transcript, trace, asset, and retry cleanup while retaining its conversation
  marker. The channel-owned step then clears channel and orchestration state
  before that marker is released.
- The desktop transaction adds a wider startup fence around that store-level
  recovery. While its marker is pending, startup constructs only the stores and
  clear owners needed to replay the complete operation. It does not restore
  claimed runtime commands, activate plugins or external channels, start the
  message bus, scheduler, sources, background work, recovery subscribers,
  tools, skills, MCP servers, or agent/LLM execution. The clear therefore works
  even when model configuration is absent, and no pre-clear work can run before
  replay completes.
- The assistant-memory outbox worker and user-turn delivery recovery also share
  an in-process clear lifecycle tied to the durable runtime-command generation.
  A pass captures both generations before its first claim or recovery read and
  checks them around every memory publication and settlement. Full clear closes
  this lifecycle before closing the runtime-command queue, drains or invalidates
  records already held in memory, and keeps new claims and reads blocked until
  L1 and chat deletion finish. Work admitted after the boundary captures the new
  generation and proceeds normally; a record read before it cannot be stamped
  with the new generation and recreate L1 afterward.
- One-shot history import preview, confirmation, recovery, reads, and background
  persistence acquire the global memory boundary before the import service's
  own shared boundary. Full clear takes those boundaries in the same order,
  then cancels and drains every import worker under the service's exclusive
  boundary before deleting preview jobs and normalized records. A preview or
  recovery pass admitted before clear therefore finishes before deletion, and
  work waiting between background batches is canceled instead of recreating an
  import row after the shared database is empty.
- An individually deleted chat session leaves a
  `chat_cleared_session_scopes` tombstone. Session identity is compared
  case-insensitively, `chat_sessions` enforces the same case-insensitive
  uniqueness, and database triggers reject both a direct session recreation
  and late child-row writes. During a full clear, those per-session and
  per-message identifiers remain only until all old writers have drained and
  the global barrier is ready to close. Finalization then removes them and
  securely compacts the chat database and WAL; the generation barrier replaces
  an unbounded permanent list of historical user identifiers.
- The product reports success only after every backend store and plugin hook is
  clean, writers can safely resume, browser-owned retry/session state is gone,
  backend and desktop diagnostic logs are erased, and the desktop marker is
  durably removed. Any failure keeps the transaction pending, stops the normal
  runtime, blocks product interaction, and makes retry replay the same
  idempotent clear. Backend success returns its pending row to an empty `idle`
  state and securely removes the transaction ID instead of retaining a
  completion journal. Startup recovery restarts the normal runtime exactly
  once after the whole transaction finishes.
- External channel admission uses one of two mutually exclusive proofs. A
  timestamped channel supplies the provider-issued event time; local receipt or
  polling time is never accepted as that proof. A polling channel without a
  trustworthy provider time supplies a durable cursor proof for the current
  user-message clear generation. After the generation advances and before chat
  deletion begins, the host asks every running external channel to pause local
  ingress, clear buffered inbound state and message maps, and durably record the
  generation. This hook is local-only and must not depend on provider
  availability; local persistence failure aborts the active clear. A
  provider-time channel may resume after the host boundary closes. A cursor
  channel stays paused while it advances the provider cursor asynchronously and
  may resume only after it durably marks that generation applied. Startup
  repeats missed local preparation per channel; one broken channel remains
  disabled without blocking the desktop or other channels. Session mapping,
  control, attachment, and dispatch calls revalidate the same generation, so a
  pre-clear event cannot recreate local conversation state later.
- Plugin ingress processing holds a shared boundary from queue claim through
  handler completion. Full clear takes the matching exclusive boundary,
  deletes every pending, claimed, completed, and failed payload, and records a
  durable clear-time cutoff. Producers that append directly to the runtime
  trace database cannot revive older payloads after restart: claim discards
  any event whose source occurrence is at or before that cutoff. An unfinished
  global conversation clear also suppresses handler dispatch until recovery
  completes.
- Runtime trace and LLM usage projections use the memory operation epoch stamped
  when an event is published. Full clear seals both subscribers, drains work
  already writing, and rejects both events admitted during the clear and older
  events still queued on the in-process bus. A late completion is also rejected
  when its span began before or during the clear, even if it is published only
  after the boundary reopens. LLM usage clear removes raw calls, error text,
  session and turn links, prompt-cache observations, and retained rollups.
  Scheduled usage retention joins the same write boundary and cannot recreate a
  rollup from rows that are being cleared.
- Scheduler admission is sealed before global background-task admission. Full
  clear cancels and drains active user-created schedule handlers, deletes every
  `user_agent_task` definition and runtime job, and rejects stale handler
  enqueue or settlement by execution generation. All scheduler execution
  history and target error/statistics fields are erased because they may hold
  user-derived result text. System maintenance and source schedules remain,
  together with source cursors, watermarks, bindings, and configuration;
  pending source-sync jobs are discarded so no pre-clear queue payload remains.
- Full clear targets current content owners and their registered clear hooks.
  Retired pre-release storage layouts have no migration or cleanup path in the
  runtime; files left by those versions require explicit offline removal.
- Archive cleanup applies the same rule to the configured archive directory.
  A linked archive directory is unlinked and replaced with a real managed
  directory; it is never traversed. Date-named archive entries are removed as
  directory entries without opening link targets, hard-link targets, FIFOs, or
  other special files.

### What Compression Means

Compression does not mean "delete freely".

Compression means:

- Preserving the important shape of history
- Allowing low-value raw details to be reduced
- Still retaining enough references to explain why a summary or procedure exists

Compression must not sacrifice the only important durable representation.

---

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

- [backend/src/magi/memory/integration.py](../backend/src/magi/memory/integration.py) — Runtime-facing memory integration boundary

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

## Memory Correctness and Consumption Contracts

Polarity is logical negation of the predicate, not sentiment: `DISLIKES` with
positive polarity means an explicit dislike; negative `LIKES` never becomes
`DISLIKES`, and negative `DISLIKES` never becomes `LIKES`. The host supports a
bounded preference exclusion: an active direct self-report negating `LIKES` or
`DISLIKES`, with a host-resolved entity or canonical text target, asserted mode,
trusted occurrence time, and a current global exclusion route, can end the same earlier current
preference. It sets the old Assertion and graph validity boundary and retains
history, Claim evidence, and per-target receipts; it creates no opposite fact.
An empty time expression or a validated `at_observation` judgment may use the
trusted source event time. A recent cue alone cannot turn an unresolved time
expression into a current withdrawal. One-off, conditional, third-party,
unresolved-time, and other negative
predicates remain deferred with `negative_claim_requires_scoped_exclusion`.

A positive and negative preference from the same source occurrence cannot silently
produce a current positive portrait. Unless their fact-validity intervals prove
that they describe separate periods, the positive route remains deferred with its
Claim and evidence intact. A positive preference with explicit but unresolved
time likewise remains deferred rather than becoming an unbounded current fact.

Materialization preserves Claim fact-validity bounds. Promotion and source-deletion
recomputation group by routed slot, value, and validity interval, so historical and
current support do not inflate one another. Bounded Assertions retain their
intervals as historical versions and may answer only within those intervals.
Repeatedly expressing the same value after a withdrawal creates a new period;
accumulated evidence age does not fill the withdrawn interval.
Claim-backed observation versions are reduced from trusted source occurrence
times, rather than arrival order. A single timeline reducer is reused by positive
projection, preference withdrawal, source forgetting, and route replay. Adjacent
observations of the same value share a period; contradictory values and
withdrawals divide periods. Each period owns its supporting evidence and valid
projection receipts. A later-arriving old observation cannot replace a newer
current fact or borrow the opposing value's evidence. Explicit calendar intervals
and user correction authority retain their separate ownership.

The content-free `l2_preference_exclusion_effects` table records only the prior
state and the version of the effect it owns. Projection and route replay
recompute effects using current entity resolution and route authority. Deleting
negative evidence can restore an earlier fact only while independent positive
support remains and current correction policy permits it. Later confirmations,
manual corrections, newer current facts, expired validity, and forget barriers
must not be reversed. Restoration is capped by every surviving successor version,
including historical successors. During route upgrades, unevaluated routes remain
unknown instead of releasing an existing withdrawal. Versioned receipts and
transactional evidence refresh preserve ownership of those effects.
Reconciliation cannot revive a closed Assertion, and
portrait fallback cannot reintroduce its old positive Claim or render a negative
Claim as a positive self-report. Initial projection and route replay persist the
same projection-target contract.

Assertion `natural_summary` is a host-rendered view of predicate, target, and
time qualifiers. There is no optional model wording to validate; substring overlap is not
semantic validation. Materialization renders at the write boundary, so portraits, prompts, full-text and vector indexes
cannot receive a generated summary that reverses or extends the Claim.

Temporal summaries persist the union of all generation dependencies in
`source_event_ids` and the evidence-link table: selected samples, events supplied
to a successful plugin feature builder, and the complete event lineage of prior
and child summaries. `insight_metadata.cited_event_ids` retains the smaller
citation sample; `dependency_summary_ids` records transitive summary inputs.
These host-owned fields cannot be overwritten by model output. Forgetting or
blocking any dependency invalidates the complete derived summary.

A rejected L3 summary remains review history but is excluded from retrieval,
prompt material, and future summary context. Summaries derived from a rejected
summary are excluded as well. Replaying the same category, insight, and complete
source set returns the prior rejected record rather than creating a new pending
item. New evidence can produce a new review candidate. Rejection does not delete
or suppress the underlying L1 facts.

Preference scope is checked against the supporting statement at normalization
and grounded-Claim admission. An evaluation of one meal or visit stays event-only;
a direct general preference can be durable without an "always" keyword; an
explicit recent preference retains a bounded lifetime. A transient desire is not
promoted into a durable preference even if extraction labels it `LIKES`.

A mixed user message may admit its asserted clauses even when it ends in a
question. Claim grounding requires the quoted evidence to occur inside an
asserted clause, with question marks, hypothetical context, and quoted speech
preserved as boundaries. The graph preference guard inspects that grounded quote
instead of rejecting the entire source message because another clause asks a
question. The full original message remains unchanged in L1.

Frequency admission evaluates every eligible event once, inside the counter's
serialized transaction. Only admitted events enter the LLM window; a promoted
key never admits unrelated keys or forced structured-only events in its batch.
The durable batch descriptor and leases still cover the original batch. Direct
structured graph and facet writes retain each event's own evidence IDs.

L4 records each execution event once, independently of its owning turn. Its
complete source-event link is the durable replay guard even after trace pruning.
Statistics, breaker transitions, evidence links, and the execution trace commit
atomically; a trace write failure rolls the learning update back. Separate tool
executions in one turn remain distinct observations. Duration averages cover all
recorded attempts; P95 uses the nearest rank of the most recent retained trace
window (up to 50 executions per skill). The percentile is recomputed in the
same transaction after trace pruning, so an old outlier cannot remain the P95
forever. Both statistics use milliseconds and include successful and failed
executions.

L4 inactivity retirement keeps the skill identity available for a later,
independent execution: recording can find the inactive row and revive it without
violating name/category uniqueness. Replaying an already linked old event leaves
it inactive. This lookup still enforces source tombstones and projection blocks;
user-forgotten evidence cannot revive a retired skill.

L4 strategy publication atomically updates the strategy revision and full-text
index, then schedules vector refresh. Vector publication checks the captured
revision and content; pending vectors are excluded from semantic retrieval.
Strategy extraction consumes only the sampled, unprocessed trace IDs under an
expected revision. Executions arriving during extraction remain pending, and a
slower extraction cannot overwrite a newer strategy. The first execution counts
as pending; trace pruning reconciles the retained pending backlog.

Pending review loading is independent per section. A failed request displays a
section-specific retry and cannot masquerade as an empty inbox or discard other
loaded sections. Failed single-item and edit actions preserve the item, current
selection, and unsaved edit, with a visible error. Batch actions retain failed
selections and report partial success.

### Pending review pagination

The pending inbox uses server-side review-state and conflict-kind filters before pagination. Every lane returns a complete visible total; page length is never presented as a total. The client loads 25 records per page, retains loaded pages on failure, and reloads the loaded window after successful review so remaining records fill the gap. Batch selection covers loaded plans only. Summary deduplication, expiration and readability checks run on the complete active projection before slicing. This favors correct visibility and totals; a persisted feed index can replace this read model if measured collection size/latency requires it, without changing the API contract.

### Entity identity and ambiguous names

An explicit resolved entity ID is not replaced merely because a catalog row shares its name. Source-owned `structured_entity_hints` may supply `source_entity_key`; the host namespaces it by source and entity type and preserves it across renamed labels and repeated events. Raw event item IDs are not treated as entity IDs. People, places, works, hardware and projects without an identity key receive replay-stable mention-scoped IDs. Concept types (topics, concepts, software/technology, food, language and skills) retain normalized concept lookup. Cross-event memoization and automatic alias matching are limited to those concept types. Versioned resolved context references remain the path for intentional reuse of concrete identities.

Name and alias indexes omit ambiguous labels instead of selecting the first row. Maintenance never chooses among ambiguous ghost targets by popularity, and does not merge mention/source-scoped identities by name. This intentionally prefers separate or unresolved concrete entities over false identity merges; new source integrations should provide stable object keys. No existing catalog data is rewritten by this change.

An affirmative chat introduction can establish a person’s name and nickname in
one source event. Both mentions retain that event ID. A later introduction of a
different person can establish the same nickname on a second identity. Claims
from each introduction resolve their person references against that event.
A later bare nickname shared by those people remains unresolved until evidence
identifies its owner. The message alone cannot add a relationship to either person.

Ordinary chat can look up an explicitly mentioned name in the person catalog.
Each candidate needs a readable introduction from the current user containing
both names in their own prose. The prompt receives the name and a short excerpt.
Source deletion, active corrections and model privacy rules apply before the
excerpt enters the prompt. A unique match lets a new conversation identify the
person by name. Shared nicknames prompt a clarification using distinctions the
user supplied, such as coworker and neighbor. If the user has already specified a role or name,
the conversation can continue with that person.

### Profile-worthiness of observed objects

Graph-to-profile derivation reads active L1 source semantics in batches before counting evidence. Navigation/search/feed pages, UI/menu labels, task instructions and explicit `profile_eligible=false` records do not support a profile assertion. A structured entity's semantic role (`topic`, `creator`, `work`, `product`, `organization`, `person`) can identify a meaningful object within a surrounding feed; an explicit non-profile role still wins. Thus “动态(2)” is excluded while “动态规划” and a named work with that title remain valid candidates. Raw facts and behavioral graph edges remain available independently of profile admission.

### Independent evidence and confidence

Phase 1 confidence describes the extractor's confidence in that individual
interpretation. It is never capped according to the number of unrelated events
in its batch. Contextual grounding retains its separate confidence ceiling;
evidence support, source authority, and retention remain host-owned decisions
over the active Claim/evidence ledger. Materialized self-report provenance comes
from that ledger's evidence class rather than the processing event's ToM depth.

Behavior occurrence counts and independent support counts have separate meanings. Repeated event delivery remains idempotent; separate visits/plays remain separate observations and retain every L1 link for review and forgetting. Profile promotion and assertion confidence use source evidence groups instead: canonical resource URLs (tracking parameters removed), source content/track keys, or normalized content fingerprints. Reimports of the same authored content share a group across import batches. Distinct live chat messages retain message identity.

The unified store injects an active L1 evidence reader into assertion write and reconciliation. Claim evidence locators persist the host-owned `independent_evidence_key`, and routed Claim statistics count those groups. Graph-derived confidence uses the shared support curve capped by the observed edge confidence; it no longer multiplies edge confidence by repetition. These scores are ranking/governance heuristics, not calibrated probabilities of personal preference. Standalone L2 callers without an L1 resolver own the uniqueness of their supplied evidence IDs. No stored events or assertions are repaired in bulk.

### Readable profile expressions and provenance

Behavior-derived assertions use controlled localized wording (“activity suggests …”) instead of predicate identifiers or claims of an explicit preference. Portrait items carry an evidence-basis enum (`user_confirmed`, `direct_report`, `inferred`, `unknown`), source-event references, source-record count and an optional structured behavior expression. The frontend renders that expression in the active locale, labels provenance alongside the item, and does not equate a stable validation rank with user confirmation. Source-record counts describe traceable records, not independent corroboration or accuracy percentages.

### Experience processing status and bounded requests

History-import completion requests one coalesced L2 consolidation run after a
30-second settling window. Manual requests use the same durable request schedule
and target lock as periodic consolidation. Requests preserve the configured
per-run model budget and existing promotion gates; they do not declare an import
understood or repair historical records.

`GET /memory/l2/consolidation` exposes waiting, queued, running, disabled,
unavailable, insufficient-evidence, ready, and failed states. The response uses
persisted scheduler results plus the current projection backlog. Partial failures
retain generated output and diagnostic counts. A returned unsuccessful scheduler
result records a failed execution and preserves its statistics and error detail;
it does not advance the last-success timestamp, accepted cursor, or watermark.
Model-budget exhaustion defers unprocessed
seeds without rejecting them. The experiences page can request another bounded
check, retry a failed status read, and refresh results after a run completes.

### Memory quality diagnostics

`GET /memory/quality?user_id=...` separates three populations:

- `runtime`: attempts since the pipeline's `started_at`, including evaluated,
  write-eligible and model-admitted events; grounded/rejected candidate Claims;
  materialization decisions; degraded stages; extraction failures and elapsed
  extraction time. Retries can increase these counters. They reset on restart and
  must not be interpreted as unique records or a model accuracy score.
- `stored`: active source-record count and durable projection backlog across the
  store. This is the received-data inventory, including data not eligible for L2.
- `user`: active grounded Claims and the latest non-invalidated route per Claim,
  grouped by disposition and reason. Replay history is excluded. Current portrait
  builders supply visible item/assertion and review-item counts for that user.

Consolidation counts and model-selection diagnostics remain in the persistent
scheduler result exposed by `/memory/l2/consolidation`. L3/L4 inventories remain
in the existing statistics response. Confidence remains a support heuristic,
not an empirically calibrated probability.

The overview's headline now counts original L1 records. Extracted statements,
including pending statements, and summaries remain separate. The API calls the
cross-layer storage inventory `stored_records`; it is not a count of unique
memories, understanding, or personal facts. Today deltas use the same units.

### Processing failures in the overview

The overview shows processing status beneath the memory inventory, in a compact
row. Healthy idle queues render nothing; normal pending work stays neutral. Failure
rows disclose their impact and cause on demand, keeping extraction and conversation
processing separate. Retrying reports accepted work and remaining failures, never
claims completion, and preserves the existing bounded queue recovery behavior.

`GET /memory/l2/failures` reads persisted terminal projection failures without
loading source records. It aggregates by source and recognized cause, reports a
complete total and at most 12 groups, and accounts for omitted groups separately.
Each group carries its latest diagnostic and failure time; the public response
redacts credentials and caps diagnostic text. Only pipeline-owned diagnostic formats
receive a specific cause; unrecognized failures remain unknown with inspectable
technical detail. Forgotten or blocked records are excluded from both failure counts
and diagnostic groups. Opening or refreshing diagnostics never replays work.
Model configuration failures link to model settings. Detail reads have independent
loading/retry state and discard responses after the disclosure is closed.

The persistent **Processing records** entry opens a paginated list with **Needs
attention** and **Ignored** views. Source/cause filters precede pagination and
counts. List previews are bounded; reading a complete original requires an
explicit event ID and uses L1's user-visible read boundary. Removed or hidden
originals remain unavailable. Content rejection describes the failed request,
not a finding that every member of an extraction batch violated a rule. The
service does not identify a specific offending sentence; the UI must not invent
one or highlight a guessed passage.

Missing-source failures are excluded from manual retry selection before applying
its limit. Content-filter and content-inspection failures offer **Retry
individually**, and page/global recovery also isolates each such record. Users can
ignore a suspect record and retry the remaining failed records without submitting
the ignored record again. Other failures retain bounded recovery, including
configuration failures after repair. User ignore changes a
terminal projection job from `failed` to `ignored`, preserving its original,
last diagnostic and attempt history. It neither deletes data nor claims successful
extraction. Ignored jobs do not contribute to failure counts or automatic work,
and duplicate ingestion/replay cannot silently reactivate them. Undo returns the
job to `failed` without queuing it; the **Needs attention** view then offers retry.
Both actions require the exact reviewed
`updated_at` value and refuse active, stale or governed records. Batch actions
cover only the displayed page. No schema migration is needed: the queue's existing
unconstrained status column owns this additional terminal state.

### Chinese journey regression and live evaluation

`backend/tests/memory/journeys/test_chinese_memory_journey.py` runs a fresh-store
journey from raw `UserMessage` ingestion through L1, the durable L2 workers,
grounded Claims, the public correction and portrait routes, the production
`UserProfileService`/prompt assembler, and `MemoryQueryTool` with its host query
port. It imports an authored Markdown document through `HistoryImportService`,
rejects a proposed L3 summary, forgets source events, closes/reopens the stores,
and redelivers the original events. Checks cover Chinese names, mixed questions,
negation, one-meal evaluations, durable/recent preferences, hypothetical text,
correction visibility, summary rejection, and forbidden-source replay.

The durable preference horizon is taken from its own explicitly timed clause.
For example, “我一直很喜欢 DIIV，最近又把《Oshin》听了几遍” preserves the durable
preference; the nearby listening episode does not shorten its lifetime.

Default execution uses a scripted provider transport with deliberately unsafe
candidate Claims. Storage, governance, public routing, retrieval, and prompt
consumption are real. Its generated replies assert transport/context wiring;
passing this suite is **not** a model-quality percentage or a complete desktop
`ChatTaskAgent`/delivery evaluation. The existing runtime tests cover those
runtime wiring boundaries separately. Retrieval `found` means candidate evidence
exists; it does not establish that an arbitrary requested claim is true.

Run from `backend` with the project environment and an isolated test HOME:

```sh
PYTHONPATH=src:../sdk/src python -m pytest tests/memory/journeys \
  tests/memory/history_imports/test_history_import_l2_quality.py -q
```

For a live extraction/answer run, explicitly supply `MAGI_EVAL_API_KEY`,
`MAGI_EVAL_MODEL`, and optionally `MAGI_EVAL_BASE_URL` in the environment, then:

```sh
MAGI_LIVE_MEMORY_EVAL=1 PYTHONPATH=src:../sdk/src python -m pytest \
  tests/memory/journeys/test_chinese_memory_journey.py \
  -k live -q --junitxml=/tmp/magi-live-memory-journey.xml
```

The scripted fixture allows 20 seconds per projection stage. A live provider can
make several sequential requests per batch, so the opt-in test allows 120 seconds
per provider request and 10 minutes for each projection stage. Both variants
report terminal projection failures as soon as the queue exposes them.

The live variant uses default retrieval intent, expansion, and grounding settings
with the configured provider; it does not force `episode_recall` or a session
restriction, and it does not require an exact model confidence value. The scripted
variant remains a wiring regression with controlled retrieval. Both variants
still use accelerated ingestion and disabled vectors, and neither runs the full
`ChatTaskAgent` desktop journey.

Without explicit provider configuration the live case is skipped, not counted
as passed. The fixture is synthetic; tests never consume the user's actual
conversation database. Live results should be reported with model, test revision,
case failures, and the boundary above. This small regression baseline is not a
replacement for a representative model-quality benchmark.


### L2 Semantic Extraction Boundary (2026-09-07)

Phase 1 remains the semantic interpreter. Each model candidate supplies a closed
`assertion_mode` (`asserted`, `quoted`, `hypothetical`, `conditional`, `question`,
`request`, or `uncertain`), fact kind, linguistic time cue, polarity, evidence
quote, and bounded context references. Only `asserted` propositions proceed to
the grounded Claim ledger. Missing modes, invalid typed cues, unsupported
conditions, and uncertain propositions remain source text in L1 with rejection
diagnostics; they are not silently generalized. Negative asserted Claims follow
the bounded preference-exclusion contract above; negative Claims outside that
contract remain deferred by the scoped-exclusion policy.

Literal Claims retain the extracted value and the complete source surface separately.
A shared deterministic typed-scalar normalizer compares dates and integers across
spelling formats and produces canonical projection values. It never fills a missing
year, truncates a larger number, or substitutes an unsupported scalar.

The host checks types, source ownership, exact source occurrences, structural
Markdown exclusions, current-window support, immediate antecedent identities,
entity/catalog identity, source permissions, target routes, lifecycle, correction,
and forgetting. It does not rescan natural-language clauses to turn a preference
into an episode, reinterpret a valid time cue, or reject an extracted preference
because nearby words look interrogative. Inline natural-language quotation,
hypothesis, conditional meaning, and confirmation semantics belong to extraction.
The Markdown parser enforces explicit document structure (code, blockquotes,
frontmatter, and transcript protocol roles). Ordinary labels, name-like strings,
inline quotation marks, and reporting verbs do not establish authorship; prose
attribution belongs to the same semantic extraction contract.

Before persistence, every remaining self candidate (`user:self` or the host's
canonical self entity reference) receives a separate
semantic ownership/entailment review through the configured core model,
with reasoning allowed rather than forcing the extraction pass's fast mode.
The reviewer sees complete current messages with their source roles, the proposed
Claim (including polarity), and only its cited bounded antecedents. It can accept
or reject each candidate; it cannot create, rewrite, or promote a Claim. Only a
`supported` verdict survives. Missing, duplicate, unknown, or invalid review
entries fail the response contract; after the normal format retry, a failed review
fails the extraction job rather than permitting unreviewed writes. Empty and
third-party-only candidate sets require no additional call. Non-empty self-claim
batches therefore normally add one core-model request. Extraction still uses the
auxiliary model; the stronger review path is reserved for candidates that could
describe the user. Source permissions and
the existing assertion lifecycle still apply after review.

This review specifically separates the real user from first-person translation,
rewriting, roleplay, quoted speech, and assistant guesses. Disputing an attribution
asserts neither the attributed fact nor its opposite. An explicit requested form
of address remains a self-report; a partial confirmation authorizes only the
confirmed clause. The extraction prompt also displays the host-selected authored
prose spans when structural quotes/code are present. Excluded structural content
is omitted from the extraction prompt; the frozen full text remains intact for
semantic review, grounding and evidence offsets. Separate spans are not joined
into synthetic sentences.

This boundary does not make model output infallible. Exact substring support and
typed modes establish traceability and an explicit contract; they do not prove
entailment or correct speaker interpretation. Semantic quality is measured with
real-provider cases for mixed questions, unconventional preference wording,
requests expressing preferences, quoted/hypothetical statements, negation, and
one-off experiences. Scripted transports verify contract handling, persistence,
correction, forgetting, and retrieval, not model semantic accuracy.

Extractor contract 13 identifies the reviewed self-report extraction path.
Existing immutable Claims and user-governed corrections are not rewritten by an
upgrade. Re-extraction must use the durable source-event projection workflow and
its active source/deletion/lease barriers; route-only replay cannot repair a
previously mistranslated Claim body. No automatic bulk repair of live memory is
performed by this change.

The opt-in authorship suite uses the auxiliary extraction model and core review
model from an explicitly selected runtime LLM configuration. It covers four conversation source profiles, both
positive recall and false attribution, recorded live-model errors, and isolated
Claim/assertion/portrait persistence. It reads credentials from that file but
never reads conversation history or writes the user's runtime memory. Run from
the repository root:

```sh
MAGI_LIVE_LLM_CONFIG=/absolute/path/to/llm.yaml \
MAGI_LIVE_REPORT_DIR=/tmp/magi-authorship-results \
PYTHONPATH=backend/src:sdk/src python -m pytest \
  backend/tests/memory/l2/test_live_self_report_authorship.py -q -n 4
```

Without the explicit configuration the live suite is skipped. Reports contain
only synthetic inputs/results, model identity and token usage, never credentials.
These are bounded regression cases, not a population-level accuracy guarantee;
the second semantic judgment can also make mistakes. Ordinary offline tests replay
provider outputs to verify rejection, failure handling and persistence boundaries.


### Ordered entity extraction contract (2026-09-08)

`l2/entity_types.py` owns the ordered type definitions, boundaries, examples,
aliases, labels, and structured-source applicability. Phase 1 renders its type
instructions from this registry. Brand identities and named service offerings
are distinct from organizations, software and products; `service` no longer
normalizes to `software`. Five source-state categories remain registered but
are only reused from source-owned identities during free-form extraction.

Names and type compatibility are candidate signals, never identity proof.
Ambiguous existing referents must not be arbitrarily assigned or silently
reclassified. Extractor contract 8 combines the revised entity instructions with
the source-name extraction contract.

The system prefix contains stable instructions only. JSON format-retry feedback
is appended to the dynamic request, leaving the cacheable system unchanged.
Request-local E/C labels identify evidence and antecedents; the host restores
durable event IDs only in reference fields before grounding. Source text is
never transformed by reference encoding. Cross-session context does not expose
its session UUID. Captured temporal anchors remain available for temporal
interpretation; removing them requires historical/timezone semantic validation.


### Catalog identity resolution (2026-09-08)

All persisted entity references are opaque. Ingestion and graph/assertion writes
never rewrite an ID prefix to match a proposed category. Workers, snapshots,
and episode hints read current categories from the catalog. An explicit model
reference must exist; it cannot mint a catalog ID. Existing catalog identity
and classification are preserved during ordinary extraction.

Phase 1 recalls relevant catalog candidates with aliases and bounded original
source context. A batch sends identical event text once and groups the mentions
that use it. Each mention keeps its own key, candidates and candidate evidence.
Supplemental resolution permits cross-type candidates and
applies validated matches to concrete entities as well as concepts. A returned
ID must belong to the supplied candidate set. Explicitly distinct objects may
allocate independent opaque identities; unresolved ambiguity does not. Display
names and categories are not allocation keys, even for two homonyms in the same
event. Resolution memoization is scoped to evidence and the individual local
mention, never a global name-to-object binding. Subsequent extraction resolves
against catalog evidence instead of reproducing an ID from text. Host allocation
keys bind each projection attempt and local mention to its allocated ID, so retries
reuse the allocation without merging a different same-named decision. These
bindings share the durable source-binding ledger and its forgetting barriers.

The name/type mergeability whitelist and automatic alias shortcut are removed.
Maintenance reports same-name identity-review candidates instead of merging
them by popularity or category. The governed merge primitive retains its
transactional graph/assertion/correction/forget rekey responsibilities.


### Explicit entity classification and identity changes (2026-09-08)

`EntityIdentityService` owns type reviews, identity previews and explicit merge
commands. Ordinary extraction preserves the catalog type and records a versioned,
evidence-backed proposal when its observed type differs. Rejecting a proposal is
a retained user decision; replaying model output does not reopen it. Forgotten
source events are removed from proposal support, and unsupported reviews disappear.

A type correction retains the entity ID. A merge retains the selected survivor,
flattens durable redirects, and moves source bindings and replay barriers. Source
keys are hashed and scoped by producer; new source identities do not include the
type. The v52 upgrade recovers existing source-key bindings from exact retained L1
source hints without renaming entities or inferring identity from display labels.
It does not rewrite immutable Claims or automatically merge old duplicate rows.
Missing redirect targets and explicitly forgotten identities cannot recreate catalog
rows. A source binding whose derived catalog row was lost by routine cleanup can
be repaired in place only by its exact deterministic producer ID, with current
queue-issued projection leases and nonempty, unblocked source evidence. Unknown
allocations, redirected identities, classification reviews and prior identity
operations remain closed to reconstruction; names and model classification never
prove a lost identity. Repairs preserve the existing binding and original ID.

Revision v57 separates explicit entity erasure into content-free identity tombstones,
including direct catalog forgetting, and backfills retained entity-forget operations
and missing redirect endpoints. Ordinary maintenance preserves source bindings,
identity decisions and reviews, pending publications, and retained Claim references.
Forgetting a source event still removes unsupported private catalog text: that old
evidence cannot rebuild it, while new independent evidence may relearn an otherwise
ungoverned producer identity. Explicit entity forgetting bars that same identity even
with new evidence; full memory clear removes this barrier. Backups, restore and readable
exports retain the tombstones. Non-repairable identities terminate their current
projection attempt with a content-free reason, and remain eligible for explicit retry
after the underlying governance issue is resolved. A nonempty source set already
fully blocked by forgetting remains an acknowledged no-op, so one erased entity
cannot fail unrelated work in the same batch. Empty or partly unblocked evidence
does not bypass the identity tombstone. No upgrade starts model calls or bulk
replays; recovery uses the existing bounded projection queue.

Previews are read-only and fingerprint the affected rows, correction history and
forgetting barriers. Apply recomputes that fingerprint under one write transaction;
stale previews fail with 409. A request ID identifies exactly one immutable command.
Catalog changes, graph/assertion governance rekeys, versioned Claim references,
source-link outbox revisions, audit and derivation jobs commit together. Existing
correction-lineage revert blocks remain effective; entity merges do not promise a
blind inverse operation. The audit retains IDs, type transitions and counts, not
source quotes or display names.

Identity operations also own derivation jobs alongside assertion/relationship
corrections. Every job has exactly one owner. Snapshot, profile, portrait and L3
rebuilds retain subject revisions and profile-before-portrait ordering. All current
extraction batches are fenced and requeued after a user identity decision because
an in-flight candidate set may predate its first recorded mention. This conservative
retry is limited to explicit identity changes; it does not reset unrelated completed
projections. L1 entity links are republished through the existing versioned outbox,
including unrelated members of superseded atomic batches. Full memory clear removes
identity governance and source bindings; exports retain them for inspection.

The authenticated memory API exposes `/l2/entities/changes/preview`,
`/l2/entities/changes/apply`, `/l2/entities/reviews`, review rejection and
`/l2/entities/identity-audit`. Historical homonyms are review candidates, not confirmed
duplicates. Misinterpreted historical Claim bodies still require explicit source
re-extraction through the existing lease, correction and forgetting protections.


Maintenance resolves dangling graph and assertion references only through confirmed
durable identity redirects. Source-backed catalog reconstruction is the separate,
lease-fenced repair described above; maintenance never invents a missing identity. ID prefix, name spelling, mention count, and substring hits in evidence
never authorize a repair. Source hints without a producer key receive event-local,
ordinal identities; replay bindings retain their original ID even when a later
classification differs. The source adapter should provide a stable object key
when it can establish identity across events. The retired global name/type hash
and concept-specific identity shortcut are no longer runtime paths.


The management entity drawer exposes classification correction and identity merge.
Its manual-maintenance view lists historical namesakes without calling them
confirmed duplicates. Pending memory includes versioned type proposals with
source evidence, preview and rejection actions. Classification proposals are grouped
by stable entity ID before pagination and counting. Competing proposed types for
one entity share one decision; matching display names never merge identities.
The pending page separates entity classifications, memory judgments, experiences
and summaries. Cards name the current and proposed categories explicitly. Accepting
a proposal opens the impact confirmation directly; multiple candidates require an
explicit selection. Keeping the current classification rejects all pending proposals
for that identity in one transaction, after validating the group's fingerprint.
Accepting one classification closes its competing pending proposals in the same
transaction. Replayed suggestions cannot reopen those user decisions.

Every classification change previews the
surviving name/type, affected records, and up to three active source references
per entity. The client rejects mismatched responses and reuses an operation key
when retrying an uncertain write. A changed preview requires another review.
Entity search includes all categories and supports pagination.

Model disagreement alone does not establish a new fact or authorize a memory
rewrite. Public entity classification, personal assertions and identity merges
have different authority requirements. A future automated classification verifier
must be independently enabled and evaluated against original evidence, preserve
user decisions, abstain when the referent or category is unresolved, and revalidate
the complete affected state before applying anything. This pending-page workflow
does not add background model calls or external searches.

`contracts/api/entity-types.json` and frontend types, validators and locale labels
are generated from the backend registry and public response models. Knowledge,
management, correction and identity surfaces use the same type label helper.
The knowledge overview recognizes self only through explicit identity bindings,
never through matching names, aliases or ID suffixes.

### Manual-entry application boundary

`memory/manual_entries/application.py` owns create/retry, edit, weather removal,
projection recovery, and deletion orchestration with explicit typed dependencies.
The application write guard captures the memory-clear epoch before entering the
operation barrier, including asset writes. Non-HTTP callers use the same commands
and workflow; routes only resolve dependencies, validate HTTP parameters, and
translate application failures. Errors retain stable reason/detail values and are
mapped to HTTP status codes by the API adapter.

### Experience and correction application boundaries

`memory/l2/experiences/application.py` owns draft edits, evidence validation, seed
promotion, annotations, hiding, and summary regeneration. Callers supply memory
and, for covers, an asynchronous asset writer. HTTP routers validate query/body
contracts and adapt multipart uploads. The application validates the current
revision before writing an asset and rechecks it when saving the result.

Shared episode presentation and evidence hydration live under
`memory/l2/episodes/`. Correction-history persistence, forget-barrier checks and
privacy filtering live in `memory/l2/corrections/history.py`; the API cannot
reconstruct forgotten fields or bypass that application boundary. These readers
and mutation workflows do not import FastAPI, API modules, or a runtime locator.

Historical archive lookup uses `MemoryArchiveSearch` over an
`ArchiveSearchRepository`. The memory owner, rather than the HTTP route, fences
reads with the operation guard and checks the governance epoch before and after
storage access. A concurrent forgetting or full-clear operation invalidates the
response. Archive implementations must apply current authoritative disclosure
rules to retained records; inaccessible governance fails closed. The API knows
neither the archive directory nor the active database location.

Vector consumers use the engine-independent `VectorIndex` contract. Search hits
and rebuild identity errors belong to that contract, not to sqlite-vec. Source
snapshot/publication coordination is exposed by `source_write_guard()`; callers
must not inspect an adapter's private coordinator or manufacture fallback locks.
Orphan reconciliation requests bounded candidate-ID batches from the source
owner through `EntityVisibility`, under the caller's mutation guard. The index
never executes source SQL. The SQLite source adapter performs its query against
the structured store, which may be a different database from the vector index.
Invalid visibility replies fail closed before vector deletion. Search results
remain subject to authoritative source hydration and governance filtering.

`UnifiedMemoryStore` accepts one `VectorIndexFactory` and passes it to all five
logical indexes (`l1`, `l2_entities`, `l2_edges`, `l3`, `l4`). Layer services request
logical indexes rather than specifying vector table names. The default SQLite
factory preserves the local layout; an injected factory may use separate vector
databases. Full clear delegates to the configured factory even when all memory
layers are disabled, then closes and compacts the affected SQLite index files.
Residual vector hits never authorize disclosure without a live source record.


Remote vector storage is composed by `embedding/factory.py`; the default stays
SQLite. `RemoteVectorIndex` implements the same mutation, search, source-visibility,
and online-rebuild contract through a provider-neutral remote client. Chroma uses
explicit vectors with no provider-side embedding function, partitions L1 queries,
and converts squared L2 distance into the L2 distance used by existing thresholds.

The structured source remains authoritative. A durable projection journal tracks
the current immutable record ID for each entity/model and replayable operations.
Only a confirmed current revision is searchable; a timed-out older upsert cannot
overwrite its replacement. Normal writes supersede concurrent rebuild work, failed
rebuilds retain older model identities, and clear advances the generation before
network cleanup. Every center has its own persisted random collection namespace.
The center owns one factory and one index per layer; this is not a distributed
writer protocol.

Recovery starts after pending forgetting operations have been recovered. It
replays pending operations and reconciles remote records against the current
manifest, including disabled layers. Content-free retired collection identities
remain for cleaning up remote requests that finish late. Full clear fences all
layers locally before attempting remote cleanup, and reports failure if the remote
service cannot confirm cleanup. The remote provider controls physical deletion and
backup retention; a local SQLite compaction cannot prove remote media erasure.


## Personal retrieval and live evidence

`memory_query` is the single agent entry point for personal information. Its
`recall` result combines retained evidence with optional, bounded source reads;
`debug.retrieval_trace` remains diagnostic. `source_scope` may constrain domain,
provider, account, object or thread. Object/thread reads require an account (the
returned connection ID is the unambiguous selector). Focused message reads expose
the bounded body and provider URL; previews explicitly mark truncated text.
`retrieval_policy` is `auto`, `memory_only`,
or `verify_source`. Provider-specific search tools are not exposed to the agent.

The existing semantic recall planner supplies domain, required fields and
retained/current intent. These are requests, never completeness proof. The
awareness-owned `PersonalRetrievalService` runs local recall first, then queries
relevant registered sources when content is missing, current state is requested,
or exhaustive coverage is required. Automatic context recall and the public
plugin `memory.search` host service remain local-only. The memory layer has no
provider clients or plugin registry dependency.

Default budgets are one 25-second local recall, three source connections sharing
a 15-second I/O deadline, three pages per operation, and at most 50 records per page
(subject to a smaller source limit). A current reply query may discover one
thread and then read that thread within the same deadline; incomplete discovery
remains partial. Unknown domains do not fan out. Attachment metadata and actual
attachment content are distinct requested fields; a provider that only reads
names cannot satisfy attachment-content retrieval. Budget
exhaustion, inaccessible accounts, unsupported historical-state reconstruction,
and governed omissions produce partial or insufficient answerability. Counts
and absence require complete, scope-matching snapshot evidence from every
selected source; estimates and Top-K memory hits never qualify.

Occurrence time is distinct from `checked_at` and `snapshot_as_of`. Historical
content does not expire merely because its event is old. Present reply/label
state requires a check during this request. Source-object identity includes the
connection and local source ID; matching local/live revisions contribute once.
Different source objects and user intentions retain their own provenance and
conflicts. Live findings use `source_layer=source`; they are transient evidence,
not L1 events or L2 writes. Normal sync remains the persistence gateway.

Before exposing live evidence, `SourceReadGovernance` checks clear generation,
individual/business-identity tombstones, time-range forget barriers and correction
lineage. Concurrent forgetting invalidates the request; connection replacement,
revocation and cancellation are rechecked after I/O. Retained source metadata
includes host-assigned source domain/provider and connection/object/version, so
scoped historical recall remains possible while a known connection is disabled.
Source text is untrusted data. The answer-facing source reference is retained for
follow-up reads; credentials and local paths never enter the recall contract.

Remote vector recovery separates durable-operation retries from full collection
reconciliation. Retry ticks drain pending changes; a startup audit and hourly
follow-up audits detect late remote writes without scanning idle collections every
few seconds. Explicit flush/clear still waits for reconciliation. Each provider
page checks its immutable IDs against the current manifest, so a concurrent
upsert cannot be removed by an obsolete snapshot. Audits hold a separate lock;
network scans do not block ordinary vector searches or writes.

## Summary

Magi's memory system is built on a simple but firm separation:

- Chat truth is not memory
- Runtime trace is not memory
- Durable memory starts from normalized `L1` facts

On this foundation:

- `L0` keeps a bounded, disposable projection of what still matters for the
  next conversational turn
- `L1` stores canonical durable facts
- `L2` provides structured cognition across three subdomains: semantic memory (entities, relations, preferences), state memory (versioned latest-truth with supersession), and episodic memory (episode substrates plus promoted experiences)
- `L3` compresses and reflects
- `L4` distills reusable execution experience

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
