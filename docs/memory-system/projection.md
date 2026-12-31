# L2 Projection Pipeline

[Memory System Design](../memory-system-design.md)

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

A committed L2 admission wakes the flush worker. A ten-second recovery scan
also covers interrupted L1 handoffs, due retries and writes from other processes.
The worker wakes at the earliest partial-batch or persisted retry deadline. It
reconstructs that deadline from pending rows on startup and after each failed attempt.
Manual and background claims share a capacity check before taking durable leases. A full extraction queue leaves further work in the database.

The flush poller survives SQLite `BUSY`/`LOCKED` failures while claiming work.
It releases the operation guard and retries on the next polling interval;
durable pending jobs and stale-lease recovery remain the source of truth.
Other database errors still propagate so broken schemas are not hidden.

Extractors release both the shared memory-operation guard and the correction
guard during pure model stages, including the wait for provider capacity.
At dispatch, after admission, they briefly reacquire the guards in that order.
If acquisition takes longer than 100 ms, the worker releases provider capacity
and waits for the guards before resubmitting the same unsent request. This
does not spend a retry or repeat a completed model stage.
They check the correction/withdrawal revision and verify the complete running
lease set, descriptor and source blocks in a read transaction. The recipient
must still match the prepared adapter, endpoint, authorization snapshot and
privacy rules. Each application-level transport or JSON repair retry repeats
the check. A rejected dispatch sends no request and emits no provider usage
or prompt preview. Changed inputs return an eligible job to pending without
spending an attempt. A replaced lease can never transition its successor.

Before consuming a result or recovering from a provider error, the worker
reenters both guards and rechecks the revision and lease. A withdrawal cannot
recall an already transmitted request, but it still fences that result.
Exclusive maintenance or clear can cancel workers without waiting for model
capacity or a response. After joining workers and their heartbeats, the
exclusive owner returns interrupted attempts to pending for maintenance
recovery. A destructive clear then removes those rows with the other data.

Graph grounding reuses an index of unambiguous Unicode-folded catalog IDs,
names and aliases. Each lookup checks the SQLite revision. A name, alias or
identity change invalidates the index in the same transaction as the write.

Reconciliation and snapshot queues coalesce duplicate pending entity IDs. A
change arriving during active work schedules one follow-up. Entity locks live
only while a caller holds or waits for them. Identity resolutions are cached
for up to 1,024 evidence-scoped keys and invalidated on corrections or withdrawal.
Session-end review keeps up to 4,096 session/entity pairs in memory. Beyond
that limit a private temporary SQLite file holds the IDs until session review,
entity forgetting, shutdown or clear.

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
checks delivered job IDs together and loads active canonical L1 inputs for the
remaining obligations in bounded pages. The batch builder and evidence timestamp
reader also hydrate one page at a time. The handoff worker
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

### Interactive chat scheduling

The same durable projection queue owns both live conversation and background
work. Chat submits the controlled interaction kind and first-context fields.
Only memory chooses a batching owner and deadlines. An opening milestone does
not make every message in a persona session urgent. Live user messages are
scoped by user and session. Imported chat and plugin owners stay on their
source policies, including catch-up batching.

- Guided answers are eligible individually on arrival. A live session's
  first user message or a return after 45 seconds of inactivity has a 1.5
  second soft deadline. The preceding job's arrival time survives a restart.
- A continuing conversation normally batches up to 12 messages, waiting for
  seven seconds of quiet for a single message or twelve seconds for a burst.
  The oldest message caps the wait at 30 seconds or a shorter configured limit.
- A fresh undismissed suggestion makes the adjacent user reply eligible
  individually. Eligibility grants no right to accept, retract or change a
  fact. The [spoken reply checks](corrections.md) still apply.
- A single distinct user message arriving within 15 seconds of the preceding
  turn's completed, still-effective profile change gets a three-second soft
  deadline from its own arrival. The L1 comparison reads only the same
  session's adjacent messages. The queue retains just the predecessor event
  ID until claim or forgetting (`v76_chat_followup`). Claiming rechecks the
  scope, ordering, receipt and assertion. Dismissed, withdrawn, expired or
  unavailable evidence, repeats and retries keep normal scheduling. A second
  pending message restores burst batching. Earlier hints and shorter caps win.
