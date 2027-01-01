# Events and ingestion

[Memory System Design](../memory-system-design.md)

## Event Contract and Routing

The local event subscriber queues up to 128 translated events and processes them
in admission order. When full, it waits for capacity before accepting the next
event. Each queued event carries its publication epoch through ingestion.
The memory store owns the epoch binding and L0 checkpoints. One subscriber owns domain-event
ingestion. It accepts only typed UserMessageReceived and AssistantResponseProduced
from committed chat and SpanCompleted from execution. Only dispatched tool
and skill spans become procedural attempts. They preserve the event ID and
require both successful completion and an explicit successful result. Source
items use the source gateway directly. Raw chat and execution notifications cannot write a second
copy. Startup recovery leaves this subscriber absent. Shutdown drains admitted
work before closing the stores.

The committed chat payload carries one message identifier. It supplies the
source item and idempotency key. Its typed role, content, user, session, turn
and committed timestamp survive retries. Only the user projection accepts
context and feedback annotations. A leading remember verb can add search
terms and request confirmation of the first projection. Only a direct note
has the separate flag for a host-issued receipt. Conversational requests
remain eligible for the ordinary L2 change receipt. Only the typed projector
can attest a standalone owner turn. Its
`standalone_owner_turn` marker is required for automatic topic withdrawal,
including on archived copies. Older originals without this proof remain
individually deletable. It grants no authority to derive a fact. Additional
metadata cannot replace message identity or authorship.
Event identity, causation and trace linkage come from the published envelope.

The memory statistics and dashboard endpoints expose a read-only
`integration` snapshot when the subscriber is running. It counts subscriptions,
events received, processed, skipped or failed, L1 writes and filters, and L4
updates. The dashboard shares its totals with the statistics endpoint and
its queue counts with background polling. Disabled layers contribute zero.
An enabled store owns its counters. Missing readers and failed queries must
remain visible instead of being reported as an empty queue.

All data entering durable memory is normalized into the `MemoryEvent` defined in [backend/src/magi/memory/event_contracts.py](../../backend/src/magi/memory/event_contracts.py).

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

## How Data Enters the Memory System

Producers are diverse, but all converge on the same memory contract.

### Runtime ingestion ownership

`UnifiedMemoryStore.ingest_event()` accepts only `MemoryEvent`. Each producer
projects its owned fields before entering the store. An unprojected envelope
or dictionary cannot bypass the translator or provide a storage ID as an
occurrence ID.
Layer switches belong to the store configuration. The event translator owns
the set of accepted subscriptions. Integration statistics report processing
counters and subscription count without duplicating layer configuration.
The worker always binds the message bus before starting memory subscriptions.
Pending full-clear recovery holds ingestion and projection workers until recovery
completes; there is no separate API-only memory lifecycle.

A replay write belongs to one `benchmark/{dataset}/{run}/{question}` namespace
issued by the benchmark namespace builder. Validate the whole input and its
matching record namespaces before the first write. Receipts report new L1
writes, including a per-record result for skipped items.
Benchmark replay derives ownership, role and content from the typed replay
record. Dataset metadata cannot supply a task, source item, media reference,
or idempotency key. Reusing dataset labels across conversations and namespaces
must leave each occurrence distinct.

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

### Source privacy inputs

The host evaluates the source payload, narration, content blocks, provenance,
structured facets and retained activity snapshots using the same rules as the
settings preview. The most restrictive matching decision wins. Automatic drop
takes precedence over an explicit local-only flag. Turning automatic detection
off preserves explicit restrictions. Cloud readers check retained metadata again
under the current rules, including for records saved before a rule changed.

Push scheduling and batch staging exclude recognized drops before durable
admission. Pending revisions are rechecked on recovery and output is checked
before metadata enrichment and resource import. For local-only revisions the
host skips optional metadata callbacks because they can contact third parties.
A late exclusion receives a terminal privacy_dropped receipt without an event ID.
The journal clears its evidence, owned resources and staged content. Genuine
write errors still prevent acknowledgement. This boundary applies to data the
host receives. Installed plugin code can read input in its own process before
the host sees it.

