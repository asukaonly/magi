# Retention, Compression, and Deletion

[Memory System Design](../memory-system-design.md)

Retention policies are defined per event type and purpose, not as a global rule.

## General Rules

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
  pending selections, field dependencies, graph edges, assertions, or entity facets.
  A draft protects all offered originals until discard or confirmation, even
  when unchecked. An excluded experience member remains restorable. Pausing
  L2 processing leaves these protections and transactional source withdrawal
  active. Explicit forgetting always takes precedence over retention.
- L3 cleanup may age out ordinary hot-path summaries, but it must preserve
  reviewable/user-confirmed insights and episodic summaries attached to stable
  L2 episode or experience objects.

## Retention ownership

The coordinator determines eligibility under its write guard. The selected
`ArchiveRepository` owns committing batches, the physical layout and clearing
archive files. Its search side is exposed only through the memory operation
guard. The local adapter partitions by UTC archival day. Vault validation
and the writer use the same schema. An event's occurrence time (including
Unix epoch zero) is independent of when the event was moved.

The default L1 age is 90 days. This is an eligibility threshold, not a
capacity limit. The SQLite archive commits with full synchronization, then
reopens the batch and checks the occurrence, owner, source, ID, payload size
and content against each transferred original. A missing, unreadable or
shadowed transfer leaves the active batch in place for retry. The coordinator
rechecks the age and retention class under its write guard. In archive mode
only verified rows may release their payloads. Rows blocked by a source,
projection, claim or time withdrawal stay under the deletion owner's control
even when other rows in the same batch can move. If an interrupted
transfer is followed by a switch to deletion, the writer discards copies of
those expiring IDs before retiring their active originals.

SQLite retirement checks the original digests again inside the writer
transaction. It removes the body, media path, non-identity metadata, indexed
text, chunks, embedding status, pinned payload and source facets. The record
keeps event and replay keys, source version and connection, owner, time,
session, turn, and entity references for deduplication and later withdrawal.
Previously soft-deleted rows do not supply proof of a successful transfer.
Retention never sweeps them opportunistically. Ordinary deletion and explicit
forgetting keep their independent ownership and recovery contracts.

Released pages can be reused without decreasing the database file size.
SQLite attempts a file rewrite when at least 64 MiB and one fifth of the
database are free pages, sufficient temporary disk space is available and
the checkpoint can proceed. An unavailable rewrite can be retried by a
later pass. The maintenance report counts measured file shrinkage separately
from retired records. It gives no guarantee of forensic erasure.

Owner history uses a temporary SQLite occurrence directory for archived L1
originals. It resolves the newest physical revision per event ID before
owner, source, half-open time range or keyset selection. An unreadable batch
makes this view incomplete and prevents the disclosure of an older revision.
The directory stores only locators and scope keys. It has a bounded SQLite
page cache, is replaced when the file or WAL signature changes, and is closed
on full clear or shutdown. Payloads and permissions are checked on every page.

## Reading retained history

The chat memory tool can open an archived L1 hit using the same event reference
and chunk offsets as an active record. Archived candidates retain the event
owner, session, evidence scope, source identity and egress policy. Recall filters
these before selecting the archive page. The archive browsing response exposes
only its historical display fields. Both paths check the scoped plugin object
and revision identities against current barriers even when a stale retained
copy still exists under another event ID.

An active hit, even an exact literal hit, cannot close a history search.
Scope and authorization determine eligibility. Physical placement affects
how the provider obtains the record. A newer active revision always masks
its retired copy, even when the active row cannot be disclosed. The model
reader checks ownership, session, source, correction and egress before
scoring an archived candidate.

For a point-in-time request (`as_of`), both active and archived originals
must have occurred at or before the instant. Apply that inclusive upper
bound before lexical and vector ranking, when computing structured totals,
and when opening the original. L2 still resolves which claim was valid at
the specified instant. The timeline calendar uses its own half-open ranges.

