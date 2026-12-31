# Memory configuration and data management

[Product Configuration Guide](../product-configuration-guide.md)

## Memory System

Memory facts in Manage Memory, Pending, Overview, About You, Knowledge and Recall
use the host's complete fact description, including the subject, object and any
retained time qualification. Internal affinity values such as `like` are not
standalone memory descriptions. Sources, assertion types and lifecycle states
use localized product labels. Missing descriptions or unresolved entities are
shown explicitly without guessing names from internal IDs. Correction forms show
the fact separately from their semantic editor; controlled options have localized
labels while the submitted value remains structured. These display rules do not
change confirmation, promotion, evidence or forgetting policies.

The daily source pulse requests `include_activity=true` on the day summary.
The service derives counts, latest timestamps and intervals from one read
of the entire service-local day, excluding the next midnight. An interval
continues while each consecutive gap in a source is at most 45 minutes.
The client positions intervals against the service's four-hour ticks, including
23- and 25-hour days. A dot represents an interval too short to draw at the
current scale. Event bodies are loaded only on the detail page.

The summary feed keeps the visible rows, server offset and counts together per
filter and language. A background refresh preserves both loaded pages and an
in-flight request for older summaries. It publishes one complete snapshot,
deduplicated by summary ID. Failed reads offer retry without discarding a
confirmed snapshot. A failed refresh must rebuild from the first page through
the requested depth, even when the user selects older summaries instead of
retry. Only an uninterrupted append may reuse the last confirmed server
offset. Content resets invalidate these snapshots and pending reads.

Chat memory references, Pending judgments and conflicts, portrait items, and Recall
results share an on-demand evidence detail. It reads the exact assertion or
relationship identity, then loads referenced source records with source labels and
occurrence times. Every source remains reachable through pagination. Missing
references, unavailable records and retryable read failures are distinct states;
legacy chat references without identities cannot fabricate a source link. The
detail opens the existing correction dialog with raw values and concurrency tokens,
or returns an unmaterialized review to its existing edit flow. Forgetting a source
requires its own confirmation and uses the existing source-deletion cascade; it
does not relabel record-error correction as forgetting. Manual-entry sources are
deleted through their owning manual-entry workflow after checking the linked event;
missing owner identities disable that action. Chat-source forgetting removes the
memory projection and explicitly retains the original chat message.

Source detail resolves a manual record's owner from its governed event before
showing the current entry for confirmation. Mismatched or missing owners
disable deletion. The generic event endpoint must never delete a manual entry.

Bulk source forgetting requires a verified connection snapshot and a selected
connection when multiple accounts are available. A failed or pending verification
never means zero connections. Invalidation or a changed binding revision retires
the current preview, including any pending confirmation.
Confirmation names the account and previews the distinct active and archived records in
that scope. History-only sources offer an explicit all-accounts confirmation. The API
requires either a connection ID or an explicit all-connections selection.
The preview issues a single-use confirmation valid for five minutes. A service
restart, expiry or a change to any selected event ID requires a new preview
and another user confirmation, even if the total count stays the same.
Cleanup retries stay limited to the IDs the user confirmed.

