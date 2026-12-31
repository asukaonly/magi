# History imports

[Product Configuration Guide](onboarding.md#onboarding-flow)

## Personal writing

The history-import path is a one-shot transfer rather than a continuous activity
source. The host owns the Markdown picker, preview, per-file inclusion, authorship
confirmation, progress, retry, deletion, and memory handoff. It accepts `.md` and
`.markdown` files or folders and presents the task as importing journals, notes, or
personal reflections rather than as a format-first workflow. Generic Markdown import
supports personal writing only: it never guesses message boundaries, speakers, or
participant identity from headings, colons, or timestamp-like text.

Each selected file becomes one authored document, so headings, date-like headings,
dialogue-shaped passages, and long sections remain structure inside that document and
never create additional import records. The preview renders Markdown structure such
as headings, lists, quotations, and code while leaving embedded HTML inert.

The selected file subset is durable across navigation and refresh. Before
confirmation, the user may append more Markdown files or another folder to the same
preview job. Existing inclusion choices remain unchanged, newly discovered files are
included by default, and exact duplicates are reported without being added again. A
different file that collides with an existing source name is rejected explicitly
instead of being silently merged. Clearing and choosing again remains a separate
destructive preview action. Platform-export previews do not inherit this generic
append behavior because their incremental and replacement semantics belong to the
source-specific importer contract.

The selection list stays compact, offers select-all and invert-selection actions, and
treats confirming the selected files as the declaration that their ordinary author
prose was written mainly by the user. Files dominated by quotations, saved articles,
chat exports, or other people's writing must be left unselected. Long-document vector
indexing may create internal retrieval chunks later, but every chunk remains attached
to the same parent event and is collapsed back to that event for product-facing
recall; chunks are not presented as imported content or separate memories.

## Chat archives

Chat archives require a dedicated source importer for a declared platform export
format. The history-import screen shows installed importers beside personal-writing
import and may offer installation in place when a supported importer is available
from the trusted registry. Installation and file selection are separate actions:
after installation, the user chooses the export file, selects conversations, previews
them in original order, and explicitly identifies which participant is themselves.

For importers that offer calendar filtering, choose an optional first and last
month in the displayed timezone. Both months count. A bounded import omits
undated messages. Files are still transferred in full to the connected service,
but only records within that range can enter preview storage. Use separate
non-overlapping month ranges to process large exports, including archives with
more than 100,000 records. Each selection must still fit the 250 MiB upload
budget. The later conversation checkboxes control memory processing. Unchecked
conversations remain in preview storage until their last referencing job is
removed. Confirmed scopes are fixed. Reopening the same file with a different
range creates another preview. Model processing follows the service's configured
providers and privacy rules, independently of local file parsing.

In large groups, search by the displayed nickname or the participant's message
sample. The first 20 participants and any additional selections remain visible
when collapsed. Check the sample before confirming an ambiguous display name.

The importer provides stable source, session, message, speaker, parent, order, and
timestamp semantics; the host owns identity confirmation and every memory write. An
LLM may analyze those normalized messages only after import and must not invent the
structural facts needed to create them. Generic Markdown continues to reject chat as
a supported scenario. The ChatGPT adapter accepts official data-export ZIP or
conversation JSON files as a one-time local import and links to the platform's export
instructions; it does not connect to the account or continuously synchronize it.
Large conversation lists remain complete and user-selectable within the bounded
preview contract, while the screen renders them in pages instead of mounting
the entire list at once. The product must fail explicitly when an export exceeds
that contract; it must never present an adapter-chosen recent subset as a
complete import.
If a later export only appends messages, Magi reuses the existing stable message
identities. If it revises the earlier order of a conversation, the UI must not
silently merge it; it explains that the earlier import should be deleted before
the complete replacement is imported. That explicit replacement workflow is
real deletion followed by a new import: deletion removes the old source and
derived memory without leaving a history-import replay barrier that would make
the replacement appear successful while silently skipping the same stable
messages.

## Confirmation and first chat

The guided first-context and first-chat return flows send `anticipate_recall`
on confirmation. This scheduling hint reserves a foreground opportunity on
the constrained auxiliary model before L1 can wake projection. It lasts up to
five seconds, with one renewal on quick readiness with imported records.
Failure or cancellation releases it. Leaving the guide needs no cleanup request:
an unused opportunity expires automatically. This hint grants no access, changes
no selection, and is never persisted. Ordinary imports omit it.

Confirmation prepares a bounded recent raw slice for first-chat context without
waiting for durable conclusions. The first-contact opening may use at most one
low-sensitivity detail from this explicitly selected user writing, must treat archive
text as data rather than instructions, and must not mention files, imports, memory,
or sources. Thin, private, or ambiguous material is ignored rather than forcing
personalization.

The import ledger supplies candidate IDs only. Opening excerpts use current
user-visible L1 content, verify authorship and enforce provider privacy rules
before truncation. Generic activity samples and their summary fallback exclude
history imports so they cannot bypass these checks.

The complete selection is then stored and submitted to the ordinary memory pipeline.
Reader-facing progress distinguishes original-text persistence from durable L2 queue
handoff: the product renders them as two labeled stages with independent counts and
never presents source-text saving as an aggregate import percentage. An import can
report that source text is saved while some records are waiting or need a retry
before memory processing accepts them. Neither state claims that assertions, graph
relationships, or portraits have already been derived.

A document has only one document-level time: common frontmatter date fields, a dated
filename, or file time as an explicitly approximate fallback. Body headings are
content, not a document segmentation or timestamp contract.

After files are selected, the onboarding footer becomes the single confirmation
action and cannot silently finish while the import is still waiting for confirmation.
An explicit discard action remains available. Once the recent raw slice is ready, the
footer changes to the normal completion action.

The first-chat preview reads `GET /api/memory/history-imports/{job_id}/events`.
It checks at most nine recent stored members of the confirmed job and shows
up to three records still visible in L1. It never reads withdrawn content from
staging or fills gaps with another job's records. An unconfirmed job returns
no records. Deleted or unknown jobs are unavailable.

When a user starts in the first guided chat and opens Sources from its source
catalog, that visit can return to the same conversation. Only a preview
confirmed in the open editor can trigger the return. General source browsing,
background progress updates and another conversation cannot create this
handoff. The handoff carries job and session identity, never the file text.
It exposes a verified preview in chat without submitting a question.

## Job recovery and progress

Import jobs are durable and idempotent for the same selected content, resume after
interruption, and appear after onboarding under Memory → Sources with progress,
retry, new-import, and whole-batch deletion controls.

Forgetting even an unrelated record can invalidate a running write. The worker
stops on an epoch change and retains the confirmed job and its progress for
explicit retry (`memory_changed_during_import`). It cannot infer deletion of the
batch from the epoch alone. Retry goes through the same deletion checks as
initial ingestion. Cleared and deleted jobs stay unavailable.

Deleting an import removes both its stored source events and memory derived from them
without modifying the original files. Clearing all memory removes the import jobs and
records as well.
After deletion, that job retains only a content-free deletion marker; its file
selection, participant choice, warnings, fingerprints, memberships, and orphaned
preview text are removed. Readers cannot see deletion markers. Job, source preview,
event and resume requests return 404, while repeat deletion remains idempotent.
An unconfirmed overlapping preview may keep the source
text needed for its own preview, but it has no authority to keep another job's
L1 or derived memory alive. Once confirmation commits a selection and participant
scope, that scope is immutable: repeated confirmation of the same normalized
payload is idempotent, while a different selection or identity is a conflict.

Reopening an import restores the saved job by ID. While it is ready or running,
the page polls for progress. Switching jobs or leaving the page ends that poll.
The editor and its parent accept updates only for the selected job.
If a progress request fails, the page keeps the last known job and offers a refresh.

The [import flow](../../frontend/src/components/history-imports/HistoryImportFlow.tsx) opens a session for the selected job. The [session hook](../../frontend/src/components/history-imports/useHistoryImportSession.ts) owns selection, confirmation and discard. It delegates uploaded files and provider discovery to the [source hook](../../frontend/src/components/history-imports/useHistoryImportSources.ts), and job restoration and polling to the [progress hook](../../frontend/src/components/history-imports/useHistoryImportJobProgress.ts). Run the mounted flow and parent
component tests from the repository root.

```sh
npm --prefix frontend test -- src/__tests__/firstContextHistoryImport.test.tsx src/__tests__/historyImportsSection.test.tsx
```