Fallback work observes resource budgets independent of the display limit.
The local defaults allow two concurrent fallback scans. One undated pass
can visit 4,096 batches or 131,072 records. Both dated and undated passes
check payload volume (128 MiB) and elapsed time (45 seconds) between
batches. The SQLite fallback reads row headers and occurrence bounds before
loading payloads, grouping at most 8 MiB of original JSON at a time. Even
an out-of-range identity shadows its older revisions. The fallback encoder
checks its own accumulated input between groups. These are soft work thresholds. Exact references can bypass the
scan queue. A batch date describes archival, never occurrence.

A caller can supply a shorter monotonic deadline shared across archive
operations, including queueing and structured aggregation. Personal retrieval
reserves five of its 25 local seconds for governance and result processing.
The SQLite reader attempts to checkpoint a second before the fallback deadline.
A continuation gets a fresh allowance and rechecks its original scope. If I/O
is still blocked at the deadline, discard the unfinished archive pass, keep
independently verified active evidence and mark coverage partial. Retry when
there is no safe checkpoint. An outer timeout can still interrupt the whole
query. A deadline never changes the requested dates.

The retrieval trace includes `archive_coverage` with a stage status, the window's
file and row counts, the candidate file count, earliest archival timestamp
examined, aggregate errors and an optional opaque `next_cursor`. A partial,
skipped, failed or expired scan does not prove absence. Unreadable batches stop
the bounded search because unseen revisions could mask older records.
Retained records are checked against current governance on every page.
Continuation tokens expire after ten minutes, restart or eviction. They are
bound to the query, owner, session, filters, context, provider locality, privacy
rules, memory-operation epoch and file catalogue. Changed inputs require
a fresh search. Up to 32 positions share one temporary SQLite index for the
current catalogue. The index stores hashed identities and the newest batch
seen before filtering, with a 2 MiB page cache. Retrying a page cannot suppress
its own rows, and continuing a large query needs no growing copy of all IDs.
The index is released on catalogue replacement, clear or shutdown.

