# L1 facts and manual entries

[Memory System Design](../memory-system-design.md)

## L1 — Normalized Event Facts

`L1` is the durable fact layer and the factual foundation of the entire memory system.

It stores normalized events that are stable enough to participate in downstream processes:

- Recall
- Search
- Cognition
- Reflection
- Audit and debugging of memory projection pipelines

If a fact will later affect the system's understanding, review, or reasoning, it typically enters `L1` first.

History ingestion checks each occurrence against its own source, turn and
time-range barriers under the governed write lock. The optional storage
capability `event_batch_v1` accepts 1–100 ordered append commands in one
transaction. The selected SQLite provider returns the original identity and
sequence for each replay and writes evidence, search, sequence and projection
rows only for new events. Embeddings are scheduled after commit. Providers with
only the base event contract use individual appends under the same admission
rules. An interrupted job can replay an unacknowledged batch without duplicating
facts or search entries.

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

### Links between chat turns

An accepted chat turn can answer, continue or resume an earlier turn in the
same conversation. [Chat turn links](../../backend/src/magi/memory/chat_turn_links.py)
resolve both turn IDs against the configured L1 provider. Each turn must have
one user message followed by one assistant message, both with the same owner
and session and exact chat message identities. The earlier response must
precede the later user message in session sequence and cannot have a later
timestamp. Missing or ambiguous pairs, including multiple L1 assistant
originals for one turn, are skipped. Several display bubbles represented by one
canonical assistant original can still qualify.

The shared memory database stores the four event IDs, two sequence numbers
and the inferred relation (`answers`, `continues` or `resumes`). The index
works with L2 disabled and leaves original content, embeddings and evidence
authority unchanged. Any of the four originals can lead to the other turn.
The reader follows one hop, newest first, and by default returns at most one
user/assistant pair per anchor. It resolves an archived message by its exact
event ID. The assistant's words supply conversation context only.

### Reading personal history

The gateway identifies a paired owner or the local OS owner. The service fixes
the principal to the canonical owner, holds the shared memory operation guard
and rejects an absent device identity. `PersonalHistory` reads the selected L1
provider directly, without a conversation, model request, prompt or reranker.
The model-only flag `exclude_from_llm` does not prevent the owner reading an
original. Records marked `local_only` for reading require the authenticated
local owner. Source and connection filters narrow the host's retained scope.

Date filters on `GET /api/memory/l1/source-records` require the viewer's IANA
timezone. Include the first local midnight and exclude midnight after the
last selected day. Resolve both boundaries separately, including on days
with daylight saving changes. The continuation binds the resulting interval.

In this source browser only, keyword search also matches the visible title,
artist, album, location and domain of the card. Storage narrows candidates
before pagination. The host then verifies each projected label after applying
ownership, correction and withdrawal rules, filling the requested page from
successive candidate batches as necessary. Raw metadata, destination URLs and
ambiguous or suppressed labels do not add matches.

`POST /api/timeline/find` takes literal title/body text in the body and optional
half-open occurrence bounds. The SQLite reader and the retained reader use
Unicode case folding on literal substrings, including fragments inside words.
An FTS token or derived term cannot replace the literal check.
`GET /api/timeline/events/{event_id}/around`
reauthorizes its anchor, keeps explicit source filters and reads 30 minutes on
each side across sessions. Both use strict `(timestamp, event_id)` ordering.
Short-lived opaque continuations bind the device, scope, query, anchor,
direction, provider sequence watermark and governance revision. Late imports
appear on a fresh search. Discard stale pages on HTTP 409 or an unavailable
anchor. An unavailable history capability reports partial coverage.

Ordinary timeline searches include retained archives by default. Internal
callers may explicitly restrict retrieval to active records. Both paths use
the same owner checks. Withdrawal and forget barriers always hide the original. Active corrections are marked
`later_corrected`, with a link only to an independently readable correction
event. Unknown correction status is distinct from an uncorrected original.
The model recall and archive policies still suppress governed evidence.

For ranked reads, the optional in-process `LocalHistoryReader.scan_history_inputs`
returns checked event projections. Each row carries the original UTF-8 byte
count of its content and stored JSON, including whitespace and escaped forms,
outside its event fields. Both the provider page and the host work unit use
this measurement. The SQLite worker applies its byte and row limits while
decoding and leaves an overflowing record for the next occurrence seek.
An individually oversized original advances on its own.

