# Imported history and authorship

The [import service](../../backend/src/magi/memory/history_imports/service.py) owns job selection, locks and recovery. The [preview reader](../../backend/src/magi/memory/history_imports/import_previews.py) owns importer admission and parser shutdown. The [processing worker](../../backend/src/magi/memory/history_imports/import_processing.py) saves raw records and hands them to memory.

[Memory System Design](../memory-system-design.md)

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
must never define message identity. Creating and extending a preview use the
same [source write](../../backend/src/magi/memory/history_imports/store.py)
inside the job transaction. Every submitted key must match the persisted
source facts before job membership can be committed.

Month-aware importers declare the IANA timezone that defines their stable
session boundaries. Optional inclusive start and end months are passed to the
parser before preview persistence. Host workers reject any undated or out-of-range
result in a bounded import. The scope and zone enter the job fingerprint while
individual record identity remains independent of that filter. This lets a user
return to one archive for a different set of months without duplicating events.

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
than inheriting user authority. The parser retains first-line indentation,
including immediately after frontmatter, so an indented code sample stays code.

For both documents and platform archives, the preview and quick-import counts
(`meaningful`) measure nonblank text. Language, length and acknowledgement words
do not decide whether writing matters. The opening reads only confirmed, visible
and shareable user events and uses the same structural authorship spans as L2.
It selects a contiguous passage of complete author lines within the excerpt
budget. Excluded spans cannot join two fragments into a new statement. The
model decides which, if any, of the supplied details warrant a greeting.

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

Each quick or background pass orders pending membership keys once, using
whole-session anchors for chats. The worker rechecks the selected job and
pending state when it loads each bounded page. Chat writes use the same
governed L1 guard and memory epoch for up to 100 events. The import ledger
then commits accepted and skipped rows together with the counter increments.
Only pending rows can advance. A crash before acknowledgement may replay
durable event identities without duplicating their contents. Projection
acknowledgements cover at most 40 rows. The worker checks for newly retried
projections under the job lock before marking the job complete.

History-import completion describes the importer boundary, not completed
cognition. Reader-facing counters distinguish source records durably stored in
L1 from records accepted by the durable L2 projection queue. A duplicate enqueue
is successful when the same stable event already has a projection job. Records
that were stored but could not be handed to that queue remain visibly retryable;
the import does not wait for assertion, graph, or portrait derivation before the
user can continue.

The job, progress and list responses use `projection_target_count` for the
queue denominator. Before confirmation it is zero. After confirmation it
counts selected user-authored records pending or stored in L1. Counterpart
turns and rejected raw writes are excluded. A stored user record with a
skipped handoff remains in the target so a retry stays visible. The store
derives targets for a page from persisted membership and speaker roles in
one grouped read. It caches only the counts and invalidates them on scope
confirmation, raw exclusions and deletion.

Platform-specific chat importers reuse the normalized history store and memory
handoff only after they supply explicit stable source, session, message, speaker,
source-order, parent-message, and timestamp semantics. The user identifies their
own participant identity in the host-owned confirmation UI; display names are not
identity keys. Counterpart turns remain non-cognitive L1 context, while confirmed
user turns follow the ordinary L2 assertion/graph/portrait pipeline. When a
confirmed `history_import.chat` batch runs L2 extraction, the pipeline hydrates
explicit earlier `parent_message_key` antecedents and bounded immediately
preceding same-session turns per batch event. The selected L1 repository reads
active imported turns for the same owner and session. The pipeline applies
model-egress policy, prioritizes direct parents, then orders the selected context
chronologically. Only resolved earlier targets can receive reply labels in the
Phase 1 prompt. No label confers user authority. Historical chat questions and requests retain conversational evidence scope. They can
prove what was asked, without establishing the answer as a personal fact.
Document authorship is independent of punctuation in the title or body, and
counterpart turns may provide bounded conversation context without receiving user
authority. An LLM may analyze normalized messages after import, but it must not
invent structural identities or decide who the user is.
Adapter speaker IDs are source-scoped by default before they become persisted
host participant IDs. Export-global scope is accepted only as an explicit
importer-format guarantee; host-reserved document identities are never accepted
from platform adapters.

Model recall preserves the imported speaker separately from the author of the
current chat. The role and display label come from the governed record. The Timeline
history reader shows them on imported records, including an explicit unknown
speaker state. It receives neither the provider account nor the speaker ID. A
source- and session-scoped author reference distinguishes equal display names.
Unknown authors remain unbound. An imported assistant never becomes the active
persona. The body can quote another person, so the speaker alone does not
identify the subject. Imported quotes remain historical evidence through
search, exact-reference reads and conversation expansion. Re-import and
withdrawal use the original identity and existing lifecycle.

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
