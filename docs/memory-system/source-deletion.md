# Source withdrawal and chat correction

[Memory System Design](../memory-system-design.md)

## Experience evidence and cover ownership

An episode change removes auxiliary links. A confirmed event selection
survives while its original events remain available. Actual event withdrawal
also follows field dependencies, including events removed from the current
selection. It withdraws generated prose and dependent chapters, invalidates
request results, drops affected drafts and feedback, and recomputes the bounds
of the remaining events. Independent notes and hidden status survive until the
last event is withdrawn. A new source tombstone immediately removes the
object index entry and pending review previews. Reimportable withdrawal
performs the same cleanup in the source transaction even when it creates
no permanent tombstone.

A hidden owner cannot grant a cover read. It can still retain the file.
Each image request rechecks the ticket issuer's current access to all original
events and field dependencies. A draft includes all offered events and its
target experience. A linked manual entry can grant a paired device access
only through an original it can read. If one owner is unavailable, another
independently authorized owner of the same bytes can still grant access.
Attaching a stored reference to a manual entry or period cover performs
the same check for protected cover references. A client cannot make a
private cover readable by reusing its content hash in another record.
A cover upload queues the content reference before writing bytes. The
request serializes against cover reclamation until its final ownership check.
A stale edit, cancellation or process interruption leaves a retryable cleanup
record, and equal-content uploads retain any independently owned file.
Changes also queue the displaced reference in the shared database. Source cleanup
and runtime maintenance recheck experience, draft, episode, period-cover and
manual-entry ownership under a SQLite writer lock before unlinking a managed
file. A failed unlink leaves the queue entry available for retry.

## Canonical Source Deletion

Scheduled diary recaps record the original event IDs of all selected excerpts
in the summary and its evidence links. Withdrawal of any one source hides the
entire generated recap and clears every episode slice from that generation,
including slices on otherwise unrelated episodes. The next successful run
can replace it using the remaining eligible episodes. Rejecting or retiring
a diary also clears its slices. This does not remove user labels or notes.

Bulk source deletion takes the union of active and archived event IDs in the
explicitly selected connection or all-account scope. A short-lived opaque
preview token binds this scope and the sorted membership digest. Confirmation
rechecks both under the memory write lock. A stale or consumed preview returns
HTTP 409 before any operation is created. The approved event IDs are stored as
target references in the same transaction as the operation intent. Barrier
selection pages through these targets, including on startup recovery. Later
arrivals remain outside the operation. If retention has removed the original
L1 row, deletion recovers plugin replay identities from the archived payload
before withdrawing that copy.

Direct ingestion, derived L1 writes and pending cognition handoffs use one
admission decision. It records any applicable time-range blocks and reads
source withdrawals and the turn cutoff in a single transaction. Missing
identities create no reference and cannot match an ID such as `None`. After
turn withdrawal, only a finite acceptance time strictly later than the
cutoff can qualify. A derivation-only block preserves the eligible original.

The forget runner uses the same required source-owner registry during
selection and recovery. Any persisted owner claim must be finalized before
the operation can finish. A missing owner leaves the operation recoverable.

The chat forgetting coordinator owns the order of source withdrawal and session cleanup.
Its chat, outbox, memory and runtime transaction contracts and the clear result are defined in [forgetting ports](../../backend/src/magi/chat/forgetting_ports.py).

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

For plugin source batches the host hashes the connection-scoped source object
identity and the immutable source version into the business key. Clearing the
connection cache changes evidence handles, never the replay identity. Clearing
a source blocks the selected revisions while allowing a new version. Forgetting
an individual source item also blocks future versions of that object. Both
host digests can be checked before collecting the plugin output, without
knowing its event type. The L1 admission boundary checks them again under
the write lock. During withdrawal the stored immutable version supplies the
revision identity even if its evidence resource was already cleared.

Retained recall checks all candidate identities and context neighbors together
before releasing a page. The batch preserves each occurrence time, source
object, revision and historical scope. Any tombstone, applicable time barrier,
missing governance decision or clear generation change invalidates the result.
An undated occurrence is blocked when any time barrier exists. A correction
allows a historical reading only for that reference, never a current use of
the same evidence. Live plugin results still receive individual checks.

A lookup also binds the returned evidence to the active use context. Nested
and parallel reads contribute to the same in-memory dependency set. Subsequent
provider calls, tool dispatch after validation, and final release check the
original time, version and event identities again. A live source must still
be enabled and bound to the same connection, including a successful empty
search. This check never re-queries the provider. Derived results without
complete page-level lineage depend on the wider withdrawal and correction
revision, so an unrelated change may require a fresh lookup for such a page.
Authorization applies at dispatch and cannot retract a request already sent.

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

- A [chat turn link](event-facts.md#links-between-chat-turns) depends on all
  four original messages. A tombstone for any one of them removes the link
  in the barrier transaction, including when only an assistant message is
  deleted. A retained time-range block also removes the link. A full clear
  empties the index even with L2 disabled. Writes and reads check active
  corrections and withdrawals against all four sources. Reads also apply the
  current source scope and receiving model's privacy rules to the entire
  group. An unavailable or ineligible original suppresses the whole link.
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
  retired. Both paths erase the invalidated text, generated prose, prompts
  and descriptive fields. Only surviving evidence can support regeneration.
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
  Once derivative cleanup succeeds, the host withdraws matching source journal
  receipts, resources and pending payloads by exact event ID. When the L1
  commit precedes the source receipt, the stable revision digest identifies
  its pending copy. Withdrawal removes free-form batch diagnostics and
  selection details from affected coverage reports, marks coverage partial
  and preserves unrelated revisions. Assets still owned by a surviving
  revision remain available. The selected storage provider
  physically purges soft-deleted plugin L1 records and their satellite tables.
  These steps run before each durable page is acknowledged. A failure keeps
  the operation recoverable, and restarting retries with the same barriers.
  On upgrade, already withdrawn plugin records are reconciled from durable
  deletion references. Where both the source journal and the original L1
  record have already disappeared, the host cannot reconstruct a missing
  version identity from an opaque receipt alone. Existing barriers remain in
  force. The upgrade does not retroactively modify earlier backup files.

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
offer invalidated records. Experience withdrawal retires pending reviews,
the index reference and dependent drafts. The remaining direct originals
can still support independent annotations. There is no public seed queue.


Older databases may not retain complete provenance for names and procedural
skills created before source governance existed. Upgrade is intentionally
fail-closed: unattributable legacy names are not treated as independently
user-authored, and pre-governance procedural skills whose recorded attempt count
exceeds their recoverable source links are retired and rebuilt from newly
observed, fully linked evidence. This may discard rebuildable legacy learning,
but it prevents an old untracked source from surviving a later user deletion.

## Chat Recall Correction Boundary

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