The same read may verify a visible parent with one expected child by checking
the canonical child ID, parent and index together. This evidence applies only
to that occurrence and the pinned revision. It proves neither vector coverage
nor permission to return the original. Remaining rows follow the ordinary
bounded child lookup. Wire providers return the typed event fields alone,
and an arbitrary retained predicate still receives full records.

History, draft selection and experience evidence use the beginning of a manual
note as its readable preview. A localized source label is not part of the
note's searchable text. The original retains its line breaks, and evidence
previews also carry the current correction status.

### User-authored Manual Entries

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

When the owner writes a reflection in Timeline, the server timestamps a
new text-only manual entry and explicitly sets `exclude_from_llm`. A
reference to the governed original is committed in the same transaction
as the note, before ordinary L1 projection and recovery. The reference
contains no excerpts. The original's date, author, attachments and context
are never copied into the new entry. Link reads check both projections for
the requesting device. A detached link cannot be recreated by replaying
the original create command.

The manual-entry API accepts a boolean `exclude_from_llm`. It defaults to
false on creation and stays unchanged when omitted from an edit. Creation
retries must agree on this choice. Changing the flag alone requires the
current revision and replaces the L1 projection, withdrawing diaries that
used the prior event. Excluded notes remain readable by their owner and
cannot enter a local or cloud diary. The client checks that the saved
snapshot confirms an explicit choice.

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

The memory lifecycle injects one image object store into manual entries,
experience cover uploads, timeline reads and owner-aware reclamation. The
SQLite reference repository owns upload reservations, visibility checks
and the release queue.
The byte store implements the same asynchronous read and release protocol
as a source store, with upload and clear capabilities for owned content.

The manual-entry upload endpoint reserves the image for its authenticated
device for 24 hours. A reservation allows the device to attach the image
to a manual entry or custom cover. It grants no read access on its own.
Saving consumes that device's reservation. A visible existing owner can
also grant reuse. An expired or inaccessible attachment returns
`attachment_unavailable` with the affected positions. The open editor keeps
the draft so the user can retry the upload or replace the unavailable image.
Startup recovery and periodic maintenance reclaim displaced and expired
images after checking live owners, pending uploads and saves in progress.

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

A source image has a separate opaque `source-object://` locator. Discovery
uses the registered source types and the source's image projection. A read
requires the exact device-visible, uncorrected original and a matching
current journal object, accepted event receipt, evidence and enabled
connection. The source owns byte resolution and checks its active selection.
Magi repeats authorization after I/O, sends private non-cacheable image
responses, and treats withdrawn or unavailable objects as missing. A saved
cover never grants access to source bytes. No L1 metadata path is opened by
the timeline and there is no fallback to searching recent events. Clearing a
reference does not imply erasing an original outside Magi.

#### Manual entry ownership and recovery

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

### Evidence Interpretation and Retrieval Authority

`L1` raw events and retrieval authority are separate concerns. The raw event row records what happened; evidence interpretation records how that event is allowed to participate in fact recall, episode recall, audit views, and downstream cognition.

Evidence interpretation is shared memory governance, not an `L2`-only helper:

- Classification uses provenance, event type, structured control metadata and authorship. Ordinary user prose is `user_utterance`, including mixed questions and assertions. Punctuation, first-person pronouns and introductory phrases do not confer fact authority.
- Policy answers what the evidence can do: enter fact-like retrieval, remain episode/audit-only, write L2 graph/assertions, affect snapshots, count as new evidence, or require a source backlink.
- L2 may admit user prose for semantic extraction without upgrading that event's L1 retrieval authority. Claim evidence records the model's assertion mode, the host-verified source author, and the original event class; this is Claim provenance, not a new L1 span index.
- The baseline durable annotation is event-level. Span-level retrieval atoms are optional derived projections for mixed or long events once they are justified by measured retrieval pollution, not the default raw-memory shape.
- If span-level atoms are introduced, they must hydrate back to the parent `fact_events` row and be protected by immutable source text or content-hash validation.