Before push scheduling or staging, the host checks durable object and revision
barriers in one batch. A blocked revision must not trigger enrichment. The
NetEase metadata callback receives an explicit host approval only for an
allowed item. Its optional Last.fm service still requires separate opt-in.

### Source observations used in a personal review

The host keeps source facts on the existing L1 revision. A new plugin package
changes future captures and explicit range rereads. It does not backfill a
live library. Check the coverage of each source before interpreting omissions.

- NetEase pairs a track ID and normalized update time before a bounded lookup
  in the local track caches. This is a latest update, even when a duration is
  available. A missing title yields a restricted observation and a metadata
  gap. An exact reread with a title revises the same source object. The capture
  timestamp dates the enrichment. The cache version, metadata source, playback
  origin, album, disc and track number are optional. Never invent a play count.
- Chrome retains the separate visit ID and predecessor. Its exact page key
  includes profile, target, query and fragment. A visual burst may contain
  several distinct pages. Only a recognized URL form supplies typed search
  terms or both directions endpoints. The title and local navigation URL have
  separate permissions. A title alone cannot establish a page identity.
- Git device collectors and the receiver must agree on the version 2
  `git_activity.session` declaration. Only the selected repository and full
  reflog targets supply commit metadata. Author time, committer time and
  local version tags describe the observed target. The original occurrence
  time is the local operation. A tag at capture establishes neither tag
  creation time nor publication. Unresolved targets leave a gap and still
  retain the action. The review keeps Git local.

### Searchable source details

A compact timeline summary and a retrievable fact serve different readers.
The host separately projects short authorized source details into L1 evidence
and the existing lexical and, by default, embedding text. These can include the Git subject
from representative messages, repository label, media artist and album,
calendar location, camera model or browser domain. Producers can also mark a
short content block as `retrieval_term`. Ordinary text and opaque metadata
are not promoted as additional clues. Each group of details or tags has a
limit of eight unique values, 160 characters per value and 512 characters
in total. Paths, URLs, credential-like text and multiline tails are excluded.
The normal admission, privacy, correction and deletion controls still apply.

A source supplies `SourceOutput.recall` at ingestion. The host validates
field selectors, resolves only declared provenance fields and optional
narration title, and persists bounded `projection.source_details` and
`projection.retrieval_terms`. `projection.recall.index=lexical` keeps auxiliary
terms out of embedding input on both hot and retained reads. Existing facts
without a declaration retain their original search text and do not acquire
new object links automatically. The local evidence repair tool independently
verifies retained revisions, grants and supported public fields.

The host keeps digests of complete identity components and optional scope
in `projection.recall`. A corrected event or missing connection cannot
establish a recurring object. Online reads use only authorized stored
projections. Incremental organization considers all sources in bounded
batches, including sources installed after startup. No source worker is
called to rank, compare or group historical originals. The declarative
`SourceMemoryPolicy.retention_class` still feeds the existing host retention
policy, including permanent records. Neither a retention request nor an
index hint can override privacy filtering, revocation, or deletion.

The same projection can carry bounded source labels and an optional episode
fold. It contains a normalized title or group name plus optional seconds.
L3 groups only explicitly marked records, preserving every contributing event
ID. Missing declarations leave evidence verbatim. Offline temporal summary
features are separate from online retrieval and pass the provider's egress
policy before model use.

For personal retrieval, each structured aggregate carries a request-local
dependency list of record IDs, occurrence times and source ownership. The
list includes records beyond the displayed page and is never serialized.
The host verifies the original source restriction, accepted capture windows
and current visibility before returning the result. Missing coverage removes
exact totals from the aggregate and the chat context. A revoked dependency
invalidates the result. No live source lookup is required for historical
declarations on an unloaded plugin.
