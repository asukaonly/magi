# Persistence & Migrations

Authoritative reference for how Magi stores data on disk and evolves
those schemas over time. If you are about to add a SQLite column,
create a new table, change an index, or reason about which database
file owns a piece of state — start here.

## Desktop background delivery storage

`<Tauri app_config_dir>/delivery/outbox.db` is a private producer database,
independent of the selected server's `data_dir`. `magi-delivery` owns schema
version 1, producer identity, per-destination stream sequences, pending payloads,
leases and retry deadlines. It uses an OS ownership lock, SQLite FULL synchronous
commits, DELETE journaling and secure deletion. Supported platforms use the same
owner-only filesystem protection as connection credentials. Queue capacity is
10,000 outstanding records / 64 MiB of payload, plus at most 10,000 stream
watermarks. Admission fails explicitly when capacity is exhausted.

Server delivery receipts and work items live in `runtime/runtime_trace.db`;
A plugin connection's first ingress epoch is its immutable host-issued UUID.
A clear request durably replaces that epoch in host-only
`plugin-connections/{connection_id}.ingress.json` before erasure. Settings
updates and stop/start preserve it. This metadata is separate from account settings:
the connection registry format is unchanged and needs no compatibility reader or
configuration reset. Runtime trace revision `v7` requires connection-scoped ingress records. Unscoped pre-v7 work is
removed because assigning it to one of several accounts would be unsafe; receipts
retain only identity hashes. Connection erasure removes payloads, and startup
retires any obsolete generations left by an interrupted clear.

Runtime trace revision `v8` adds `plugin_rpc_receipts` for connection creation and
settings-action start. Admission and response commits use SQLite FULL synchronization.
The journal stores an input hash (no request credentials), authenticated device,
data epoch, request identity, owner and bounded response. It permits at most 4,096
receipts and 64 MiB of results, with a 256 KiB per-result limit. It is not an execution
queue: losing the owner of a running attempt makes its outcome uncertain. New
attempt identities expire after 24 hours, so seven-day GC cannot enable a stale
request to execute again; results are retained for seven days. Lookup of an older
identity returns its retained result or an explicit expired outcome. Operator-reviewed
closure writes a completed rejection tombstone without replaying effects; it refuses
live attempts and preserves any already-completed result. The client releases its
saved identity only after the closure is confirmed, and a new execution requires a
separate user action. Connection
content clear and global chat/content clear erase private results while preserving
uncertain identity tombstones. Result recording cannot overwrite such tombstones.

Alembic revision `v6` creates `background_delivery_receipts` and ingress retry
columns/index and the work item delivery epoch. Admission uses a FULL synchronous
transaction for both receipt and payload. Receipts contain identity and a payload fingerprint, not a payload
copy. A reliable sender admits the next sequence only after confirming the prior
ACK. Advancing a stream therefore compacts its receipts to the latest fingerprint
and sequence watermark. Replaying that latest event returns the same ACK;
older stream positions are rejected without execution. No timer deletes a current
watermark. Event identity is scoped to its producer/epoch/stream position; an
event must never be moved to another stream or assigned a new sequence to retry.
There are at most 10,000 retained stream watermarks. Existing streams can advance
at that limit; new streams receive backpressure. Completed ingress payloads are
erased immediately and completed metadata is capped at 1,000 rows.
Failed background ingress work is retained until retried or explicitly cleared.
Full content clear removes receipts and queued payloads under the ingress barrier.
The gateway data epoch additionally invalidates offline work on clear/restore.
The next normal worker retires inbox work and receipts from replaced epochs before
recovering claims; restricted restore workers leave the inbox paused and intact.

Memory revision `v64_maintenance_indexes` indexes pending active graph embeddings, procedural breaker and retention deadlines, pending procedural traces, and episodic summary provenance.

## Saved picture stickers

Saved picture stickers are chat-owned files under
`data/resources/chat/stickers/<sha256-user-id>/`, separate from session/turn attachment
directories. Each bounded library has an atomically replaced `index.json` and
content-addressed PNG/JPEG/WebP/GIF files. The source attachment is copied only
after an explicit save request; sending creates another managed turn attachment.
Chat asset mutation serialization covers library writes and clears. Session
deletion and orphan-session sweeps leave the library intact; global chat/content
clear erases it. Removing a library entry does not erase pictures in existing
messages. See `conversation-rhythm-architecture.md` for controls and limits.

## Async SQLite lifetime

Projection repositories only read and write migrated schemas. Profile and portrait
queries must never run DDL. The memory clear-generation singleton is installed by
the migration chain; a missing singleton fails explicitly instead of resetting its
generation to zero. Bootstrap must migrate even when memory layers are disabled,
because destructive clear and recovery still depend on that durable fence.

The composition root supplies the same `UserProjectionRepositories` to API
reads, derivation jobs, chat prompt assembly and the opening dialogue. Prompt
services receive repository methods and a subject-invalidation signal; they do
not infer a database location from L2 or construct their own SQLite repositories.
Durable source revisions and clear generations still gate projection freshness.

The shared helpers in `magi.core.sqlite` own connection creation and closure
through cancellation. Cancelling an awaiting coroutine cannot interrupt SQLite
work already running in its worker thread. An interrupted open therefore waits
for the connection result and closes it; context exit waits for pending work and
closure, including repeated cancellation. Shutdown must not report completion
while these operations can still create or update database files.

Ranked search and prompt assembly group sequential reads in
`magi.core.read_session.read_session`. Prompt readers close when assembly ends.
Dispatch rechecks evidence against current data after that session has closed.
Each storage adapter owns its readers within the requesting task. SQLite keeps
up to eight idle `readonly` handles per session. It enables query-only mode,
checks the file identity on reuse, and ends each short read transaction when
the repository returns the handle. Consumers must exhaust or close result sets
inside each borrow. New commits are visible to subsequent authorization reads.
Nested borrows, writers and child tasks use independent handles. An interrupted
read retires its handle and cancellation waits for all session readers to close.

The persona editor reads existing relationship data under
`sqlite_read_only_scope()`. This task-local constraint opens existing SQLite
files in URI read-only mode with query-only enforcement even for default
profiles and child tasks. It bypasses ambient pooled handles, cannot create
a missing database and leaves concurrent chat writers outside the scope.
Provider-owned non-SQLite reads still require their normal read-only ports.

History-import progress, preview details, scheduler status and job-history queries
use the shared `readonly` profile. Reads retain the database's existing journal mode and use
the workload's busy timeout during a final WAL checkpoint. Write profiles own
journal-mode changes and apply a separate bounded retry policy to that operation.

## External relational connection boundary

The L1 `MemoryEventRepository.append` boundary commits the event, embedding
state, pinned source payload, source facets, text index and session preview
atomically. SQLite acquires its write transaction before looking up an existing
event or allocating a session sequence. Duplicate identities return the original
event and sequence, including after soft deletion. An interruption rolls back
the sequence and all side records; embedding work is scheduled only after a
confirmed new insertion. Point and filtered reads decode database values into
`MemoryEventRecord`; point reads explicitly select raw, active or user-visible
scope. Evidence lookups exclude deleted events while maintenance identity reads
retain their turn, source and replay identities. Batch hydration preserves caller
order and session windows retain user filtering. Source-facet reads return typed
values; each facet rebuild page holds a write transaction from source selection
through publication, so deletion cannot race between those operations. Counts,
source summaries and retention pages share the repository boundary. The selected L1 storage plugin owns embedding-state publication and full-clear
transactions through the same repository contract.

Selective deletion resolves event and vector identities through the repository,
then removes vectors under the memory service's mutation guard before committing
the source tombstone. Physical purge selects only tombstoned events and repeats
that condition inside its write transaction before removing any side records.
Passing an active event ID to purge cannot delete its payload, facets, text index,
chunks or vectors. Raw deletion selectors intentionally retain hidden identities
so interrupted forgetting can resume.

Pinned capture-time payloads and the durable cognition handoff ledger also use
the event repository. L2 reads the frozen payload rather than a live source;
retry timing and acknowledgement are persisted beside the canonical event.
SQLite payload I/O uses the shared cancellation-drained connection boundary.

### Storage plugin selection

SQLite is the bundled `storage-sqlite` plugin. MySQL implementations, migrations,
and database drivers live in the companion `magi-plugins/plugins/storage-mysql`
package. The host has no MySQL driver dependency or database-kind factory.
`runtime_storage_plugins` loads selected packages before recovery and domain
startup; `StructuredStorageModule` injects their typed repository ports.
The backend type gate checks the SDK storage models and ports together with
their host consumers so extracting a contract cannot erase its static types.

A storage session can opt into specific search operations with the typed
`StorageOpened.capabilities` field. SQLite advertises `event_search_v1` for
`memory_events` and binds a separate `event_search` dispatcher. The event proxy
only exposes this port when the session offers it. The base `events` operation
list remains independent, so providers can implement their own query plans
incrementally. A failed advertised operation propagates as a storage failure.
It never redirects a read to a different database.

The scoped query port resolves imported chat parents and adjacent turns in one
read using `query_import_context`. Both selectors are exact and restricted to
the active imported chat rows in the requested session and owner. Sessions
offering only the base port use bounded `query_events` pages within that scope.
A failed scoped read propagates to the caller.