The selected archive owner can store complete local L1 chunk vectors under
the same model and text-builder identity when moving an original. The SQLite
adapter writes these blocks with the original in one transaction. Replacing
or deleting the row also removes its block. A separate reader accepts only
authorized event IDs and archive revisions, verifies the active profile and
dimension, and falls back to native document encoding in batches of 16 for
missing projections. No external adapter receives an archived document.
An incomplete chunk set cannot stand in for the full document. Device-local
projections stay out of portable backups and readable exports. After a
restore, a [local L1 rebuild](vector-indexes.md#retained-originals) can
recover these blocks from the archived originals. Ordinary recall never
writes its temporary encodings back to the archive.

Timeline discovery and chat can both reuse these vectors. Chat compares
indexed records across the lexical window even if the window contains
literal hits. The active model profile pins a shared query encoding and
one score population across batches. For unindexed records, fallback
can encode up to 128 authorized L1 originals per pass with a 15-second
native document budget. The reader checks the archive catalogue again
before releasing semantic results. Changing the embedding identity
invalidates the continuation.

When more originals remain, the next pass resumes at the end of the encoded
window, even within a batch. A dated continuation can reuse the initial
lexical miss against the same catalogue. The trace counts rows read, including
the lexical scan, so this count is not an embedding count. A local encoding
failure or timeout yields partial coverage (`archive_semantic_incomplete`).
Retry with a narrower range to review the affected records. A pass can expose
up to five `archive_lead` findings with the original references. These are
possible matches requiring inspection. The L1 ranker receives the qualified
vector ranks and distance separation from the authorized neighborhood, even
when only one original qualified. Like active retrieval, the comparison
stops at the twentieth neighbor. A singleton has no measurable gap. A
qualified clue can precede a run of otherwise indistinguishable vector-only
neighbors without overriding direct hits or cross-encoder decisions.
When the archive candidate window is filled with lexical hits, a multi-result
window retains one clue. The single-result case keeps its direct hit.
Leads do not establish a fact, a latest
observation or exhaustive coverage. A dated exact question with no qualifying
semantic match does not fall back to arbitrary records from the day.

The normal Memory Recall page sends the same query and optional
`archive_cursor` to `POST /api/memory/search` for the next bounded pass.
Each response replaces the previous evidence. Changing the query, opting into
earlier dialogue, cancellation or a memory invalidation retires pending
responses. A partial search shows a continuation or retry action, with
the independent history tab still available. The `include_conversation`
option exposes eligible previous questions and replies in a distinct group.
A conversation hit does not establish a personal fact.

For chat, `memory_query` exposes a valid continuation as
`pagination.next_archive_cursor`. Pass it back as `archive_cursor` with the same
question and filters to scan another local archive window. Begin that window
at offset zero. Within a window, keep its input cursor and use `page_offset`
to page through the ranked evidence. A continuation never starts a live source
check and cannot be combined with `verify_source` or an individual event read.
An expired cursor requires a fresh search. The result formatter preserves the
continuation in pagination without disclosing archive file identities.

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

## Recovering local source search terms

Stop the service and use the repository's Python environment. The command takes
the worker lease and runs the normal private-directory checks. It previews one
page by default. Use the actual L1 owner and the connection that collected the
records.

```sh
python scripts/reindex-source-clues.py --root "$MAGI_HOME" --user-id "$USER_ID" --connection-id "$CONNECTION_ID" --limit 100
```

Repeat the same page with `--apply` to commit its local full-text updates.
For each subsequent page add `--after-id N`, using the previous applied page's
`next_after_id`. A null position ends this scan. The page limit is 1–250.
If interrupted, retry the last unconfirmed page. Each page rechecks the
active SQLite binding, current connection, package trust and consent.
A page commits its projection metadata and FTS rows together. Repetition
skips records already carrying details. The report contains counts and
omission reasons. A skipped run exits nonzero.

This operation only examines identifiable hot records owned by the requested
user and connection. It compares Git repository names and short messages or
calendar titles and locations in the activity snapshot with the exact retained
journal payload. Eligibility requires the same projection package version,
a current accepted receipt, a matching payload digest, a selected local
repository or calendar, and current privacy, deletion and correction checks.
Old records without an attributable connection cannot enter this scan.
Missing, superseded, revoked or unverifiable evidence cannot supply new terms.
The journal has no per-observation permission history. Paired collectors and
other source types are outside this operation. No plugin code runs, no source
is reread, and no provider receives a request. Original event text, archives,
source assets, existing vectors and embedding jobs stay unchanged. Vector
results can therefore differ from full-text matches. When a reindexed record
later moves to an archive, the reader checks its bounded details against the
event identity and includes them in local matching and provider privacy checks.

## Bounded retention progress

Scheduled L1 and L3 retention scan at most 10,000 candidates per pass. Each layer
persists an indexed keyset cursor ordered by event timestamp and ID or summary
period end and ID, retaining one fixed cutoff throughout a scan. Completed scans
wrap to revisit evidence after protection changes. Progress advances only after a
successful page, survives restarts, and resets on full-memory clear. L1 retirement
reads active event payloads and verifies current L3 coverage and evidence
protection together in bounded batches under the write lock. L3 archives read
the batch's event and task links from one snapshot. Each archive batch commits
before its source rows can be retired. L3 retirement checks each summary's
revision inside the deletion transaction. Restored portable snapshots start a
fresh scan.

## Destructive Full-Clear Boundary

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

## What Compression Means

Compression does not mean "delete freely".

Compression means:

- Preserving the important shape of history
- Allowing low-value raw details to be reduced
- Still retaining enough references to explain why a summary or procedure exists

Compression must not sacrifice the only important durable representation.

---