Fact retrieval admits `fact_authoritative` and `review_required` candidates before ranking under the same visibility, source and time constraints. The latter are complete originals for semantic review. They have no event-level graph, assertion or snapshot privileges. A literal value requires a supported answer bound to the visible original. An unavailable review leaves a historical record only. An exchange request can also include `conversation_only` material. Neither a question nor an assistant answer proves its premise.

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
artist". Plugins provide these fields through `domain_payload.source_facets`.
Offline repair replays the stored declarations. The host does not infer
facets from raw provenance, rendered narration or the installed plugin list.
Sources without declarations retain ordinary text retrieval.

L1 migration `v9_source_facet_lookup` adds a field-first SQLite index for
exact matching across providers. Omitting a provider filter queries any
source that emitted the requested field. At the repository boundary an
explicit empty source list matches nothing. Existing user, source, time,
correction and model recipient restrictions apply. Online queries never
invoke a rebuild. The bounded facet query reads an extra row to detect
truncation and reports partial coverage when truncated or when required
counts are missing. A track update without a declared play count cannot
establish a play total.

For exhaustive structured requests, the active index is combined with
a bounded scan of declared fields on retained originals. This scan is
independent of top-K text/vector results and their display limit. It
honors source, principal, session, domain, model recipient and correction
restrictions. Active records shadow duplicate archive entries. Forgotten or
withdrawn originals are excluded before accumulation. A failed revision
check discards the retained buffer. Read errors, row or byte limits, and
incomplete archive coverage cannot yield an exact total or prove absence.
The scope is the available declared observations, not all real-world
activity. Source capture coverage is checked separately by personal retrieval.

## L1 Fact Event Storage

`summarize_event_sources` groups undeleted events by source, with inclusive
Unix timestamp bounds. For a bounded window, a positive `group_gap_seconds`
requests one aggregate row per continuous interval within each source.
Adjacent times exactly one gap apart stay together. Tied events count
individually and share the same interval. The storage provider owns grouping,
so callers can sum counts and draw a full day without scanning paged bodies.

The `L1` canonical store is at [backend/src/magi/memory/l1/event_store.py](../../backend/src/magi/memory/l1/event_store.py).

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
- Canonical `l1_retrieval_scope` labels are `none`, `fact_authoritative`, `review_required`, `conversation_only`, `audit_only`, and `source_backlink_only`
- Evidence columns describe L1 retrieval authority for the event; L2 graph/assertion policy remains a runtime decision and is not duplicated into `fact_events`
- Unknown or failed evidence annotations default to `l1_retrieval_scope='none'`
- Versioned evidence annotations can be backfilled in place without rewriting raw event content
- Embedding observation fields live in `l1_event_embedding_state`; `fact_events` remains the durable event truth table
- Durable events support soft deletion via `deleted_at`
- Schema evolution is migration-backed for current local databases; very old pre-Alembic development databases may still need a rebuild

---

## Manual-entry application boundary

`memory/manual_entries/application.py` owns create/retry, edit, weather removal,
projection recovery, and deletion orchestration with explicit typed dependencies.
The application write guard captures the memory-clear epoch before entering the
operation barrier, including asset writes. Non-HTTP callers use the same commands
and workflow; routes only resolve dependencies, validate HTTP parameters, and
translate application failures. Errors retain stable reason/detail values and are
mapped to HTTP status codes by the API adapter.

### History segment catalogue

L1 revision `v10_history_segments` records nonempty seven-day UTC windows
anchored at Unix time zero. Existing facts populate the initial counts.
Fact changes, embedding metadata and chunk membership advance the window
revision within the writer transaction. A move dirties both windows. The
last removal drops the empty entry. A separate mutation fence distinguishes
changes to existing facts from new arrivals beyond the pinned high-water
mark. A segment revision is an invalidation hint, never an authorization
decision, a returned count or a date limit.

For sparse SQLite scopes spanning at least eight nonempty weeks and no
more than 1,000 catalogue records, the reader offers one interval. Its
opaque stamp uses the global input revision in a namespace distinct from
weekly stamps. It changes even on removal of a whole week. The request's
exact half-open bounds, visibility filters, byte and child budgets still
apply. Larger scopes retain independent weekly invalidation.

L1 revision `v11_history_relations` adds a separate transaction counter for
manual and projected event/entity links. Only local original-to-original
discovery needs this stamp. Replacing a link does not invalidate the
text catalogue or advance its input watermark.
