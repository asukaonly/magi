# Memory data portability

Settings offers a restorable vault and a readable export. Restoring a vault replaces the data in its manifest scope. A readable export lets the user inspect records that remain visible after corrections and deletions.

## Find the code and its test

| Change | Implementation | Focused test |
| --- | --- | --- |
| Add data to a restorable backup | [Vault manifest](../backend/src/magi/memory/portability/models.py) and [snapshot selection](../backend/src/magi/memory/portability/storage.py) | [Encrypted vault round trip in a fresh home](../backend/tests/memory/portability/test_vault_v2_roundtrip.py) |
| Change which records or assets a readable export includes | [JSONL writer](../backend/src/magi/memory/portability/export.py) and [field definitions](../backend/src/magi/memory/portability/export_fields.py) | [Export contract and removal of retracted content](../backend/tests/memory/portability/test_export_contract.py) |
| Change which ZIP containers and members can be extracted | [ZIP directory and member validation](../backend/src/magi/memory/portability/zip_container.py) and [manifest-bound extraction](../backend/src/magi/memory/portability/vault_payload.py) | [ZIP64, member bounds, and manifest checks](../backend/tests/memory/portability/test_preflight.py) |
| Accept a new database layout at inspection | [Staged database validation](../backend/src/magi/memory/portability/staged_databases.py) and [SQLite schema comparison](../backend/src/magi/memory/portability/sqlite_schema.py) | [Preflight](../backend/tests/memory/portability/test_preflight.py) and [vector schema](../backend/tests/memory/portability/test_vector_schema.py) |
| Change replacement or recovery after a restart | [Restore](../backend/src/magi/memory/portability/restore.py) and [recovery journal](../backend/src/magi/memory/portability/recovery.py) | [Interrupted restore](../backend/tests/memory/portability/test_restore_recovery.py) |
| Change what Settings displays or confirms | [Data Management](../frontend/src/components/settings/memory-data/MemoryDataManagementSection.tsx) and [operation state](../frontend/src/hooks/useMemoryPortabilityOperation.ts) | [Settings actions and progress](../frontend/src/__tests__/memoryDataManagementSection.test.tsx) |

## Package contents

The version 2 vault (`.magibackup`) includes persisted L0–L4 memory, date
archives, correction and forgetting records, managed memory assets, local chat
and attachments, personas and their growth and emotional state, personal tasks,
and uploaded avatars. The manifest records each payload's purpose, size and
SHA-256 digest. Password protection uses Argon2id and AES-256-GCM. Device
credentials, configuration, plugins, downloaded models, in-flight execution
and original external source files stay on their respective devices. A restored
record can refer to an unavailable source. The device-local plugin ingestion
journal and its resource cache are outside the vault. A completed plugin source
withdrawal purges the selected L1 copies and invalidated L3 text before a new
vault is created. The snapshot writer rejects vaults and readable exports while
an interrupted source withdrawal or a migration redaction still awaits recovery.
Restarting the service resumes this cleanup. Earlier vaults, independently
authored conversations and the external original are unaffected. Restoring an
earlier vault can restore its older state. This is logical removal, without a forensic disk-erasure guarantee.

New vaults also omit the cached `recalled_memories` and
`recalled_memory_summary` fields from the private copy of chat messages and
outbound delivery payloads.
The snapshot writer cannot authorize each preview against the destination's
future memory state. It removes both fields before hashing and packaging the
database, without editing live chat. This includes currently readable previews.
Restored messages retain their text, labels and attachments, but cannot use
the original citation snapshot for feedback. Readable exports omit chat storage.

The version 1 readable ZIP contains documented JSONL records and their
referenced managed assets. The user must explicitly select L0 to include
persisted attention. Restore accepts the version 2 vault format.

## Readable export visibility

If the snapshot contains sealed records, the ZIP is restricted to unsealed
active and archived originals, eligible manual entries and their managed
assets. It also excludes other messages in the same identified chat turn.
Aggregate, audit and profile fields can repeat details without complete
attribution, so the restricted package omits derived records and L0 even
when requested. The confirmation screen, package README and manifest
(`selection=unsealed_originals`) describe the reduced scope. Source counts
reflect emitted originals. A seal or release during packaging invalidates
the ZIP before publication. A full restorable vault preserves the source
records and seal state. Already exported copies remain with their owner.

The writer groups records under `l0/`, `l1/`, `l2/`, `l3/`, `l4/`,
`governance/`, and `archives/<date>/`. Each record carries `record_type`,
`schema_version` and `layer`. The same field definitions drive serialization,
`schema.json` and `README.txt`. Both the manifest and `schema.json` report
the number of records actually emitted in each file. Exposing a new database
field requires an explicit export contract and version decision.

- L1–L4 records include public source, category, time and status fields, source
  evidence and correction or forgetting lineage. Stable IDs link L2 aliases,
  mentions, claim references, location samples, place labels, experience
  members, seeds, seed evidence and chapters. L3 includes the field-sourced
  profile and evidence-backed self portrait. Scopes, selectors and event ID
  lists are JSON values. Archived payloads have explicit field lists.
- The writer omits soft-deleted L1 events, manual entries and L4 procedures
  with their source payloads, facets and traces. Manual entries and managed
  assets observe pending deletion, replacement and time-range barriers.
  Deleted archived L1 records are omitted. Governance files retain content-free
  forgetting markers.