The independent optional `event_retention_v1` capability accepts a bounded
set of exact active-source digests and retires only matching compressible
rows. It also provides a separate physical space reclamation operation.
SQLite offers both. A provider without this capability retains its normal
identity-preserving soft-delete behavior. See [retention ownership](memory-system/retention.md#retention-ownership).

Within the process, an `event_search_v1` session can also supply a
`LocalHistoryReader`. The bundled SQLite plugin binds this narrow reader to
its selected event repository. Every call verifies the live session. The
reader offers `scan_history_inputs` with the same validated fields as
`scan_event_history`, [read-local byte and child evidence](memory-system/event-facts.md#reading-personal-history),
and separate change stamps for local index maintenance. No database handle
or write operation is exposed. Remote
providers still use the validated storage protocol and its finite operation
list. Local projection stamps are absent from that list.

Scope-aware FTS receives exactly one filter family. Chat uses inclusive event
ranges and owner history uses a half-open interval, connection, seek position
and snapshot watermark. The selected provider applies these filters before
deciding whether to relax an expression or limit the result. Host-only policy
still filters originals before release. Providers offering only the base port
control lexical relaxation and can require additional reads to resolve the
full scope. Keep production-path validation through the provider session in
`backend/tests/memory/l1/test_provider_search.py`.

The same optional port offers `scan_source_facets` for aggregate reads.
The provider applies the typed event scope and watermark, advancing in
`(facet_name, normalized_text_value, source, event_id)` order. It may repeat
an original across aliases. The host owns authorization, deduplication and
[aggregate coverage](./memory-system/retrieval.md). A provider with only
the base facet lookup can certify a bounded, exhausted prefix.

The current selectable domains are `chat`, `memory_events` (L1), and `channels`
(including outreach). Other memory projections, vectors, runtime traces, identity,
scheduler and service authorization retain their existing owners. A storage
plugin does not gain control of those databases or of host files. Chat assets,
workspace preferences and trace enrichment remain host services.

Install and trust the MySQL package through Extensions, create and enable a
connection, and supply its host, database, user and password in that connection.
Passwords use the connection credential store. Remote hosts require verified TLS;
only loopback test connections may disable TLS. Drivers use bounded pools, disable
local infile and never retry an uncertain write. Provision a dedicated empty
MySQL database with privileges for its tables, indexes, migrations and triggers.

Select the connection in the server's `config/agent.yaml` while stopped:

```yaml
structured_storage:
  chat:
    connection_id: conn_0123456789abcdef0123456789abcdef
    provider_id: mysql
  memory_events:
    connection_id: conn_0123456789abcdef0123456789abcdef
    provider_id: mysql
  channels:
    connection_id: conn_0123456789abcdef0123456789abcdef
    provider_id: mysql
```

The ID is the connection's actual ID from Extensions. Omitted domains or `{}` use
the built-in SQLite connection. Database credentials and addresses never belong
in this selection document. Selection is startup-only; active or durably bound
connections cannot be disabled, reconfigured, removed, or have their packages
replaced through normal plugin lifecycle actions. Unselected connections can be
configured without opening a database.

For an existing center, stop the service, configure the destination, then run
one command for each domain being moved:

```bash
python -m magi.bootstrap.storage_transfer --root /absolute/magi-root --domain channels
python -m magi.bootstrap.storage_transfer --root /absolute/magi-root --domain memory_events
python -m magi.bootstrap.storage_transfer --root /absolute/magi-root --domain chat
```

Use the server's Python environment with the installed SDK and plugin dependencies.
The command holds the exclusive worker lease. It locates the source by its durable
connection binding, exports a complete logical snapshot, imports in one destination
transaction, verifies the logical digest, and activates the destination. It leaves
source data intact. Selecting `{}` and running the same command moves back to
SQLite; an occupied destination requires `--replace-target`. Keep the original
connection available for remote-to-remote migration. Changing its database address
would invalidate the recorded source identity and is rejected.

Binding files under `data/chat/`, `data/memory/` and `data/channels/` record a center
identity, plugin/connection/provider identity, contract version, and pending transfer
intent. Interrupted transfer blocks normal startup. Rerun the same command and
flags to verify or resume the exact intent; it never replays deliveries or tool
effects. A foreign center cannot claim a populated MySQL owner.

Existing pre-plugin version-1 bindings require an explicit offline metadata upgrade.
Configure the same physical database through its plugin connection and run the
command for each domain with `--adopt-current-binding`. It validates the old identity,
opens without schema migration, verifies a complete snapshot, and retains the
center ID. Wrong owners and unfinished old transfers are rejected. This is an
operator migration, not an automatic runtime compatibility path.

## Runtime SQLite layout

Personal commitments live in `RuntimePaths.personal_tasks_db_path`
under the app-owned data directory. The `personal_tasks` Alembic target owns
`personal_items` and `personal_item_changes`. The Python personal-task service
is their sole mutation owner; the gateway proxies its authenticated product API.
Current structured fields and the Markdown body are saved with the mutation
receipt in one transaction. Optimistic versions reject stale writes, and scoped
request hashes make retries idempotent. Body revision hashes in change history
avoid copying the complete Markdown into every progress response.

Deleting an item scrubs its current content and change content, while retaining
content-free mutation/deletion receipts to prevent delayed retries and source
replays from recreating it. Project deletion requires an explicit cascade. Full
user-content clear seals admission and uses the same store cleanup; original
chat and source records retain their own deletion scope. Reminder registrations
are derived in the existing scheduler and reconciled after commits and restart.
The format-v2 personal backup includes this database and its tasks when present.
Readable memory exports only cover the memory layers and their managed assets.

Migration `personal_tasks/v2_attention_watches` adds explicit watch definitions,
capture cursors, prepared results, content-free mutation receipts, and rolling
model-attempt receipts to this same database. The personal-task lock and clear
generation also own watch mutations. Full clear removes watch definitions,
results and attempts while retaining request hashes to prevent resurrection.
Source forgetting invokes a composition-injected cleanup before the durable
forget operation finishes; both persona thoughts and watch results derived from
those event IDs are scrubbed and compacted. Read-time evidence hashes and memory
governance revisions reject changed or corrected evidence. Notifications contain
only a generic label and a watch ID; results are read through the governed owner.

Migration `personal_tasks/v3_watch_progress` separates the L1 ingestion
position, rolling attempt time, checked time and remaining backlog.
An active watch with pending coverage may retain citation IDs and digests
in `evidence_json` to reopen the originals. No proposed text is persisted.
Forgetting those IDs invalidates pending evidence as well as finished results.
`updated_at` on an active definition marks the start of its current grant.
A historical capture position cannot identify a unique repository sequence.
Upgrade therefore rescans only active windows from their existing start,
within existing budgets. An earlier negative batch can be reevaluated once.
Completed results, paused definitions and request and attempt receipts remain
intact. All later create, edit and resume operations bind a fresh high-water
sequence. Downgrading restarts capture-time scanning at the current grant.

`personal_tasks/v4_watch_sources` saves per-source digests over the connection
ID, revision, plugin and source identity at creation or explicit edit.
Connection-free originals need no binding. No previous label alone can grant
access to a connected account. Existing connected watches therefore require
an edit to select the source again. Pending or completed results without
verifiable bindings cannot be delivered. A downgrade discards these digests.

Runtime-trace migration `v10` moves notification-center rows from the old
`default_user` owner to the canonical `local_user`; all notification producers
and the center feed use that canonical owner.

All runtime data is rooted under `RuntimePaths.base_dir`
(`~/.magi` in the desktop product). Tests and maintenance code may inject a
different `RuntimePaths` instance, but the shipped Settings UI does not
currently support moving an existing runtime directory. The runtime keeps
state across multiple SQLite files, grouped by lifecycle ownership:

The runtime root is a private operating-system account boundary. Before the
desktop host opens logs or starts Python, it creates or repairs the complete
`~/.magi` tree so only the current account can access it. On Unix-like systems,
directories use owner-only access and files use owner-only read/write access
while preserving the owner's executable bit where required. On Windows, the
tree uses a protected access policy for the current account and the operating
system. The Python worker repeats the Unix protection when it starts outside
the desktop host.

The native protection implementation lives in the Tauri-independent
`crates/magi-platform` leaf crate. Hosts share these OS checks without depending
on each other's UI or lifecycle implementation.

The independent server uses the explicit `data_dir` in its configuration and
passes it to Python as `MAGI_HOME`. The server and Python worker hold separate OS
leases in `runtime/server.lock` and `runtime/worker.lock`; these files carry no
credentials and may remain after a normal or abnormal exit. File existence is
not evidence of a running instance; ownership is determined by the OS lock.

Startup rejects a runtime root or descendant that is a symbolic link, Windows
reparse point, externally hard-linked file, or an entry owned by another
account. It fails before normal runtime startup instead of following the entry
or weakening an external target. This policy applies only to the Magi-owned
runtime root. User-selected workspaces, repositories, photo libraries, and
other external source directories are never traversed or modified by it.

Center authorization lives in `service/server.db`, owned exclusively by
`crates/magi-gateway/src/auth/storage.rs`. Schema version 1 contains the stable
server identity and client names, creation/revocation times and SHA-256 hashes
of high-entropy device credentials. Raw credentials are returned only at
pairing. Schema version 4 adds a persistent Ed25519 private key to `server_identity` for
credential-free route proofs. It stays in the protected service database; only
the public key is exposed. Migration generates it once without changing server
or client identities. A newer `user_version` fails closed. The CLI uses a same-account,
permission-protected Unix management socket rather than modifying an active
service database directly.

Pairing grants, access sessions, desktop OS-owner sessions and resource tickets
exist only in process memory. Pairing grants expire after 30 minutes; access
sessions after fifteen minutes; owner sessions end with the host process.
Service restart preserves client authorization but requires fresh access
sessions. Revocation persists and also invalidates existing resource tickets.
Raw credentials and ephemeral tokens must not enter SQLite, YAML, logs,
backups, chat payloads, memory records, or plugin state. `service/server.db` is
outside memory portability and business-data restore ownership.

Native L1 and shared-memory read indexes belong to the Alembic migration chains
(`v5_gateway_read_indexes` and `v53_gateway_read_indexes`). The Rust gateway
never creates schema objects at startup. This keeps production snapshots equal
to the schema used by restore validation; an index outside that contract can
otherwise make a newly created backup impossible to restore.

### Vault restore transaction and recovery

Restore recovery runs before database migrations. The service ownership marker
fences other readers during replacement. The Python journal controls rollback
and commit of the staged databases and managed files. See the
[vault restore procedure and recovery tests](./memory-data-portability.md#vault-restore-transaction-and-recovery).

### Database file ownership

| File | Owner | Holds |
|------|-------|-------|
| `data/chat/chat.db` | chat | sessions, session-creation idempotency mappings, turns, durable root-turn execution budgets, visible messages, append-only model-context events, current context surfaces, deduplicated system/tool epochs, model-call boundaries, attachments, per-turn context-usage snapshots, canonical message-to-asset and message-to-code-delegation ownership, private attachment/code-delegation cleanup registries, named boundary summaries, user-turn delivery checkpoints, retryable assistant-memory projection intents, interrupted global-clear intent, permanent cleared-session and cleared-message scopes |
| `data/memory/l1_events.db` | memory L1 + L1-projected chat sessions | normalized event log, embeddings, FTS, entity links |
| `data/memory/memory.db` | memory L0 / L2 / L3 / L4 | short-term attention checkpoints, grounded Claim/evidence/entity-reference ledgers, exact L2 projection attempts and outcomes, knowledge graph, ToM, correction history, stable context identities, summaries, procedural skills |
| `runtime/runtime_trace.db` | runtime trace | canonical run manifests/events, versioned plans, normalized spans / llm calls / tools, plugin ingress events |
| `runtime/llm_usage.db` | llm | per-request usage + cost telemetry, daily rollups, pinned daily FX reference rates, deduplicated dispatches by task and branch, and cache write durations (v4) |
| `data/app/persona_registry.db` | personality | personas, active persona, source-linked reference dossiers for generated personas |
| `data/memory/behavior_evolution.db` | personality | historical task interactions, category statistics, and behavior profiles; no runtime collection or inference |
| `data/memory/emotional_state.db` | personality | emotional state KV + events |
| `data/memory/growth_memory.db` | personality | milestones, relationships, personality evolution, evidence-backed persona thoughts and bounded reflection attempt receipts |
| `runtime/scheduler.db` | scheduler | schedules, execution history, source sync jobs |

| `runtime/bootstrap_state.db` | bootstrap | completed revisions, content fingerprints, attempts, and errors for versioned startup work |
| `runtime/message_queue.db` | runtime | runtime command queue, stable user-turn deduplication, command rollups, plugin/source full-clear checkpoint, pending service full-clear transaction |
| `runtime/plugin_sources.db` | sources | per-connection checkpoints, accepted object versions, memory receipts and source coverage |
| `runtime/background_tasks.db` | runtime | background-task rows and event history, stable task-level execution budgets, privacy-minimized tool-effect intent/completion records, plus recoverable terminal-completion snapshots with frozen outreach intent/body |
| `runtime/permission_rules.db` | runtime permissions | trust and permission rule state |
| `data/channels/channels.db` | channels + outreach | external channel session mappings, binding preferences, delivery receipts, notification cursors, proactive-outreach outbox and delivery log |
| `data/identity/identity.db` | identity | external channel identity to canonical user mapping |
| `data/batch/batch.db` | batch | batch job and item manifests |

Scheduler v7 disables user agent plans with caller or workspace information
in mutable inputs and removes their scheduler bindings. Keep the definition
and execution history for inspection. Recreate affected plans from an
authorized conversation. Desktop plans without an attached conversation and
system schedules retain their timing.

Scheduler migration `v3` adds content-free creation receipts keyed by the client
schedule identifier. A request fingerprint prevents identifier reuse with a
different payload. Receipts survive schedule execution, deletion, and user-data
clear, so delayed retries cannot resurrect completed work; they contain no
prompt or metadata text. Schedule read revisions use the definition's
`updated_at` value. Runtime job binding changes leave that revision unchanged;
conditional definition writes compare it inside an immediate SQLite transaction.

Batch migration v3 removes the timer that could conflict with durable task
ownership. It retains item evidence, attempts and decisions. In-flight items
without reported outcomes move to review. Completed manifests remain closed.
A resumable manifest requires a scoped owner, session, root and inline prompt.
Those manifests pause for explicit resume. Incomplete plans and unsupported
handlers fail closed. Former skill names remain historical metadata only.
Downgrade restores columns without reviving leases or granting approval.

### Versioned startup work

The shared-memory revision `v50_profile_fact_descriptions` removes only the exact
obsolete profile-settings diagnostic template from assertion `natural_summary`.
It preserves other retained wording, semantic values, evidence, lifecycle and
timestamps. New settings writes no longer create that diagnostic, so no runtime
source-name exception or old-format fallback is required.

The revision `v51_portrait_prompt_contract` adds a persisted prompt contract
version to the portrait cache. Existing rows retain their text and receive
version `0`; the migration initially required a successful rebuild to record
version `1`. The current host-resolved wording contract requires prompt version
`2`, using the same persisted field without another schema migration. Older
prompts are ineligible for model-context fallback,
including when L2 or profile reads fail. Current-contract caches still follow the
existing last-successful-result policy on transient failures. This version is
independent of the UI item shape, assertion lifecycle and source revisions.
The same migration clears the rebuildable `user_profile_projection` cache so
unchanged source highwaters cannot preserve values decoded under the previous
generic JSON rules. Retained assertions, evidence and portrait prompt text remain
unchanged; subsequent reads rebuild profile fields with their trait-specific
value contract.

Claim-backed assertion wording has a separate, explicit recovery boundary:
`magi.memory.l2.assertions.summary_recovery.recover_assertion_summaries` accepts
between 1 and 100 exact assertion snapshots (`assertion_id`, `expected_updated_at`,
`expected_summary`) and defaults to `dry_run=True`. It never scans or repairs an
entire memory database automatically. Under one write transaction it checks live
assertion state, active immutable Claims and projection receipts, authoritative
entity identities, routed semantic values, supporting and antecedent evidence,
source deletion/forgetting barriers, user corrections, and completed source
projection jobs. A stale snapshot, unresolved name, conflicting support, or a
competing projection refuses the affected item.

A committed repair replaces only `natural_summary` and the assertion's
`updated_at`, appends an `assertion_summary` recovery receipt, invalidates L3
insights linked by dependencies to those exact rebuilt assertions, and advances
the affected subject revision. L3 invalidation removes stale search entries while
preserving existing insight content and user review states until rebuilding.
Only current or already stale dependencies are eligible; retired, rejected and
deleted insights are excluded. Unrelated insights remain unchanged. Claim bodies,
evidence, negation, temporal cues,
confidence, promotion, correction and forgetting state remain unchanged. The
revision makes stale profile and portrait caches ineligible immediately; normal
reads rebuild them even after an interrupted recovery.

Explicit L3 wording recovery requires every original dependency to be an
assertion. Mixed assertion/edge dependencies fail closed and remain stale, so a
wording repair cannot drop an edge's correction or forgetting dependency.

Operators can rebuild the affected profile and portrait immediately through the
existing handlers:

```python
from magi.memory.l2.assertions.summary_recovery import (
    AssertionSummaryRecoveryRequest, recover_assertion_summaries,
)
from magi.user_profile.correction_derivation import UserProfileCorrectionDerivationHandlers
from magi.memory.l3.correction_derivation import L3CorrectionDerivationService

# Build these snapshots from a read-only inspection of explicitly selected rows.
requests = [AssertionSummaryRecoveryRequest(assertion_id, updated_at, natural_summary)]
preview = await recover_assertion_summaries(db_path, requests=requests, language="zh")
# Apply the same inspected snapshots after reviewing the preview.
result = await recover_assertion_summaries(
    db_path, requests=requests, dry_run=False, language="zh",
)
handlers = UserProfileCorrectionDerivationHandlers(db_path=db_path, l2_store=l2_store)
insights = L3CorrectionDerivationService(db_path=db_path, l2_store=l2_store)
for subject, revision in result.subject_revisions.items():
    job = {"target_key": subject, "target_revision": revision}
    await handlers.rebuild_profile(job)
    await handlers.rebuild_portrait(job)
    if result.l3_summary_ids:
        await insights.rebuild_subject(
            subject, expected_revision=revision, summary_ids=result.l3_summary_ids,
        )
```

This operation needs no model call when the retained Claim, evidence and entity
resolution already describe the correct proposition. It repairs derived text,
including summaries previously generated from entity IDs, without rewriting
immutable Claims. A mistranslated Claim requires the versioned original-event
extraction workflow under extractor contract 7; it must retain source, deletion,
forgetting, correction and exact task-lease barriers. Summary recovery and route
reprojection are not substitutes for that workflow.

`runtime/bootstrap_state.db` is the central ledger for bounded startup work
whose result can be reused across launches. Each step owns a stable ID, an
explicit revision, and an optional content fingerprint. The expected revision
stays in code; the ledger records only the last successful revision and source
fingerprint plus the latest attempt state.

The ledger follows these rules:

- unchanged successful steps are skipped without rewriting their target store
- a new revision or content fingerprint triggers the owning step
- success is recorded only after the work completes
- failure preserves the last successful revision and records the failed attempt
- work interrupted by a dead process is reclaimable on the next launch
- a live second process cannot execute the same step concurrently

The ledger does not replace per-database Alembic revisions. Schema versions
remain inside each owned database so restoring or replacing one database cannot
be hidden by a global bootstrap record. Crash recovery, process-local bindings,
and other every-launch work also remain outside the skip mechanism.

Source sync resumes from the connection and source checkpoint in
`runtime/plugin_sources.db`. Each accepted object version has a memory receipt
that allows redelivery after restart without publishing the event again.
Scheduler attempts live in `source_sync_jobs` in `scheduler.db`.
An older installation may retain `runtime/source_state.db`, a retired
fingerprint cache. Startup and synchronization leave that file untouched.

The source sync history API projects this existing ledger per connection and
source, with a bounded page size. Failure category and service platform are stored
under `stats_json.failure`; original bounded error text stays in `error`. Permission
failures are terminal for that job, while transient failures retain bounded retries.
Worker IPC preserves permission failures as typed errors rather than requiring the
host to parse exception messages. No duplicate error-history table is maintained.

Source pagination is part of scheduler truth. When a completed source batch
reports more source data, `scheduler.db` records the parent success and admits
the next queued job plus execution row in one transaction. A failed
continuation insert rolls back the parent success instead of leaving a
successful record with unqueued source data.
Each continuation carries the parent's explicit connection identity and sync
request, keeping normal sync and backfill on the same connection and checkpoint.
A missing connection identity rejects the continuation within that transaction;
it is never inferred from a plugin name or another available connection.

A destructive full clear treats scheduler configuration and scheduler content
differently. It preserves system-owned schedules and each source's cursor,
watermark, and binding, while deleting user-created agent schedules, their
runtime jobs and target state, every execution-history row, and every queued or
running source-sync job. Remaining target state keeps progress fields but loses
error and statistics payloads. The scheduler applies SQLite secure deletion and
truncates its WAL before reporting that this store has been cleared, so removed
prompt, result, error, and statistics text is not left in database sidecars.

A full clear applies the same physical-cleanup rule to every SQLite store from
which it removes user content. After writers are quiesced and logical deletion
commits, the owning boundary rebuilds the database from live rows and truncates
its WAL before success is reported. This covers shared memory, runtime traces,
LLM usage, background tasks, batch manifests, channel conversation state,
scheduler history, chat, the runtime command queue, and learned persona state.
Configuration rows intentionally retained by the product remain live; deleted
payload bytes must not remain in free database pages or SQLite sidecars.

The independent server coordinates crash recovery with
`runtime/full-data-clear.pending.json`, using shared native marker primitives
from `crates/magi-platform`. The marker contains only a version and opaque
transaction ID. It is atomically published and synced before destructive work;
one valid transaction-named temporary file can recover an interrupted write.
Invalid names, multiple candidates and filename/payload conflicts fail closed.

Native database handles own bounded maintenance permits. Closing the gate
rejects new native reads/writes and waits for existing handles, even when their
HTTP caller has disconnected but a blocking task is still running. The server
then stops its normal worker and launches a recovery worker with the pending
transaction ID. Python adopts that ID before queue recovery and suppresses
ordinary agents, collectors and background work. Only the supervisor invokes
the internal full-clear implementation. A failed clear keeps the marker and
business gate closed; the same operation can be retried or recovered on restart.

Python clears its pending queue row and truncates its WAL after its own phase
succeeds. The supervisor stops the recovery worker, then asks the
[log owner](../crates/magi-server-runtime/src/logs.rs) to truncate the current
files and backups in place. Unexpected directory entries fail the clear.
After log cleanup the server persists content-free completion/count records
in `service/operations/` and removes the pending marker. A completion record survives an ambiguous HTTP response and
makes the same operation ID idempotent. If the process exits after completion
publication but before marker removal, startup finishes the marker removal
without repeating the clear. The completed operation also becomes the durable
business-data epoch. Center identity and paired devices remain unchanged;
private resource tickets are invalidated. Normal workers restart only afterward.

Client cache and desktop-log cleanup are device-owned. The connection integration
must compare the center's data epoch and clear stale local state before allowing
interaction; an offline device cannot hold the center's completion hostage.
The previous desktop-coordinated UI flow is being replaced alongside the local
service-host migration.

Plugin- and source-owned user content uses the same full-clear generation stored
by the runtime command queue. `runtime_plugin_user_content_clear_state` records
only the latest generation whose plugin/source hooks may be treated as applied;
it is not the global clear completion record and does not create a second
generation stream. It advances only at the surrounding clear's success edge.
The checkpoint remains behind when any hook fails, the clear
is cancelled, a later global clearer or diagnostic-log erasure fails, or source
collection cannot be resumed safely. Collection is started in a non-claiming
paused state before the checkpoint write and released only after that write
succeeds. Startup detects a pending shared generation after plugins load and
fails closed before collection or other plugin ingress starts; plugin-only
replay is not allowed to claim completion for the cross-store clear.
Configuration, credentials,
connected-account state, and source cursor/watermark are intentionally retained;
plugin hooks delete only their locally retained raw, derived, pending, and
temporary user content.

The stable-context migration converts legacy free-text correction scopes into
typed local identities. Scoped relationship IDs and uniqueness are rebuilt at
the same boundary, and all version, correction, dependency, snapshot, profile,
and portrait references are rewritten together. Malformed scopes are isolated
instead of becoming global. Alias collisions retire losing current claims and
invalidate affected derived views so they can be rebuilt from the surviving
governed records.

Relationship correction side effects are stored separately from mutable
relationship rows. This lets revert restore only the state still owned by the
correction and preserve evidence added after the correction was created.

Each subsystem owns the schema for its own file. There is no
cross-file foreign-key enforcement.

The historical behavior database keeps its registered schema and runtime path
for explicit learned-state clearing. Normal persona initialization and chat
processing neither read nor update its behavior records. Clearing removes all
three historical tables' rows and securely compacts the existing database; it
does not create a missing database or remove the database file. This deletion
responsibility does not reintroduce a behavior-learning execution path.

Persona registry revision `v2_identity_revision` initializes each row's `identity_revision`
from its exact prior `updated_at`. Existing journal entries keep their original
version and provenance. Older invalid revisions remain invalid. Configuration
updates keep a separate optimistic version even for a display-only change.

Persona registry revision `v3_shared_presets` adds `translations_json` and
normalizes only the four known language-specific builtin seed keys. Active
selection, then explicit edits, then the original unsuffixed seed determine
which live row remains managed. A second live row becomes an independent local
persona. Tombstones retain the common preset key. Registry slugs, IDs, edits
and all other stores stay in place. The first sync attaches translations
without invalidating journals. This ownership migration is forward-only.
Restoring the pre-upgrade registry requires its backup.

Registry revision `v4_presentation_overrides` adds `personas.presentation_json`.
The localized name and card description maps and shared avatar hold only
display overrides. Empty defaults leave existing seed ownership, prior content
edits, timestamps and stable IDs unchanged. The registry projects a view on
read and applies overrides in the same transaction as the editor revision.

The persona registry stores reference research separately from the runtime persona
configuration. `persona_reference_dossiers` is keyed by stable `persona_id` and
keeps the canonical reference fingerprint, grounding status, structured evidence,
source metadata, coverage, contradictions, and unknowns as one validated JSON
document. It does not store fetched page bodies. Builtin, original, and private-
person personas need no dossier row. Repeated onboarding creation with the same
persona ID may refresh the dossier without creating a second persona.

The runtime command queue provides durable **at-least-once handoff through chat
agent admission**. Publishing a user message to the process-local bus does not
acknowledge its command. The command remains claimed until the task-agent
manager has either admitted that exact delivery attempt or recognized it as an
already admitted or superseded attempt. Lease expiry or acknowledgement failure
may replay the same physical command and attempt. On process startup, the queue
restores claimed rows and chat recovery first checks for a durable terminal
surface. Any remaining pre-restart non-terminal attempt is superseded by a
higher attempt and scheduled with a new command ID while preserving the stable
turn ID and runtime envelope. Stable correlation IDs identify the logical turn,
while an explicit attempt number and command ID distinguish deliberate
redelivery from duplicate transport. Repeating the same attempt is idempotent;
only a higher attempt creates a new command, including after completed command
rows have been cleaned up.

`create_user_turn_once` is the sole user-turn acceptance operation. It requires
a request fingerprint and a nonempty delivery envelope. The new queued turn
has no run or disposition. Repeated submissions return the existing receipt
after matching the original request. Acceptance cannot bind the turn to an
execution or select its revision.

Initial delivery, caller retries and startup recovery share one validated
runtime envelope. Its owner, turn, accepted text, reply target and public
attachment projections must match the original message. A caller retry also
checks the authenticated ingress source and runtime namespace. A malformed
envelope must not schedule commands or seed memory. Recovery handles it via
the existing invalid-input failure or quarantine path.

The foreground path and recovery both schedule through
`ChatUserTurnDeliveryScheduler`. Only a queue receipt matching the requested
attempt can be attached. The scheduler confirms an ambiguous database write
by rereading the exact turn, command and attempt. An older request cannot
borrow the receipt for a newer attempt. The foreground reservation transfers
to the command after scheduling, before chat ledger confirmation.

Before loading a managed chat context, `claim_admitted_run` binds the exact
admitted command to one run ID and revision in the selected chat store. The
turn changes from queued to running in that transaction. A second run cannot
take over the same attempt. Advancing an unfinished attempt clears its old
live binding in the same transaction as the delivery rotation. It keeps the
original turn, its budget and the ledger of earlier model dispatches.
The immutable `ChatRunClaim` identifies the command owner, run ID and revision.
The same claim binds the process-local input queue and the durable input writer.
Only a running root holding that claim may merge a follow-up. A queued turn
cannot establish authority by attempting a merge.

Managed replies carry this exact claim through presentation, asset preparation
and final acceptance. The relational commit requires the same running root,
user, session, delivery command and revision. Callers cannot assign the run,
revision or disposition at reply time. Native notifications and receipt
storage take their destination, turn and execution identity from the accepted
claim. A different content turn cannot be delivered under that claim.
A lost binding produces no transcript,
reaction, memory outbox or channel delivery. The dedicated bootstrap write
reserves version zero of an active, empty session for its owner. It inserts
a new completed turn, first message and assistant projection in one transaction.
An existing turn or delivery cannot be rebound by an opening. A failed insert
rolls back the reservation as well as the new rows. The host and storage
worker expose no generic turn replacement. Run claims, merges, cancellation,
admission recovery and reply acceptance each own their state transitions.
A successful silent turn follows the same acceptance path as a visible
answer. The delivery ledger cannot be marked terminal independently of its
turn. Recovery checks the durable surface before reconciling a split state.

This closes the former publish-to-subscriber loss window, but it does not make
agent execution or external side effects exactly once. A replay after admission
is rejected by the durable chat delivery record and then acknowledged without
entering the agent twice. Transcript completion and external tools must still
converge on stable turn or message identities and provide their own
idempotency where needed.

Chat read pages use the `v18` keyset indexes and content-free
`chat_read_revisions` ledger. Session-list revisions are per user; history
revisions are per user and session. SQLite triggers advance the owning revision
in the same transaction as session, message, turn, and context-usage mutations,
including updates and deletions. Epochs prevent a recreated revision scope from
matching an older cache. Revision rows contain scope identities and counters,
without transcript text. Global chat clear removes the ledger in its final
cleanup transaction so session identities cannot survive erasure; newly created
scopes receive fresh epochs. `history_version` retains its separate prompt-history meaning.

SQLite chat revision `v23_message_search` orders visible, non-replaced messages
by owner, creation time, sequence and message ID. Cross-session literal search
can stop once the page and its lookahead are full. A rare or absent substring
can still require checking all eligible messages. The index stores no message
content and follows deletion and replacement in the same transaction.

Runtime trace revision `v9` adds a separate, content-free per-user/session
`trace_read_revisions` ledger. Triggers cover turn records, spans, model/tool
details, run manifests/events, and plans, including updates and deletions. This
revision remains distinct from the chat ledger because trace details can settle
after a chat turn becomes terminal. History validation includes both revisions
and checks the trace revision again after projection so a concurrent trace write
cannot publish a mixed snapshot. The revision lookup uses the owner primary key
and does not reconstruct trace trees. Session deletion removes its ledger scope;
global clear removes every trace revision before database compaction and WAL
truncation, and recreated scopes receive fresh epochs.

The Python chat session reader loads its revision and page within one
read transaction. History combines its chat revision with the `v9` runtime-trace
scope revision. It keeps the chat read snapshot open and checks the trace
revision before and after enrichment; a concurrent trace write retries the read
up to three times, then reports temporary unavailability instead of returning a
mixed snapshot. Late terminal trace events therefore invalidate cached history
without forcing other sessions to reload. Cursors bind the owner, session
or list scope, revision, and the timestamp/sequence/identity boundary. A changed
snapshot rejects its old cursor with `409 stale_page_cursor`; clients restart
from the newest page. Unchanged first-page reads may return `not_modified`, and
active chat turns bypass conditional history responses so trace activity can
still reconcile. Pages read at most the requested message/session count plus
one lookahead row before display enrichment. Per-turn trace status appears only
on the page containing that turn's first visible message, and exact-turn recovery
also includes its initiating user message through one bounded anchor lookup.
A selected session outside the recent list is resolved through the authenticated
`GET /api/messages/session/{session_id}` lookup; it returns the same typed summary
and rejects another owner, an archived session, or a deleted session with 404.

The chat-owned user-turn ledger moves through ready, queued, admitted, and
terminal states. Terminal is evidence-backed: it is written only after the
matching chat turn has a durable final surface, a legal no-message/reaction
outcome, a persisted cancelled/interrupted/merged state, or another durable
handoff. When the runtime fact carries an attempt number and command ID,
terminal transition is an exact compare-and-set; a late result from an older
attempt cannot close a newer one. Recovery without command identity may close
only the currently stored attempt and only after verifying the durable terminal
surface.

The [run input writer](../chat-storage/src/magi_chat_storage/run_inputs.py)
serializes follow-ups against cancellation and assistant commits. It accepts the
exact admitted root and input commands in their original order. The transcript
supplies the visible text. A merge closes both the follow-up and its delivery,
and a strict stop closes the stop message with its root in the same transaction.
An admitted replacement stays open for redelivery. A repeat cancellation can
observe an existing receipt without promoting the working context again.

Terminal-surface recovery closes the chat turn and its exact delivery attempt
in one `chat.db` transaction. It may update an existing queued or running turn
to completed when the durable final or complete rhythm surface proves the
result, but it never inserts a missing turn. This keeps a late recovery pass
from recreating a turn that message or session deletion already removed. The
chat `v4` migration applies the same rule while backfilling existing delivery
rows.

User-memory delivery is an independent obligation on the accepted user-turn
ledger. Ordinary chat can proceed when memory projection is temporarily
unavailable, but `projection_completed` remains false until a memory-owned
receipt confirms L1 persistence and the required durable L2 job, or an explicit
disabled-layer, empty-prose, quarantine, policy, or forget disposition. Publishing
to the process-local bus alone is not a receipt. Startup and periodic recovery
also inspect queued and terminal turns with pending memory; they retry only the
memory projection for already executed turns and never rerun the agent.
Retries, including a repeated submission of an accepted turn, check the
durable receipt before publishing. A late commit by the memory subscriber
therefore closes the pending obligation without a second publication.
Confirmation uses the original accepted timestamp and stable business identity,
so a forget rule terminates the obligation without resurrecting the message.
For chat user and assistant projections, event translation also preserves the
committed chat timestamp in `MemoryEvent.created_at`. Retries cannot substitute
the current delivery time, and payload metadata cannot override this clock.
The memory-owned write guard therefore enforces the same turn cutoff even when
forgetting occurs between publication and ingestion.

L1 cognition handoffs survive database backup inspection as durable obligations.
The existing backup sanitizer still omits L2 execution jobs: a backup taken after
L1 handoff acknowledgement but before L2 job completion does not retain that
pending execution. The new handoff ledger guarantees runtime restart recovery,
not complete reconstruction of this already-handed-off backup window.

Assistant transcript completion and assistant-memory projection use one chat
transaction. The chat store derives the projection directly from the committed
assistant rows, so callers cannot save a visible answer while forgetting its
memory handoff. A normal final reply uses its message ID and text. A segmented
reply uses the first segment ID as the stable identity and the ordered segment
texts joined with newlines as the canonical content. Reaction-only and other
legal no-message outcomes create no projection work.

The shared [chat repository](../chat-storage/src/magi_chat_storage/relational_store.py)
assembles the SQLite and MySQL write path. Sessions, turns, messages, context,
attachment ownership and delivery each have an explicit store. Acceptance, failure
recovery and completion pass their open transaction into the stores that update
related rows. The provider supplies the database and the host asset operations.

The [assistant outcome writer](../chat-storage/src/magi_chat_storage/delivery_outcomes.py)
passes its open transaction to the repository's
[assistant-memory outbox](../chat-storage/src/magi_chat_storage/assistant_memory_outbox.py).
After the commit succeeds, the writer signals the worker. The outbox owns
claims, retries and acknowledgements. The [projection tests](../backend/tests/chat/test_assistant_memory_projection.py)
cover rollback, recovery after reopening the store and a clear during processing.

The same accepted-outcome transaction stores one context-usage snapshot when a
provider input measurement is available. The snapshot keeps the used input,
the exact model window and input capacity used for that turn, the compaction
threshold, the model identity, and whether the count was provider-reported or
estimated. History reads select the newest snapshot whose final assistant
surface is still visible, so reload survives process restarts and deleting the
latest answer falls back to the previous visible turn. Runtime notifications
only refresh this durable state; they are not its owner.

The pending projection remains in `chat_assistant_memory_outbox` until L1
confirms the exact `chat` / `AIResponse` / message-ID identity. A worker starts
during runtime bootstrap, recovers expired claims, retries with bounded
backoff, and periodically scans even if its in-process wake hint was lost. It
checks L1 before publishing so a crash after successful ingestion does not
publish a duplicate. If L1 is disabled, the row is completed without blocking
the visible reply. Successful confirmation deletes the outbox row, including
its answer text; failed attempts retain the text only for the next retry.

Terminal background-task delivery uses the same durable-work principle in
`background_task_completion_intents`. The first outreach intent and rendered
body are frozen before delivery, and every attempt is claimed in the database.
Pending rows are drained both after startup and by the bounded periodic
outreach pass, so a live delivery failure does not require a process restart.
Successful acknowledgement scrubs the private snapshot and removes it from
pending work. Retries retain the same task-attempt identity and wording.
External background completion is limited to an accepted result or partial
result of a verified external turn. Its private owner reference is part of
the frozen intent fingerprint. Native tasks, failures and cancellations
cannot acquire external recipients from a session lookup. A changed or
revoked mapping drops the queued external delivery and scrubs its copy.
Unbound pre-upgrade external rows cannot pass current identity validation.
Each proactive send carries a deterministic delivery ID and uses the shared
send timeout. The receipt must match the channel, delivery and session, carry
a valid confirmation time and identify the provider message. A timeout or a
mismatched receipt after dispatch leaves the attempt uncertain, with no
automatic retry or delivery-log success.

The relational reader delegates message and transcript deletion to
[history cleanup](../chat-storage/src/magi_chat_storage/relational_read/history_cleanup.py)
and session and full-store deletion to
[session cleanup](../chat-storage/src/magi_chat_storage/relational_read/session_cleanup.py).
Both use the selected reader's connection and asset snapshot.

Destructive chat operations use two database phases around external cleanup.
The first phase validates the exact message or transcript snapshot, removes all
public content and attachment metadata, and retains only private ownership
records for managed attachments and code-delegation artifacts. Code delegation
is registered before its first filesystem write, so cleanup does not depend on
an assistant message having been committed successfully. The first phase
commits before any trace row, managed file, delegation log/diff, temporary
worktree, or delegation branch is deleted. After external cleanup succeeds, a
second transaction removes those private records and physically deletes the
redacted message and turn rows. Shared artifacts survive while another visible
message in an active session still owns them. Applied edits in the main
workspace are user project state and are never reverted by conversation
deletion. A crash or cleanup failure therefore never leaves public transcript
content pointing at an already removed file, and retry retains exact cleanup
identities without retaining user-facing content.

Session deletion and full chat clear use the same message and session redaction
fields in the shared storage implementation's [deletion phases](../chat-storage/src/magi_chat_storage/relational_read/deletion_phases.py).
The first clear advances each affected session's history version once. Retrying
a pending clear preserves that version.

The same operation holds a matching background-task admission scope from before
the memory delete snapshot until chat-surface cleanup returns. Enqueue and retry
check that scope under the manager's admission lock, so newly submitted work
cannot enter between cancellation and deletion. Exact-message deletion derives
the scope from the complete logical replacement chain, including linked task
and pending-message identities; session and history operations hold the whole
user/session scope. Work outside the selected scope is unaffected.

Full chat clear uses the same ordering and additionally persists one
`chat_global_clear_intent` row in the first transaction. The intent records the
original visible-session count. Chat cleanup removes traces, assets, messages,
turns, and sessions but deliberately retains the intent: the same clear also
owns conversation mappings, delivery receipts, notification cursors, pending
proactive outreach and its delivery log in `channels.db`, plus persisted
background execution state outside `chat.db`. The intent is deleted only after
those stores have also been cleared.

The full-memory clear boundary holds a global background admission seal,
cancels matching non-terminal work, and waits for its terminal listeners until
the cross-store clear finishes. It then deletes every task row, event, and
completion intent from `background_tasks.db` before releasing admission. The
Tasks UI may still dismiss individual rows and scheduled retention still
governs ordinary operation, but a product-wide clear does not preserve this
audit history.

Startup recovery is split across the stores. Chat recovery first finishes the
local redaction and physical cleanup while retaining the intent. Before channel
plugins start, the channels lifecycle sees that marker, clears channel
conversation and outreach state, and then asks chat to complete
the intent. External delivery remains blocked while the marker exists. This is
an immediate crash-recovery path; it does not rely on the periodic orphan-file
retention window.

Deleted and globally cleared session IDs are retained in
`chat_cleared_session_scopes`. The table key, session lookup, and the unique
`chat_sessions` identity index all use case-insensitive comparison. Insert
triggers on sessions and every session-scoped chat table reject a cleared ID,
a case-only alias, an archived/deleted session, or any write while the global
clear intent is active. These tombstones are permanent privacy barriers, not
temporary recovery rows.

An explicit stop does not depend on an in-memory run already existing. The chat
store validates the requested user, session, and turn in the same transaction
that marks the turn cancelled and closes any ready, queued, or admitted
delivery. A queued runtime command may remain in the separate queue database
briefly; when consumed, the terminal chat record rejects admission and the
command is acknowledged. A fact already transferred into an in-memory agent
batch is revalidated against the same exact delivery before any context, tool,
or model work and is discarded if cancellation or supersession won. Other
executable facts in that batch are preserved. The final revalidation and
in-memory run creation are serialized with stop: cancellation either closes the
delivery before a run exists, or observes and cancels the exact run that was
created first. This deliberately avoids pretending that the queue and chat
databases share one atomic transaction. Repeated stops are idempotent, while a
completed outcome that committed first remains completed.

An ordinary text message received while a session run is active remains a
durable chat turn and is attached to that exact run as pending input.
`RunInputQueue` consumes it once at a safe model-step boundary and records the
supersession link to the root turn. Structured interactions that require a new
root run remain in the normal durable delivery flow. There is no persisted
AUGMENT/STEER/DEFER semantic disposition and L0 does not own this recovery.

L0 tables persist only disposable workbench projections: session metadata,
attention items, L0-local source barriers, and temporal entity cutoffs. An
attention item stores its kind, compact summary, lifecycle state, confidence,
salience, source turn/event references, the durable accepted times of its
source turns, optional linked entity or task attempt, and expiry metadata.
Exact raw-turn deletion cutoffs are instead shared memory governance: they
survive an ordinary L0 clear and are removed only by full-memory clear.
Full-memory clear removes dormant rows from every persisted memory layer even
when that layer is disabled. L0 does not
persist current chat runs, pending interruptions, cancellation controls,
triggers, tool results, or its pending post-turn analysis queue. The
runtime-scoped queue is shared across chat-agent instances; only runtime
shutdown attempts to flush it for up to five seconds. A crash can lose pending
analysis or uncheckpointed changes. Execution recovery comes from the chat
delivery ledger, which re-drives non-terminal turns with a fresh live run;
startup does not rebuild a missed L0 analysis backlog.

## Two tiers of schema management

### Tier 1 — Alembic-managed runtime DBs

Each database registered in [`MIGRATION_TARGETS`](../backend/src/magi/db/runner.py)
has its own Alembic revision chain.

| env name | file |
|----------|------|
| `personal_tasks` | `personal_tasks.db` |
| `chat` | `chat.db` |
| `l1` | `l1_events.db` |
| `memory_shared` | `memory.db` (L0/L2/L3/L4) |
| `runtime_trace` | `runtime_trace.db` |
| `llm_usage` | `llm_usage.db` |
| `persona_registry` | `persona_registry.db` |
| `behavior_evolution` | `behavior_evolution.db` |
| `emotional` | `emotional_state.db` |
| `growth_memory` | `growth_memory.db` |
| `scheduler` | `scheduler.db` |
| `plugin_sources` | `plugin_sources.db` |
| `background_tasks` | `background_tasks.db` |
| `message_queue` | `message_queue.db` |
| `permission_rules` | `permission_rules.db` |
| `channels` | `channels.db` |
| `identity` | `identity.db` |
| `batch` | `batch.db` |

With the backend development environment active, run
`python -m magi.db history memory_shared` to see the revisions shipped in the
checkout. The first revision is marked `(head)`. Substitute any environment
from the table above, or omit the name to see every chain. To check which
revision the local database has applied, run `python -m magi.db current memory_shared`.

The following revisions introduced the chat-clear, memory-projection and delivery boundaries.

| Environment | Revision | Boundary introduced |
|-------------|------|------------------------|
| `chat` | `v21_outbound_redaction` | per-target delivery intents and content-scrubbing receipt retention |
| `chat` | `v25_active_turn_index` | index only turns that prevent reuse of a stable history page |
| `background_tasks` | `v4` | tool-effect intent/completion ledger with explicit uncertain crash recovery |
| `background_tasks` | `v6` | fence pre-upgrade work without a verifiable live grant. Preserve history and budgets, discard and scrub unbound completion snapshots, cancel protected pending rows on recovery and require a new request instead of retry |
| `background_tasks` | `v7` | fence checkpoints lacking a matching chat budget, scrub unbound private replay and delivery data, keep history and counters |
| `background_tasks` | `v8` | convert the task and its exact frozen completion to one structured run trigger, retire unverifiable origins and stale deliveries without resetting execution counters |
| `background_tasks` | `v9` | retire handoffs lacking individual inputs or scoped attempt evidence, discard unverified frozen completions and preserve task history and budget use |
| `batch` | `v3` | retire handler aliases and item lease clocks, fence unfinished pre-upgrade work |
| `batch` | `v4` | meter the whole job across leases. Pause prior unmetered attempts and require review for in-flight items |
| `channels` | `v3` | connection and thread scoped session bindings |
| `runtime_trace` | `v12` | durable questions, atomic answer arbitration and frozen notification intents |
| `message_queue` | `v7` | pending service full-clear transaction adopted before command recovery; success returns to an empty idle row |
| `memory_shared` | `v79_identity_evidence` | content-free operation-to-event fingerprints captured before a merge or type change, in the same transaction. An empty digest marks a fully scoped operation. Missing coverage retains the conservative journal fence. Full clear deletes these rows. |
| `memory_shared` | `v53_gateway_read_indexes` | own native query indexes in the portable schema, following earlier revisions for portrait prompt contracts and entity identity governance |
| `memory_shared` | `v80_task_defaults` | order owner, persona and task defaults by acceptance time independently of their removable source text |
| `memory_shared` | `v81_l4_attempts` | discard generated tool and workflow advice and its search material while keeping measured reliability and personal defaults |
| `memory_shared` | `v82_task_scope` | retain the task partition digest for late unlabelled writes. Derive it only for existing complete, live defaults. Already scrubbed rows retain the original slot fence alone |
| `memory_shared` | `v83_diary_evidence` | link generated episode slices to their source diary. Clear untraceable generated slices and retire unlinked scheduled diaries with their search text and chunks. Preserve user annotations. Downgrade cannot restore discarded prose |
| `memory_shared` | `v84_diary_note_guard` | mark a linked diary stale in the transaction that excludes, replaces or deletes a manual note, including unfinished mutations at upgrade. Retain evidence links for cleanup. Downgrade does not restore stale diaries |
| `memory_shared` | `v85_timeline_keeps` | store only owner, original ID and occurrence time for explicit chat keeps. Withdrawal barriers release the reference. Downgrade discards marks without changing chats |
| `memory_shared` | `v86_timeline_reflections` | link a present-day manual entry to one exact original. Withdrawal detaches without deleting the new text. Downgrade removes the links alone |
| `memory_shared` | `v87_timeline_seals` | Reversible owner references for sealed originals. Triggered revisions withdraw stale search results, month previews and pending selections. Edited manual notes retain their seal. |
| `memory_shared` | `v88_sealed_turn_members` | Store event IDs for sealed chat turns. If the displayed message is withdrawn, keep a surviving member behind the same seal. Startup indexes existing turns before forget recovery. Downgrade drops membership and loses this protection on subsequent deletions. |
| `memory_shared` | `v89_album_editions` | Save one reference-only reading per owner device and closed local month. Index every input, including unselected records, to withdraw affected editions on seals, corrections, omissions and source or note withdrawal. Full clear and downgrade discard the arrangements. Neither action deletes their originals through these tables. |
| `l1` | `v5_gateway_read_indexes` | own the native deleted-event query index in the portable schema |
| `l1` | `v8_owner_history_index` | read active originals in owner, timestamp and event ID order for bounded history pages |

The SQLite history reader uses the partial owner index in both directions.
The insertion watermark still excludes late imports and the host checks
device visibility, withdrawals and corrections before ranking. The index
contains no content or vector data and requires no embedding rebuild.

`chat_task_execution_budgets` is owned by the accepted root turn. Its
`root_turn_id` is a non-null primary key and a foreign key to `chat_turns`, with
`ON DELETE CASCADE`, so session, turn, and full-clear deletion cannot leave an
orphaned allowance. Reservations and refunds use immediate SQLite transactions;
the limits first persisted for a root remain authoritative after restart.
Chat-derived background continuations retain this root identity. Standalone
background tasks store the equivalent counters on their `background_tasks` row,
keyed by the stable task id, so another attempt or process restart rehydrates the
same allowance.

The root key includes its storage owner. Enqueued children preserve either
the accepted chat turn or the independent background task, including after
restart. Chat origin, parent run and trace identifiers do not grant a new
budget. An inherited allowance must exist in the selected store. A missing
background parent cannot turn a queued child into a new standalone root.

SQLite chat revision `v25_active_turn_index` rebuilds the active-turn partial
index without rewriting chat records. Exact turn reads and conditional history
pages use the same set of closed states. In particular, partial, uncertain,
blocked, interrupted and merged outcomes all permit a cache hit once the
revision is stable. MySQL uses the shared predicate on its session index.

SQLite chat revision `v24_task_continuation` and MySQL chat revision
`mysql_chat_v3` (storage-mysql 1.4.0) add a single-use continuation claim to
that budget. Repository transfers include it. A checkpoint can claim only
its accepted user, session and root. A known replacement run or closed scope
rejects the claim. The turn must be queued or running. If foreground delivery
already completed, its visible final acknowledgement must identify this
root's exact continuation task. Other outcomes cannot authorize a late start.
An absent budget cannot be created by a checkpoint.
The claim is independent of money and call counts. It survives restarts,
a lost acknowledgement, task deletion and concurrent admissions on another
device. Deleting the chat root deletes the budget and prevents resumption.

A batch manifest owns a separate allowance in `batch_job`. It is frozen
at the first lease according to the original pending count and batch size.
In one write transaction, `batch_lease_budget` reserves only capacity still
available across concurrent leases. Each model call updates both counters.
Settling the lease returns unused capacity, never charged calls. Exhaustion
leaves the outstanding items in review. See the
[task runtime](task-agent-runtime-architecture.md) for dispatch and recovery.

A child group reserves its launch count before queue admission. An admission
failure can return that capacity only before the queue starts its durable
commit. A missing commit acknowledgement or failed notification leaves the
charge intact. An unused model reservation is claimed before issuing its refund,
so unwinding a cancelled branch cannot retry an ambiguous subtraction.

A stable message claimed through `append_session_message_once` belongs to
one active user, session and workspace. The claim, transcript row and history
version advance in the same write transaction. A repeated claim returns the
stored row and no ownership. The owner compares the original input before
replaying a result. `read_session_message` checks the same binding in a single
snapshot. Hidden, replaced, and cleared messages cannot authorize more work.

Chat model context is intentionally separate from the visible transcript:

- `chat_model_context_events` is the append-only provider-neutral event log;
- `chat_model_context_surface_nodes` orders the events visible to the next model
  call, while `chat_model_context_heads` owns its optimistic revision;
- `chat_model_context_epochs` deduplicates the exact stable system prompt and
  canonical tool declaration set;
- `chat_model_context_boundaries` binds each actual model call to one surface
  revision and one epoch.

The shared model-context store controls the accepted and working surfaces. Its
revision and boundary operations receive the active database connection so the
event rows, surface index and head revision advance in the same transaction.

The runtime synchronizes the surface before a model call and after every output
that can affect a later call. Surface replacement records new events instead of
mutating earlier log rows. Raw attachment bytes are not stored in context JSON;
stable attachment identifiers and metadata are retained. The runtime trace
stores only privacy-safe fingerprints and metrics, not a duplicate prompt
archive.

There is no data migration from `chat_messages` or an earlier transcript-summary
format. Existing development sessions begin with an empty context head when they
receive their first post-cutover turn. This follows the pre-release no-
compatibility policy and prevents the visible transcript and Model Context Log
from becoming competing prompt sources.

Message deletion clears the complete session Model Context Log because surviving
context may still contain the deleted content or a tool result derived from it.
History clear, session deletion, and global clear physically remove the matching
heads, events, surfaces, epochs, and boundaries inside the governed chat cleanup
transaction. The visible transcript is never used to reconstruct a partial
replacement after deletion.

`tool_effect_attempts` is the execution-safety source of truth for non-read-only
tool calls. It stores stable scope and tool-call identities plus SHA-256 digests,
never raw arguments or results. An intent is committed before the tool body is
entered. Process recovery converts leftover `attempting` rows to `uncertain`;
only policies that prove replay safety may pass an unresolved matching row.
Conversation-scoped deletion removes matching effect rows, and global clear
removes and compacts the complete ledger under the background admission seal.

Shared-memory revision `v62` indexes relationship provenance by source event
ID. The evidence ledger covers ordinary graph writes. Two small lookup tables
store IDs found only in current or historical relationship snapshots, and
SQLite triggers maintain these links in the same transaction as their owner.
The upgrade builds the lookup tables once and marks withdrawals recorded by
existing forget rules. The ledger keeps each withdrawn link and its withdrawal
time so retries can distinguish prior cleanup from pending work. An explicitly
re-importable source can contribute again when the graph accepts a new write.
Existing confidence scores carry forward. A deleted link with no surviving
record of its withdrawal cannot be reconstructed during upgrade.

Revision `v63` records the event IDs admitted by each assertion version.
An event can predate materialization and a preference can recur across several
periods. The migration recovers ownership from the stored evidence preview,
a single owning assertion, or an unambiguous period in the ledger. Ambiguous
historical links remain unassigned. Existing forget rules mark previously
withdrawn support. An event index also covers IDs present only in a snapshot.
On deletion the store can locate a preference, its grounded Claims, and the
associated projection receipts without scanning the full preference history.
The stored preview remains bounded independently of the evidence used to score it.

The L2 Claim-ledger chain was introduced by `memory_shared` revisions `v38`
through `v42`: grounded Claims and their evidence/projection outcomes, projection
leases, the durable L2-to-L1 entity-link outbox, Claim-aware subject revisions,
and exact projection-batch descriptors. Fresh-store baseline DDL and each
incremental migration define the same columns and indexes. `v42` deliberately
adds nullable descriptor fields and resets legacy `queued` / `running` rows to a
retryable pending state rather than guessing the members of an interrupted
attempt; the new runtime then enforces exact descriptor binding before execution.
`v48` is a bounded repair over durable `known_events` operations whose selector
explicitly records `replay_policy=explicit_reimport` and whose reason is
`history_import_deleted`. It deletes only those stable event IDs from the L2
projection queue, removes only their event-scoped forget evidence, preserves
mixed or unrelated rules, excludes every event that still has a permanent replay
tombstone or any non-reimportable durable forget operation, and resets affected
active import memberships for a real retry.
Permanent and ordinary forgetting operations are outside its scope.
`v58` adds `history_import_source_records.source_role` with a checked
`user|assistant|other|unknown` vocabulary. It stores the importer-declared role
independently of the user's confirmed participant mapping. Existing rows default
to `unknown`: previously discarded roles cannot be recovered from names or prose.
The migration preserves existing content, mappings and L1/portrait state; new
imports enforce immutable roles and reject assistant/other self-selection.
Calendar timezone and civil-range provenance live in L1 event metadata and the
Claim temporal frame, so they require no additional shared-memory schema revision.

Layout under `backend/src/magi/db/`:

```
db/
  __init__.py              # exports MIGRATION_TARGETS, run_upgrade_head
  __main__.py              # python -m magi.db CLI
  _alembic_env.py          # shared env.py logic (every env delegates here)
  runner.py                # MigrationTarget table + run_upgrade_head()
  migrations/
    chat/
      env.py
      script.py.mako
      versions/
        v1_initial.py
    l1/...
    memory_shared/...
    runtime_trace/...
    llm_usage/...
    persona_registry/...
```

### Store baselines

L3 summaries and L4 procedures always use the migrated `memory_shared`
database. Their shared embedding lifecycle starts the index and worker only.
Neither layer creates a partial application schema on first access. Standalone
callers must apply the same migration chain before opening these stores.

Some stores keep `CREATE TABLE IF NOT EXISTS` baseline DDL for fast
fresh-install initialization, but registered runtime DB schema is still
owned by its Alembic environment. Additive schema changes to registered
DBs require both a migration revision and a matching baseline update.
Reserved or experimental stores that are not in `MIGRATION_TARGETS`
may still use store-owned DDL until they graduate into a migration
environment.

LLM usage v4 stores twelve-hour cache writes on individual calls, cache
observations and daily rollups. They are a subset of cache writes. Rows from
before v4 have no reliable duration breakdown and keep a null count. An
aggregate containing those rows also returns null for that subset. The usage
store relies on the Alembic chain for both new and existing databases.

Scheduler v5 checkpoints each enabled interval's next deadline before contributors
detach at shutdown. A cadence hash binds the deadline to its schedule, target
and interval. On restart a matching contributor recovers the deadline once its
capability is ready. During deferred startup, unregistered contributors retain
their deadlines across further restarts. Once all capabilities are ready,
bootstrap discards deadlines with no registered schedule. The checkpoint stores
no payloads and full data clearing erases it.

## Operational lifecycle cleanup

Runtime data retention is configured in `~/.magi/config/lifecycle.yaml`,
materialized from `backend/configs/lifecycle.example.yaml` on first run.
The operational GC schedule defaults to one hour. It uses migration-owned
rollup tables and retention indexes in runtime trace v14, message queue v8
and scheduler v4. Attachment and log directory scans run
off the event loop. The configured maintenance interval overrides this default.

Current governed runtime cleanup:

| Area | Default behavior |
|------|------------------|
| `runtime_trace.db` | delete run journals, run plans, normalized traces, notifications, and terminal plugin ingress rows older than 7 days |
| `llm_usage.db` | roll up expired raw rows by day, then delete raw rows older than 7 days |
| `message_queue.db` | roll up completed rows by hour, delete completed rows older than 24 hours, delete failed rows older than 7 days |
| `scheduler.db` | delete success history after 30 days and failed history after 60 days |
| `background_tasks.db` | delete terminal task rows, event history, and their completion-intent rows after the configured background-task history window |
| chat resources | preserve every file with a surviving message owner, including hidden transcript rows; remove unclaimed files from active sessions only after the longer of the configured grace period or 25 hours; optionally sweep old orphan session directories after the configured grace period |
| ephemeral jobs | personality generation job snapshots use the configured TTL |

Cleanup deletes operational rows or files after any configured rollup step;
it does not soft-delete runtime telemetry. Durable memory history remains
governed by the memory retention/archive settings described in the product
configuration guide.

Chat upload storage and transcript ownership are intentionally separate:
uploading writes the managed file first, while accepting the message creates
its durable owner record. Periodic cleanup therefore always bounds abandoned
uploads in active sessions, even when orphan session-directory cleanup is
disabled. The extra 25-hour floor protects in-progress browser recovery across
a full day. `lifecycle.chat_assets.delete_on_session_delete` controls only the
whole-directory sweep for sessions that no longer have an active row; it does
not disable cleanup of unclaimed upload files.

User-requested memory deletion is tracked separately from periodic retention.
The shared memory database stores the selected source references, replay
barriers, cleanup progress, projection blocks, and the current recovery lease.
Time-range deletion also stores the interval itself, its L1-retention choice,
reason, and owning operation. This interval remains active after the original
cleanup completes so a source first synchronized later is governed before it
can recreate memory from that period. Full memory clear removes both the range
rules and their operation history.
The complete selected L1 set is hidden when its barriers commit; cleanup of
derived memory, chat projections, and archives can then resume safely after a
crash. Startup must stop if these barriers cannot be read or pending deletion
cannot be recovered, because continuing would allow data the user removed to be
projected again.

The `v67_source_redactions` revision queues exact event IDs with existing
durable source replay barriers. Startup resolves their object and revision
hashes through the configured L1 provider or the local source journal before
retiring linked chat citations, derivatives and old source copies. A retry can
finish an interrupted page without reconstructing erased content. Full memory
clear also clears the queue. Archive-only withdrawals with an exact event
barrier can recover a version from a remaining journal receipt.
Previously retired summaries with no remaining sources and stale temporal
summaries lose their prose and descriptive fields during the upgrade. Stale
insight metadata remains available to the correction worker. A downgrade
cannot restore erased data.

## Managed image uploads at v72

Memory shared revision `v72_managed_images` adds `pending_image_uploads`
keyed by content reference and authenticated device. Reservations expire
after 24 hours. A successful attachment consumes only its own device's
reservation. Pending reservations block downgrade. Backup and restore
exclude reservations and pending releases as operational state.

SQLite triggers on manual entries, timeline covers and episodes enqueue
displaced managed images in the same durable `experience_cover_reclaims`
queue as experience and draft covers. Recovery and maintenance also enqueue
expired reservations. Each batch checks all owners before requesting an
idempotent release from the image store. Failed releases stay queued.
Full clear drains operational state after removing the owners. This revision
does not sweep pre-existing files with no recorded owner or reservation.

## Detached drafts at v71

`v71_detached_drafts` marks uncommitted drafts that lost their target.
They remain local to the owner, since the target's device restrictions
can no longer be checked. Downgrade refuses to drop this restriction.

## Chapter restoration at v70

`v70_chapter_restore` adds one nullable chapter ID to the existing member
row. Only an explicit exclusion from a surviving manual chapter sets it.
Restoring the member, deleting the chapter or forgetting the source clears
the association. Downgrade refuses to discard a pending restoration.

## Experience cutover at v68

`v68_experience_curation` replaces the seven experience tables at an empty
domain boundary. It installs owner, structure, decision, selected-event and
occurrence fields, dependency and feedback indexes, and mutation receipts.
Triggers record displaced managed covers for a later ownership check.
Fresh databases and empty prior domains upgrade normally. The migration itself
checks for remaining rows and experience-owned L3 reviews before DDL. It
refuses a downgrade that would discard decisions. Full clear erases the new
tables with the other L2 user data.

Keep the old application available and stop the server before replacing any
installation. Use the new version's Python environment alongside the old one.
Service startup and the ordinary migration CLI check for prior data before
upgrading the registered databases. They cannot authorize losing experience
content. Pre-cutover desktop releases cannot perform this check before
installation. The release workflow withholds their `latest.json` feed and
exposes signed updates to newer desktops only through `memory-v68.json`.
Old desktops may report a failed update check. Keep the existing app until
the offline procedure succeeds. Manually replacing an app or standalone
binary bypasses the updater, so inspect the data before copying any files.

Preflight, backup and retirement use `agent.memory.archive_path` in the
selected root's `config/agent.yaml`, defaulting to `data/memory/archive`.
Reconnect an unavailable custom archive before proceeding. Invalid settings
or missing external storage stop the check before upgrade.

Run the first command to see counts for drafts, annotations, exclusions,
covers, members, seeds, chapters, reviews and archives. Cancel by stopping
there. The second command explicitly starts fresh experiences. Substitute the
fingerprint from the first command and a new directory outside the data root.

```sh
python -m magi.db experience-cutover --root /path/to/magi
python -m magi.db experience-cutover --root /path/to/magi --start-fresh FINGERPRINT --backup /private/old-memory
```

The worker lease excludes other writers. The command validates a private raw
backup of the local memory databases, binding files, archives and referenced
managed assets, including drafts, against the old schema. Keep this sensitive
directory private and use it only for isolated inspection with the original
version. This operation leaves provider-owned data and configuration in place.
It does not snapshot an external service or replace a complete system backup.
A readable export omits drafts. A vault with an earlier, nonempty experience
domain reports `legacy_experience_format_unsupported` after validating its
original manifest and schema. Inspect that vault using its corresponding
version in isolation.

The tool stages retirement on private copies. It follows explicit
`source_experience_id` provenance for summaries and archives, removes their
text and vector references and queues remote vector deletion. It checks
integrity, current schema, empty experience tables, retained data and source
fingerprints before SQLite publishes the candidate in a transaction. WAL
pages are included. A durable journal gates startup while affected archives
and unowned old covers are finalized. On interruption stop the service and run
`python -m magi.db experience-cutover --root /path/to/magi --resume`. Before
publication this discards staging and returns a new inspection. After
publication it completes only the unfinished cleanup and never restores the
previous database over newer writes or forgetting barriers.

## How migrations run

`DatabaseMigrationModule.init` (in `backend/src/magi/db/lifecycle.py`)
calls `magi.db.run_upgrade_head(runtime_paths)` immediately after core runtime
paths are initialized and before any store opens its connection. It iterates
`MIGRATION_TARGETS` and runs `alembic upgrade head` against each. A failure
aborts startup with a logged error.

Startup, staged backup or restore, and the database CLI run Alembic commands
through `magi.db.runner.run_alembic_command`. Commands take turns within a
Python process because Alembic shares its active environment and operation
objects across database files. The lock is released after each command.

Every store also keeps its own baseline `executescript(...)` of
`CREATE TABLE IF NOT EXISTS` statements as a fast path on fresh
installs. Because every CREATE in both the store baseline and
`v1_initial` uses `IF NOT EXISTS`, the two paths are idempotent
relative to each other. The first time Alembic runs against an
already-populated DB without an Alembic stamp it records `v1` in a
new `alembic_version` table without rewriting anything.

## CLI

The wrapped entry point auto-resolves DB paths from the active
runtime layout:

```sh
python -m magi.db upgrade [target] [revision]   # default revision: head
python -m magi.db downgrade <target> <revision>
python -m magi.db current [target]              # omit target = all envs
python -m magi.db history [target]
python -m magi.db revision <target> -m "describe change"
```

`target` is one of the registered `MIGRATION_TARGETS` names above. For
`upgrade`, `current`, and `history`, omitting `target` runs the action
against every env in order. `revision` and `downgrade` always require
an explicit env.

For an isolated upgrade, point `MAGI_HOME` at a temporary directory.
The wrapped CLI resolves the selected database path inside that directory.

## Adding a schema change

The workflow for any change to a Tier-1 DB:

1. **Generate the revision file**

   ```sh
   python -m magi.db revision chat -m "add foo column to chat_messages"
   ```

   This creates an empty file under
   `db/migrations/chat/versions/<rev>_<slug>.py` populated by
   `script.py.mako`.

2. **Write the upgrade / downgrade**

   For additive changes use `op.add_column`, `op.create_index`,
   `op.create_table`. For SQLite-specific reshapes (drop column,
   change type, change NOT NULL) wrap the affected table in
   `op.batch_alter_table(...)` so Alembic does the
   create-new-table + copy + swap dance for you.

   ```python
   from alembic import op
   import sqlalchemy as sa

   revision = "0002_add_foo"
   down_revision = "v1"
   branch_labels = None
   depends_on = None

   def upgrade() -> None:
       op.add_column(
           "chat_messages",
           sa.Column("foo", sa.Text(), nullable=True),
       )
       op.create_index(
           "idx_chat_messages_foo",
           "chat_messages",
           ["foo"],
       )

   def downgrade() -> None:
       op.drop_index("idx_chat_messages_foo", table_name="chat_messages")
       op.drop_column("chat_messages", "foo")
   ```

3. **Update the store's baseline DDL to match.** The Tier-1 store's
   `CREATE TABLE IF NOT EXISTS` payload should always reflect the
   shape *after* head — fresh installs run the baseline directly
   before `upgrade head` stamps the version. Forgetting to keep the
   baseline in sync means fresh installs and migrated installs end up
   with different schemas. Treat baseline DDL and the revision as a
   pair.

4. **Verify locally**

   ```sh
   # Apply against a fresh database.
   fresh_home=$(mktemp -d)
   MAGI_HOME="$fresh_home" python -m magi.db upgrade chat

   # Apply against a consistent snapshot of a pre-change test database.
   upgrade_home=$(mktemp -d)
   mkdir -p "$upgrade_home/data/chat"
   sqlite3 -readonly /path/to/pre-change/chat.db ".backup '$upgrade_home/data/chat/chat.db'"
   MAGI_HOME="$upgrade_home" python -m magi.db upgrade chat
   MAGI_HOME="$upgrade_home" python -m magi.db current chat

   # run the affected test surfaces
   cd backend && pytest tests/chat -q
   ```

5. **Commit the revision and the baseline change together.** Never
   land one without the other.

## Adding a new Tier-1 environment

If a Tier-2 DB needs to graduate (e.g. `behavior_evolution` starts
needing column-level migrations):

1. Add a new `MigrationTarget` to `MIGRATION_TARGETS` in
   `db/runner.py` mapping the env name to its `RuntimePaths` accessor.
2. Add `db/migrations/<name>/{__init__.py, env.py, script.py.mako,
   versions/__init__.py}` — copy from any existing env.
3. Add a `[<name>]` section to `backend/alembic.ini` pointing at the
   new `script_location`.
4. Add a `"magi.db.migrations.<name>" = ["script.py.mako"]` entry
   under `[tool.setuptools.package-data]` in
   `backend/pyproject.toml` so the template ships with the wheel.
5. Write `v1_initial.py` using the same shape as
   `db/migrations/chat/versions/v1_initial.py`: a SCHEMA_SQL string
   with `CREATE … IF NOT EXISTS` everywhere, a DROP_SQL string in
   reverse-dependency order, and `upgrade()` /  `downgrade()` calling
   `op.get_bind().connection.executescript(...)`. Copy the live
   baseline DDL verbatim — keep it idempotent so existing DBs upgrade
   cleanly.

## Conventions

- **Always use `IF NOT EXISTS`** in both the store baseline DDL and
  any 0001-initial-style revision. Only later revisions that add new
  objects to a known-stamped DB are allowed to omit it.
- **`*_at_ms`** for INTEGER millisecond timestamps;
  **`*_at`** without suffix for REAL Unix-second timestamps. Existing
  columns mix the two (chat uses `_at_ms`, L1 uses unsuffixed `_at`);
  follow whichever convention the table already uses.
- **JSON payloads** live in `_json` suffixed `TEXT` columns
  (`payload_json`, `metadata_json`, `ux_plan_json`, `label_json`).
  Default to `'{}'` on NOT NULL JSON columns.
- **Use soft deletion where the schema defines a lifecycle tombstone** through
  `_at_ms` (chat) or `deleted_at` (L1, L4). Governed chat transcript deletion is
  the deliberate exception: it first commits an inaccessible redacted state for
  crash recovery, then physically removes message and turn rows after strict
  trace and asset cleanup succeeds. Do not add any other hard-delete path
  without documenting its recovery and ownership boundary.
- **Indexes belong in the same revision** as the column they support.
  Don't split them.
- **Never write data migrations from old tables that no longer exist
  in the baseline.** Pre-release on-disk databases are not supported;
  when a column is removed, delete it cleanly instead of leaving
  backfill code behind.

## Background

The Alembic introduction landed in the run-up to the first public
release after a sweep that removed the previous generation of
hand-rolled `ensure_*_columns` helpers and `try/except ALTER TABLE`
idioms. The short version:

- Pre-release on-disk databases from earlier development builds are
  not supported. A clean release requires a fresh runtime directory.
- Every `ensure_*_columns` helper is gone; the columns it added are
  now part of the baseline `CREATE TABLE`.
- One-shot data migrations (legacy L1 → ChatStore, ToM legacy table
  rebuild, envelope-id retrofits) have been deleted along with their
  tests.
- Going forward, all schema deltas to Tier-1 DBs go through Alembic
  revisions; Tier-2 DBs continue to evolve their `CREATE TABLE`
  statements directly.

## External conversation threads

Channels revision `v3` keys session mappings by the connection-scoped channel,
external conversation and external thread. Existing conversation bindings migrate
to the unthreaded scope without changing session IDs, metadata or timestamps.
A thread reset deletes only that thread binding. Notification cursors remain
conversation-scoped. Downgrade requires a pre-migration snapshot because merging
independent thread histories would lose their identity.
### External message delivery ledger

Chat migration `v20_outbound_delivery` adds `chat_outbound_deliveries`, one immutable
intent per accepted message and concrete endpoint. The message owner inserts intents
inside its existing acceptance transaction. This is separate from incoming
`chat_user_turn_delivery` runtime admission and from the tool-effect ledger.

The storage port is `delivery.outbox.DeliveryOutbox`; its shared relational writer
lives in `chat-storage/src/magi_chat_storage/outbound_delivery.py`. Each record freezes content and target,
owns a lease token and expiry, and retains its per-target receipt. An expired lease
before provider invocation can be reclaimed. An expired in-flight attempt can be
retried only when provider idempotency was recorded before invocation; otherwise its
state becomes `uncertain`. A stale lease cannot settle a newer attempt. Chat clear
barriers fence claims, attempts and settlement, while message deletion cascades to
its outbox. Revision `v21_outbound_redaction` scrubs delivery content when a message
is hidden or replaced, cancels unsent work and marks in-flight work uncertain while
retaining successful receipts for external retraction. Message commits validate the
plan owner and roll back both the message and intents on any ownership mismatch.
The sender echoes the stable delivery ID and session in its receipt. Missing,
foreign or partial confirmations never become successful delivery records.

### Durable questions and first-answer arbitration

Runtime trace migration `v11` adds control-owned `control_asks`. The
`AskRepository` port owns persistence; its SQLite adapter owns serialization and
compare-and-set updates. Opening a new question cancels the previous pending
question in that session. Every accepted answer is committed before its broker
waiter is notified. A pending row can transition once, and invalid choices, empty
answers, expired requests and later device replies are rejected.

The broker remains a process-local wait mechanism. Startup cancels orphaned
questions (or expires overdue ones), because their suspended coroutines did not
survive the worker restart; closed answers remain inspectable. Permissions are
never persisted or restored as authorization. Session/history deletion clears the
control owner inside chat's deletion workflow, including recovery. Full user-content
clear deletes question content and fences stale replies before reopening admission.

Runtime trace migration `v12` adds `control_ask_deliveries`. Question opening commits
the explicit origin endpoint and formatted notification in the same transaction.
`control/persistence/` owns row mapping, question-state guards and lease updates;
`channels/ask_outbox.py` adapts that queue to the common `DeliveryWorker`. The bus
only wakes recovery, so missing an event cannot lose an accepted question notice.
The original answer deadline also bounds delivery, including time spent resolving
the route. Answer, timeout, replacement, restart recovery and clearing cancel unsent
work; an already invoked provider call can remain uncertain. Clear deletes question
content and cascades to its notification records. Physical tool effects and transient
permission prompts do not use this queue.

Memory shared revision `v59_timeline_cover_preferences` adopts the previously
runtime-created timeline preference table, preserving existing rows and adding an
asset-reference index. Cover and daily-mood repositories no longer create tables
as a fallback. Test composition uses migrations and injects repositories, just as
runtime composition does. Cover row conversion yields a typed domain record; HTTP
serialization remains the timeline service's responsibility.

Vector engine construction is centralized in `embedding/sqlite_factory.py`.
The shared structured-data clearer no longer creates vector adapters. The unified
clear coordinator invokes the configured factory under the existing exclusive
memory barrier, including dormant indexes, and requires cleanup to finish before
reporting success. SQLite vector cleanup truncates WAL and compacts every affected
index database, including files stored separately from structured memory. Normal
shutdown closes factory-owned resources after stopping layer workers.


Memory revision `v60_vector_projection_journal` owns remote vector namespaces,
collection generations, desired revisions, and publication operations. SQLite row
and JSON conversion lives in `embedding/sqlite_projection.py`; vector consumers
use typed contracts. Pending upserts include the vector payload until a matching
receipt commits. Replacement/deletion removes obsolete payloads and queues cleanup;
a late receipt cannot publish a different revision.

Memory backups exclude the complete remote projection journal. Restore staging
carries forward only the current center's content-free collection identities and
advances their generation; it never imports another center's pending writes or
remote addresses. This update is included in the staged file fingerprint and fsync
sequence, while the exact rollback database remains unchanged. Restored source
records rebuild new indexes, and recovery removes the center's retired remote
collections. Standalone vector databases remain derived caches outside the portable
memory archive.


Chat session creation, rename, workspace updates and labels have one mutation
owner in Python. The gateway authenticates and proxies these routes; it no longer
opens chat SQLite for writes. Creation and its idempotency receipt commit together,
return HTTP 201 on both first creation and retry, and return 409 if the retained
identity points at an archived/deleted session. Missing/foreign sessions return
404 for rename and workspace mutations. Storage unavailability is a service error,
never a successful response with an empty session ID.

Recent workspace choices use the chat-owned `RecentWorkspaceRepository` port.
The JSON adapter preserves the existing five-path file, validates persisted values,
serializes concurrent updates, and atomically replaces the private file. Both HTTP
methods are registered through the public Python router. Rust retains transport,
authentication and native file security, while chat owns serialization and mutation
semantics.

Native attachment downloads resolve a typed ownership record through authenticated
`chat.resolve_attachment` IPC. The chat owner joins the exact user, session, turn
and visible message; the gateway independently verifies the returned identity and
managed-file boundary before streaming ranges. It does not open `chat.db`.

Schedule execution history is served by the Python scheduler repository, including
recent and per-schedule endpoints. The gateway does not query scheduler tables.

LLM usage summary and time-series HTTP endpoints delegate to the Python usage
store, which owns aggregation, currency grouping and row conversion. Missing
runtime storage returns an unavailable response instead of fabricated zero usage.
The chat trace management endpoint joins only a verified chat root to the
usage store. Missing or expired usage, uncertain ownership and a concurrent
turn retirement all yield `task_usage: null`. Neither stored trace events nor
chat rows duplicate the resulting task price breakdown.

Runtime overview combines native OS/readiness measurements with authenticated
`runtime.metrics` snapshots assembled from the usage, memory and scheduler owners.
The gateway contains no business-metric SQL. Memory layers count their own pending
embedding records (L1 uses numeric state in `l1_event_embedding_state`); scheduler
next-run times come from its authoritative job store. A failed owner is represented
as a null section and the UI displays unavailable, preserving other measured data.

The gateway notification bridge polls authenticated `runtime.notifications` IPC,
not `runtime_trace.db`. The owner reads the watermark and rows in one snapshot,
bounds both row count and payload size, decodes JSON and supplies authoritative
routing fields. Both final chat replies and streaming chunks persist their
turn ID in the notification column. Chat selects the public text preview
before inserting notification rows. Raw model events, private reasoning,
tool arguments, provider error details and usage belong outside these rows.
The feed discards payload-only routing
IDs before SSE delivery. Missing/rewound cursors and malformed/oversized
payloads request a snapshot resync. Worker generations, storage readiness and the maintenance gate
fence in-flight reads before events reach SSE. Gateway database access is enforced
to `auth/storage.rs`; the former business SQL/path helpers have been removed.

The memory lifecycle injects one `ImageAssetRepository` for manual entries,
timeline reads, upload reservations, cover changes and memory clear.
The local adapter owns reference parsing, MIME conversion, content digest validation,
size bounds and atomic durable files. Application calls use the asynchronous
`asset_io` boundary, which drains an in-flight blocking storage operation before
propagating cancellation so a memory-clear barrier cannot be released early.
New adapters implement the same byte/reference operations. Upload routes use
`AssetReferenceRepository` for device reservations and owner admission.
Business services receive no filesystem paths. Source images use the object
store registered by their source worker and have a separate access lifecycle.

Entity-link reads and projection publication use `MemoryEventRepository`. The
SQLite adapter owns manual/projected rows, atomic batch revision checks and the
durable clear-generation fence. A recreated repository rechecks the persisted
generation before publishing; a stale worker cannot repopulate cleared links.
Lexical query grammar and driver rows also belong to the adapter. Every lexical
candidate joins the current active event, even without a user/time filter, and
index backfill holds the source write transaction through publication. Search-text
construction is storage neutral and shared by ingestion and rebuild.

L1 embedding workers pass immutable source snapshots and typed publication records
to the event repository. Chunk rows, embedding profiles and completion status
commit in one transaction after rechecking the active source snapshot. A stale
publication or removal is ignored without modifying the current source. The
repository also owns rebuild pagination, chunk hydration and orphan visibility;
vector search ranks typed records and never sees SQL rows or source paths.

L1 initialization verifies the migration-owned schema; it no longer assembles or
executes a partial schema at runtime. Full clear deletes event facts, payloads,
previews, handoffs and projections and advances the entity-link fence in one
repository transaction. It preserves the database identity, migration version and
unrelated tables; derived vector indexes clear through their own port. In-flight
embedding work carries a local generation so a pre-clear result cannot publish
even if an identical event ID and text are ingested again.
Evidence reclassification scans a bounded high-water snapshot and publishes
conditional updates against the exact source record read. Deleted, replaced or
concurrently reclassified sources are skipped. Invalid stored rows are reported
as scan errors, and dry runs never persist annotations. Chat preview rebuilds
hold a write transaction from source read through publication.

The event adapter translates driver constraint and availability failures into the
shared persistence error contract after connection cleanup. This applies to side
records and maintenance as well as insertion. Lexical failures propagate as
unavailability instead of returning a misleading empty result; cancellation keeps
its cancellation semantics and still drains the underlying connection.

`L1EventStore` requires an injected event repository and vector factory and has no
database path or default SQLite implementation. `UnifiedMemoryStore` requires the
event repository whenever L1 is enabled and forwards it unchanged. The memory
lifecycle composition selects the adapter; standalone tests use explicit test
factories that prepare migrated databases. A pathless repository contract test
runs ingestion, reads and clear while rejecting any attempt to open SQLite.

### MySQL event repository

The L1 MySQL owner uses the `mysql_l1` migration chain and `magi_l1_*`
InnoDB tables. Event and idempotency identities are stored without truncation;
fixed-size SHA-256 keys provide indexed identity constraints. The owner state
row binds the tables to one logical center and serializes write transactions,
including session sequence allocation. Event insertion commits embedding state,
pinned content, source facets, chat previews and cognition handoffs together.
Repository initialization validates an already migrated schema; it never creates
tables. Storage selection must be performed at composition, after migration and
logical cutover validation. It must not silently switch from existing SQLite data.

MySQL event readers hold a shared owner-row lock for multi-query snapshots;
writers hold the exclusive lock. Evidence updates compare the complete source
record inside that transaction. Embedding publication verifies the current source
and atomically saves chunks, profile and completion state. Clear deletes owned
facts and all side records while advancing the entity-link fence, preserving the
center binding, schema version and other owners' tables. Pending cognition
handoffs and retry times remain durable across worker restarts.

MySQL manual entity links and L2 projections have separate ownership. Projected
batches compare revisions, lease identity and payload fingerprint before changing
any row, and check the durable generation after restart. Advancing a generation
removes only projected links. Physical event retirement selects tombstones inside
the write transaction before deleting side records, so mixed live/deleted input
cannot erase a live event's evidence or vector metadata.

The MySQL event adapter implements the complete `MemoryEventRepository` contract,
including facets, retention/evidence scans and lexical retrieval. Its lexical
index uses MySQL's ngram parser; rank values are normalized to the lower-is-better
repository convention, but scores are not numerically interchangeable with FTS5.
Strict English queries additionally enforce word boundaries. Every lexical or
facet candidate is checked against active source rows. A real MySQL + Chroma
contract test covers ingest, retrieval, rebuild, service recreation and clear;
a late remote vector cannot hydrate a source event that no longer exists.

The `mysql_l1` owner keeps its monotonic event scan sequence in transactional
state. It survives clear and is transferred explicitly; it is not inferred only
from surviving facts. Failed inserts roll back the reservation. This lets logical
imports preserve scan fencing without nontransactional `AUTO_INCREMENT` resets.

`EventStorageSnapshot` is the versioned logical transfer format for L1. It carries
facts, source metadata, session/event sequence counters, embedding states and
chunks, pinned content, exact cognition obligations, facets, profiles, manual and
projected entity links, their revision/lease state, and session previews. It omits
SQL paths, hashed lookup keys, center credentials, lexical indexes and remote
vector collections. Adapters validate identities and references before importing.
The destination import is one transaction and refuses nonempty state unless
replacement is explicit. SQLite triggers must not recreate acknowledged cognition
handoffs during restore; the exact saved ledger replaces trigger-created rows.
Lexical data is rebuilt from active facts. Maintenance callers must hold the
offline runtime lease and coordinate vector rebuilding and cross-owner epochs.

Event cutover records its selected target and pending transfer digest in
`data/memory/event-storage-binding.json`. Startup selection rejects an unfinished
transfer, an unapproved target change, or existing local facts when MySQL is
selected for the first time. The offline coordinator preserves the source,
imports the complete logical snapshot, verifies it and then activates the target.
A crash before activation resumes the original intent. A MySQL-to-MySQL move
retains the original source connection identified by the durable binding.


For event storage, select `structured_storage.memory_events`, stop the center,
and use the generic transfer command with `--domain memory_events` described above.
The per-domain `magi.bootstrap.event_storage_transfer` entrypoint accepts the same
flags without `--domain`. Recovery opens the bound plugin before normal domain
consumers and never migrates its schema while restoring a rollback snapshot.

Backup and readable export open the event owner identified by the active storage
binding under the memory maintenance boundary. The output operation owns its
private snapshot through packaging or export and discards it even if progress
recording fails. Only backup requests the vault. A readable export records
success only with integer source counts from the published manifest.
Both export logical event state
and materialize a new private SQLite container inside snapshot staging. The
container is a portable package representation, independent of the live driver;
MySQL backups never read the inactive local `l1_events.db`. Configuration must
match the active binding, and maintenance owns its connection lifetime separately
from runtime pools so shutdown cannot invalidate a safety backup connection.

The restore journal pins the external event target and center identity without
credentials. Preparation creates an exact logical rollback container as well as
the portable safety backup. Cutover imports the validated incoming container in
one MySQL transaction before replacing local memory projections and assets.
Rollback restores external events before local files; an unavailable or changed
target leaves the journal and rollback artifacts intact and prevents startup.
Startup recovery opens its own short-lived driver connection before normal
database migrations, so recovery also works before runtime pools exist. A
committed journal only finalizes cleanup and never replays an import. Neither
cutover nor rollback touches the inactive local L1 file in MySQL mode.

Chat cleanup invokes the `TraceContentRepository` port for session, turn, and
global trace deletion. Runtime-trace persistence owns the corresponding SQL,
notification cleanup, and file compaction. Chat does not open the trace database
or inspect its schema. Threaded chat operations retain the injected workspace,
trace, and artifact-cleanup dependencies rather than constructing partial service
instances that silently lose those owners.

Chat application writers depend on `chat/ports.py`: transcript, acceptance,
outcome, model context, outbound delivery, memory handoff, and execution budget
contracts. The chat domain imports its writer ports from the same
`magi_plugin_sdk.storage_ports.chat` declarations used by storage dispatch.
Only the SDK declares their method signatures. Model-context writes carry an
ordered tuple of items encoded as a JSON array. The generated dispatcher
validates every item before invoking the repository, including when the
operation also records a model-call boundary. The architecture test checks
both the application imports and those declarations for physical storage
access. `ChatRepository` composes those capabilities without exposing a path,
connection, or database row. `bootstrap/chat_storage.py` selects the storage adapters for
the shared `magi_chat_storage.relational_store` repository.
Atomic write workflows live in that package's capability modules. SQLite and
MySQL supply their respective connections. They consume the internal `ChatDatabase` connection port,
including an explicit write-transaction boundary. SQLite connection ownership
and driver setup remain in `sqlite_database.py`; workflow modules never open a
filename or configure a driver row factory. Identity
conflicts and finalization results live in domain contracts rather than driver
modules. The import-linter chat-write-storage contract rejects application,
agent, event, and outreach imports of concrete chat storage. Context assembly
must use the injected reader; it cannot retarget a shared reader by mutating a
database filename. Startup workspace claims consume a repository projection.

Historical speech verification uses the transcript port's
`load_completed_transcripts` with an explicit owner, session and turn IDs.
The shared relational implementation checks session visibility and turn
admission in the message query. The worker returns ordered message records
grouped by turn, including replacement and visibility flags. A missing turn
cannot prove authorship. Every verification pass reads current storage.

Chat queries, session commands and delivery recovery use the same operation
signatures for the bundled SQLite provider and external storage workers.
`magi_plugin_sdk.storage_ports.chat_reads.ChatStorageReads` defines the storage
operations used by both the host and the worker dispatcher. The host adds a
reader factory and workspace preferences when it composes `ChatService`.
The application owns attachment payload resolution and cross-store cleanup in
`chat/read_ports.py` and `chat/service.py`. Database transactions and row
mapping live in `magi_chat_storage.relational_read`.
The async `aget_session_attachment_page` operation joins live messages to their
owned attachment records. Its user- and session-scoped position includes the
message timestamp, sequence, ID and original attachment ordinal. Each page
rechecks visibility, so deleting the anchor does not prevent traversal and
deleted messages disappear from subsequent pages. Rows within a page follow
conversation order. No storage location crosses this boundary.
For a session summary field, start with [the SDK model and its wire serializer](../sdk/src/magi_plugin_sdk/storage_models/chat_reads.py)
and [the shared row mapper](../chat-storage/src/magi_chat_storage/relational_read/serialization.py).
The [session summary reader](../chat-storage/src/magi_chat_storage/relational_read/session_summaries.py)
owns the visible-session projection for detail, batch, recent-list and paged queries
on both drivers. It uses the calling reader's connection so pagination reads
the revision and rows in one snapshot.
Verify the field through the [public SQLite reads](../backend/tests/api/test_chat_read_pages.py)
and the [native MySQL reads](../backend/tests/chat/test_mysql_chat_repository.py).
`ChatReadDatabase` owns connection creation and presence checks;
`ChatReadConnection` owns read/write transaction boundaries and physical
reclamation. The SQLite driver keeps secure-delete, vacuum, and WAL checkpoints
in `sqlite_database.py`. The composition root supplies the database, workspace
preferences and a read-only asset inventory to persistence, and trace/file
cleanup collaborators to `ChatService`. Session/history pagination retains
one database snapshot and its revision while projecting response models;
deletion retains its persisted retry phases and asset ownership checks. API
and application code obtain the selected reader through `chat/provider.py`
and cannot import the concrete storage package.

Memory database footprint reporting is an optional `MemoryStorageUsage` port.
Local composition measures the selected event/shared/vector files and their WAL
and SHM sidecars once per canonical path. External event or vector storage has
no complete filesystem measurement, so the API returns `disk_usage_bytes: null`
instead of reporting inactive local files or a partial total. Database filenames
are no longer part of the per-layer statistics response. A local filesystem
measurement failure also returns unknown rather than zero or partial bytes.

The native MySQL chat adapter shares those write workflows and uses the explicit
`mysql_chat` migration chain. `ChatSql` contains authored SQLite/MySQL statements
and trusted fragments; drivers only choose a native statement and bind values,
without parsing or translating another database's SQL at runtime. MySQL JSON
array queries, upserts, and ASCII-only case comparisons preserve the existing
chat contracts. The adapter checks ignored-insert warnings so invalid values do
not silently become accepted rows.

MySQL chat transactions hold the center ownership row until an explicit commit
or rollback. The initial implementation serializes write-repository operations
at this boundary, preserving SQLite's atomic acceptance and lease arbitration.
Early returns roll back unfinished writes. An unowned populated schema cannot
be claimed. Complete external identities remain binary `LONGTEXT`; internal
hashed keys enforce primary/foreign/unique constraints without truncation. The
post-turn batch identity is the server-generated SHA-256 digest and retains a
native nullable foreign key so revoking one member releases surviving members.
Internal key columns are removed by the driver row mapper. Read revisions,
clear barriers, post-turn invalidation and outbound content scrubbing remain
in the same native database transaction. Production selection is controlled by
`structured_storage.chat`.

For both relational backends, each post-turn lease re-reads the accepted
user-message feedback scope and source message ID in the claim transaction.
The outbox holds references only. Resuming a frozen analysis after restart
cannot promote a scoped reply to an ordinary learning input. No feedback
transcript, second consent store or migration is needed.

The shared read/cleanup workflows also run against native MySQL through
`MysqlChatReadDatabase`. A bounded synchronous pool serves isolated read-service
threads. Standalone reads use autocommit; page assembly holds an explicit
repeatable-read snapshot, and cleanup acquires the same center lock as chat
writes. Connection-local deletion scopes are dropped before pool return. Query
failures propagate as storage failures instead of becoming empty histories.
Filesystem failures preserve redacted rows and exact private cleanup receipts,
allowing restart to resume removal. MySQL commit confirms logical deletion;
server log, backup and physical-block retention remain the operator's concern.
The external MySQL plugin locks its own PyMySQL, asyncmy and SQLAlchemy dependencies;
the packaged host does not include these database drivers.

SQLite chat revision `v22_retired_turns` and MySQL `mysql_chat_v2` retain a
content-free SHA-256 receipt for permanently removed turn identities. User-message,
history, session and global cleanup record these receipts in the redaction
transaction. Repository acceptance and late turn/message writers check the
receipt under the same writer lock; replacing a message ID cannot resurrect a
cleared turn. Global-clear completion deliberately retains these receipts.
Retries of still-present committed messages keep their original idempotent
acknowledgement. Receipt enforcement is a repository invariant, not a promise
that arbitrary external SQL writers can bypass the owner safely.

`ChatStorageSnapshot` is the complete typed transfer contract for all 30 chat
collections, including transcript, model context, consumed-message dependencies,
execution budgets, projection and delivery queues, leases, cleanup receipts and
read revisions. Schema coverage checks reject a newly added column or table that
has not entered this contract. Native generated keys and center ownership markers
are not business data and never enter the snapshot.

`RelationalChatStateTransfer` imports through the selected native connection in
one write transaction. Parents precede children; unavailable session state and
cleanup fences are restored before the exact read revisions. Guards and foreign
keys remain enabled. An in-transaction logical digest check rejects lossy mapping
before commit, and explicit replacement rolls back entirely on failure. The
offline cutover in `bootstrap/chat_storage_transfer.py` pins source, target and
digest in a durable intent and verifies the destination again before activation.
Interrupted activation resumes without repeating a verified import. Remote-to-remote
moves require settings that identify the original server. Transfer preserves
pending/uncertain states and never invokes delivery or device operations. The
existing runtime root continues to own attachments, workspace files and trace
data; changing the chat backend does not relocate those assets.

Run-to-message consumption records and code-delegation artifact registration
use narrow chat repository ports backed by the same selected transaction owner.
`ConversationLog` no longer opens a second SQLite store. Artifact registration
normalizes filesystem identities in the application service and persists them
through `ChatArtifactRepository` before writing files. Retired-turn and closed
session guards also apply to these writes. Orphan asset collection asks
`ChatAssetOwnershipRepository` for one consistent ownership snapshot; it never
opens an inferred local database. An unavailable ownership query suppresses
deletion, preserving files until ownership can be confirmed.

Both chat drivers expose `PersistenceConflictError` for rejected constraints and
`PersistenceUnavailableError` when an operation cannot be confirmed. SQLite
normalizes failures from open, execute, row fetching and transaction completion;
native driver exceptions remain chained for diagnostics. Product history/session
routes handle these owner failures as unavailable responses, never as empty data
or not-found results. Driver details and query values are not user-facing errors.

Chat reads, writes, asset ownership and logical transfer are selected together by
`bootstrap/chat_storage.py`. The structured-storage lifecycle publishes them
through `runtime_chat_storage_exports` before chat consumers start, then closes
the reader pool after those consumers stop. No container factory can independently
open a local chat database. Startup checks the durable storage binding before
connecting to a newly configured target, initializes the write owner, verifies
the read connection, and only then activates a fresh binding.

To move existing chat state, stop the center, select the destination connection
and run the generic transfer command with `--domain chat`. The per-domain
`magi.bootstrap.chat_storage_transfer` entrypoint accepts the same flags without
`--domain`. Remote-to-remote transfers retain both connections and do not touch
inactive local chat files. Configuration changes alone cannot activate a new store.

Memory lifecycle assembly also injects the vector-index factory, asset-reference,
daily-mood and archive-query repositories. The unified memory coordinator wraps
archive reads in the existing governance barrier and uses these supplied ports;
it never creates a default implementation for these collaborators. Their current
shared-memory projections and local archive adapters remain separately owned from
the selectable L1 event store.

Plugin RPC receipts, background-event admission and notification-read
acknowledgements translate native failures at their persistence owners. Their
HTTP handlers depend on persistence failure contracts rather than database
drivers. Admission failure cannot start a plugin mutation or acknowledge a
background event; a lost storage confirmation remains unavailable or retryable.
Repository cleanup finishes before the original driver exception is translated
and retained as a diagnostic cause.

### Packaged storage clients

Release workers bundle `storage-sqlite` alongside `core-tools`. The MySQL plugin
installs its locked drivers into its own dependency directory and runs in a
supervised worker with the SDK and shared chat storage package. Host package discovery, trust, credential and lifecycle
rules apply to it. No external database driver is needed for a default local start.

The vector adapter connects to external Chroma servers through the v2 HTTP API
using HTTPX. The frozen worker's `--check-storage-runtime chroma` constructs and
closes the packaged HTTP client offline. MySQL validation belongs to plugin
dependency installation and real plugin contract tests.


### Plugin source journal

`runtime/plugin_sources.db` is owned by the `plugin_sources` Alembic chain.
Revision v1 adopts the existing connection/object/version/resource/checkpoint
journal without rewriting data. Revision v2 adds `source_coverage`, keyed by
connection and local source identity, with the accepted checkpoint revision,
coverage document and host acceptance timestamp. SourceStore initializes through
the same migration runner; it does not own runtime DDL. Revision v4 binds pending batches to the connection revision and backfill request, and indexes source receipts for erasure. A backfill continuation receives its own opaque page token in the durable scheduler job. It never replaces normal incremental progress. Staging and fetches cannot
advance accepted coverage. Scheduler v6 discards source push bodies and page tokens from terminal jobs.
Success, cancellation and permanent failure perform the same cleanup as part
of settlement. Only pending retries keep those fields.

Plugin sources revision v5 additionally keeps unresolved bounded intervals in
`source_coverage_gaps`. Each accepted batch updates the latest observation
and merges uncertain windows transactionally. A newer complete observation
can remove only the intersection for the same account, source and hashed
selection (query, containers, objects, fields). Cursor movement, missing
coverage and unbounded checks cannot repair a dated gap. Grant changes and
user-content clear invalidate the observations and gaps.

Plugin sources v6 binds live progress to a hash of the selected locations
and initial history policy. The original lower bound survives idle days,
new pages and restarts. A different profile or selection starts a separate
position without deleting accepted memory. Versioned photo checkpoints are
converted once at database upgrade. Incremental positions retain modification
time, and a pending Apple Photos scan revisits the boundary capture second.
Historical sessions lacking per-asset identity cannot establish per-asset
deletion barriers after an intentional rescan.

Delivery preparation runs while the intent is leased, before recording a provider
attempt. Its timeout or cancellation cannot imply an external effect and therefore
returns the intent to pending without consuming a send attempt. A prepared sender
is invoked only after the business owner rechecks visibility, expiry and the lease.
Speech preparation generates the clip; only submitting it to the audio adapter
enters `sending`. The common `core/delivery_policy.py` owns lease duration, retry limits and
backoff for both chat and control queues. Preparation and send deadlines are bounded
by the intent's remaining lifetime. The composition root injects the speech service
into channels; channels do not resolve bootstrap-owned speech singletons.


Explicit delivery destinations are validated only for a new chat admission,
after the durable request identity lookup. An identical retry reuses the accepted
snapshot even while discovery is unavailable. The endpoint catalog retains known
audio identities during discovery outages and marks them unavailable; failure to
discover an unseen address is an availability error, not proof of an invalid ID.


Chat consumers select read, session-command, cleanup or delivery-recovery ports.
`ChatService` owns cross-store cleanup and local attachment resolution. Its
persistence collaborator commits redaction and returns a `ChatCleanupPlan`, then
acknowledges completion in a separate transaction after trace and file cleanup.
If external cleanup fails, durable references remain for exact retry. The storage
adapter has no trace or filesystem deletion capability; its asset inventory port
only discovers candidate references, filtered against database ownership. The
composition contract aggregates capabilities solely for assembly and lifecycle.

### Shared-data receipt projection

Runtime trace migration v13 adds nullable `source_type` metadata and a scoped
index to `plugin_ingress_events`. The delivery boundary assigns it only to
validated device source observations. It survives completed payload erasure but
shares the existing 1,000-completed-row retention, epoch retirement, connection
clear and full-clear lifecycle. No additional health payload journal is created.
The shared-data browser reads current revisions from `plugin_sources.db` and
checks governed L1 visibility before returning their existing evidence payload.

Plugin source migration v3 assigns a monotonic `read_order` to retained revisions.
Its content-free sequence survives connection clears so pagination never reuses
identities after `VACUUM` or a clear/reimport. Cursor order describes source revision
admission order, not the time of the underlying health activity.

The `growth_memory` baseline schema includes persona/user-scoped thoughts
(`persona_reflections`) and reflection attempt receipts (`persona_reflection_runs`).
Full learned-growth clear removes both tables alongside milestones and norms.
Source and correction eligibility is rechecked by the memory owner at read and
write boundaries; user-dismissed topics remain suppressed across new runs.