- A timely [shared analysis](attention.md) hint can lower the existing ready
  threshold for its own pending turn. Earlier compatible messages in that
  batch can run with it. Repeating the exact preceding request does not
  request another expedited extraction. No new classifier, replay, or
  additional model request is scheduled by the hint.
- Claiming takes one ordered prefix per active chat scope. In-flight leases
  and retry deadlines remain barriers, including during manual flush. Other
  sessions continue independently. Token-split batches share an execution
  lock only within their live scope. Live jobs may overtake up to one bounded
  queue length of background work. Running calls are never preempted.
- After durable completion the runtime may send the client a content-free
  wake-up with the exact user, session and message IDs. Only a fresh read of
  the governed receipt can display a change. Polling covers a missed signal.

These are eligibility times. They exclude waiting for worker capacity, model
inference, retries and writeback. A standalone save still acknowledges its
durable L1 entry without waiting for L2. The `L2 chat prefix selected` log
records the scheduling reason and queue age (`waited_ms`) without message
content. `change_followup` distinguishes the three-second deadline from a
post-turn `analysis_hint`.

### Background batch policy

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
- The `runtime_worker` registers `memory_l2_consolidate` for episode promotion, merging, invalidation and missing episode summaries. Scheduled and manual consolidation leave Timeline experiences and drafts untouched.
- Episode summary backfill attempts at most eight generations per call, including failures and empty results. Existing valid summaries do not consume this allowance. Scheduled consolidation revisits the latest 500 active episodes and newly promoted episodes, promotes candidates once either their creation age or elapsed time since `time_end` clears the maturity threshold (so closed historical episodes promote immediately after import), and schedules a bounded follow-up pass when deferred episodes remain after making summary progress. Generated, attempted, and deferred counts remain distinct. Manual reconsolidation uses the same generation cap. Both exclude invalidated records before generation.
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
- Phase 1 fact extraction uses request-local sentence references (contract 14). After recipient filtering the host labels eligible current prose, for example `[E1.S2]`. The model returns a single `evidence_ref` per fact. The host supplies the exact text and supporting event. Recent context may still be cited as a bounded antecedent. Assistant messages, structural quotations, pasted dialogue, code and redaction placeholders cannot supply user facts. Comma clauses stay together so corrections and negations remain visible. Unrecognized references, copied quotes and supplied supporting IDs invalidate just that candidate.
- For [imported chats](history-imports.md), Phase 1 assigns each external participant a temporary label such as `[speaker=P1]` in order of first appearance after recipient filtering. Labels group turns by the host speaker ID within one prompt. The renderer omits speaker IDs and display names from the labels and leaves each unidentified turn unlinked. Only message references such as `#C1` identify reply targets. The prompt asks the model to keep concurrent discussions separate and omit claims that depend on an ambiguous speaker, topic or missing reply target.
- Evidence mode describes which text the fact needs. A correction that supplies the complete instruction and replacement value in the current message uses `direct` even after a follow-up question. A `clarification` needs a missing part from its immediate antecedents. A review cannot upgrade a contextual claim to a direct instruction.
- A bound claim keeps its Unicode range through grounding, profile filtering and persistence, even when the same words occur twice. The event, provenance, snapshot hash, exact slice and eligible author range must still match. Only durable event IDs, locators and hashes survive, never request-local labels. Explicit chat instructions require the existing semantic review to cite the candidate's sentence via `directive_ref`. A direct directive whose target has no grounded wording there is discarded before projection, including ambiguous cross-sentence pronouns. A supported statement alone does not grant directive authority. Alias declarations and event-only remember requests keep their own quote contracts. A spoken acceptance of a pending address must additionally declare `scope=standing` in the same extraction. Missing, temporary and uncertain scope cannot confirm it. The preceding suggestion, session adjacency, source name and complete reply are still checked before mutation.
- Phase 1 extracts current-batch entities, facts, and candidate observations from admitted events, using source-owned hints and extraction-profile instructions as anchors. Each fact includes a grounded linguistic temporal cue (`one_off`, `recent`, `recurring`, `stable`, or `unspecified`) that reflects explicit source wording only; it never owns retention policy. The host then assigns each retained fact a deterministic claim reference and verifies its current quote, evidence mode, and bounded antecedent IDs. Missing, out-of-batch, context-only, or unmatchable support rejects that candidate without retrying the full response and without expanding evidence to the whole batch.
- L2 extraction binds each batch to its auxiliary adapter. For a cloud or unknown endpoint, the shared memory privacy rules check the stored event and its frozen extraction text before admitting evidence. The same check covers recent messages, cross-session history, structured entity hints and unshortened catalog evidence. Cloud prompts use only names and aliases supported by permitted evidence. Filtered events remain available to local deterministic projection. If a batch has no eligible model evidence, it issues no extraction request.
- Entity resolution, self-report review and format retries also check their receiving adapter. If a strict remote reviewer would receive a draft built from local-only context, the host skips that review request and discards the claims requiring it. Local L1 records retain their original text and durable evidence IDs.
- Phase 1 entity candidates are admitted only when their exact surface occurs in eligible current evidence. Cross-script translated normalized names are restored to that surface before typed entity resolution, and alias signals absent from the same evidence are discarded. Imported Markdown occurrence checks exclude blockquotes, code, and pasted dialogue. Extracted entity mentions are then attributed only to events that literally contain the surface or retained normalized name. A context-only entity may be used transiently only for a validated contextual claim when its exact catalog ID and canonical name already exist, but it cannot create catalog records, aliases, event-entity links, or mention evidence for the current event. Underspecified entities are not registered.
- Grounded Phase 1 claims receive a deterministic semantic route before projection. The graph projector consumes that same route decision, including graph-only relationship and derived-rule routes. Predicate/fact-kind mismatches authorize neither target. `INTERESTED_IN` accepts an explicit stated interest classified as either `explicit_fact` or `stable_preference`. Only routes that explicitly target the graph and have resolved catalog endpoints become graph candidates; independently eligible assertion routes are not discarded merely because an optional graph endpoint is unresolved. The graph store owns merge, corroboration, exclusivity, and opposite-predicate handling; facts are projected only from their grounded Claims.
- Entity disambiguation is an optional enrichment. If it exhausts its model/JSON retries, affected mentions remain unresolved and no fallback entity is created. Independently eligible Assertions, reviews, and terminal outcomes still persist with an explicit degraded-stage marker.
- Host materialization reads the complete active Claim/evidence ledger required for occurrence, currentness, conflict, and lifecycle decisions. This host-owned retrieval does not call an LLM and is never truncated to fit a model prompt.
- Phase 1 resolved entities may be used to fetch directly linked L1 event text through the event-entity index; this is preferred over asking the model to rediscover history. External source events without a session must not fall back to arbitrary same-user recent chat context.
- The host derives family, evidence, confidence, horizon, volatility, lifecycle, review eligibility, and safe conflict actions from routed Claims and the complete active ledger. A deterministic renderer produces the user-facing factual description without a second model call.
- Passive observations remain graph or episode evidence. They never enter the direct Assertion write path. A graph-derived rule may independently promote aggregated observations into expiring recent context after its own observation, distinct-day, time-span, and recency thresholds; durable profile conclusions additionally require a plugin-declared non-passive signal preset and explicit durable permission.

## Durable conversation understanding

Only completed, admitted conversation replies with text create post-turn
intent. A receipt for continuing work in the background belongs to the
user turn that requested it and carries the task and attempt identity.
The host distinguishes conversations from guided first-context stories at
acceptance. Stories and separately inserted bootstrap openings remain chat
truth without personality or post-turn understanding admission. The
ordinary evidence projection for guided answers is independent of this rule.
The chat database records the intent atomically with visible assistant
acceptance. Live processing and restart recovery use the same reader and
the same key derived from the last accepted message ID. It owns frozen batch
membership, model analysis, fenced leases and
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

## Durable extraction retry policy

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
The knowledge page can flush pending projections. Recovery operates on eligible
failed jobs through their dedicated retry actions. Neither the inspection drawer
nor the public API can inject a synthetic event, replay an arbitrary original,
reconcile an arbitrary entity or force snapshot regeneration. Manual entries
use their own writer and governed L1 projection.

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