- An invalidated L2 episode loses its exported membership and evidence.
  Only visible, active experiences whose members and field dependencies pass
  the withdrawal checks are exported. The experience record distinguishes
  user labels and notes from generated interpretation, records progress and
  rejection, and links to field sources in `l2/experience_dependencies.jsonl`.
  Hidden and invalidated experiences, their linked reviews, chapters and
  unshared covers stay out of the readable export. Stale seeds and their evidence are omitted,
  including user-created seeds with titles derived from an episode.
  L3 summaries and their evidence must pass source governance. Independent
  summaries retain their review decisions. Archived stale or retired summaries
  are omitted. Only emitted records can contribute assets and totals.
- Indexes, caches, projection progress, drafts, leases and background jobs
  stay outside the readable format. A private database may retain historical
  prose on an invalidated row. A vault preserves the row with its governance
  state. Readable export applies current visibility even to older rows and
  reserves space for JSONL expansion, reporting `insufficient_space` if the
  destination fills.

The complete vault retains active and hidden experiences, drafts, manual
decisions and their owned assets. Snapshot creation and staged restore both
discard queued, running, failed and ready review previews, including any
generated prose. A restored preview can never trigger another model request.
Pending cover reclamation and the Timeline object index are device-local.
The private copy preserves discovery and model preferences, feedback and
accepted reviews, and resets scan progress so the destination can rebuild
under current source permissions.

Before the v68 boundary, empty experience
domains can upgrade. Restoring a nonempty earlier format requires the
corresponding old application in an isolated directory. See the
[experience cutover](persistence-and-migrations.md#experience-cutover-at-v68).

## Storage bindings and snapshots

Full backup and restore require the active local SQLite chat binding. Readable
memory export can run with external chat storage. All three operations use the
selected L1 event store. An external L1 owner supplies its repository transfer
contract.

Snapshot creation holds the unified memory maintenance boundary, drains writers
and uses SQLite's online backup API. It checkpoints persisted L0 for a vault
and for an explicitly selected L0 export. It omits WAL, shared-memory and
journal sidecars. Retained vector blocks and their cleanup trigger are removed
from the private archive copy. Raw history-import content, speaker and message identifiers,
and source-file lists are redacted from the snapshot. Opaque batch-to-event
lineage supports later batch deletion. L2 frequency-admission counters and event
receipts are device-local. Snapshot creation and restore inspection clear them
in the private copy. Upgrading a live database preserves its counts and receipts.

## Vault restore transaction and recovery

### Inspect the package

Inspection first validates the ZIP directory and local headers, then bounds each
member and streams the declared files into private staging while checking their
sizes and hashes against the manifest. Once extraction succeeds, inspection checks
SQLite consistency, Alembic revisions, table layouts, and record counts. It switches the extracted databases
to rollback journaling before fingerprinting, so each staged database can
be verified as a single file even when the original ran in WAL mode.

Vault creation and inspection clear local vector caches in the private
database copy. For a model-specific SQLite index, preflight creates the named
layout in memory with the installed sqlite-vec extension and compares the
generated objects, including dimensions and partition. Active relationships
become eligible for embedding again. Archived and superseded relationships
keep their history with embedding disabled. Remote collection cleanup uses
the destination's generation journal.

### Confirm and replace

Confirmation accepts a canonical inspected candidate UUID, which becomes the
operation UUID. Repeated confirmations return the running operation or its
persisted receipt. A separate replacement starts with a fresh inspection.

The service writes the UUID and a `run` or `verify` stage to the content-free
ownership marker `service/memory-restore.pending.json`. The marker fences native
readers and HTTP work before Python replaces files. Both restricted worker
startups recover the Python journal before loading agents or plugins.
Verification requires the existing operation.

The engine creates an unencrypted owner-only safety vault under
`data/memory/backups/`, logical SQLite rollback copies and incoming sibling
stages on every target filesystem. User-selected backups and readable exports
can live outside the runtime root. Private snapshots, inspection candidates
and crash-recovery state live under `runtime/memory-portability/`.

The Python journal at `runtime/memory-portability/memory-restore.pending.json`
has a single owner. It stores the transaction ID, process owner, phase, target
identities, private artifact paths and integrity digests. Passwords, input
package paths, prompts and memory content stay out of this journal.
The engine syncs the journal before each cutover phase and removes SQLite
sidecars at the database boundary. An absent optional
category clears its target. Cutover leaves the automatic safety vault available.

### Recover and rebuild

An exception during replacement rolls back immediately. At startup,
`runtime_memory_restore_recovery` rolls back an uncommitted cutover before
`runtime_database_migrations` opens the databases. A registered transaction
can initialize and validate its own replacement in the same process.
Commit requires runtime validation and durable admission of index rebuild work.
After commit, recovery keeps the new files and removes plaintext rollback
artifacts. Completed receipts use format 2 under `service/operations/`,
omit backup paths and private content, and publish `data_epoch` separately
from the full-clear `content_epoch`.

A configuration-only runtime can restore data before a model is selected. Its
index work is deferred. At normal startup, the latest committed restore with
pending, running or deferred index work resumes rebuilding every layer,
independently of newer backup or export jobs. The restricted verification
worker leaves this work to normal startup. Completion updates the indexing
field of the committed receipt without reopening the replacement.