The standard memory pages share a 960 px reading column. Stories show memory
updates. [Timeline](timeline.md#experiences-and-original-records) owns experiences,
their drafts and organization suggestions. Experience evidence in chat and
Recall opens its Timeline detail.
Pending uses the toolbar when multiple categories have items. Recall uses it to
switch between current memory and archived history.

Recall separates current memory from Archived history. History supports keyword
search and blank browsing, labels source text and summaries as historical, and
shows original and archive times. Partial archive reads and incomplete semantic
searches offer retry and cannot claim exhaustive absence.
Open evidence and archive views discard cached content and pending reads when
memory governance changes. A missing record never falls back to a prior conclusion.

About You starts with a fact input and three optional writing prompts. Once
basic profile data is present, unformed dimensions appear as prompts for
projects, preferences and collaboration. Selecting a prompt focuses the input
with an editable opening. Only submitting it creates a manual entry. Formed
dimensions show their actual summaries or items. Profile fields and portrait
items reveal an evidence icon on hover or keyboard focus.

Memory overview previews up to three current, non-private decisions about the
user. The dashboard filters before pagination and returns the total for this
preview subset. The link to **Pending** uses the shared sidebar count, including
private decisions and two-version conflicts that need the dedicated review page.
Optional items never enter the preview. Pending groups are filtered before pagination.

- **Decisions** covers current, unconfirmed self-profile changes to communication
  preferences or private fields, contradicted judgments and live profile conflicts.
  This is the only group counted by the Memory sidebar badge and the Pending tab.
- **Optional** contains ordinary tentative observations, plans, reviews before
  materialization and memory-update summaries. These remain available for
  correction without creating a running backlog on the sidebar.
- **Later** contains deferred profile conflicts. Restore a decision here before
  choosing a value.

The page prioritizes decisions. With only one nonempty group it shows the list
directly. Private profile proposals are omitted from inline overview previews
and start collapsed on Pending. Their details and actions appear on explicit
reveal, and a new version starts collapsed again. Entity classification proposals
and historical namesake audits belong to **Manage Memory → Manual Maintenance**
in Developer Mode and are excluded from the personal counts.

The lead story and up to three older summaries on the overview open the story feed.
Source coverage links each row to its details and groups processing records,
queue status and source management in the same panel. The footer groups record
counts, positive daily changes, storage and semantic search status.

Memory overview and source pages preserve independently available snapshots when
a sibling request fails and show a partial-data notice with retry, including on
background refresh failure. Unavailable counts, runtime state and sync times remain
unknown. On the overview and sources pages, a successful status read identifies
built-in event streams such as conversations and manual entries as recorded live
and shows their most recent event time. A failed status read leaves every
source's status and sync time unknown, including built-in streams. Source totals
aggregate all connections. Account-specific names, batch sizes and sync
timestamps appear only when one connection owns the row.

In a source detail view, the summary still covers the source. Selecting an
account scopes the record feed, future cursors and actions to that connection.
Clearing the selection restores the combined feed. Date presets, the date
picker and record groups use the viewer’s local calendar. The source summary
keeps its own service day. Report the number of
loaded originals separately from aggregate counts. Account names use the same
disambiguating ID in filters, display preferences and deletion dialogs. A
disconnected record remains visibly attributed to its former connection and
cannot authorize media or silently retarget a surviving account. A change of scope retires
old responses. Refresh the visible depth with fresh continuations after a
source change. Reopen a record by event ID through the ordinary evidence viewer.

The [source record projection](../plugin-extension-architecture.md) supplies
photo, music and web fields. The host renders the list, gallery and preview.
Web destinations open only on explicit request. Source preview preferences
are off by default and independent of the experience reader. Save consent
on this device for the current center epoch, profile, source, plugin,
connection and connection revision. Allow revocation even when the
connection or image is no longer available. An opt-in does not grant OS
or plugin access. Fetch only visible thumbnails, requesting the full image
when the user opens it. Drop open media on a binding or access change.
Keep authorized text readable when images are unavailable. A background read
may fetch records and status concurrently but must validate the account snapshot
before showing refreshed media. On failure, allow users to revoke a saved display
choice locally. Chat updates do not disturb a non-chat source viewer.
Processing status remains visible before the first memory is stored, and refreshing
unavailable status does not replay failed jobs.

The shared processing status distinguishes memory extraction from post-turn
conversation processing. Conversation work reports pending, running and failed
counts with its own bounded retry action. A retry receipt means work was queued,
not that derived memories or interaction state are complete. Unavailable backlog
reads remain unknown and offer refresh instead of showing an idle state.

Magi now exposes a lifecycle-based memory system instead of the older feature-stacked memory layer framing.

The current conceptual model is:

- `L0`: short-term attention
  A bounded, disposable projection of the current focus, current situation,
  open loops, active objects and their relevance, and local constraints needed
  to receive the next conversational turn naturally

- `L1`: event memory
  Long-term normalized source events and the factual base for later recall

- `L2`: structured cognition
  Entities, relationships, and defensive ToM assertions derived from L1

- `L3`: reflection memory
  Summaries and distilled insights generated from retained event streams

- `L4`: procedural memory
  Reusable strategies, execution heuristics, and learned failure avoidance

Product expectations:

- users can understand the lifecycle of memory at a high level
- ordinary users should see memory through natural-language recall, evidence, and correction workflows before seeing layer-specific internals
- advanced memory configuration remains expert-oriented
- L0-L4 workbench and inspector surfaces should be treated as expert/operator tooling, not as the default user memory experience
- first-run onboarding should not force detailed memory tuning
- settings should expose the main lifecycle toggles and key pipeline switches
- the L0 toggle description should explain short-term attention and continuity;
  it must not promise transcript storage, task recovery, or crash recovery
- general memory settings should expose a global hot-memory retention window, whether aged history is deleted or archived, and the archive directory when archiving is selected
- the managed memory storage directory remains an internal runtime path until live path switching and migration are supported safely
- general memory settings should also expose retrieval reranker controls, including whether LLM reranking is enabled, whether it runs locally or remotely, and where managed local reranker models are stored
- vector writes remain asynchronous. Server operators may select derived-index storage through `agent.memory.vector_storage`; model/provider selection remains independent. The ordinary Settings UI and system-settings tool do not switch storage backends while the center is running.
- L1 through L4 require an active embedding mode, an enabled layer and its vector
  switch for live vector work. If the configured settings reader fails, vector
  work pauses until it recovers. Only standalone stores without a reader use
  the vector switch supplied at construction.
- changing the active embedding model must run a save preflight: model or dimension changes for existing vectors require a strong confirmation and should prompt users to rebuild vectors; remote provider/base URL changes with the same model and dimension may show a softer provenance warning
- Settings → Memory & Backup → Data & Backup shows vector ready counts under Vector maintenance. Rebuild Vectors starts a persisted background job. Same-model rebuilds keep previous searchable material available while each current item is refreshed, let newer normal writes win over older rebuild work, and report cancellation or an embedding-identity change instead of claiming a partial mixed rebuild succeeded. Saving a vector-affecting configuration change must first stop and await the current rebuild and briefly prevent a new one from starting until the runtime has refreshed; ordinary embedding requests that started under the previous configuration must be discarded if they return after that boundary. The selected local embedding variant is part of this identity-affecting configuration and must round-trip through Settings. After switching to an incompatible embedding model, search coverage becomes complete progressively during rebuild; zero-gap atomic switching would require a separate shadow-index workflow and is not part of the current product contract
- the Knowledge Memory workspace should let operators manually claim and run currently pending durable L2 projection jobs
- the memory maintenance panel reads current layer switches, registered schedule
  availability, and recent execution records from `/memory/maintenance/tasks`.
  Enabled, disabled, paused, partially available, and unavailable states are
  distinct; failed requests show unknown rather than retaining a healthy state.
  The panel refreshes every 30 seconds while open and supports manual retry.
  Availability and the latest execution outcome are separate: handler-declared
  failures are persisted as failures even when no exception is raised, and
  explicit memory-handler skips are displayed as skipped runs.
- L1 event memory should default to a 30-day hot retention window
- graph-spreading recall should default to enabled for relation-assisted memory retrieval
- memory search must distinguish unavailable results from a successful empty result,
  provide an inline retry, and ignore responses for a query the user has replaced.
  Repeated submission of the same pending query must not start duplicate requests.

The current settings surface should support at least:

- enable or disable `L0` through `L4`
- the L4 switch controls observation and use of execution reliability and
  [explicit task defaults](../memory-system/procedures.md). No separate
  background model turns repeated attempts into reusable directions.
- configure how many newly accepted complete turns trigger an L0 attention
  update; the default is 3, with an allowed range of 1 through 20
- configure the conversational idle delay before pending accepted turns are
  understood; the default is 30 seconds, with an allowed range of 1 through 300
- configure the hard maximum attention-update delay from the first pending
  accepted turn; the default is 90 seconds, with an allowed range of 1 through
  600 and it must not be shorter than the idle delay. This deadline applies
  only while the in-process attention scheduler remains running
- configure the separate maximum delay before already changed L0 state is
  checkpointed
- configure a global memory retention window
- choose whether aged history is deleted or archived into date-partitioned archive databases, with a configurable archive directory
- enable or disable memory retrieval reranking
- choose reranker execution mode (`local` or `remote`)
- configure reranker candidate count and timeout budget
- configure local reranker model reference (`managed` cache ID or external file path)
- enable or disable query expansion and configure the maximum number of expansion queries
- enable or disable graph-spreading recall for relation-assisted memory retrieval
- enable or disable user confirmation reminders for profile-memory conflicts
- configure how long L2 waits before refreshing the About You portrait after assertion changes, so repeated updates can be merged
- enable or disable L3 LLM reflection

### External records in conversation

In the chat composer, open **Records for this message**. Choose saved sources,
include or exclude chat and optionally limit the dates. Each date includes
that entire calendar day in the viewer's timezone. Choose **Use once** to
apply the selection or **Use defaults** to withdraw it before sending.
Extra reply destinations must be removed first. The selection is transient,
expires on acceptance or a session change, and is never a session default.
The search reads stored originals only.
Disabled, removed or changed connections cannot be replaced with a different
account. A selection does not change the policy for subsequent conversation
or authorize external delivery. A retry must keep the submitted scope.

Memory settings exposes `agent.memory.external_memory_use` for the local owner.
The default `query_only` permits external records for an explicit owner search
such as “Search my notes for the repair shop” or through a selection for
this turn. A question about a personal detail can initiate verification within
chat without enabling connected sources. Selecting sources fixes the search
to that selection. In this
mode, ordinary conversation and its portrait sidebar can still use native
chat evidence and settings entered by the owner. The `chat_association` option
also permits related imported records, notes and connected activity in owner
chats. This setting applies to all personas in the installation.

An explicit instruction such as “Use only our chat history” or “只查聊天记录”
narrows this turn to native Magi conversation records under either setting.
It does not change the installation default. Imported chats remain external.
A source mentioned or guessed by a tool cannot widen this restriction.

Both settings respect the source, correction and provider privacy controls.
Neither setting authorizes background persona reflection over external records.
This control governs new reads. Text already shared in a conversation remains
in that transcript until the owner removes it. It does not change collection,
retention, or the owner's access in memory management.

### Private channel accounts

To use an external messaging account, start a direct message from that account,
then open Memory settings in the authenticated app. Compare the channel, account,
chat and thread IDs with your provider, enable only your own binding and save.
The first unconfirmed message registers a destination candidate. Send it again
after approval. Group chats are ineligible. The nickname alone cannot establish
identity. Existing installations start with no approved external accounts.

Approved accounts can use private memory, run control commands and receive private
messages. Disable one binding or revoke all, including disconnected accounts,
and save. The separate tool auto-approval setting cannot grant owner access.
The host stores the approved recipient fingerprints in
`agent.memory.owner_channel_refs`. The authenticated channel bindings response
lists direct message candidates separately from sender-level approval settings.

### History search performance

Settings → Memory → General configures `agent.memory.history_performance` on
the connected center. Economy uses a 32 MiB on-demand history feature cache,
Auto (the default) uses 160 MiB with idle preparation, and Speed uses 384 MiB
with idle preparation. Optional `cache_mib` (0–1024) and `prewarm` override the
mode. A blank budget and inherited warmup use the selected defaults. Zero
disables reuse and preparation, even with an explicit warmup preference.

The budget concerns reusable history features in memory. Working sets,
model weights and the rest of the service use additional resources. Changing
the mode leaves retention, archive coverage, user corrections and embedding
settings unchanged. Unprepared history remains searchable.

### Memory data management

Open **Settings → Memory → Data Management** in Quick or Expert mode.

**Check usage** measures files on the connected center on demand. The overview
shows only active memory databases (including their journals and local indexes).
The usage panel also lists the selected archive directory's dated databases,
managed resources and manual-entry assets, downloaded models, and the built-in
backup directory. External originals, model references and separately saved
backups are out of scope. These are logical file lengths, not physical free
space. An external database provider has unknown active usage and can still
report the other local categories.

**Inspect database indexes** requests a bounded local SQLite page scan. The
vector and chunk tables, full-text structures, other indexes and reusable
pages are subsets of their database columns. Counts include owned indexes
with their table category. SQLite can reuse free pages without giving those
bytes back to the filesystem. Unsupported, inaccessible and timed-out page
scans return unknown, independently for active and archived data.

The same inspection reports **Semantic index size** from stored L1 metadata.
Active counts include undeleted originals, originals with chunks, and individual
chunks. Archives count originals per file, originals with structurally valid
stored vectors, and their vector chunks across models. Chunks can exist before
encoding. Duplicates across archives, older models, access rules and corrections
can all make these counts differ from searchable items.

Expand the estimate to see its inputs. The estimate uses four bytes per value
at the configured local model dimension. It counts existing eligible active
chunks and one chunk per eligible unchunked original with nonblank text in the
first 128 characters, plus existing archive vector chunks. Long texts can
need more chunks. Missing dimensions or counts leave the estimate unknown.
This describes the vector values alone. Do not add it to measured disk use
or use it as the extra space needed for a rebuild.

**Clear search cache** drops prepared history windows and result pages in RAM.
It leaves original and archived data, vectors, models and preferences intact.
The display shows the current feature cache estimate and its budget. A later
read or idle preparation may refill it. Vector maintenance below tracks semantic
index coverage independently.

| Action | What the user sees |
| --- | --- |
| Create backup | Writes a version 2 `.magibackup` for restoring the center. Password protection starts enabled. |
| Export readable data | Writes a documented JSONL ZIP with records and referenced assets. The optional short-term attention (L0) checkbox starts unchecked every time the dialog opens. The API also defaults to excluding L0. |
| Restore backup | Inspect the package first. Settings shows the creation time, versions, encryption, scope, counts, compatibility and warnings. Encrypted packages prompt for a password. Confirmation replaces every reviewed category, including clearing categories absent from the backup. The center first saves an unencrypted safety backup in its private backups directory. |

Backup and restore require the active bundled SQLite chat store and a completed
storage transfer. Readable memory export also works with external chat storage.
All three actions use the selected L1 store. After changing the archive directory,
restart the center before starting an operation.

One operation runs at a time. Settings reconnects to its persisted progress
after navigation, loss of a start response, or restart, including when a restore
restarts the memory runtime. The package allows ZIP64 members up to 16 GiB and
64 GiB total uncompressed, subject to free space and per-asset limits. The
Settings uploader and desktop download each support up to 2 GiB. Larger backups
stay at the selected destination on the center.

**Clear All Memory** runs exclusively and removes private candidates, operation
records, abandoned snapshots, restore journals and automatic safety backups.
Files the user saved in an external directory remain there. For the exact vault
inventory, readable fields, and recovery behavior, see
[Memory data portability](../memory-data-portability.md).

### Memory layer behavior

When an L2 extraction reaches the daily background token cap, its durable batch
returns to pending until the budget resets. Restarting the service preserves
the deadline and the remaining retry allowance. Deterministic work can continue.

- `L1` is the long-term foundation
- `L2`, `L3`, and `L4` depend on `L1`
- `L0` is derived short-term attention, not transcript truth or durable user
  truth
- an L0 update may begin only after an accepted complete turn is durable and
  terminal; it affects later turns and never feeds the current user message
  back into its own answer
- active L0 attention is injected directly in a small labelled block, while
  background attention is included only after a current-message relevance
  match and is labelled as reference-only rather than a new instruction. That
  inclusion does not change the stored item back to active
- L0 may help formulate a long-term-memory query but does not enter the L1-L4
  retrieval index
- post-turn understanding should be shared across L0, personality, and
  durable-memory candidate extraction when practical, while each destination
  keeps independent validation and storage authority
- runtime telemetry should not be treated as equivalent to user-authored memory
- user-visible chat transcript is not owned by `L1`; it is owned by the dedicated chat domain store
- expert memory controls belong in Settings and operator tooling, not first-run onboarding
- personal profile settings are user-confirmed facts; memory-derived values may be shown as suggestions, but accepting and saving them is the action that turns them into authoritative profile settings

The destructive **Clear All Memory** action is broader than L0-L4:

- it removes chat history and managed chat files, session summaries and traces,
  working/orchestration state, all memory layers, manual-entry assets, external
  channel conversation mappings and receipts, notification cursors, and queued
  proactive notifications plus their delivery history
- it erases existing center diagnostic log contents while center writers are
  paused; new operational entries can appear after the boundary
- each connected desktop clears its own caches and logs separately; an
  unreachable device can still show an explicitly opened earlier offline
  snapshot until it learns about the clear. It must reconcile the durable epochs
  and clear obsolete content before returning to the live app. Known local
  clear/restore intent or incomplete cleanup blocks the offline reader entirely
- it preserves product configuration: installed/enabled channels, external
  account authentication, channel binding preferences, LLM settings, persona
  settings, and unrelated runtime notifications are not remembered
  conversation content
- the confirmation and completion copy must describe this real scope rather
  than saying only “L0-L4”
- before deletion starts, the center records a durable operation ID. Closing
  the requesting client does not stop it. Center restart resumes restricted
  recovery before ordinary storage access; a completed ID never deletes twice
- partial center cleanup keeps center maintenance pending. A device cache/log
  cleanup failure blocks that device and retains its own retry marker, without
  making the completed center job pending again
- the client retains an operation ID before sending so an uncertain network
  response can be inspected or retried without inventing a second operation
- a clear action is exclusive with turn submission: it waits for an admitted
  send to settle, blocks new sends during the boundary, and releases the
  composer only after success or failure is known

The host prevents already-seen messages and cleared session identities from
returning after this action. It cannot classify a remote-platform backlog item
that reaches Magi for the first time only after the clear. Until channel
plugins participate with a provider-side cursor or time/sequence watermark,
the product must not imply that clearing local memory also deletes or blocks
unseen history still held by the external service.

Current storage implementation notes:

- `agent.memory.db_path` is persisted for forward compatibility, but the current Settings UI hides it until runtime directory switching and migration are implemented; active memory still uses `data/memory/`.
- `message_queue.db` is reserved for runtime command persistence, not long-term L1 memory.
- `chat.db` owns both chat presentation state and model-facing continuity, but in
  separate schemas: visible transcript rows drive the product surface, while the
  canonical Model Context Log/Surface drives later model calls. Neither L0 nor
  the visible transcript is a fallback prompt store.
- `~/.magi/config/lifecycle.yaml` owns local data lifecycle policy for runtime telemetry, LLM usage rollups, LLM prompt-cache diagnostics, command queue history, scheduler history, chat asset GC, and ephemeral job TTLs; it is copied from `backend/configs/lifecycle.example.yaml` on first run.
- L1 is stored in `data/memory/l1_events.db`.
- `data/memory/l1_events.db` is now a lossy canonical projection target for `user_text` and `assistant_final` only; it is not the transcript source of truth.
- when history behavior is `archive`, aged-out hot-path events are copied into the configured archive directory as `YYYY-MM-DD.db` before being removed from the active L1 projection; the default archive directory is `data/memory/archive/`.
- the global hot-memory retention window currently applies to active L1 history projections and L3 history summaries; it does not prune L2 knowledge or L4 skills.
- L0/L2/L3/L4 are consolidated into `data/memory/memory.db` (multi-table layout).
- Workbench Memory owns four distinct timing controls:
  `checkpoint_interval_seconds` persists an already changed projection;
  `attention_update_turn_threshold` defaults to 3 accepted turns;
  `attention_update_idle_seconds` defaults to 30 seconds; and
  `attention_update_max_delay_seconds` defaults to 90 seconds. The final three
  decide when pending turns are understood and must not be described as
  checkpoint, transcript-retention, or task-recovery settings.
- pending L0 analysis batches and their retry timers are in-process only.
  Normal quit makes a best-effort flush with a five-second budget; force quit,
  a crash, or a timed-out flush may drop pending analysis. Restart restores
  checkpointed attention but does not replay a durable L0 analysis queue
- L0 item expiry is currently fixed by item kind rather than exposed in
  Settings: six hours for current situations, 24 hours for focus, active
  objects, constraints, and recent consensus, 72 hours for open loops, and one
  hour of non-prompt retention for resolved or superseded items
- Layer vectors are stored per layer (`L1/L2 entity/L2 relation/L3/L4` vector tables) instead of a shared `embeddings.db`.
- The vector backend is fixed to sqlite and vector writes stay async; Settings no longer exposes backend or scheduling switches.
- Vector table identity is strict for incompatible embeddings. Remote vectors are keyed by model, dimension, and text-builder version; local vectors are keyed by model file hash, dimension, and text-builder version. Provider provenance changes are surfaced as warnings but do not invalidate the hard identity by themselves.
- L2 projection batching timing and host conflict policy remain internal runtime behavior rather than ordinary user-facing settings.
- `agent.memory.l2.portrait_projection_refresh_delay_seconds` controls the debounced About You portrait refresh after L2 assertion changes. The default is 120 seconds, and repeated changes for the same user during that window are merged into one refresh.
- L2 consolidation produces activity segments. It no longer promotes them to
  experiences. Timeline discovery and the optional model assistance have
  separate controls under Timeline → Experiences → Organization settings.
- Profile-memory conflicts compare a proposed change against the exact current assertion. The decision checks both versions, ownership, scope and visibility again inside the L2 write transaction. A stale decision cannot resurrect a removed value or replace a more recent correction.
- When conflict reminders are enabled, both the maintenance scan and an inbox read can publish the newest live proposal per scoped slot. Repeated scans do not bump the same version. Additional evidence for an unchanged pair invalidates old action IDs while preserving read and deferred state. The bell stores only opaque references and a generic title. The Pending page renders the two facts directly from L2. Resolved, obsolete or unavailable pairs are filtered before pagination and counts.
- Deferring a conflict removes that version from the active count and bell without rejecting it or changing any memory. Pending can restore a deferred version while both sides remain current. Deferrals live with the notification, separate from plugin suggestion dismissals.
- Accepting a change makes it current from confirmation onwards and preserves the earlier value as history. Keeping the existing value rejects only the conflicting proposal.
- Memory facts use the same host-owned description in management, pending review,
  overview, About You, recall, and correction surfaces. An unresolved object or
  unavailable description is shown explicitly; a missing display contract is a
  loading error with retry, not permission for the page to invent a sentence.
  Correction controls keep structured values separate from their visible text.
- About You display explanations never become chat facts. Prompt context is
  generated independently from qualified, complete facts. Previously materialized
  portrait prompts must satisfy the current contract before reuse; a temporary
  read failure may retain a qualified last-good prompt but cannot revive an
  unqualified cache.
- Managed local reranker assets belong under `~/.magi/cache/models/rerank/<managed_model_id>/`; externally referenced local reranker files stay in place and are referenced by path only.
- Current `local` reranker execution first tries a configured provider instance such as `llm.providers.local.services.chat` that points to a local OpenAI-compatible service.
- If that local provider path is unavailable and a managed/external local reranker model file is configured, retrieval may fall back to direct `llama-cli` execution against that local model file.
- If neither the local provider path nor the local CLI path is available, retrieval falls back to heuristic reranking.
- `llm_usage.db` lives under `~/.magi/runtime/`.
- `llm_usage.db` may include bounded prompt-cache diagnostic rows controlled by `lifecycle.llm_usage.cache_observability`; disabling that setting removes those rows during lifecycle cleanup.
- `runtime_trace.db` is reserved for execution observability and live runtime notifications, not durable chat transcript recovery; raw trace data defaults to a 7-day retention window.
- managed chat attachment and derived text files live under `~/.magi/data/resources/chat/`; an explicit user message/session/history deletion makes the content inaccessible before file cleanup begins. Shared files remain while another visible message owns them. **Clear all data** always deletes every managed chat attachment and derived file; there is no retention override for that destructive action. If private file cleanup is interrupted, the full clear remains pending and startup finishes the cleanup before normal use resumes. `lifecycle.chat_assets.delete_on_session_delete` controls only the separate periodic orphan sweep for session directories that no longer have active chat rows.
- runtime logs are governed by size-based rotation limits rather than lifecycle
  row retention; the destructive Clear All Memory action is the explicit user
  boundary that erases their existing contents.
- rebuildable plugin state belongs under `~/.magi/cache/plugins/<plugin_id>/`, not under memory storage.

## Operator Memory Access

Memory Governance and the raw events, knowledge, and skills workbenches require
a confirmed expert-mode preference. Quick mode hides the governance navigation
and direct operator URLs redirect to `/memory/overview`. Saving a mode change
re-evaluates both navigation and active routes. Until the preference is loaded,
or if it cannot be read, operator tools are not exposed. Ordinary memory pages
remain available in both modes.

Source detail and timeline settings share one sync/backfill request controller.
It tracks the connection and job identity, keeps queued/retrying/continuing work
busy, prevents duplicate submissions, and retires responses when the selected
connection changes or the view unmounts. An older terminal job cannot complete a
new request. An admission with no observed job expires after 90 seconds without
reporting success; transient polling failures retain known running work.

## Server vector storage

`agent.memory.vector_storage.backend` defaults to `sqlite_vec`. An optional
`sqlite_path` stores all five indexes in a separate SQLite file. `chroma` selects
an external Chroma service through its v2 HTTP API. The client is included in Magi.
`chroma.host`, `port`, `ssl`, `tenant`, and `database` identify that service.
HTTPS verifies the server certificate. For a private certificate authority, set
`SSL_CERT_FILE` in the Magi server environment to a PEM trust bundle that includes it.
`chroma.headers_env` names an environment variable containing a JSON string map of
authentication headers; credential values are never saved in Magi configuration.
Timeout and reconciliation intervals are bounded server settings.

These are startup settings. Stop the center before changing storage, retain the
source database, and rebuild all vector layers after the change. An already-bound
Chroma namespace rejects a different remote endpoint identity instead of silently
leaving its existing data behind. Remote access can fail independently of source
persistence: failed projection operations remain durable and are retried. The
storage adapter filters obsolete revisions before returning search results.
A collection cleared during a search or vector read yields no matches once the
client confirms the configured database still exists. Database and service
errors propagate to the caller.

The [memory API client](../../frontend/src/api/modules/memory.ts) exposes the endpoints and their typed results. The response models for [working memory](../../frontend/src/api/modules/memory/attention.ts), [knowledge](../../frontend/src/api/modules/memory/knowledge.ts) and [activity segments](../../frontend/src/api/modules/memory/episodes.ts) live with their respective domains. The [Timeline client](../../frontend/src/api/modules/timelineExperiences.ts) owns experience reads, drafts and edits.

### Source privacy and removal in the client

The connected service receives the sample to simulate ingestion and the primary
chat endpoint without invoking any model. It also reports the saved location
classification of chat, auxiliary and summary models, embedding and vector
storage, including the runtime fallback to the chat selection. Local is an
address classification that can include private networks. It cannot inspect
proxy forwarding or independent plugin traffic. Vector and auxiliary model
recipients need their own checks. The connected service can be on another
machine.

Disabling stops collection. Clearing a connection cache keeps imported memory
and the checkpoint. Disconnecting also removes that connection's state and
credentials. Forgetting one identifiable object prevents future revisions on
that connection. Clearing a source withdraws the selected records and blocks
their known versions, allowing genuinely new versions. Separate messages,
external originals and existing backups remain. Restoring an older backup
can bring data back. These actions do not promise forensic erasure.
