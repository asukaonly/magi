# Task-Agent Runtime Architecture

A user message enters through [chat ingress](../backend/src/magi/chat/ingress.py). Accepted submissions and replay fingerprints belong to [turn receipts](../backend/src/magi/chat/ingress_receipts.py). [Delivery](../backend/src/magi/chat/ingress_delivery.py) hands an accepted turn to memory and the runtime command queue.

Before projection can wake background inference, a persisted turn ready for
delivery signals up to two seconds of foreground demand for its core model.
The first guided turn allows four seconds to observe the L1 receipt and
required durable L2 job on cold storage, with a five-second demand signal.
It exits on confirmation without waiting for extraction. A missing receipt
still fails closed and can be retried with the same turn ID.
The signal holds no permit or database lock. Failure before enqueue releases
it, and retries of queued turns do not renew it. Memory still drains durable
handoffs while a constrained shared model is busy, deferring automatic L2
claims outside the operation guard. One poll interval bounds voluntary
deferral even if slow handoffs interrupt the capacity checks. In-flight
handoffs finish normally. Only the limiter governs actual dispatch.
See also [guided import](product-configuration/history-imports.md#confirmation-and-first-chat).

## Purpose

This document is the source of truth for Magi's current task-agent runtime. It
covers ordinary chat turns, headless/background execution, child runs, runtime
control, completion governance, reasoning policy, persistence, and read-side
projection.

The architecture is model-first but runtime-governed:

- the main model decides task semantics and the next useful action;
- deterministic code owns admission, permissions, effect policy, budgets,
  cancellation, persistence, completion requirements, and bounded recovery;
- ordinary user messages do not pass through a semantic intent-classifier LLM;
- chat, background, worker, and skill-backed work share one bounded run loop.

Last reviewed against the implementation: 2026-08-25.

## Core Decisions

1. **One model-facing loop.** A direct reply is simply a run whose first model
   step proposes a final response and passes the completion gate. It is not a
   separate execution mode or handler.
2. **No ordinary-turn semantic pre-router.** `ChatTurnAdmissionService` only
   recognizes non-user domain facts, standalone memory commands and a narrow
   class of owner questions that require a retained fact check. All personal
   reads stay in the unified loop. Natural questions still need a model answer.
   `CapabilityResolver`
   builds an initial bounded capability surface deterministically.
3. **Code governs invariants, not task semantics.** Permissions, destructive
   controls, effect replay, validation requirements, budgets, and repair bounds
   are enforced by code. The model chooses whether to answer, call tools, update
   a plan, or launch child runs within those bounds.
4. **Plans are runtime state.** `RunPlan` is versioned and evidence-linked. The
   main model updates it through `todo_write`; the frontend reads a projection
   from the canonical `run_plans` row joined with run events, rather than a
   duplicate chat transcript message.
5. **Child agents are child runs.** The `agent` tool launches bounded runs via
   `ChildRunCoordinator`. There is no separate parent DAG orchestrator.
6. **Reasoning depth is a policy, not an inferred intent field.** The user picks
   `auto`, `fast`, or `deep`; completion evidence and the model's typed
   `request_reasoning_depth` control may request monotonic escalation, while the
   runtime owns the ceiling and budget.
7. **Durable stores have one truth each.** The chat-owned Model Context Log,
   Session Accepted Surface, and per-run Working Surface own reconstructible
   model-visible conversation state; visible transcript rows own product
   presentation; ordered run events own execution observability; `run_plans`
   owns current plan state. None is rebuilt from another as a compatibility
   fallback.

## System Topology

Each center has one Python `ipc_worker` process behind the Rust gateway.
`magi-server` owns both lifetimes. The local desktop starts that same service
executable; a paired desktop connects over HTTPS (or HTTP to `127.0.0.1` on the
same machine) and runs neither process. Loopback pairing does not transfer
lifecycle ownership to that desktop.
For independent deployment, `magi-server run` is a small process owner that
launches a separate gateway process through the private stdin protocol. The
desktop already supplies that owner and launches the gateway directly. Both
owners reserve `runtime/owner.lock` throughout recovery and cooldown; the gateway
holds `server.lock`, and Python/plugin ownership retains `worker.lock`.
Its in-memory ASGI app accepts product requests and enqueues durable commands;
the same process consumes commands, runs task agents, owns the message bus,
executes model/tool loops, and writes outcomes. These are logical responsibilities,
not two independently deployed Python processes.

Gateway routes use a replaceable `RuntimeConnection`. Replacing the worker
connection closes the previous socket and fails outstanding requests without
replaying them. New requests use the new connection generation. A missing
connection returns `IPC_UNAVAILABLE` for Python-backed routes; readiness can
still report the unavailable runtime. Worker process restart policy belongs to
the lifecycle owner, not to individual HTTP requests.

HTTP caller cancellation reaches Python-backed reads through a request lifetime
signal. Dropping the proxy's pending IPC read sends a best-effort `ipc.cancel`
for its request ID. The exact POST paths under `cancellable_read_posts` in
`contracts/api/gateway_routes.json` cover memory search, memory search preview,
timeline discovery, month selection and import month lookup. These reads
retain the long scan deadline and publish no
mutation notifications. Suppressing notifications alone does not authorize
cancellation. Writes are never cancelled or replayed merely because the caller
disconnects. Native blocking work
keeps its database admission permit until execution settles, even after its HTTP
caller leaves; maintenance cannot mistake a dropped response for completed work.

The desktop distinguishes explicit gateway/runtime unavailability from individual
request failures. Only `IPC_UNAVAILABLE` and `RUNTIME_NOT_READY` server errors
immediately degrade the shared backend health state. Provider/MCP errors, capacity
rejection and request deadlines remain local to the operation; readiness probes
own network-failure thresholds and recovery. A timed-out mutation may still finish
and must use its domain's receipt or reconciliation flow before retrying.

The independent `magi-server` entry implements bounded restart/backoff while
keeping its listener alive. It gates native and proxied business routes until
the worker publishes readiness after storage initialization. The worker launcher
holds `runtime/worker.lock` before importing runtime modules, preventing a second
worker from opening the same instance. A supervised worker observes its parent's
lifetime; normal teardown releases the lease after runtime/plugin shutdown.
The server separately holds `runtime/server.lock`. Neither lock file is deleted
on exit, so another process cannot lock a newly created inode beside a live owner.
Unix external-plugin families inherit the worker lease through a separate,
standard-library-only process owner and a group guardian. Host death closes the
owner's private lifetime pipe. The guardian watches a separate owner lifetime
pipe and shares its process group with the plugin worker, so an owner crash also
kills the family independently of plugin event loops and the plugin GIL. The
host monitors owner exit separately from stdout, which descendants may still hold.
Replacement remains excluded until those inherited leases close. Windows uses
kernel Job ownership for this boundary.

The service continuously supervises the HTTP listener, operator listener and
notification bridge alongside the worker loop. A critical transport task ending
stops the service and its worker, allowing its external owner to restart it.
The external owner also probes authenticated `/api/server/info`. Three consecutive
response failures (by default) replace its owned gateway even when the PID is
still alive. A missing model, worker startup or active maintenance does not count
as a failed gateway probe. Probe deadlines and intervals use `supervision`;
long owner suspension gaps discard previous misses instead of firing catch-up
probes. Only local ownership can restart a process; remote clients only reconnect.
The headless owner backs off and cools down on repeated failures, resets its
budget after sustained responses, and logs gateway failures/retries. `max_restarts:
0` keeps the gateway stopped and the owner alive until an explicit operator restart. The
API supervisor status continues to describe the Python worker, not its outer owner.
The server console shares a read-only deployment inspector with explicit `status`
and operator-command preconditions. It combines the private management response,
existing owner/server/worker leases, and (on macOS) a verified launchd registration
and loaded arguments. It does not create lease files while inspecting. A loaded
matching job with a missing socket is unreachable, including after a live runtime
directory was moved; a listening port never grants lifecycle ownership. This
inspector controls presentation and avoids implicit starts, while OS leases remain
the authoritative runtime exclusion mechanism. `status` reports service readiness
separately from business setup completion and Agent readiness. The interactive
console only tears down foreground children it started; exits and configuration
edits never adopt or terminate an existing owner.

A lightweight authenticated IPC `ping` probes the Python main event loop every
10 seconds with a 5-second deadline. Three consecutive failures replace the
worker; slow asynchronous model requests and deferred capabilities do not count
as failed probes. Maintenance workers retain their operation-specific deadlines.

Persistent scheduling uses a background scheduler thread for synchronous
SQLAlchemy job-store reads and writes. Scheduler management calls also run off
the worker event loop, including availability reads and shutdown. A runtime-loop
executor submits scheduled coroutines back to the existing worker loop, retaining
its task, lock and container ownership and APScheduler's instance limits. Job
replacement reads and preserves the next deadline under the same job-store
lock as due-job processing, so a concurrent tick cannot be overwritten. SQLite
lock waits must never prevent the asynchronous transaction holding that lock
from committing. Cancelled management calls retain ownership until their thread
operation settles; shutdown closes execution admission, joins the scheduler,
and cancels and drains both scheduled and manually triggered coroutine cleanup
before returning. Cancelled executions release their target and record failure;
cancelled one-off schedules remain available after restart. Due-job scans acquire the executor lock before the
job-store lock, matching shutdown so an in-flight tick cannot deadlock service
exit. A scan rechecks stopped state under that lock, so a tick queued behind
shutdown cannot admit fresh work after the executor's cancellation sweep.
Transient scheduler failures retry on the scheduler
thread without blocking IPC or HTTP handling.

Worker retries use exponential backoff and a consecutive-failure budget (default
three). Sixty seconds of successful probes restores that budget. Exhaustion
enters a 60-second cooldown before a new attempt; `max_restarts: 0` disables
automatic retries. Failed durable maintenance stays blocked for explicit repair.
Authenticated server info and private operator status expose `supervisor.phase`,
`restart_count`, `last_error` and `next_retry_at_ms`. The frontend server-info
contract validates these fields and rejects unknown phases or invalid counters
and retry timestamps. Probe failure closes business
admission until responsiveness returns; gateway liveness is not worker health.

The configured `shutdown_timeout_secs` (default 30) is the Python drain budget,
passed to the worker owner monitor. Log readers share a 2-second cleanup budget;
HTTP teardown is bounded to 3 seconds. The service reserves 8 seconds beyond the
worker budget and its desktop/launchd owner reserves another 5 seconds. Normal
shutdown closes admission before asking Python to drain, and never replays
outstanding requests. A hard deadline can interrupt cleanup; domain journals,
effect ledgers and durable queues remain responsible for safe business recovery.

Desktop-owned service recovery releases the connection operation lock before
launch and identity verification. Switching profiles or disconnecting invalidates
the attempt immediately, cancels its startup wait, and disposes any late child
outside the connection lock. A stale recovery cannot replace the new connection.
The desktop exposes a credential-free native connection snapshot and a monotonic
connection generation. Recovery events are hints: the WebView reconciles on focus
and every five seconds even if event registration fails. Startup readiness must
match the generation that supplied its address and credential; a changed generation
reloads that connection before application bootstrap can complete.

The standalone gateway owns a bounded SSE fan-out hub and a single reader of
`runtime_notifications`. SQLite polling runs on blocking workers with bounded
batches, and no read connection is retained across a database replacement.
Stream replay is process-local; an epoch change explicitly requests a snapshot.
Notification payloads remain hints about committed domain state. Product API
mutations also emit scoped invalidations; they do not make cross-database
notifications atomic with the business write.

### Durable background delivery

Desktop-origin background facts use the same path in local and remote modes:
`producer -> magi-delivery outbox -> authenticated HTTP /api/delivery/events ->
gateway data-epoch admission -> Python durable inbox/domain store`.
`frontend/src-tauri/src/background_delivery.rs` owns the sender; WebView timers
and page lifetimes do not own delivery. Fully quitting pauses transmission;
reopening resumes persisted records. Only the active connection is sent to.
Switching profiles retains the original destination, and forgetting a remote
profile removes its private queued data.

The request contract in `magi-service-contract::delivery` carries a stable
producer ID, event UUID, stream, monotonic sequence, observation time, server ID
and `data_epoch`. A stream has at most one event in flight; separate streams can
share a batch (up to 32 events, 64 KiB payload each). Missing sequence numbers are
allowed for coalesced state. Ordering never depends on device wall clocks.
Retry uses persisted exponential backoff with jitter and server backpressure.
The gateway admits at most four delivery batches concurrently.
Uncertain responses replay the same event identity. Receipts must cover exactly
the submitted IDs and match the destination before any record is removed.

`reliable` retains accepted producer records until ACK or explicit data removal;
`latest` coalesces unsent state in one stream and retains the latest state until
ACK; `best_effort` expires after one hour and explicitly reports drops at capacity.
The outbox caps pending/failed records at 10,000 and payload bytes at 64 MiB.
Reliable/full queues reject admission so collectors must pause and retain their
own cursor; a failed local write is never reported as successful collection.
Permanent failures remain visible and block only their stream. Settings →
Connections → Background sync shows per-stream origin, connection, oldest record,
attempt count, next retry and a safe error category. It supports targeted retry
and explicit discard (with confirmation); executing/leased records cannot be
discarded. Discard preserves ordering watermarks and cannot restart an old event.

For plugin facts, Python atomically writes a fingerprinted deduplication receipt
and `plugin_ingress_events` work item before ACK. This is acceptance, not completed
memory processing. The worker recovers interrupted claims, backs off failures,
and quarantines after ten processing failures. Per-stream processing order is
preserved; failed/backed-off streams do not block independent streams. Four
consumers process work concurrently, with one claim per connection and at most
two per handler target. A slow connection cannot consume every processing slot.
The shared clear barrier drains all consumers. Permission, invalid-payload and
unsupported-schema failures stop automatic retries immediately; transient
failures back off, up to ten attempts. SDK ingress errors preserve these bounded
categories across the process boundary without exposing arbitrary error text.
A replay-safe handler must deduplicate its
own effects using the stable host event ID. No transport layer promises exactly
once external execution. Failed inbox work is retained by operational GC. Completed
payloads are erased and at most 1,000 completed ingress metadata rows remain.
Ingress routing includes a
host-owned plugin connection and content epoch, with leases shared by admission
and processing. Plugin lifecycle detaches and drains these leases before worker
shutdown. Clear/delete fence stale observations durably; ordinary reload retains
the connection epoch and uses the replacement handler. Sender identity is scoped
by the gateway-authenticated client, never by a forwarded caller-supplied header.

Notification reads are the first desktop producer: exact-ID monotonic updates
use a coalesced outbox and ACK after durable domain commit. Notification action,
dismissal, mark-all-read, configuration, queries and tool execution remain direct
requests. Chat retains its existing turn-ID recovery contract. Existing server
Source collection retains its source journal/checkpoint contract instead of
adding a redundant outbox around local domain writes. This change does not add
automatic client-side plugin installation or new telemetry collection. The explicit `magi-server collect` host is described in the plugin architecture and uses this admission contract.

Gateway admission checks `data_epoch` while holding the maintenance permit.
Clear and restore change this epoch; old outbox data is retired after observing
the authenticated new epoch and cannot repopulate a cleared/restored center.
The supervisor supplies the committed epoch to each worker as `MAGI_DATA_EPOCH`.
Before starting ingress processing, Python retires inbox work and receipts from
other epochs, then recovers current-epoch claims. Restore execution/verification
workers hold ingress without deleting it: rollback resumes the old epoch; only
a committed replacement retires its work. Ordinary service restarts keep the
epoch. A delayed ACK cannot acknowledge a replacement record with a different
identity, epoch, sequence or payload.

The event client retries both initial connection failures and interrupted streams
with bounded backoff; disconnecting or switching centers cancels its retry owner.
The notification bell and panel share one mounted reconciliation owner. Center
state hints, replay gaps, reconnect, focus and the bounded refresh clock reload the
notification snapshot, including read-state changes made on another device. Hints
arriving during a read coalesce into one trailing read; stale-center responses
remain guarded by the runtime generation.

The desktop reads pending questions and permissions from the active session.
Matching control events wake those readers. Center synchronization, focus and
the shared refresh clock reconcile missed events. Preview chunks cannot create
an interaction or trigger an interaction read from model-supplied arguments.

Plugin connection creation and settings-action start additionally retain durable
RPC receipts before invoking their existing lifecycle/operation paths. The receipt
owner survives an HTTP timeout, scopes identities by authenticated device and data
epoch, and exposes a read-only result lookup. Process replacement, unknown failures
and erased results become `uncertain`, never a new attempt. The desktop retains only
an input fingerprint and request ID; pending requests are not an offline command queue.
It queries the original result after a lost reply, and only resubmits the same ID
when the center explicitly reports that it was not admitted. Settings actions offer
result confirmation for an uncertain start using the original inputs. Existing
install candidate/job and chat turn recovery contracts remain the owners of those flows.

### Maintenance and process-local messages

Full-clear lifecycle belongs to the independent service. It closes and drains
native SQLite access, stops the worker, then starts a restricted recovery worker
with the durable clear transaction identity. No ordinary collector/agent starts
while that recovery is pending. The supervisor performs the internal clear and
persists completion before launching a normal worker. Business HTTP stays gated;
identity, pairing, events and maintenance diagnostics remain available.

The message bus is process-local. SQLite queues and domain stores, not the bus,
own restart recovery.

```mermaid
flowchart TD
    U[User or external message] --> G[Rust gateway]
    G --> I[Typed chat ingress]
    I --> C{Envelope control?}
    C -->|client/control command| X[Deterministic command owner]
    C -->|inline skill| S[Expand trusted skill context]
    C -->|ordinary message| Q[Durable runtime command queue]
    S --> Q
    Q --> B[Runtime worker message bus]
    B --> T[ChatTaskAgent]
    T --> A[Deterministic turn admission]
    A --> R[Build AgentRunRequest]
    R --> L[Unified model/tool loop]
    L -->|tool call| P[Permission + effect policy]
    P --> L
    L -->|agent tool| W[ChildRunCoordinator]
    W --> L
    L -->|proposed final| K[CompletionGate]
    K -->|continue/repair| L
    K -->|blocked| O
    K -->|complete| O[Durable chat outcome]
    L -->|explicit suspend control| H[Checkpoint and wait]
    O --> V[Run-event trace projection]
```

## Bootstrap And Readiness

`bootstrap/` is the composition root. It wires layer-owned modules rather than
placing business logic in one global service bag. Startup follows four broad
phases:

1. infrastructure and database migrations;
2. stores, registries, model providers, tools, skills, and runtime bindings;
3. recovery workers, task-agent runtime, scheduler, channels, and business
   services;
4. exported bindings, maintenance dependencies, and readiness publication.

The current runtime-worker sequence in `bootstrap/runtime_worker_builder.py` is:

1. `subprocess_orphan_cleanup`
2. `runtime_core_dependencies`
3. `runtime_initialization_state`
4. `runtime_storage_plugins`
5. `runtime_memory_restore_recovery`
6. `runtime_database_migrations`
7. `runtime_personal_tasks`
8. `runtime_identity`
9. `runtime_configuration`
10. `runtime_structured_storage`
11. `runtime_chat_storage_exports`
12. `runtime_command_queue`
13. `runtime_message_bus`
14. `runtime_chat_store`
15. `runtime_plugin_system`
16. `runtime_llm_pool`
17. `runtime_llm`
18. `runtime_memory`
19. `runtime_memory_processing`
20. `runtime_plugin_activation`
21. `runtime_chat_forgetting_recovery`
22. `runtime_media_registry`
23. `runtime_location`
24. `runtime_manual_entries`
25. `runtime_history_imports`
26. `runtime_memory_ingestion_subscriber`
27. `runtime_llm_usage_subscriber`
28. `runtime_chat_projector`
29. `runtime_chat_assistant_memory_projection`
30. `runtime_control_transcript_subscriber`
31. `runtime_trace`
32. `runtime_trace_subscriber`
33. `runtime_hooks`
34. `runtime_first_party_tools`
35. `runtime_tools`
36. `runtime_skills`
37. `runtime_mcp`
38. `runtime_personality`
39. `runtime_source_hub`
40. `runtime_context`
41. `runtime_agent_core`
42. `runtime_chat_delivery_recovery`
43. `runtime_command_processor`
44. `runtime_plugin_ingress_processor`
45. `runtime_timeline`
46. `runtime_scheduler`
47. `runtime_agent_schedule_registration`
48. `runtime_source_scheduler`
49. `runtime_base_exports`
50. `runtime_plugin_exports`
51. `runtime_memory_exports`
52. `runtime_scheduler_exports`
53. `runtime_source_exports`
54. `runtime_exports`
55. `runtime_control_plane`
56. `runtime_l1_maintenance_scheduler`
57. `runtime_l2_maintenance_scheduler`
58. `runtime_l2_consolidation_scheduler`
59. `runtime_l2_derive_scheduler`
60. `runtime_l3_summary_scheduler`
61. `runtime_l3_maintenance_scheduler`
62. `runtime_l4_maintenance_scheduler`
63. `runtime_timeline_organization`
64. `runtime_timeline_schedulers`
65. `runtime_operational_gc_scheduler`
66. `runtime_other_dependencies`
67. `runtime_channels`
68. `runtime_outreach`
69. `runtime_personal_task_reminders`
70. `runtime_persona_reflection`
71. `runtime_attention_watches`
72. `runtime_scheduler_activation`
73. `runtime_source_sync_executor`

Important rule: bootstrap order is dependency order, not ownership order. The
phase lists above group modules for maintainers; they are not a global startup
barrier or the Python import-layer order. `backend/.importlinter` continues to
protect the existing numbered layers. Recovery explicitly precedes migrations,
and migrated database consumers declare that dependency. Chat forgetting recovery
also requires the control plane, so durable questions are loaded before recovery
can cancel the questions associated with a deleted conversation.

The IPC worker first initializes the dependency closure of
`runtime_base_exports`: runtime paths, recovery/migrations, configuration,
control services, chat persistence, command queue, bus and trace. It then binds
IPC and writes `worker.ready`. Optional capability activation runs as a tracked
worker task after that point. A failed plugin or model configuration leaves
management and repair APIs reachable. Foundational database or configuration
failures still fail worker startup rather than advertise unsafe storage access.

One process-owned lifecycle lock serializes initialization, configuration
reconciliation and shutdown. Each module initializes and finishes its own
post-init hook before dependents start. Deferred or failed optional modules
block only their dependency descendants. Already-ready modules remain owned;
a later configuration save resumes blocked/failed modules on the same context.
Partial initialization is cleaned up before retry. Failed cleanup retains the
module and its dependencies for a strict shutdown retry. No duplicate runtime
or deferred-mode fallback service graph is constructed.
Cancellation waits for an admitted plugin lifecycle thread to finish before
releasing its mutation barrier or cleaning up the module's resources.

Plugin discovery/metadata and activation have separate owners. The lazy LLM pool
exists before a core model selection; activation registers plugin providers
before core model validation. Storage opens independently of that validation.
Raw source ingestion can persist events and durable L2 projection intents while
core model selection is pending. `runtime_memory_exports` publishes the active
retrieval service for each request. Its initial service supports keyword search
with rule-based routing and no language model bridge, including with L2 disabled.
`runtime_memory_processing` starts L2 extraction and enables model-assisted
retrieval when the core model becomes available. Withdrawing that capability
restores the original search service on the same stores. Embedding workers
retain their separate embedding configuration.

The scheduler may run independently of Agent initialization. Every production
scheduled target is mapped to its lifecycle contributor in
`bootstrap/schedule_readiness.py`. Timeline organization requires the scheduler
and the L1 and L2 stores. It remains available while model selection is pending
and through changes of the core model. Unavailable targets keep paused jobs and
reject manual execution without consuming a persisted one-off task. After
capabilities resume, the scheduler re-arms those jobs. A user-agent firing
checks the exact schedule revision and origin again under the mutation
lock immediately before admission. A one-off firing consumes only its own
revision, even when the replacement has an identical trigger. A late busy
retry also checks that revision. Loss of readiness before dispatch preserves
the original job, paused until the capability returns. A task already
admitted has an independent background identity. Source synchronization
retains its dedicated execution thread. The desktop never decides Python module
activation from which onboarding page happens to be visible.

Readiness has three distinct meanings:

- `service_ready`: management transport and its basic persistence are available;
- `storage_ready` becomes true when the initialized memory store is available to API consumers through `runtime_memory_exports`. Clients can then request session deletion, including retraction of its derived memories.
- `runtime_ready`: the model adapter, Agent exports and runtime command processor
  are ready. An unrelated optional capability failure degrades health without
  disabling an otherwise usable Agent.

`/api/ready` exposes per-module `capabilities` with `state`,
`reason` and `blocked_by`. Model readiness validates local selection/adapter
construction; it is not a successful live provider request. Overall startup may
be `starting`, `deferred`, `ready`, `failed`, `stopping` or `offline`; health can
be `degraded` while management remains usable. The public `/api/health` endpoint reports gateway liveness only. The supervised
IPC probe separately reports an unresponsive worker. Server-info and operator-status protocol version
2 use `service_ready`, never an ambiguous `runtime_ready` for a connected worker.

The readiness IPC query has a one-second deadline and includes database-backed
queue statistics; a missed query alone does not prove that the event loop is
blocked. `/api/ready` and the runtime overview share failure classification:
`probe_timeout` for a query deadline, `disconnected` for a missing/closed IPC
connection, `probe_busy` for exhausted control capacity, and `probe_failed` for
other query errors. `unresponsive` requires both a query deadline and the
supervisor's failed event-loop probe. `recovering` is only reported during
supervised restart backoff, cooldown or a retry startup. The desktop describes
these separately in health state and never infers recovery merely because a query
failed. It validates readiness responses, requires two non-ready polls before
recording degradation, and rechecks every four seconds while degraded. Temporary
startup, probe failures, disconnection and supervised recovery do not show global
warnings. Only explicit missing or invalid model configuration retains a global
configuration prompt, cleared on readiness recovery. A reachable gateway with an
unreadable readiness response remains unknown; it does not establish that Python
is offline. Event authorization failures after session renewal remain actionable;
ordinary event transport failures retry silently.

Full-clear recovery is completed before ordinary runtime commands are admitted.
This prevents pre-clear queue rows, projections, or plugin ingress from
recreating deleted user content.

## Ingress Envelope And Slash Commands

The client sends structured fields for controls that must not be guessed from
natural language:

- reasoning preference (`auto`, `fast`, `deep`);
- active-run disposition (`message` or explicit `replace`);
- inline skill identity and expanded content hash;
- reply target and managed attachments;
- controlled interaction responses;
- workspace and source-channel identity.

The message API also accepts a bounded `client_environment` (OS family and
validated IANA timezone). Chat owns this advisory snapshot in the durable turn
delivery envelope, outside message identity, transcript content and memory
projection. Idempotent retries reuse the first accepted snapshot. Host tool
capabilities read it only for the owning user/session/turn and apply a 30-minute
freshness window. Runtime World State describes the service host; it is not a
substitute for client context in remote connections. `environment_query` and
`current_time` expose this distinction as resident read-only fact tools.
The host binds client observations to the active principal, session and turn.
The clock receives only timezone and freshness. An explicit timezone or
service time needs no client read. Only an environment request for location
or all sections receives the location reader.
`task_query` provides a bounded read of existing background tasks, with owner and
optional conversation scope enforced by its host adapter. It is offered automatically
when the current user and conversation have nonterminal tasks, and remains available
through their completion within that run. Historical or cross-conversation queries
remain reachable through explicit discovery.

Slash recognition is owned before the model-facing run:

- `CommandRegistry` is the canonical catalog for client, control, tool, and
  skill commands;
- client actions such as `/clear` are handled deterministically by their
  declared owner;
- `/auto`, `/fast`, and `/deep` are inline message modifiers: the composer
  keeps the prefix visible, strips it from semantic message content on submit,
  and writes the selected preference into the typed turn envelope;
- selecting a picker result consumes only the active slash query: reasoning
  modifiers are inserted before the remaining draft, while client, tool, and
  skill commands execute without discarding unrelated draft text;
- cancellation remains run-targeted: the locked composer exposes a stop
  button; when interjection keeps the composer enabled, `/cancel` is offered
  only while an exact active foreground turn is known and dispatches against
  that turn identity;
- `CommandRunner` resolves only user-invocable names, captures the submitted
  transcript and hands the registered call to `ToolInvocationService`. The
  user and model paths share pre/post hooks, final argument authorization,
  exact-target confirmation, effect admission and the `tool_invocation` span.
  The service pins one registration before hooks. Direct commands also pin
  it across transcript admission. Validation sees its own argument copy.
  The registry verifies that both the admitted registration and its write
  ledger are still current after waiting for clear or validation. A replacement
  never inherits approval, even when the same tool object is installed again.
  Execution evidence uses the admitted effect metadata through post-hooks and
  teardown. The model run journal records effect admission only when the
  invocation carries dispatch arguments or a ledger outcome. Rejected proposals
  retain their result without a fabricated admission. Arguments stay out of
  the admission event. Direct commands carry the `user` trigger and require no model generation.
  A command rechecks availability before dispatch, records the effective
  arguments with the result and leaves unknown effects for reconciliation.
  Chat owns command admission. A client submission key names one immutable
  request for its owner. The live session, workspace, input and user must match.
  A terminal retry returns the original result, including an uncertain effect
  or a preflight refusal with no invocation. Pending and conflicting retries
  return HTTP 409. A retry never resumes dispatch from an invocation row alone.
  Approval rechecks the submitted entry. The result transaction also requires
  a live entry so a retired command cannot repopulate a cleared session.
- inline skills are expanded by the backend and become typed, trusted context in
  `UserMessagePayload.skill_invocation`; each `allowed-tools` rule is parsed into
  a base tool name for capability pinning plus an argument-aware, run-scoped
  permission pre-approval rule;
- a slash-like string not resolved by the command catalog remains ordinary user
  text. The model may interpret its meaning, but cannot turn it into a privileged
  command.

The command catalog checks enabled and user-invocable skills independently of
the model registry. A model-disabled skill never appears in discovery, exported
schemas or dispatch, including plugin contributions. Model skill calls pass
through the permission gateway and revalidate the registered owner, source,
invocation mode and current policy before use. A model selecting a skill cannot
grant itself permissions. Only explicit user invocations supply run-scoped rules.

Skill indexing and loading share one validated frontmatter parser. A missing or
malformed policy invalidates the document. Loading a skill cannot execute a
shell command. Shell examples remain literal text. Only explicit file links
within the skill directory are expanded, within one 256 KiB UTF-8 budget.
Each invocation reads the current document without caching authorization or
scanning unrelated resource folders.

Slash expansion and model execution use one pass over the original template.
`$ARGUMENTS` and `$@` join the arguments, `$#` counts them, and `$0`, `$1` through
multi-digit indices select individual arguments. `${user_id}`, `${session_id}` and
`${PWD}` come from the host. Substituted text, unknown tokens and environment
variables stay literal. Expanded content must fit the same UTF-8 budget.

Every command invocation/result written to chat uses the chat-owned surface
writer. Commands do not assemble transcript rows directly.

## Deterministic Turn Admission

The chat, timeline and default factories snapshot `agent.runtime` at startup.
Each actor bounds its waiting facts with `task_agent_queue_maxsize`. The one
`task_agent_enqueue_timeout_ms` deadline includes transfer-lock contention and
waiting for free capacity. Rejection happens before durable admission. Once
that write starts, publication settles even if the caller cancels. A store
timeout remains a store failure. Active-run input and cancellation keep their
own control path.

The chat execution scope pins the resolved reply plan before admission. It
binds a host-owned memory use across admission, prompt assembly, the model loop
and its tools. A direct message needs the verified sender on the original
thread. Inherited preferences and explicit targets participate in the same
recipient check. An unresolved audience, a group, or an additional unverified
output (including an audio device) disables private memory lookup and automatic
recall for that turn. It cannot activate the required personal fact check.
The stricter native-only rule still applies to cross-session quotations and
automatic fact verification. Private results reuse the pinned plan when the
outcome is committed. Private target identity includes the confirmed sender,
connection, address and thread. A second approved sender at the same address
does not inherit a live grant. A detached external turn keeps only its
original owner reference for completion routing. The reference cannot
authorize access to the checkpoint. External sends verify the recipient again.

The generic `TaskAgent` pipeline names its stages after their actual runtime
responsibilities: `admit_context`, `resolve_capabilities`,
`build_execution_request`, `execute_request`, and `finalize_result`:

- `classify_chat_batch` selects the single user command from the transferred
  batch and normalizes its payload once. A batch with only observations uses
  its last event. In chat, `latest_fact` means that selected source. The raw
  order remains available in `batch_facts`. Revalidation, admission and
  settlement use this same source. Correlation IDs cannot supply a turn ID.
- `ChatTurnAdmissionService` routes non-user facts to `ExecutionMode.FACT_ONLY`;
- a standalone Chinese or English “remember” request with stated content uses
  the committed user chat message as its sole L1 source. The host confirms the
  visible transcript identity and reads the source through local factual recall
  before issuing a receipt with an original-record link. A local-only source
  gets a separate acknowledgement when the active chat model is remote. An
  unresolved “remember this” asks for the content. Search labels stay separate
  from the quoted evidence. If an ordinary factual lookup comes up short,
  chat can search the explicit-save label with the existing memory-only factual
  query. L2 extraction remains asynchronous. Forgetting the source also retires
  the saved memory;
- for conversational memory requests, the reply can acknowledge what the
  user said. The host independently reports committed changes beneath the
  reply. The agent cannot conclude that a save succeeded or failed from the
  absence of a receipt. A provisional address is not a durable choice;
- a standalone “forget my …” or “忘记我的…” request identifies a personal topic.
  The handler verifies the committed user message and withdraws the matching
  original chat evidence by event ID, including earlier values in other
  sessions and retained archives. The command's timestamp bounds the search.
  If a matching original contains multiple facts, the handler asks for
  clarification before withdrawing any evidence. The receipt gives the count
  only after durable withdrawal completes. Chat history has its own deletion
  operation.
- a standalone owner request to look up retained personal records carries
  an `InitialRead` with an answer function owned by chat. Only the complete
  standalone grammar can supply an answer. Compound tasks carry the search
  operand for retrieval and keep the complete user request for generation and
  completion checks. Quoted labels keep their original punctuation and
  cannot add command boundaries. Coordinated fields in one question may
  share an answer. A second sentence, a follow-on task or an ambiguous
  modifier preserves the model turn. Retrieval and query-only source access
  use the same search operand. An empty quoted term or a follow-on command
  alone supplies no operand and cannot open external sources. A later
  supplement invalidates the standalone answer.
  The run executes the registered read-only
  `memory_query` with `memory_only`, the current principal and normal tool
  permissions. A model without function calling can still use this operation
  when the registered capability was rejected solely for that model limitation.
  A first read, whether standalone or followed by generation, starts the
  [retained read deadline](memory-system/retrieval.md#incomplete-searches)
  before permission checks. The tool and retrieval service inherit it. Once the
  read finishes, subsequent generation stays within the parent run budget.
  Pending observations stay off the working surface until control is checked
  again. Cancellation and withdrawal discard pending replies. The run journals
  attempt timing and outcome without adding the tool arguments or record bodies
  to those events. The host uses structured answerability, coverage and existing
  citation references to finalize the reply without a main-model generation
  or speculative streaming. Retrieval's own configured services and privacy
  checks still apply. A factual reply binds the quote and clickable citation
  to the same verified original, even when that record ranked below another hit.
  Partial evidence carries a localized qualification. An ambiguity can prompt
  one clarification, while unsupported answers remain unconfirmed. Explicit
  original reads and scoped counts keep their own presentation rules.
  Feedback on a previous answer keeps its bounded scope.
- when the owner explicitly asks to use their earlier words as input for
  another task, the first read can also verify that dependency. Without a
  separately selected source, this operation is confined to native chat.
  It continues the original task and cannot authorize a subsequent action.
  A refusal takes effect before resolving source connections. A conditional
  hold on a downstream call when a value is unconfirmed does not, by itself,
  revoke an explicitly selected read. An explicit prohibition on lookup,
  record access or tool use still takes precedence.
- a personal historical anchor and a requested detail can request an
  `InitialRead` without a standalone answer. Quoted labels and surrounding
  narrative do not disqualify a question. Quoted instructions are inert.
  The decision to check a fact cannot open external records under `query_only`.
  An owner search command or selected scope is required for that.
  A question about plans the user already made can have a
  historical anchor even when the planned activity is in the future. This
  includes direct first-person questions about an existing day's schedule
  without a past-tense verb. The host leaves date resolution to retrieval.
  This does not create a calendar entry or a task. Explicit to-do-only requests
  stay outside this record read. It changes neither the execution mode nor the tool catalog.
  It excludes mixed work, explicit account restrictions, attachments, external
  delivery, quoted commands, previous-answer feedback and opt-outs. The owner,
  session and current text must agree. Incident reports take priority.
  Style selection alone cannot revoke a read. The host skips unrelated implicit recall. On a fresh root chat
  with the registered read-only capability exposed, the same read boundary
  sends the original question and `memory_only` through ordinary permission
  checks. The journal identifies the request as `personal_fact_check` and
  omits the question from the request event. The paired call and result stay
  in model context. The model generates the answer and can request further
  evidence. A checkpoint does not initiate a second host read. These bounded
  Chinese and English patterns cannot resolve every indirect question.
- an owner refusal or new conversation-only restriction invalidates an active
  run at ingress. The coordinator requests cancellation before the next wait,
  cancels owned work, and reserves the entire incoming turn for fresh admission
  through the delivery ledger. This works during a read, an approval wait, or
  before answer commit. A restriction is never acknowledged as a merged input
  into the cancelled run. A structured source selection belongs to its own root.
- for model-selected memory reads, the system prompt asks for the original
  personal question before answering, preserving explicit scope without
  guessing extra filters. The turn-level persona guidance distinguishes casual
  questions about real past activities from ordinary conversation. General
  questions need no personal lookup. Emotional and crisis turns keep their
  priority override. This is model guidance, not a forced tool call.
  Chat intercepts standalone printed lookup
  calls before committing an assistant reply, including fallback finalization.
  A memory-only tool sequence with no supporting result terminates on execution
  failure, timeout, loss of authority or unavailable capability. Argument
  validation still permits normal repair. Mixed workflows retain the completion
  policy for their other effects.
- other ordinary user messages return the `unified_agent_run` admission with no
  route-derived execution mode;
- every ordinary model-facing run deterministically requests a collapsible trace
  entry, while fact-only domain events keep trace display disabled; this
  presentation policy does not depend on semantic intent classification;
- `CapabilityResolver` exposes resident, default web, explicitly pinned,
  attachment-required, and bounded continuity capabilities without predicting
  a chat/code/explore class;
- `ExecutionMode` therefore describes only deterministic domain-event handling,
  not chat/code/explore/orchestration model paths.

This distinction is intentional. Removing the pre-router does not mean removing
typed ingress or validation. It removes an extra semantic prediction whose
output previously duplicated decisions the main model had to make again.

## Initial Capability Resolution

`CapabilityResolver` constructs a bounded, auditable initial tool surface before
the first model call. Its inputs are deterministic:

- an explicit resident tool policy, independent of category;
- default web capabilities (`web-search` and `web-fetch`) when registered,
  enabled, and model-invocable under the active feature flags;
- base tool names referenced by an inline skill's pre-approval rules;
- attachment resolver tools required by current/replied-to assets;
- a bounded continuity pin for a recent failed tool;
- model support for tool calling, feature flags, registrations, and effect
  metadata.

Admission parses the trusted inline skill rules once. Capability selection
pins the distinct tool names. Foreground and detached execution retain the
same argument restrictions. Only explicit reply targets contribute attachment
resolvers and managed attachments.

An SDK tool owns one JSON input schema. The execution loop selects registered
tools, checks model invocation eligibility, resolves provider-safe names and
builds one ordered definition list. Only the provider bridge translates that
list to its native protocol. The registry has no provider-specific export API.

The schedule tool exposes the nested add and update contracts. A validation
failure identifies the field and constraint without echoing argument values.
The caller can submit a corrected proposal. The host never relocates fields
or retries an effect on its behalf.

The user's message text is deliberately not an input to initial capability
resolution. Ordinary messages with the same deterministic runtime inputs expose
the same name-sorted tool schemas, so keywords or negation cannot perturb the
provider prompt-cache prefix. The initial surface changes only for an explicit
skill, current/replied-to attachments, bounded failed-tool continuity, model or
feature availability, registry/configuration changes, or the authoritative state
conditions described below.

Admission carries resolved capabilities. It does not predict a task domain,
tool order or local versus web intent from prose. Trace details describe
actual selections and observations. A discovery score is neither a permission
grant nor an instruction to move a local request to an external service.

The stable chat core follows the [exposure table](../backend/src/magi/tools/system_tools.py).
It includes plan controls, questions, delegation, discovery, memory, personal
tasks, attention and runtime facts. The default web capabilities are added
separately. A new tool defaults to discovery even if its category is `control`.
`trace_query` and `batch_create` are deferred capabilities.

At run start and subsequent model boundaries, the host refreshes three contextual
tools from runtime state: `exit_plan_mode` while this session is planning,
`request_reasoning_depth` when the remaining policy budget can reach a different
effective provider setting, and `task_query` for scoped nonterminal background
work. No message classification or extra model call is involved. Plan exit and
reasoning controls are host-managed and excluded from discovery; task history
queries remain discoverable. Children retain their driver's selected capabilities
and do not automatically gain root-chat controls. Resumed runs keep discovered
capabilities and their expansion counter but recompute state-dependent controls.
At every boundary the host rechecks live registrations and authorization,
rebuilds schemas, preserves the active plan exit and prioritizes contextual
controls when fitting the prompt. If a declared model limit or the actual
window cannot fit a minimal tool path, admission stops before the request.
The run manifest and capability event record the effective initial catalog;
subsequent model-context events record the actual schemas at each boundary.

Plan mode permits canonical read-only web tools, discovery, runtime queries, and
planning controls. Discovery can offer a capability but does not bypass the
plan-mode permission guard; write tools remain blocked while planning.

Default web tools let ordinary chat search directly or read an already-known
URL without a discovery call or a child run. They remain capability tools,
separate from resident runtime-control tools, and are recorded in `default_tools`
in the capability-resolution trace. Exposure does not execute a network request
or bypass provider configuration, permission checks, or fetch network policy.
`web-fetch` accepts known URLs from the user, prior context, or search results;
search is not a prerequisite. The model should fetch when page details,
verification, or source text are needed.

An enabled explicit skill pin on a tool-capable model stays in the catalog
through compaction and checkpoint recovery. Local-write and unknown-effect pins
travel with `verify`. Losing a required registration or its verification companion
blocks the run. Historical continuity hints remain optional. A skill's
`allowed-tools` list does not force a text-only model to use tools or grant
permission to execute a call.
Attachment resolver tools are hard requirements because the current message
cannot be grounded without resolving its managed assets. Patterned rules such as
`bash(git diff *)` pin only `bash`; the full pattern travels separately on the
run and is matched against actual arguments at the permission boundary.

The initial surface is bounded by `CapabilityResolver` before the first call.
`ModelCapabilityProfile` then fail-closes model-shape constraints such as native
image support, tool calling, image-plus-tool support, tool-schema count, and
schema-token limits when the active profile declares them. It never silently
drops a required attachment or pinned capability to make a call fit.
Tool-schema count and schema-token limits travel through the same production
model metadata, per-model override, and per-scenario selection chain as context
window and output-token limits. An undeclared limit remains unknown; a declared
limit is projected into the resolved model context and enforced before the first
provider call. The [shared model window policy](../backend/src/magi/llm/window_budget.py)
measures provider messages and reserves generation space for chat, task execution and memory answering.

If the first surface is insufficient, the model may use the resident,
bounded `find-relevant-tools` capability during the loop. Metadata retrieval and
L4 advisory reranking happen only inside that explicit discovery step.
When permitted, availability, breaker state, attempt count and success
rate inform ranking. The finder rechecks visibility after the advisory
lookup. Its structured result keeps canonical names, scores and metrics for
the host. Its model observation contains only ranked provider function names.
Only the schemas admitted to the next decision can be used. Tool results
cannot supply future instructions or
argument defaults. Only an explicit, scoped user instruction can do so.
The model sees the tool's description, optional author-supplied usage hint
and the SDK's complete input schema. The registry alone binds provider
function names, including aliases for skills and connected tools.
A skill named `verify` and a tool named `verify` are independent capabilities.
Selection, discovery, permissions, schema admission and dispatch identify
the skill by `skill_verify` and the tool by `verify`. The registry reserves
the `skill_` prefix for this purpose. User commands and authored skill
metadata keep the skill's original name.
Registry labels for intents, domains, operations and query shapes inform discovery
only. They imply no ordering, prerequisites
or additional tools. Side effects, authorization and required verification
come from the host's capability and execution contracts.
Exact eligible identifiers resolve before ranking, including names too
short for lexical search. Otherwise the index scores the identifier,
the capability description and tool-owned vocabulary in separate BM25
fields. Each field has its own length and term statistics. A change to an
argument description cannot dilute the identifier's contribution. Only
the description field uses expanded query synonyms. Identifiers and
optional `metadata.search_terms` use literal words, including overlapping
pairs in contiguous Han text. Search terms stay out of provider schemas.
Tools, skills and plugins use the same field scores. Tags, argument hints
and labels contribute to the description once, with no extra bonuses.
The registry filters candidates before scoring using the live run scope,
model visibility, role, feature flags and blanket denials. The host supplies
loaded and suppressed names. Neither a prior success rate nor the privileges
of the search invocation determine target permissions. No query or final
recommendation cache survives the search, and a run without memory access
does not consult L4. A recommendation is only a requestable candidate.
A model call must use an exact function name offered to that decision.
A discovery result can only affect a later decision. Premature calls return
`TOOL_NOT_OFFERED` without executing, requesting approval or poisoning a
legitimate later attempt. Every admitted invocation still passes the
argument-specific permission gate and the registry's live execution checks.

Discovery defaults to two recommendations and accepts larger requests. The host
accepts ranked recommendations from the finder and the fixed job-management
capability for a running shell handle. Other tool results cannot expand the
catalog. Each candidate travels with its verification dependency. The host
checks schema count, schema tokens and remaining prompt space for each group.
It can evict optional schemas under pressure. A rejected group leaves other
groups intact and gives a reason in typed Working Context. Newly admitted
groups stay protected until a model decision sees them, including across a
checkpoint. `CAPABILITIES_EXPANDED` records the additions and effective catalog.
The shared task budget continues to govern model calls.

## `AgentRunRequest`

`backend/src/magi/agent/execution/function_calling/run_input.py` defines the
single model-facing request contract. It carries:

- typed `UserTurnInput`, effective system prompt, history, summary, reply and
  ephemeral context;
- selected tools and a snapshot of capability resolution;
- user/session/turn identity plus one canonical `run_id`, optional parent run,
  and a separate background task ID owned by the scheduler;
- execution preset, workspace, model capabilities, timeout, and task bounds;
- `ReasoningPolicy` and current `ReasoningState`;
- `CompletionPolicy` and a run-bound reader for the current versioned
  `RunPlan`;
- `RunControl`, checkpoint, and context-source snapshots.

`AgentRunRequest.headless(...)` is used by background and child execution. It
cannot smuggle chat presentation services into the engine. Chat-specific prompt
assembly and outcome projection stay in the chat driver.

## Unified Agent Loop

`AgentRunHandler` prepares the request. `FunctionCallingOrchestrator` and
`FunctionCallingLoopRunner` execute it. The chat prompt service only renders
reply, feedback and recent-tool context. Final prose and tool decisions share
the model request path. It polls cancellation and withdrawal before charging
the root budget and drains interrupted provider I/O even before the first
streamed chunk. Withdrawal takes precedence over cancellation.

One logical iteration follows this sequence.

```text
safe-boundary control/input drain
  -> resolve effective reasoning depth
  -> model call with current capabilities
  -> if tool calls: permission/effect admission -> execute -> record evidence
  -> if child launch: execute bounded child run(s) -> return structured results
  -> if proposed final: evaluate CompletionGate
       complete  -> finish
       continue  -> append repair observations and iterate
       blocked   -> finish with a governed blocked outcome
```

The inbox has one consuming boundary. Before committing a provider decision
and immediately before dispatch after permission waits, the host checks for
newer inputs without consuming them. A stale decision owns no new effect. The
next boundary injects each correction once. A late input during no-tools
finalization stays with the session handoff. Explicit user constraints and the
memory-lookup grant travel in private checkpoints. One immutable
`RunInstructions` snapshot contains the initial text, base revision and each
individual owner follow-up. The active run snapshot supplies the execution
identity for budgeting, context consumption, planning and dispatch. Handoff
requires its revision to match the checkpoint base revision. Resume restores
that base as the execution revision, even after supplements. The instruction
count drives compaction and its current revision
travels with the provider decision, action requirements and tool evidence.
Model-facing text may join entries for display. Neither a line break nor a
change of execution revision can create an additional owner input. Runtime
repair instructions remain in working context but cannot become user-authored proof. An opt-out is
inherited by following children. The current instruction revision determines
claim checks and streaming holds even when the initial turn needed neither.
After any stateful or uncertain tool attempt, final tokens wait for completion
review. Ordinary and no-tools steps return answer candidates to the same gate.
Neither writes a standalone assistant draft to a Working Surface or publishes
its text on a loop progress event. Native tool calls still require their
assistant envelope. Only the visible-outcome transaction promotes the accepted
answer. The provider owns session-scoped model diagnostics.

The runtime owns maximum iterations, model/worker reservations, timeouts,
permission waits, effect identities, repair bounds, context compaction, and
cancellation checks. The model owns semantic decomposition and the choice of
next action within the exposed capabilities.

New interactive roots have 60 logical model calls. A standalone unattended
root starts with 30. Roots allow up to eight child launches where the preset
permits delegation. Batch handlers cannot delegate. A persisted root keeps
its original limits across retries, handoff and restart. A parent and its
children share those limits. A decision reserves one further call for a
no-tools response. Forced synthesis produces `task_budget_finalization`.
With no calls left, `task_budget_exhausted` uses local evidence only.
A branch cannot increase the shared allowance.

Chat, schedules, batches and forked skills have no independent default step
quota. An explicit limit, including a worker role’s step limit, can only
tighten the run and remains cumulative on resume. The engine separately
bounds its own loop entries at twice the admitted root call limit. This allows
one control-only transition per possible call and stops even an executor that
fails to increment its step index. The journal distinguishes this emergency
stop (`loop_safety_limit`) from an explicit `max_iterations_reached` and
records requested and effective limits. Reaching either bound ends tool use.

The loop runner owns sequencing only. `FunctionCallingModelCapabilityFlow`
owns model-shape validation and attachment grounding;
`FunctionCallingRunJournal` owns privacy-safe manifest/context/terminal event
projection; and `FunctionCallingToolBatchJournal` owns requested-tool,
tool-result, evidence, and child-run projection. Tool execution, cancellation,
suppression, and retry policy stay in `FunctionCallingToolBatchExecutor`.

The chat handler applies the turn's media permission and core vision capability
before preparing attachment context or reading image bytes. Both current
attachments and explicit reply targets use this decision. Resolve reply
attachments once under the admitted user and session. The prepared request
carries the same attachments, assembled prompt context and scoped capability
selection into execution. Apply the host tool scope before prompt assembly.
Background handoff narrows the prepared selection to the destination preset.
Resumption also scopes checkpoint tools, including any discovered during the run.
The context owns privacy counts and the pre-dispatch permission check,
including when the run detaches. Historical messages
and serialized detach checkpoints carry text references only. The generic
execution loop and provider adapters receive the resulting inputs and never
consult chat preferences.

Host invocation identity owns the caller and session. Model arguments cannot
override either identifier for attachment, trace or memory queries. Memory
retrieval across conversations is governed by the active owner and audience
grant. A lookup opt-out excludes historical traces, older attachments and
cross-conversation task queries while retaining the current upload and the
current session's task handles. In this mode the task read model emits only
identifiers, status, attempt and timing facts, and whether user input is needed.
Both lists and exact-ID lookups omit titles, goals, summaries, errors and
cancellation text before the capability receives the observation.
The host reads a trace asynchronously and returns only the requested turn and
tool projection. A request for the previous turn cannot return the current
turn. A missing current turn cannot fall through to an unrelated snapshot.

Tool execution results and model observations are separate projections.
`ToolCallResult` and journal evidence retain structured results for permissions,
completion checks, trace UI, and replay. `FunctionCallingPostprocessor` renders
an explicit successful SDK `model_text` observation first, regardless of tool
name or exported alias. This optional field survives worker transport,
`OperationResult` / `ToolResult` conversion and `ToolCallResult`; the canonical
`data` / `value` remains available to programmatic consumers and schema checks.
Blank or absent text uses the host's existing formatters. Custom text shares
the total observation budget (currently 24,000 characters) and gets an explicit
truncation notice when clipped. Failed results ignore custom presentation so
it cannot conceal error codes or recovery instructions.

Without an explicit observation, the postprocessor renders
successful web searches as source links and snippets, and fetched pages as text
with source identity and truncation notices. Web content shares a bounded total
observation budget instead of silently reducing each page to a generic preview.
Web failures and permission/parameter failures retain error codes,
retry/terminal flags, and recovery guidance in JSON. Other structured
capabilities keep their JSON observation.

The same text-observation boundary covers `file_read`, `file_list`, `glob`,
`grep`, `file_diff`, native shell output (`bash` or `powershell`), and text from
`read_chat_attachment`. Renderers retain file paths, match line numbers and
requested context, command exit/timeout status and both output streams, diff
errors, and explicit omission notices. Attachment continuation offsets refer to
the text actually exposed to the model, including any observation-budget cut.
Image attachment references remain structured and do not imply pixel inspection.
The session manifest includes the newest 40 visible attachment references and
a continuation when older files exist. `read_chat_attachment(action="list")`
lists up to 20 references in the current session, accepts `before` from the
manifest or a preceding page and returns `next_before`. The model receives the
references and continuation together. Listing has no file-read receipt and
exposes no storage path. Reading requires the exact attachment ID.
The host binds each read to its authenticated owner and session, checks the
stored source turn, and limits reads to the current upload when recall is off.
Only the requested page or image metadata reaches the capability. The host
rebuilds missing derived text from a managed original. A preview excerpt alone
cannot satisfy a read or produce a complete read receipt.

Image edits resolve references through the same managed attachment reader.
The host binds authorization to the selected image provider, rechecks the
recipient after resolving references and confines generated files to the
active workspace. The SDK capability receives a single generation operation
and delivery metadata. An explicit rate limit permits one rechecked retry.
A timeout or failure to persist provider output has uncertain delivery and
cannot trigger automatic regeneration. Provider usage survives delivery failure.

For local text files, offset, limit, size, total_size and next_offset use bytes.
A page returns at most 16 KiB of encoded text, stopping at a character boundary
or completing the first character for a smaller requested limit. An initial byte
order mark consumed by the selected codec counts toward the byte position. CRLF
is preserved. The next page starts at next_offset, which is null at EOF.
The model sees the continuation of the actual displayed prefix if observation
rendering must shorten a page. Only a range displayed from zero through the
reported file size is labeled as the complete file. A final suffix retains
its byte bounds. A file range journal records revision identity
and the SHA-256 of those file bytes from the original descriptor. Checking edit
eligibility compares both. A prior whole-file journal cannot authorize edits
after this change. Session cleanup removes the entire derived cache directory.

Whole-file completion uses the continuous union of **displayed** ranges from
one revision, starting at zero through EOF. Local files use byte ranges.
Text attachments use character ranges bound to the extracted text digest.
A truncated extraction is insufficient for a full read. A plan item must
cite the ranges it relies on. Superseding writes retire earlier read evidence.

Control plans, child/background/scheduled task handles, tool discovery,
memory/trace queries, settings, weather/time/file metadata, write/rollback
receipts, validation reports, and generated asset references remain JSON because
their identifiers, typed values, and state relationships are useful to subsequent
calls. Native tool execution contracts and direct programmatic consumers keep
the original structured output regardless of model presentation.

Tool messages carry a small runtime-only `ToolResultMetadata` record with
success, a bounded activity summary, and the evidence reference. Chat persists
it in model-context item metadata and restores it only for runtime reuse;
provider requests exclude it. The Working Surface stays append-only while the
measured prompt fits. Tool round count alone never discards an intervening
user correction. Only the context window owner compacts history, keeping
complete call/result groups and the active instructions together. Missing
status remains unknown and cannot be promoted to success or failure by text
inside a web page. The chat Model Context Log owns the exact observation for replay. The run journal keeps a scoped digest and size.

An `INVALID_PARAMETERS` result rejects that invocation, not the tool for the
whole run. Corrected arguments remain eligible even when several calls in one
model response fail validation before the model can see the errors. A failed
batch does not consume a separate repair quota. Each new candidate eliminated
by a replayable read can advance the task. Invalid argument churn, a request
ID change, and revisiting the same target/result pair do not count. The same
rules apply across a checkpoint. The host retains invocation digests for
terminal failures, writes and uncertain effects. An unrelated successful
mutation cannot reopen them. Permissions and the effect ledger still decide
every dispatch.
Provider challenges and missing provider configuration suppress the affected
tool, while other available tools may continue the task. Search timeouts and
rate limits retain their transient classification through provider aggregation
and use the existing bounded read retries; a challenge is never retried as a
transient network failure.

There is no `DirectLLMHandler`, `TaskOrchestrator`, `ExploreTaskAgent`, route
graph, or route-derived handler registry for ordinary turns. A simple chat still
costs one main model call because it naturally takes the shortest path through
the same loop.

## Tool Effects And Replay

Every executable tool is normalized through canonical effect metadata:

- effect class: `read_only`, `local_write`, `external_write`, or `unknown`;
- replay policy and semantic effect identity;
- permission/risk metadata;
- whether uncertain outcomes must be reconciled.

The invocation service records effect attempts before calling effectful tools.
An ambiguous or uncertain attempt is not automatically replayed. Provider-level
idempotency is still required for remote systems; a local ledger cannot make a
remote transaction atomic.

Every tool call crosses the permission gateway, including skill-originated and
child-agent calls. Missing gateway wiring, provider lookup failures, and gateway
exceptions deny execution; they never become an implicit allow. Permission
precedence is deterministic: the system kill list and plan-mode guard run before
skill pre-approval, cached user rules, mode/risk policy, or channel auto-approval.
A skill rule can suppress an interactive prompt for the exact matching call, but
cannot bypass hard safety or plan-mode restrictions. Tests that need permissive
execution must inject an explicit test gateway rather than relying on a runtime
fallback.

Local path validation owns the public failure category and a path-free
explanation. The final call guard, direct registry and batch enumeration use
the same decision. Invalid paths and patterns can be corrected. Access denied
applies to the requested target, so an allowed alternative in the same
workspace can still be tried. A missing workspace blocks local use. Neither
the schema renderer nor the failure projection infers permission to search
the web from a local rejection.

Plan mode evaluates the final operation's declared effect, including mixed-action
tools' read actions, rather than maintaining a second tool-name read allowlist.
Existing denials take precedence over pre-approvals. Destructive actions
require a fresh user decision regardless of ordinary prompt mode, remembered
allow rules, binding preferences or skill rules. Positive decisions cannot be
persisted for this risk class. A recognized message send, including a
namespaced send, also requires a fresh decision. The destination is shown
alongside the complete final arguments. A past interaction, a recalled
address, a skill or a remembered allow rule never supplies approval. The
registry checks the active registration, one-time argument snapshot and
applicable audience and source grants after parameter validation. The remote
adapter consumes its own approval. The host binds a shell approval to the
registered implementation, command, dialect and directory. The shell receives
the decision for this call and a read-only stop signal that can outlive the
foreground wait. Model parameters cannot grant approval.
Hard shell denials inspect destructive targets and copy/link write destinations,
without treating every absolute path or read source as a protected destination.
Tool subprocesses start with a minimal environment for executable lookup,
home, temporary files, platform services and locale. Shell commands may inherit
a configured credential-free proxy. Authenticated proxy values are confined to
the network transport. MCP stdio servers receive only their explicit connection
settings on top of the same baseline. Environment filtering is not an OS sandbox.
File reads, mutations, scans, explicit verification paths, attachment imports,
batch seeds and shell working directories must resolve within the workspace.
One host path policy is enforced on the final arguments and again at dispatch.
Environment substitutions, traversal and protected application or credential
paths cannot grant access. The managed chat workspace is the one usable
subtree of application data. Shell directory checks do not confine arbitrary
commands. A batch worker inherits its canonical seed directory and rechecks
it against the persisted lease before starting.
Child scan defaults
skip large dependency trees and lockfiles only for broad scans; explicit targets
and explicit exclusion lists take precedence while result limits remain bounded.

Without an isolated process sandbox, unattended runs use the host allowlist in
`core/tool_scope.py`. A checkpoint stores tool names and rebuilds schemas from
the live registry. The host rechecks the ceiling after expansion and at dispatch.
Background parents may manage their own children and delegate reads. Only an
interactive parent may launch a workspace-write child. A batch may report item
results against its lease. Shell, external coding, remote tools, arbitrary plugin
tools and forked skills cannot be added by a model or a restored selection.
Unattended web fetch uses direct HTTP to checked public addresses, including
after redirects. A configured proxy prevents this operation, and private-network
exceptions and browser rendering are confined to interactive requests.

Tool results become `ToolExecutionEvidence`. The completion gate consumes this
normalized evidence instead of trusting a model claim that work succeeded.
Mixed-action tools explicitly declare their read-only actions. Invocation
authorization, effect admission, and completion evidence use the final executed
arguments after hooks: reading settings, listing stickers, or inspecting
schedules does not create a write-validation obligation, while mutations retain
their declared effect and replay restrictions.
A registry invocation dispatches once. Tool schemas have no implicit retry
settings. Providers can fall back within the tool's deadline. Information
tools receive single-use attempts for the approved query, ordered by the
host. Revocation during admission, pacing or a network call stops fallback
and excludes late data from the cache and the observation. A subsequent
agent request requires a new effect and budget decision.
Only a declared read-only operation with read-only replay policy can revisit
a missing target or transient failure at unchanged arguments. For progress
and failed retries, omitting an optional parameter and explicitly passing
its declared default identify the same attempt under the offered schema.
This comparison does not fill in arguments for authorization, execution,
or effect accounting. An explicit terminal or non-retryable result still
blocks it. A pre-publication file rejection can instead return
`FILE_READ_REQUIRED` with a proven no-effect receipt. A checkpoint preserves
each blocked attempt and its optional session, workspace and file binding.
A successful `file_read` must record the inspected revision before that
binding can be cleared. Read guards, edit snapshots, diffs and validation use
the same host-resolved session. An invocation identity overrides environmental
session hints, including when that identity has no session.
A new write decision rechecks permission, the ledger,
the inspected bytes and the live version. Other failures, unknown effects and
unrelated reads never reopen the attempt.

A blocked repeat rejects only that attempt. The model can select another
target or explain the failure even when only one tool is offered. The batch
owner removes unavailable providers before deciding whether any alternative
remains after an authority denial. An all-failed batch with a terminal effect
ledger error cannot replan. Repeated invalid proposals count towards the
same progress check as other batches.

Count complete tool batches
without new observations. After two static repeats or five unchanged batches
with a temporary failure or ineligible polling batch, give the next decision one chance
to change approach. New evidence, the next page, a changed state or a new
user instruction restarts this comparison. If the next batch is unchanged,
finish through the ordinary no-tools completion check with stop reason
`no_tool_progress`. The control boundary runs first, including on handoff.
A new instruction can supersede the pending stop. Resource, cancellation and
authority checks still apply throughout.

If a batch contains an in-flight operation, it can change independently of the
model. All calls must be successful, explicitly replayable reads. This allows
another required check (such as current authorization) to accompany each poll.
Every nine unchanged batches the host asks the model to use a
native wait or notification, or continue only within an explicit finite
polling plan. This reminder does not grant a new allowance. An explicit
terminal or non-retryable result, any failed call or the absence of a live
pending state disqualifies the batch. The root budget and deadline still stop a model that
ignores the advisory.

Native shell execution requires the user's opt-in in the host dialect's tool
settings. The live registry checks enablement for discovery, direct selection
and execution. Job control remains separate so disabling new work never
prevents a user from stopping an existing job.

Native shell commands with a normal exit return a successful tool observation
containing `return_code` and `command_succeeded`, including nonzero exits. Test
failures are therefore available for diagnosis and a new invocation after repair,
without being mistaken for uncertain effects. A replay of the same call identity
is still blocked; timeouts, cancellation, and execution infrastructure failures
retain their failure and uncertainty handling.

Native shells separate foreground waiting from process lifetime. After at most
30 seconds, a continuing command returns an owned `job_id`; `background=true`
returns after process startup. `shell_job` lists, polls, waits for, or stops jobs
without reissuing commands. Parent and child agents in the same user conversation
can share those handles; another user or conversation cannot access them.
Output tails remain bounded, and completed receipts are retained in memory (the
latest 64 per scope). The shared runner retains process-tree isolation, explicit
cancellation, shutdown cleanup, and orphan registration. Session/history deletion
and plugin shutdown stop the corresponding jobs and erase their receipts. An
abrupt service restart does not restore job output; persisted orphan records are
for cleanup, not command replay. These are runtime behaviors, not user settings.

`PreToolUse` hooks run before final invocation authorization. Registry-backed
agent calls reapply worker guardrails and argument normalization to the hook's
final parameters, then pass those parameters through the permission gateway.
Only that authorized call may enter the effect ledger and tool registry.
A mutable or unknown operation requires the live runtime ledger. Registration
does not enable unmetered writes during startup or after shutdown. Explicit
reads run without effect intents. The host ledger contract lives in
`tools/effect_ledger.py`. Agent receipts bind its outcome to action proofs. Hook
decisions that also inject context must still apply their argument changes.
Callers without a final authorization callback reject hook argument rewrites;
an earlier approval for different parameters cannot authorize the new effect.

## Completion Gate And Repair

`CompletionGate` is deterministic. It evaluates a proposed final response using
the run's tool evidence, current canonical plan and repair count.
The run policy bounds additional repair decisions. It cannot waive effect
reconciliation, change which tools may verify a result, or turn a failed
check into success. A model or preset cannot weaken these obligations.

It enforces these current invariants:

- an uncertain effect blocks completion until reconciled;
- every required plan item must be terminal and completed items must cite
  evidence from the current run. Analysis and writing may cite `user_input` or
  `final_response` when that material actually exists; these references prove
  textual delivery, not external execution. Permission, discovery, ask, and
  plan-maintenance calls cannot prove task completion. The caller supplies a
  frozen set of eligible observations to `todo_write`. The control store checks
  each newly completed or changed item before persisting the version, so an
  invalid reference leaves the previous plan editable. Final delivery checks
  the same rule again, this time requiring actual nonempty text. A terminal
  plan stays immutable;
- a read-only inspection may complete with a failed diagnostic result without
  changing the inspected file. In mixed checks, each target retains its own
  outcome: pre-existing failures outside the run's declared mutations do not
  invalidate a passing check of its changed files. Unscoped effects still
  require all relevant checks. Failed validation of a mutation must be followed
  by successful checks of the same targets
  using the same verifier after repair; an unrelated success cannot clear a
  failure, and skipped targets with no available verifier require a real check
  of that target;
- canonical `verify` outcomes treat `fail` as failed validation; `timeout` and
  `skipped` are inconclusive, cannot satisfy validation, and do not by
  themselves justify deeper reasoning;
- empty or malformed validation results are inconclusive. A successful file
  check identifies its path, verifier, and SHA-256 content version; a file
  changed during verification cannot produce passing evidence;
- file inspection, verifier parsing and before/after digests run off the
  request event loop, so other tool calls can proceed during a slow read;
- verification follows the artifact type: code retains compile/parse/type checks,
  YAML and CSV use safe format parsers, and Markdown/plain documents use complete
  byte readback matched to the written content version. Document readback proves
  persistence and integrity only. A confirmed built-in write or edit already
  performed that full readback. Its bound receipt supplies the same check
  for that document revision without a separate model decision or another
  read. Partial observations, arbitrary tool payloads, format-specific files
  and unknown formats cannot supply this check. A later command or mutation
  that invalidates the version still requires fresh verification.
- Verification defaults to explicit paths. Only an explicit changed-mode
  request inspects the session's reversible edit journal. It cannot take a
  path list and cannot establish coverage of new or appended files outside
  that journal. Neither mode runs workspace code.
- Static checks in `verify` do not execute workspace code. `mode=project`
  requires explicit paths and a fresh, one-shot user approval in an interactive
  run. Approval is consumed by the host for the exact arguments and registered
  implementation. The verifier receives only the decision for this invocation.
  Its effect ledger treats local compiler execution as non-idempotent.
  TypeScript and JSX use the installed project compiler and actual source
  references. Without approval, a static check returns an inconclusive result
  for these files. A successful result must include the target in the program.
  The packaged sidecar carries the checker, but Node and TypeScript belong to
  the user's development environment and missing dependencies are inconclusive.
  Read inputs and project membership are checked for changes before producing
  passing evidence. Python syntax checks compile in-process without execution
  or bytecode writes, so they also work in the frozen desktop sidecar.
- file writes and edits require current verification of their final content
  version. A later mutation may replace an earlier version, but a check must
  follow that mutation and confirm the same target's stable contents;
- file changes resolve paths against the tool workspace. An overwrite or edit
  in a session requires a read of the current bytes. Replacement counts and
  output use the same contiguous source spans, including CRLF and repeated
  matches on one line. Preserve surrounding bytes and the target file mode.
  Stage changes in the same directory, reject unchanged bytes and stale
  versions, then read back the published digest. A mismatch is an uncertain
  effect and has no passing receipt. The process lock serializes Magi's final
  check and rename. External writers do not share the lock, so the tool still
  checks the path identity and contents before and after publication;
- explicit deletion verification checks absence after a successful mutation;
  a missing file in an ordinary check never implicitly passes. A rollback's
  own byte readback proves restoration to its snapshot, even if the restored
  original would fail a syntax checker. Restore uses the same publication
  path, requires the recorded post-edit digest and stops at the first
  conflict. Retain the receipts from successful earlier restorations;
- settings mutations verify their saved values by reading them back. Their
  scoped receipts cannot validate unrelated files or unknown effects;
- an effect reported as committed by a failed operation counts as applied,
  including partial rollbacks. Stop the batch, preserve the failed operation
  and settled effect separately, and require reconciliation. A resumed run
  with that evidence cannot report success or automatically repeat the work;
- a native command's normal exit proves execution ended, without requiring an
  unrelated file check. It does not clear declared file obligations or an
  existing failed mutation check. An automatically continued job requires its
  matching terminal receipt. A matched execution failure ends the pending wait
  without proving success; read-only failure can be reported diagnostically,
  while potentially mutating execution failure remains an uncertain effect.
  Explicit background startup or stop proves only the requested process-control
  state, not successful command completion;
- local writes require declared targets. An unknown effect without a trusted
  terminal contract blocks delivery directly, even if the tool returns a
  purported file target. A subsequent filesystem check cannot settle an
  unrelated effect. Entering and leaving plan mode and updating the run plan
  are reconcilable control-store writes, with no file verification obligation;
- repair cannot exceed the configured budget.

Before approval, compare the final proposal after hook changes to the active
literal requirements. Do not dispatch a conflicting recipient, quoted body,
destination, task or reminder. Bind a named file to the complete quoted
literal or bare path token. An extension prefix or the tail of a long path
cannot stand in for the target. This negative check never supplies missing
authority. The invocation service binds authorized arguments after hooks and permission
checks to domain readbacks before settling the effect ledger. The host retains
only the resulting action identities and confirmation state alongside private
checkpoint evidence. Trace references and the ledger contain no action fields.
File identity, the task owner and resulting version, and the exact scheduled
instant have separate checks. Saving a task and synchronizing its reminder
produce distinct facts. A send must bind the recipient to a channel receipt
with the same session, channel and delivery ID and a remote message ID.
Missing or mismatched proof after a reported send leaves the durable effect
uncertain. A host delivery without a concrete recipient, channel, session
and delivery ID cannot be dispatched. Within one task or turn, another tool
call ID or delivery ID cannot replay a pending, uncertain or confirmed send.
Reusing a delivery ID for changed arguments is also refused. Known failures
before dispatch can be retried. A different message with its own ID, or a
new task, requires a separate approval. A confirmed delivery remains an
independent event even when a second send to the same recipient fails.
Each dispatch key and each confirmed remote message can close only one
delivery obligation. Checkpointed digests bind those identities without
adding message bodies to public receipts. Match goals to evidence one to one,
so a general goal cannot consume the only receipt for a more specific one.
Number duplicate destinations in partial summaries by request order.
This coalescing applies only to the registered delivery contract.

For direct file reads and saves, personal-task changes, reminders and sends,
the host holds the reply until it has checked each requested action separately.
Match a reminder request at its instruction boundary, preserving offsets when
masking times. A report that somebody reminded the user creates no obligation.
Identify the current action before interpreting a historical question. A
question inside a future activity does not turn that request into a past
event. Independent commands outside a draft use the same literal operands
and withdrawals as standalone commands. Each independent prohibition also
withdraws its own earlier request.
Concrete paths, recipients, task IDs and requested status, quoted content and
explicit titles, weekdays, calendar dates, elapsed durations, clocks and
zones must match current-run evidence. Treat an ISO timestamp as one calendar
expression when locating an instruction. Its offset and date belong to the
same clock in both a proposal and a displayed receipt. Vague times cannot
certify a precise instant. Only a quoted title operand or labeled title supplies a literal
title. Leave the wording of an ordinary reminder to the model. Do not turn
the words left after removing a command and a date into an equality check.
A name quoted inside an activity need not be the title. Treat the body of
a reminder or new task as future work. It does not require an immediate
send, file access, record lookup or completion of the new task. Separate
commands and prohibitions outside that body still apply. Within a new task's
activity, only a reminder with an explicit clock or delay adds an independent
notification requirement. A due day alone does not. A duration given
alone in a correction replaces the previous delay. An elapsed trigger
belongs to its own clause. Keep durations and dates in surrounding narrative
and future activities outside that trigger. The first task operation governs
the item even when its title describes another operation. In a displayed confirmation,
compare clocks in the registered zone and allow sentence punctuation after
a quoted title. Only the presentation has this latitude. The owner-specified
title, approved arguments and stored fields must agree exactly.

At each decision, bind the accepted instruction version and digests of its individual
objectives to the invocation evidence. A later correction cannot borrow a
receipt for a newly introduced objective. An explicit withdrawal drops its
corresponding obligation without requiring the cancelled action to execute.
Dispatch and completion derive obligations and prohibitions from the same
ordered instructions. Separate commands and explicitly separate quoted
messages remain distinct inside a sentence. A quoted body cannot declare
recipients or commands. Withdrawing a named target leaves the other targets
in place. An unspecified later target cannot undo that restriction. A
correction amends the latest matching objective and retains its independent
constraints, including the date and time on a change of subject.
The verified interaction clock available at dispatch takes precedence over
the service clock. Later clock reads cannot move a settled relative deadline.
Compare instants independently of their wire representation. A declared
timezone is a separate constraint. Check an explicit schedule title against
the stored title. Bind the background prompt to the authorized prompt, which
can use different wording. A trigger-only update retains the stored prompt.
The same policy applies to the cited evidence for a completed plan objective. Reading
a different object, citing proposed prose and looking up an existing schedule
cannot prove a change. An unverified proposal is discarded. A compound request
can return a bounded account of verified and outstanding targets. The gate
never repeats a write to obtain proof. A pending registration can prove the
task was saved without proving its reminder was scheduled.

Derive required actions once per immutable instruction revision. The final
answer check, bounded reply and delivery status share one in-memory receipt
assessment. A truthful limitation can be shown while its action remains
unfulfilled. The assessment and its private targets never enter decision
events or checkpoints.

The language boundary recognizes common explicit Chinese and English requests,
including compound requests. A direct file request binds the same literal
path syntax used for receipt matching, including quoted names. Resolve named
reads and saves against the invocation workspace frozen in the private receipt,
including after resume. Another directory with the same suffix does not count.
A reply may abbreviate the name of an already matched file. Attachment names
are separate from workspace paths. A quoted read
example, a question about an earlier action or a negated instruction does
not establish an obligation. Distinguish the object of a reported action
from the destination of a new instruction or prohibition. Use the same
quoted literal boundaries for owner restrictions, read operands, action
targets and proof. Preserve the exact quoted data, including line breaks,
without promoting its words to new actions, claims or recipients. Split a
negative follow-up outside quoted payloads so its targets cannot replace or
expand the preceding obligation. Bind each operation to its own object,
including in withdrawals. A coordinated “read and edit” can share a path.
Reading personal records or an unnamed attachment before exporting a file
does not require reading the destination as source material. The tool still
checks its version before overwriting it. Keep filenames out of both the
verb scan and the literal write contents. Repeated instructions for one
literal path must all hold for its
current revision. A permission qualifier with no path constrains the
requested reads without demanding another file. Distinct targets and
independent unnamed requests still require separate evidence. Questions,
explanations and refusals can still be delivered. This does not establish the meaning of arbitrary prose or infer
a recipient from a pronoun. These checks do not decide access or choose tools.

The input vocabulary lives in `control/actions/`. It produces typed
constraints for both the original request and independent assertions in the
proposed reply. A comma or conjunction alone does not introduce another
assertion. Keep a time with the action it qualifies unless the next phrase
confirms its own action. Check each against the same private receipts. For a combined
read and save confirmation, bind each named operand to the action that
reports it. A matching path cannot substitute a write receipt for a read
or prove a separate operation. An affirmative
external-action claim needs proof even on a read-only request, after a
negative instruction or beside a limitation. Check a single reminder's
displayed date, time and explicit title together, including labeled lines after
the confirmation. Repeated descriptions of the same state do not require
new effects. For a list of reminders, check each reported trigger against a
distinct registration. A shared heading does not require its own receipt. Omit quoted examples. An unsupported statement cannot erase
an already verified request or cause another dispatch. Report the confirmed
targets, omit conflicting details, and keep that response partial. Reject
unsupported content without exposing invented destinations. Check unsettled
effects and required verification before accepting any proposal. A
clarification can be delivered without proof of completion, but the journal
still accounts for the outstanding request.

For verified feedback on an assistant reply, the reply context carries the
selected scope and the absence of any confirmed lasting change. Apply the
feedback to the current reply. Preserve authored text, including quotations
and dialogue. Feedback by itself neither buffers the reply nor edits its
opening words. Model wording cannot grant a write, prove persistence or
change scope. The post-turn review owns learning.

Asking for wording the user can send creates no delivery obligation. The host
still holds a message draft through completion to check for a delivery claim
outside the proposed copy. A separate instruction to send it, or a claim that
the assistant has sent it, requires matching current-run proof. Quoted wording
does not establish a command to send or a delivery receipt.

The same check withholds a standalone promise to inspect a file without a
read receipt. A request to paste a missing line does not claim its content.
A statement giving the line still needs proof alongside a limitation.
On a record-lookup opt-out, an admission of uncertainty is
valid, but a categorical denial of prior disclosure is unsupported. Empty
personal-task results alone cannot establish an empty schedule or an absence
of prior conversations. Chat holds these guarded responses through completion
and returns a scope-limited explanation on rejection. These checks cannot
authorize another read, execute an action or bypass the model's tool policy.

Every rejected proposal retains its underlying evidence or plan reason. The
completion gate evaluates that evidence first, then applies the remaining
repair and task budgets once. A repairable rejection emits a repair observation
for the next model step. When further repair is unavailable, the gate reports
`repair_exhausted` as the outcome without replacing the reason. The loop
records `REPAIR_EXHAUSTED` directly from that outcome and the run ends
with a localized message describing the unresolved check or plan. A label on a
rejected proposal cannot make it safe to deliver. Only independently confirmed
targets can be reported as partial work. The host never copies the rejected
prose, even if it also contains a plausible explanation. A pending command
yields a pending notice without the proposed answer, internal job IDs or
repair instructions. Finalization checks the same gate, but cannot start a
repair, advance its counter or inject an instruction for an unfunded step.

A run can finish the loop without fulfilling its task. The terminal receipt
records loop status, stop reason, delivery, resumability and counts of ledger
outcomes separately. A completed delivery requires both a completed loop and
fulfilled work. When an explicit action is missing, partial delivery requires
a settled receipt for another requested action. Reading the clock or discovering
tools cannot count as part of a reminder. The ledger tracks applied effects, known no-effect failures and
unresolved attempts independently of successful reads. Only a completed
delivery or a separate successful launch acknowledgement can be stored as a
successful answer. When a suspended run reaches chat without a handoff,
it is blocked. An unconfirmed detach is a failed handoff. Neither enters
assistant memory. In-flight cancellation and retraction are silent. Execution
exceptions use stable failure categories in the trace and model context. Chat
renders a localized notice from that category and never uses upstream
diagnostics as the reply. A verified partial explanation from the completion
gate can still be shown without recording a successful turn.

Gate rejection is not a hidden fixed workflow such as “always plan, then act,
then validate.” Simple conversation skips plans, tools, and validation. The
runtime adds those constraints only when observed effects, an explicit plan, or
evidence make them necessary.

## Reasoning Depth Policy

Reasoning depth has four layers of ownership:

1. **Explicit preference.** `auto`, `fast`, or `deep` enters through the typed
   message envelope or the corresponding slash control.
2. **Preset baseline.** Chat/background/child presets select an initial depth,
   maximum depth, and escalation budget.
3. **Model/provider clamp.** `ModelCapabilityProfile` maps the requested depth to
   what the active provider/model can actually support.
4. **Evidence-driven escalation.** Validation failure or another completion
   rejection marked `reasoning_helpful` may raise the next policy target
   monotonically.

Composer controls and the `/auto`, `/fast`, and `/deep` modifiers edit the
visible draft prefix rather than hidden UI state. On submit, that prefix writes
only to the current user-turn envelope and is removed from the semantic message
body. The canonical transcript payload preserves an explicitly selected
preference so the user bubble can render the modifier without adding it back to
model or memory content. It is not global or session configuration. A retry
preserves the original turn's explicit preference because it reuses the
already-built envelope.

The contextual `request_reasoning_depth` control lets the model request one
policy-defined increase for a small stable set of reasons such as conflicting
evidence or stalled reasoning. The request is advisory: `ReasoningPolicy` may
deny it because of `fast` mode, the maximum depth, or the escalation budget.
Permission, dependency, network, uncertain-effect, user-input, and exhausted-
budget blockers are not reasoning problems and must not be converted into an
escalation.

Approval and denial are both successful runtime-control outcomes. The executor
checks cancellation and resolves each request against the live policy before
recording evidence or materializing the provider observation. Both surfaces
receive the same decision. A denial continues at the current depth. Keep it
internal unless the user asks to inspect reasoning controls.

`ReasoningState` is checkpointed. Escalation cannot lower depth, exceed the run
maximum, or reset its counter on retry. A validation-required rejection caused
only by missing evidence does not automatically buy more reasoning.
Tool admission and both escalation paths use the same provider mapping.
A target advance spends one approval only when a deeper effective setting is
reachable within the remaining policy. If adjacent targets coincide, report
the unchanged effective setting and require the next independent signal.
Never skip directly to a more expensive level to force a visible change.

Operationally, ordinary `auto` chat starts at low depth without a router call,
then moves to high and max after at most two independently approved escalation
signals. `fast` starts at none and is capped at low. `deep` starts at medium and
moves through high to max where the provider supports it.

Provider input is assembled in three lifecycle layers instead of one repeated
per-turn blob:

- the Stable Prompt Epoch contains identity, durable behavior constraints, and
  other byte-stable system instructions;
- Runtime World State contains host-owned facts such as local date, IANA
  timezone, OS, working directory, and active agent identity. The first run
  emits a full snapshot; later runs emit another full, superseding snapshot only
  when those canonical fields change or recovery finds no raw snapshot. Exact
  wall-clock time is deliberately absent and is read through
  the resident read-only `current_time` tool when a task actually needs it;
- Working Context contains run-local persona steer, bounded memory recall,
  profile projection, attachment extraction, reply/continuity hints, inline
  skill instructions, and capability guidance. It is visible and reconstructible
  for every call in the run, but is removed when the run is promoted to the
  Session Accepted Surface.

Chat admission owns the first evidence read. An eligible owner question
keeps its verification requirement across persona registers, including an
emotional reply. The current payload must match the user, session and input.
A reported incident is detected independently of style. It defers automatic
verification and implicit retrieval so the model can address the immediate
situation. Explicit opt-outs and audience restrictions still take precedence.
An incident may change working guidance without changing the cached system head.

The verified profile projection is the only source for preferred names,
forms of address and other profile fields in the working context.
Retrieved payloads cannot supply a second profile. Task-specific working
preferences still enter through the L4 procedural section.

For an explicit retained lookup, a first personal fact check, an opt-out
such as “不要查我的记录”, or feedback on a prior answer, `allow_implicit_memory=False` skips memory
retrieval, profile and portrait reads, journal entries, recent life briefs,
session persona state and relationship history. Static persona configuration
and the current user input remain available. For opt-outs and old-answer
feedback the run also suppresses `memory_query` through tool selection,
discovery and invocation. A prior answer can be rechecked only against its
still-authorized cited evidence. Printed XML parsed from plain text cannot
authorize a personal lookup. A native structured call still needs ordinary
tool permissions.

A launch-only typed envelope is the short-lived subset of run-local context used
to explain why a child or detached run started. It remains distinct from Working
Context, survives any compaction before the first provider call, and is removed
by runtime provenance after the first completed tool iteration. The runtime never
tracks this envelope by a mutable message-array index.

Runtime World State, Working Context, and launch-only context use explicit typed
message envelopes. They may project to provider `user` messages for wire
compatibility, but their content identifies them as runtime-owned and they are
never treated as authored user turns. Classification uses runtime-only
provenance metadata rather than a user-spoofable text tag; provider conversion
strips that metadata before the API call while retaining the explanatory
envelope text. The actual user message remains a separate item after them. The
runtime restores or replaces each typed layer independently. Detecting that the
current user turn is already present only suppresses a duplicate user message;
it never suppresses fresh Runtime World State, Working Context, or an unexpired
launch envelope. Rebuilding a run first removes every serialized Working Context
and launch envelope, including when the current attempt has no replacement for
that layer. Launch context is not restored after a completed tool iteration. The
Stable Prompt Epoch must contain exactly one cache boundary and end there. Every
`AgentRunRequest` rejects a missing, duplicated, or tailed boundary; headless
drivers that do not define specialized stable rules receive the canonical
headless prompt epoch.
Answer-only finalization uses one typed Working Context instruction. Capacity
measurement includes that instruction and omits the closed tool catalog.
The snapshot records the actual response mode, including structured worker
results. Text in an observation or user message cannot switch on extra rules
by imitating a prompt heading. Finalization cannot change the Stable Prompt
Epoch, replace earlier working constraints or be promoted as user history.
The instruction asks for direct answers in the requested format, attribution
to the original speaker, and qualification only where evidence is unresolved.
Retrieval order does not determine which version applies. A plan or preview
cannot prove an effect. These rules guide interpretation and confer no
authority over execution or the completion gate.

Every provider-visible message is materialized before the next model call. This
includes typed context envelopes, user messages, assistant tool-call messages,
tool results, runtime observations and controls, compaction summaries, and
accepted assistant responses. During execution these messages live on an
isolated run Working Surface. A later call in the same run resumes that surface;
a later turn starts only from the Session Accepted Surface. Model history is
never reconstructed from the visible transcript. This preserves tool-call
identifiers and the exact causal chain the model already observed without
letting an unaccepted draft or turn-local recall become future session history;
runtime controls are not silently removed between calls in the same run. Their
exact causal position remains reconstructible from immutable call boundaries,
but run-only controls are removed when a successful outcome is promoted to the
Session Accepted Surface so later turns do not inherit completed repair rules.
Each internal runtime message also carries a stable context-item identity and
its originating turn where applicable. This provenance is persisted beside the
provider-neutral message, survives compaction and resume, and is stripped before
provider conversion. Context alignment must use that identity; repeated message
text is never sufficient evidence that two context items are the same.

A checkpoint resume preserves the checkpoint's stable prompt epoch, tool schema,
protocol transcript, and governance counters, then rematerializes current
Runtime World State and Working Context on top of that transcript. It does not
replace the refreshed message surface with the serialized checkpoint afterward.
Launch-only context follows its normal lifetime rule and is not revived after a
completed tool iteration.

The cacheable system head and tool declarations are stored separately as a
deduplicated context epoch. Each model-call boundary references one surface
revision and one epoch, plus provider-neutral call options such as requested
reasoning depth, JSON mode, and timeout. Revisions are immutable, including
revisions no longer at either frontier, so diagnostics can reconstruct the
exact request shape without copying prompts into the privacy-safe runtime
trace. Persisting a call boundary and its Working Surface happens in one SQLite
transaction. The provider request keeps the stable system/tools/older-history
prefix first; any changed Runtime World State, the current Working Context, and
the current user message follow it. The rolling cache breakpoint is placed
before the first of those dynamic messages. A changed system head, tool set, or
provider reasoning profile may still start a new cache partition. Cache reuse
remains an optimization and never changes semantic context ownership.

Chat, foreground child, background child, detached, scheduled, batch, and forked
skill runs all enter this same lifecycle contract. Child task descriptions and
capability hints belong to Working Context, parent snapshots belong to launch-
only context, and the host captures Runtime World State when the execution
attempt actually starts. Forked skill instructions are Working Context rather
than a dynamic system prompt. Attachment-grounding and finalization instructions
also use typed Working Context, so no runtime path appends instructions beyond
the stable cache boundary.

A chat-derived background run is only created by detaching a live unified run.
Only a foreground root with a launch service owns a detach signal. Its tool
is contextual and cannot be discovered through expansion. A run without an
owner masks the enclosing signal, including during child execution. Disabling
background work therefore leaves the foreground task running in place.
Manual detach resolves the registered control by session and run ID, checks
the original requester and any supplied root turn, and acknowledges the
actual root. The client clears pending state for a rejected or mismatched
acknowledgement. A later run cannot consume an earlier turn's button click.
The handler captures the admitted trigger before execution. Handoff checks
the speaker, session, root turn, run ID, revision and trigger against the
admission snapshot and forwards the live abort token through the pending
task transaction. The chat handler acknowledges queue admission only after
the manager returns the task ID. The acknowledgement omits the user's prompt. It never looks up a new recipient by session after running.
Its launch service requires the complete `AgentRunCheckpoint`; it never rebuilds
a chat prompt from a goal string or silently falls back to a generic headless
prompt. Scheduled, batch, and other standalone background work construct their
own explicit headless specs and do not use the chat detach service.

Universal read-only runtime facts are admitted at the shared model-capability
boundary before the effective tool set is journaled. `current_time` is therefore
available to every tool-capable driver without repeating exact wall-clock time in
prompts. Driver-specific control tools and child preset capabilities remain
separate; universal fact admission does not give leaf agents parent control
capabilities and is skipped for models without tool calling.

## Versioned Run Plans

Personal commitments are a separate durable product domain. Resident
`personal_task_query` and `personal_task_update` tools query current items and
apply versioned commands across conversations. Query lists return bounded body
previews; reading an item ID returns its full context and paginated history.
Progress commands explicitly include the resulting structured status, rather
than recording a state only in prose. User/session/turn provenance comes from
the host tool context. Relative dates use the existing client environment and
`current_time` capability.

The personal task Review view and `personal_task_query(view="brief")` share
`read_personal_review`. The private `GET /api/personal-tasks/review/summary`
route serves the same on-demand view. Offer up to three current actions from
`next`, three explicitly waiting items and the latest verified watch changes
from up to three candidates. Exclude expired notices and closed parents.
Return links by ID and version, never raw bodies or quotations. `more`
identifies where to look next, without asserting full coverage or inferring
a named debtor. Recheck evidence on release. Review never mutates tasks.

The message API accepts a typed `personal_task_id` after checking ownership and
existence. Chat carries this ID in its turn envelope, asks the existing Agent to
read current detail, and continues through ordinary tools. A finished run or
draft is progress, not proof that a human commitment is complete. Quoted text,
assistant suggestions and imported historical plans do not authorize active
commitments. This feature adds no second planner or memory extraction pipeline.

Assistant text accompanying tool calls stays with the native assistant message.
Progress can collapse. The stable chat prompt owns the visibility boundary,
delivery in the final answer and respect for the user's scope. Only a tool's
explicit input and confirmed result can establish a saved progress record.
A draft provides no authorization to persist or send it. The executor appends
the paired tool observations, including typed failures, without adding a new
request after progress or a first error. Failed-write replay, permission,
verification and replanning decisions stay in the runtime.

`runtime_personal_tasks` starts after migrations. The composition-owned
`runtime_personal_task_reminders` module registers two existing-scheduler target
types: a one-shot reminder and a periodic reconciliation pass. Reminders are
identified by item ID and reminder revision. Delivery rechecks current item and
parent state, deduplicates against durable notifications, and suppresses stale
work after completion, cancellation or deletion. Reminders more than five
minutes late are not bulk-delivered after recovery; the page shows undelivered
past reminders. Notification refresh failure never turns a committed item
mutation into a reported failed write.

Personal task and watch tools require an owner-private chat with private
lookups allowed. Enforce the same ceiling during catalog selection, expansion
and invocation. The authenticated principal and session take precedence over
ambient field values.

Explicit attention watches use the same personal-task store and mutation lock.
`attention_watch_query` exposes current definitions, available saved-source IDs
and prepared results. `attention_watch_update` requires a private owner turn,
an explicit request and an optimistic version for existing watches. The permission
gateway requires a fresh decision for each proposed operation, including when
a broad permission or skill rule would otherwise allow it. The registry consumes
that decision once for the same caller, session, turn, workspace, active tool
and arguments. A model quotation
cannot authorize future monitoring. A source listing pins the first observed
connection versions in the host's turn-local grant. Creation and editing must
use that turn's listed sources without changing the account or revision while
waiting for approval. A chat-only or individually scoped archive query cannot
mutate a watch. The memory reader resolves only the selected names on checks. For a connected source, a unique live registration,
current query permission, the original connection revision and the provenance
of every submitted record must agree. Recheck on admission, dispatch, exposure
and notification. Neither resuming nor replaying a command rebinds an account.
Ordinary task reminders remain independent.

The host grants personal task and watch tools only inside a current private
chat for the same principal. Mark their tool material as non-replayable for
the current turn. A watch result is a new governed read. It cannot widen a
chat-only or explicitly selected archive scope. Query results register the
matched ID and version for the turn's release check before further model,
action or delivery decisions. Reopen each result and its originals at that
boundary. Mutation receipts never include a prepared result.

`runtime_attention_watches` registers the existing scheduler's `attention_watch`
target every 15 minutes. It defers while foreground task agents are busy; each
active watch is inspected at most hourly. A new window records the active L1
repository's high-water sequence. The observation start independently filters
capture times. A scan reads in ingestion order through a fixed high-water
position, scoped to the owner and selected sources. It reopens eligible
originals under current privacy and correction rules. A pass scans up to eight
pages of 32 entries locally. Each model check packs complete originals and
their event and capture times, up to 24 records and 60,000 content characters
in total, subject to the selected model's window including review. The first
unread record remains pending. If even one original and the pending evidence
do not fit, `needs_review` preserves progress without making a model call. Events that arrive late during the same authorized
window can still be considered. Editing or resuming does not scan a gap that
the user chose to leave unobserved.

The durable attempt and completed-check times are distinct. A claimed attempt
must still own the same version, position and claim time to finish. Failed,
invalidated, unavailable and budget-deferred checks cannot advance coverage.
Only completed checks update `last_checked_at`. Tools and UI must distinguish
`has_backlog` and `check_status` from a finding of no match.
Model evaluation is limited to twice per watch
and 20 times per user in a rolling day, with at most ten active watches. A
proposed match remains private while there is unexamined material, including
records that arrive during inference. Only the proposed citations' identities
and digests carry across pages. Reopen their governed originals alongside the
next batch, without reusing generated claims. Before publication an independent
review must confirm both the condition and support for the proposal. Apply
the whole condition across the authorized batch. The summary describes
only the change directly supported by its quotes. Exact
excerpts and current source hashes are mandatory. No tools or external research run in this path.

Discretionary watch notices follow the shared 22:00–08:00 local quiet window.
A result can be read immediately on the task page. The next eligible scheduler
pass checks the result, linked task and deadline again before creating a new
notice. A changed source, a stopped watch, a closed task or a missed deadline
cannot cause a delayed notice. Explicit reminders keep their own schedule.

A successful match stores one prepared result and ends the watch. Notification
reconciliation creates one application-center entry per watch/version and removes
obsolete entries. It does not send a chat message, OS alert, or external-channel
message. Resume/edit starts a new observation window. Pause, expiry, linked-item
closure/deletion, source changes and full clear are rechecked before committing
model output. Exceptions preserve the cursor for bounded retries. Model review
reduces unsupported matches but does not guarantee semantic correctness; the UI
keeps the condition and source evidence inspectable.

The model uses `todo_write` when a user-visible plan materially helps execution.
The runtime owns plan ID, version, transition validation, and optimistic
concurrency. A new item declares a single result type in `proof`. Its `content`
is display text in any language. Neither the evidence type nor the `target`,
once supplied, may change. A pending item may complete directly with proof.
A rejected mutation has no effect and leaves the previous version editable.

When `todo_write` is available, each eligible observation exposes its host
`evidence_ref` and the result types and targets it can support. Completion
checks cited IDs from earlier decisions against the current run at mutation
and again at delivery. File reads require continuous displayed coverage of
the identified revision, excerpts need a displayed range, and attachment
IDs are separate from workspace paths. A task mutation proves a task change.
Only a synchronized notification proves a reminder. A generic observation
names the tool and cannot replace a domain receipt. Text references identify
actual owner input or a nonempty final response without requiring a fabricated
tool citation. They cannot discharge an execution item. A description is never parsed to infer a proof or target.

Important invariants:

- at most one item is `in_progress`;
- completed required items cite current-run evidence;
- blocked items carry a reason;
- cancellation marks the run-owned active plan cancelled;
- the completion gate reads the current `RunPlan`, not model prose.

`run_id` has one meaning across the journal, plan store, tool context,
checkpoint, and child `parent_run_id`. The chat session coordinator's active
run ID becomes this canonical ID when the request is built. A background
`task_id` remains a scheduling/delivery identity and never replaces `run_id`.
Detach preserves the foreground `run_id`; the checkpoint records its current
plan ID and version, and resume fails if that plan cannot be resolved. The plan
store may retain independent plans for multiple runs in the same session.

The runtime binds the same plan store for chat and background runs and
captures the registered child coordinator once. An active session does not
rediscover its cancellation targets through a provider or tool lookup.
The control store cancels the current version under the same lock as edits.
A preceding edit cannot make cancellation stale. Other runs and completed
plans are unchanged.

A successful `todo_write` atomically replaces the versioned `run_plans` row.
`PLAN_UPDATED` carries only the plan ID and version as an observability signal;
it is not a duplicate snapshot. `ChatTraceReadService` reads the plan row and
run events from one SQLite snapshot, so a crash between plan persistence and
later journal notification cannot make an old journal payload override current
plan truth. The retired `todo_state`
chat message and `/control/.../todos` duplicate read API no longer exist. The
workspace cache stores file-read, edit-journal, and rollback-snapshot evidence
only; it has no plan or todo model, so a restart cannot create a second plan
truth outside `run_plans`.

## Child Runs

Chat budget attribution and reply acceptance share the live command owner.
The admitted user, session, turn, attempt and command must match the run revision.
Actor recovery reopens the original turn budget only after admission of the new
delivery attempt. The new run is a separate branch of the same task. Passive
observations own no model budget or recall authority and cannot attach to a
session's running turn.

The root budget has two independent counters. The storage port uses
`reserve_task_execution_budget` and `release_task_execution_budget` with an
explicit resource (`llm_calls` or `worker_launches`). Releasing a rejected
reservation must leave the other counter unchanged. Started children consume
their launch even if they later fail or are cancelled.

The coordinator validates each child once and reserves the entire group before
publication. Background admission commits all pending rows and initial events
together, then exposes their IDs and wakes the dispatcher. A rejected group has
no executable subset. Serial groups carry their ordered task IDs in the stored
spec. Only the earliest unfinished member may start, including after a restart
or cancellation of a queued member. Foreground starts use per-run gates.

The agent tool owns one public schema. The coordinator accepts validated
[single, group and management requests](../backend/src/magi/agent/workers/worker_launch_options.py).
A group may supply a preset, iteration bound and context opt-in as defaults.
Children can override those fields within the parent capability ceiling.
Background ownership and serial ordering belong to the group. A caller
cannot set a retry count or an attempt number. An individual child launch
has one attempt. Provider attempts are metered within its run.

The parent model decides whether decomposition is useful by calling the `agent`
tool. Its model-facing description recommends delegation for a concrete,
self-contained subtask when parallel progress, isolation of substantial work,
or an independent review offers a clear benefit. Simple lookups, single-page
reads, short checks, and immediate blocking steps should use the relevant tools
directly; missing tools should be discovered through `find-relevant-tools`.
Tool metadata describes delegation rather than broadly recommending children
for external research or code exploration.

Assignments must include their goal, context, scope, and expected output. The
parent should avoid duplicating the delegated work and review the evidence
before integrating the result. Children receive no parent conversation by
default. With `inherit_context=true`, the host passes a bounded, immutable
snapshot of the caller's dialogue through its private tool context. It excludes
runtime layers, tool exchanges and binary blocks. The launch snapshot contains
whole user-led exchanges as JSON records with separate roles and content.
The disclosure limits of 20 messages and 12,000 serialized characters apply
together. A boundary cannot strip a negation from a message or leave an answer
without its request. If even the last exchange cannot fit, no snapshot is
attached. The assignment remains self-contained. There is no orchestrator-wide
conversation pointer. Model arguments cannot supply the snapshot.

Free-form descriptions and goals also carry material. Restricted turns,
protected sources and earlier dialogue require a fresh user decision for
the complete launch. The host resolves the group defaults, each tool
ceiling, current instruction version, live receiving provider and model,
workspace and actual dialogue before presenting the assignments together.
A memory-disabled parent cannot transfer a dialogue snapshot. An approval
is specific to that material and coordinator and is consumed once before
reserving any children. A general grant, cached rule or skill preapproval
cannot replace it. Unavailable approval leaves the work with the parent.
The live grant is checked at enqueue and dispatch. A changed audience,
source or tool ceiling requires a new request. A serialized identity
restricts the actual model selection but cannot restore the grant.
The host-only child context carries parent reasoning policy and state as
typed values. They never travel through the general tool environment.

A checkpoint binds the authenticated user, session and turn. A child cannot
widen its parent's memory permission. Derived work carries the parent's live
source and audience checks through permission waits and model dispatch, and
checks again before accepting results. A protected background attempt binds
those checks to its exact durable spec. Only the obligation to check is
serialized. Process restart or retry without the original live grant fails
closed; a fresh authorized request is required. Unprotected scheduled and
standalone tasks keep normal recovery semantics.
Foreground launch waits for results. Background launch returns child IDs and is
appropriate when the parent can continue useful independent work before using
`status`, `await`, or `cancel`.

`ChildRunCoordinator` owns the mechanics:

- `launch`, `status`, `await`, and `cancel` actions;
- single or batch children, optionally parallel;
- parent/child identity and run-revision ownership;
- shared task-level model/worker budgets;
- bounded iteration/await timeouts;
- cancellation propagation and structured result validation.

Child execution status and instruction coverage are independent. The parent
records its instruction version with each child identity in private execution
evidence, including grouped and background launches. Polling, a repeated
receipt or resuming under a new run revision cannot change that assignment.
A new owner input adds a working-context notice identifying children that
did not see it. The parent already holds the original messages. Do not copy
them to the child, status text or trace. Later observations report assigned
and current versions and require review when they differ or the original
assignment is unknown. Review affected work before reuse, preserving actual
effects and unrelated results. No automatic relaunch or implied cancellation.

A successful foreground group with only read-only capabilities may satisfy
a named file read in its parent. The execution journal supplies private receipts
for complete, displayed, versioned file ranges. The parent binds them to its
own explicit workspace paths on that launch only. Child prose, JSON, status
polls and background results cannot supply those receipts. No source text is
copied by this handoff. Conflicting sibling revisions, a partial or cancelled
group, a later instruction or a superseding write invalidate the corresponding
proof. A delegated read cannot establish a write or confer access.

Launch and cancellation require effect admission. Status and await inspect an
existing run. A partial foreground report carries no delegated read proof.
The coordinator settles a failed launch group from the private host receipts
of every member. A confirmed change survives a failed report. A missing or
uncertain receipt needs reconciliation. A group with confirmed zero changes
can report gaps without implying an unknown write.

A registry-wide user content clear reaches the coordinator through the
registered agent tool. The clear drains live workers and discards both
pending and published runs, including retained prompts and results, before
the registry resumes admission.

Foreground and background children use the same typed result validator in
`agent/execution/child_result.py`. A completed model call still needs a valid
business result. Invalid and reported failures end as failed. Partial delivery
is a distinct terminal state in storage, notifications and the task view.
Preserve structured findings and gaps on partial or reported failure. Only a
successful business result can satisfy the parent as a completed child.
When the host completed the turn with no delivery and no applied or
uncertain effects, a valid non-success report can return explicit gaps and
suggested next steps. It remains a failure. The first gap supplies the
summary. Findings, records and proof do not cross that boundary.

The same rule applies in both child execution paths. A model's success claim
cannot promote a partial host delivery. Unknown or uncertain host delivery
cannot supply a successful child result. Interrupted background attempts drop
late content but retain observed effect counts. Runs with unresolved effects
or applied changes followed by failure or cancellation need reconciliation
before any retry. A fresh attempt cannot blindly repeat them.

All child actions require the same user, session, parent run and revision.
The coordinator uses one ChildOwner for launch, status, await and cancel.
Missing or invalid identity cannot fall back to a default user or revision.
A handle is
an identifier, never a grant. The parent can request cancellation through the
background manager. A later run can query task summaries via the scoped task
query tool. All group responses use `children` and keep accessible results even
when another handle is missing, failed or cancelled. Waiting for input returns
control immediately. Only pending, running or cancelling children need a wait.
A durable cancellation request takes precedence over a late terminal result.
A background child carries the authenticated user, session, parent run and
revision. A missing revision cannot prove the original child grant. Revoking
that parent closes the pending group and records cancellation for its active
attempts in a single transaction, before signalling workers. A revoked child
cannot be restarted through the generic retry action.

An ordinary stop signals foreground children and closes the parent to new
launches. Already transferred work retains its own lifecycle. A record-access
withdrawal or context replay also revokes those transfers. The coordinator
marks the exact parent closed first. Admission checks that closure before
insertion and at the group commit boundary. Revocation takes the same
admission lock so any group already committed is included. Both foreground
and background work must settle before revocation succeeds.

Presets are capability policies, not semantic task classes:

- `read_only` — read-only tools, low baseline reasoning;
- `workspace_write` — read plus local-write tools, medium baseline reasoning;
- `review` — read-only review surface, medium baseline reasoning;
- `default` — conservative read-only fallback.

Children execute the same unified loop through `AgentRunRequest.headless`. They
cannot recursively launch `agent`, update the parent plan, ask the user, or
detach themselves. Their allowed tools are derived from effect metadata, and
their reasoning ceiling cannot exceed the parent's policy or remaining budget.

## Active-Run Input, Replacement, Cancellation, And Detach

`SessionRunCoordinator` owns one active foreground run per chat session.
The process-local `SessionRunStore` owns one state and control together.
Passive observations cannot take ownership. Each live root owns a single
cancellation event. Registration binds that event to the control. Cancellation
matches the user, session, run, revision, root and admitted attempt, and wakes
waiters even if the controller is immediately removed. An older execution
cannot observe another run's cancellation by polling the session. Only the
control's owner can unregister it.
It gives each caller a snapshot, latches a replacement and cancellation together,
and transfers pending inputs to exactly one finisher. Completion matches the
session, run, revision, root turn and admitted command under the same lock.
Reply, failure, cancellation and reconciliation all release the remaining
commands through the same handoff. The delivery ledger owns restart recovery,
redelivery identity and reconciliation of terminal surfaces. Context replay
takes ownership of its affected inputs before the live run is discarded. Tool loop events are observations, never input to a second
execution queue or a session result history.

Ordinary text received while that run is active is persisted as another user
turn and attached to the run with the single disposition `message`.
The pending queue retains the exact attempt and command identity without a
second copy of the text. At the next model-step boundary `RunInputQueue` asks
the chat repository to commit the matching inputs against the admitted root.
It injects only committed, visible transcript text as `RunInputMessage`.
A run without an admitted input source gets an empty reader. There is no
writable in-process inbox on the runtime control bundle.
A failed transaction leaves the ordered queue intact. Arrivals during the
write remain pending. The store signals a lost root separately from an empty
input batch. The former stops the pending decision, including the release of
any initial read, without consuming later attempts. The old AUGMENT/STEER/DEFER semantic
classifier and its extra LLM call are retired.

Ingress checks the requester and the admitted delivery attempt before a live
turn can accept an instruction. A stop or replacement first closes the exact
root turn, delivery and model context in one chat transaction. Managed roots
claim their admitted delivery before loading context. Their durable running
identity makes controls observable and lets even an early pipeline failure
promote the correct runtime outcome. Rejected claims cannot start model work.
Both a control and a late cancellation at completion must still own that
exact delivery. Re-admission of the same turn invalidates the old run. Only that
committed root and run revision may signal cancellation or retain a replacement.
A completed root wins a concurrent stop. Its follow-up is a separate turn.
Cancelling a queued turn never supplies another turn's run identity or context.
A trace sink failure cannot undo an accepted cancellation.

An explicit `run_disposition=replace` follows a different deterministic path.
It is durably queued as the replacement root, never injected into the old
model context, and cancels the exact active run plus its owned children and
plan. Once that run reaches its terminal boundary, the delivery ledger admits
the replacement as the next root run. This is replacement within one session;
starting a separate task remains the client-owned `/new-session` action and is
not encoded as an in-flight run signal.

Structured interactions that must start a new root turn remain separate from
in-flight text injection. They are not flattened into arbitrary user prose.

The control plane owns [cancellation tokens](../backend/src/magi/control/cancel.py).
All runtime consumers import them directly. Two inputs can request cancellation.

- structured `/cancel` or UI cancellation;
- a whole-message fallback defined in `cancel_protocol.py`. Every clause must
  be an exact stop phrase. Quoted examples, questions, paths, and code stay
  ordinary input. Only an active run accepts this fallback.

Durable turn cancellation and active-run
cancellation share the same ownership boundary, so cancellation can win before
admission or stop the exact already-created run. Tools, child launches, model
steps, and final delivery recheck the cancel token at side-effect boundaries.
Provider dispatch, streaming, backoff, summary and final-answer calls race
cancellation and withdrawal through the same run control. The owner drains the
interrupted operation and closes open streams before returning. Withdrawal wins
over concurrent cancellation. Suspend and detach remain graceful step boundaries.
The run owner records one terminal outcome, releases reservations and discards
late output. Stopped turns do not commit a response or enqueue post-turn learning.
A withdrawal keeps an internal rollback snapshot and is never resumable.
The invocation service settles each admitted effect before yielding cancellation.
Stopping before dispatch leaves no effect. A dispatched action without a receipt
remains uncertain under the ledger's replay policy. A known receipt survives
cancellation as status-only evidence without the tool payload, model messages,
or follow-up actions.
Storage projects the durable run identity and outcome. The chat application
adds action availability to a history page only for the same user, session,
turn, running root and revision with a live control. Reading a page never
starts an agent. A registered cancellation token enables Stop. Moving work
to the background requires a bound detach signal. Withdrawal and handoff
in progress expose no new actions. A run can appear before diagnostics are
recorded, with no trace summary. Once the executor binds its signals,
`turn_execution_control` invalidates the current product history. Publishing
this hint cannot change the command result. Diagnostic trace updates remain
outside the product stream. The public response serializer emits a trace
availability flag. Only scoped history and detail reads return the summary.
Desktop keeps that summary on its owning session message. Hints coalesce
into a read of the current turn's input anchor and latest row. Only
execution metadata can change during that refresh. A terminal hint for
a pending reply instead checks its durable delivery snapshot before
reconciling history. A session change, deletion, superseding revision
or final reply invalidates stale running updates. Interrupted turns use
one status card even when they produced no assistant text.
Each accepted reply emits one closing hint after
presentation, including plain, streamed, segmented, reaction-only and
silent results. Failure settlement returns the exact row closed by its
transaction. A replay can acknowledge an existing terminal command without
publishing another outcome. A transport error cannot undo local acceptance.
The committed messages drive destination delivery. The [assistant-memory
outbox](persistence-and-migrations.md) sends the accepted text through
`ChatProjector` as `AssistantResponseProduced`. The L1 record uses
`AIResponse` as its event type. Chat finalization does not publish a second
raw response on the runtime bus.
The chat projection exposes at most one execution placeholder per turn. A
running, cancelling, or detaching placeholder may stay at the visible timeline
tail while work is active; once terminal, the same placeholder returns to its
own turn anchor instead of accumulating below later turns. Realtime updates with
different message IDs still replace the single `assistant_interim` slot for that
turn. The desktop projects live responses, message upserts and history with
the same turn and message identity rules. A final reply may take over only
its own transient slot. Refreshing active status preserves provisional text
even after a provider flush. A terminal status retires any remaining preview.
Duplicate delivery preserves the terminal outcome on an accepted reply. A
delayed chunk cannot reopen a settled reply.
One `ChatPreviewStream` owns the turn's expression filter and preview sequence.
The common engine entry detaches inherited sinks for every non-root run.
A child, skill, batch or background run can write its own execution trace.
It cannot send progress, text or stream boundaries to the parent transcript.
It passes only typed, public events to the channel. Only that publisher
absorbs transient delivery failures. A stop or withdrawal at the stream
guard interrupts the producer before its next step. A provider's `done` ends
its preview stream and does not prove completion of a turn or an action.
Execution failure replaces provisional text with the same safe notice used
for the durable reply. Closing the stream drains a current write and rejects
late events from tasks that inherited its execution context.
The desktop validates the generated product preview before updating the
transcript or notifying subscribers. It identifies narrated progress by the
public `tool_call_narration` step label. Tool inspection uses the execution
trace. The live transcript holds neither private reasoning nor streamed
call arguments.
Receiving the same message twice does not increase the unread count. A reply
cannot supply another turn's trace or replace a question, a plan, or a
different accepted answer. Frontend turn completion and execution
presentation import one canonical
terminal-state vocabulary (`blocked`, `cancelled`, `completed`, `failed`,
`partial`, `uncertain`, `interrupted`, and `merged`). Every terminal state suppresses stale cancel and
detach controls, stops the activity indicator, and renders its own terminal
meaning instead of falling back to a running presentation. Suggestions,
feedback and first-context continuation bind to the same latest answered
exchange. Its final reply or entire ordered rhythm must belong to the
latest user turn and be free of pending or failed reply states. Each
visible rhythm uses distinct current message IDs for one user, session
and turn. Live delivery carries integer `segment_index` and `segment_count`
inside `message_payload.rhythm`. Stored message payloads use the same
coordinates. A repeated message cannot fill another position.
The status card retains the visible receipt for partial work or an
unconfirmed effect. Both states close the delivery attempt and prevent
implicit resubmission. They never enqueue assistant memory or post-turn
processing. Subsequent model context records the runtime status and reason.

A lookup-only turn without usable evidence after a timeout, lost grant or
changed memory ends with a host-owned blocked receipt. A registered person
collision or a [bound conflict between distinct values](memory-system/retrieval.md#evidence-sufficient-for-a-direct-answer)
also stops the lookup with a clarification before the model can act on one
of the candidates. A merely unreviewed result or a missing independent
detail does not trigger this stop. A blocked lookup cannot request a
speculative final answer. The retained retrieval owner can [repeat an early
read timeout](memory-system/retrieval.md#incomplete-searches) within the
original time bound. The loop never replays the whole lookup.

An explicit condition to verify a stored value applies even to a preview.
High-consequence calls drawing from memory and verbatim file writes
likewise require a [verified input](memory-system/retrieval.md#verified-action-inputs).
Separate the value-bearing argument from control parameters. A note
alongside structured content does not prove any nested field. Tool discovery
and a prerequisite read of the named destination do not propose values.
Formatting a local report does not require a literal match unless the
request conditions the operation on verification. An unrelated lookup
cannot supply or change a fully user-specified recipient and quoted message.
The normal approval and receipt checks still apply to that delivery.

A failed or empty memory lookup alone introduces no stored input into an
independent reminder. An explicit condition to verify or reuse a stored value
still requires evidence. Distinguish referring to earlier work in a new
task from asking to copy a value from that work. The same distinction applies
to preparatory reads, including a search for existing tasks. A field assignment
or separate instruction to verify a value remains a current condition.
Once records are exposed,
a literal personal task title supplied in the current instruction can stand
on its own only for a new item without additional content or links. It
cannot establish a background prompt for a schedule or authorize a change
to another item.

The immutable instruction revision owns its parsed action constraints and
goal fingerprints. Proposal checks, evidence capture and memory input checks
share that snapshot. A follow-up or restored checkpoint derives a new snapshot
from owner text. Only the latest message can independently supply a payload.

The execution owner checks the final arguments after hook edits, before
approval, then binds the exact payload and instruction revision through
registry validation. The source owner rechecks correction and withdrawal
state. A changed, missing or ambiguous input stops the proposal and replaces
speculative output with a clarification. A supported mutation uses a fresh
one-time decision. Its private preview identifies the property, literal,
source version and offset range. Channel fanout gets no additional source
details. A literal cannot grant permission or establish a delivery receipt.

Detach transfers eligible foreground work into the background runtime through a
typed control/tool path. The background task receives the trigger, remaining
budget, canonical run identity, run-bound plan reader, context snapshot, and
cancellation ownership explicitly; detach is not inferred from arbitrary prose.

## Persona Boundary

Persona planning receives task/runtime signals but does not own execution
routing. It classifies conversational register and applies hard safety/quiet
clamps inside `PersonaTurnPlanner`. The persona plan influences prompt voice,
not capability authorization, completion, or effect policy.

There is no dependency on a `ContextDecider` hint. Persona behavior must remain
correct for ordinary chat, technical analysis, tool work, emotional support,
and safety cases using the typed turn/context signals available at prompt
assembly.

## Durable Run Journal And Trace Projection

Synchronous iteration and tool diagnostic projections are best-effort: a trace
write failure is logged without discarding a valid model or tool result. This
does not relax durable run journals, effect ledgers, model-context commits, or
terminal chat transactions; those remain required for consistent execution.

`runtime_trace.db` contains:

- `agent_run_manifests` — insert-once prompt, message, tool-schema, and
  context-source fingerprints plus non-content provenance;
- `agent_run_events` — ordered lifecycle facts;
- `run_plans` — versioned plan snapshots;
- normalized spans/tool/model rows for lower-level tracing;
- runtime notifications and plugin ingress records.

Each model attempt has a request ID shared with its usage span. Generation
retries share a decision ID and step index, with a distinct attempt number and
reason. Compaction uses the structured provider response, charges every summary
chunk separately and reuses the active dispatch authorization. Empty or failed
summaries emit a fallback event and keep active constraints verbatim.
Runtime timing belongs to `runtime_trace.timing`. Lifecycle publishers use
typed `SpanCompleted` events or the run journal. The agent layer has no
separate node event protocol or independent trace emitter. The event
envelope identifies the span that completed, including when its publisher is
inside a different operation. A child task inherits only immutable trace
identity and turn scope. An explicit different trace starts a new scope.
Span completion awaits local bus admission. Subscriber processing remains
asynchronous and diagnostics cannot turn an accepted result into failure.
A root budget can serve concurrent branches. Its charge includes
prepayments, while branch reservations describe only the active frame.
Count attempts from MODEL_ATTEMPT events, never from the root charge. The
attempt is a host invocation, not proof of network delivery or billing.
The provider bridge emits language-model spans. Remote embeddings, speech
synthesis and image generation publish usage at their adapter boundary.
Postprocessing publishes
delivery facts and workers publish child lifecycles and context snapshots.
The loop records a `tool_call` observation for the model request, including
refusals. Only the invocation service emits a `tool_invocation` for a dispatch.
Each dispatched skill publishes one completed `skill_call` span. The trace
and procedural memory consume that same event, including on failure or
cancellation. A child callback cannot turn an unexecuted request into a memory event or
publish a second invocation for a dispatched request. Tool inspection and
child lifecycle projection use the dispatcher's frozen arguments after hooks,
scope checks and permission. Unexecuted requests retain the proposal. The
provider transcript and retry fingerprint keep the original model request.
Neither reconstructs usage from assistant text or loop results. Closing a
stream after its terminal event cannot create a second, failed span.
The provider bridge assigns a distinct dispatch ID after admission and
recipient checks. The usage subscriber persists that ID once, with root
kind, root key, branch, purpose, decision and attempt when present. A
decision can have multiple dispatches. Retrieval and other auxiliary
calls inherit the scope without using a main decision, and retain their
own deadline and any unattended budget. Queue expiry has no dispatch.
Remote queries and document batches share one embedding request contract.
An adapter sends one admitted request after queueing and source filtering.
It cannot split or retry a failed request. A new attempt starts with a new
source check and dispatch identity. Missing usage stays unknown and a reported
zero is measured. Rejected vectors do not erase reported usage.
Media calls capture ownership when dispatched, including
a separate attempt for a retry. An interrupted request has no inferred tokens.
Interrupted dispatches may have unknown usage. The usage store reports
observed decisions, dispatches, retries, auxiliary calls, known tokens and
unmetered calls by task. Missing token counts and missing prices are
independent. A priced image can contribute a known charge without token
usage. A metered call can lack a price. Costs stay grouped by currency.
An empty ledger produces no report. This projection
survives restart, is subject to usage retention and full clear, and cannot
grant capacity. Private usage-only operations drop task linkage. The
measurement ends at the adapter boundary. It cannot observe provider
internal retries or guarantee durable metering across a mid-call crash.

Each native completion normalizes provider token counts once. Streaming
notifications, final-answer context accounting and run events use these counts,
including cache input and nested reasoning tokens. Missing input or output is
unknown, while an explicit zero remains a measurement. Token totals cover reported calls only, with
`model_calls_without_usage` counting the remainder. Terminal events record
unused releases, instruction version, stop reason, resumability and delivery
independently. A resource-limited answer may end the loop with partial
delivery. An execution result does not prove external delivery.

When no call remains for finalization, the host reports
`task_budget_exhausted` without contacting a provider. Only settled receipts
can name a verified user goal. Otherwise the host can report successful
read and effect counts without exposing tool payloads. Uncertain effects
still require reconciliation. Without any verified work the task fails.
A local partial receipt cannot be learned as a successful assistant reply.

For repeated reads, the comparison excludes the top-level transport fields
`request_id`, `trace_id`, `tool_call_id` and `latency_ms` in the result and its JSON
text. Nested record identities, page tokens, versions and substantive text
are still evidence. The original tool response remains unchanged.

Each finished tool batch emits one TOOL_PROGRESS event. The step owns the
observation history. It counts distinct target and result pairs, including
object revisions and pagination changes, and records repeated batches and
waiting states separately. Call IDs and free-form error descriptions do not
establish novelty. A new instruction or successful state change restarts the
comparison. Only digests travel in the private progress checkpoint. A new
observation is a reason to investigate further, never proof of completion.
Terminal branch totals cover this admission, including retries, compaction
attempts, tool results and complete batches. Resumed admissions share the
same run ID and cumulative step index.

The run journal keeps call IDs, run-scoped digests, counts and evidence
references. It omits tool arguments, model text, tool observations, steer
content and checkpoint notes. Conversation and turn deletion remove events
through the owning manifest. Operational GC expires these events with it.

Important run events include model output, tool request/result/effect admission,
capability expansion, plan version notification, child lifecycle, validation,
completion decision, repair start/exhaustion, reasoning-depth change,
suspension, blocked, completion, failure, and cancellation.

One `turn` observation supplies the lifecycle root in `trace_turns`. The root
has a stable span ID for children but no duplicate row in `trace_spans`.
Admission may open a record without an end time. An accepted reply, failure,
cancellation or supersession closes it. Silent and reaction-only replies close
the record without storing their control tokens or emitting a response span.
A terminal observation can stand alone for a deterministic domain response.
A late opening event cannot reverse terminal state. The chat store owns the
outcome regardless of observer availability.

`ChatTraceReadService` prefers canonical run events when they exist and falls
back to normalized trace rows only for non-unified producers. For unified runs,
canonical events own lifecycle structure and status while normalized model/tool
rows enrich the matching nodes with input/output previews, execution timing, and
provider details. Model outputs reference the exact decision and provider
attempt via an opaque span ID. Each iteration belongs to a run and step.
A model request records its branch and attempt number at dispatch, including
retries. Tool results reference a span scoped to the run, step and call ID. Only a unique, matching observation inside the owning
trace and turn can supply detail. Missing or ambiguous references leave
lifecycle state intact with no guessed previews. Never select an observation
by arrival order or by a provider call ID alone. The reader reapplies
cancelled-draft redaction after enrichment and joins the current canonical
plan by `run_id`. The combined projection supplies these values.

- current plan summary;
- child, validation, repair, and reasoning nodes;
- run status and duration;
- model/tool/validation/repair/child counts;
- first-action and total runtime latency;
- token totals, reasoning escalation count, and repair exhaustion count.

The trace reader folds ordered journal events before grouping them into steps.
A child has one node at its first observation, including when a later wait or
status read reports its outcome. Repeated observations cannot replace the first
terminal receipt. A parent's terminal state does not prove a child's outcome or
cancel an independently owned background task. A missing receipt after write
admission remains uncertain. A rejected completion check closes that check.
A subsequent repair stays open until the next verdict or run outcome. Resuming
a suspended run reopens the journal. Only explicit success contributes to the
completed step count. Partial, uncertain and cancelled outcomes retain their
own statuses.

The container supplies one chat trace reader with a fixed database path.
Each session or turn projection opens one read-only SQLite snapshot, without
creating a missing database. The recorded run ID selects its journal. Events
must agree on the user, session, turn and run. A mixed journal invalidates
the projection. Span and model or tool detail rows match both trace and turn.
The history and tool paths never access the private model-input cache.

A management detail may include a sanitized preview of the last accepted
root-chat model input. Chat assembly contributes filtering counts only. No
preview is recorded until the model call returns. The bounded in-memory store
keys each preview by user, session, turn, run and model span. A unique reference
on the last model output in the journal is required to read the preview.
Unconfirmed, cancelled, interrupted, missing or evicted inputs are omitted.
Previews never blend prior memory items or preparatory text into later inputs.

When no run journal exists, the reader builds a tree from the recorded turn
and its spans. Both projections use host node identities for step counts and
the recorded outcome for the headline. A provider call ID can recur in another
step. Preview text never identifies a span or a committed reply. Missing modes
and unrecognized turn states remain unknown. Only span observations translate
provider `ok` and `error` statuses. The turn snapshot derives its outcome and
lineage from its summary and its timestamps from the root.

The authenticated management route `GET /api/messages/trace` returns the
selected turn's execution snapshot and a separate nullable `task_usage`.
Only matching run admissions can identify a chat root. The API checks the
accepted turn and root within the same owner and session and discards
accounting if either is retired while reading usage. Callers cannot select a
root directly. Missing usage leaves the turn detail available. Branch ordinals
group dispatches without exposing the ledger's internal identifiers. A retry
may cross groups and auxiliary calls may be retried. Neither group decision
counts nor retry counts should be added to the dispatch total. The tool-facing
reader omits both the provider input and the task ledger.

The desktop drawer preserves recorded tree order, including iterations, plan
nodes and dispatches. It never manufactures plan nodes from dispatch rows.
Pending and unknown observations are distinct from active work.

The desktop trace header describes this turn. Its task usage disclosure shows
the observed decision count, provider requests, auxiliary requests, retries,
known tokens and missing measurements for the task. It identifies groups by
branch number, provider, model and request kind, and separates estimated
charges by native currency. An unavailable price or token count is distinct
from a measured zero. No ledger means no task totals.

LLM trace previews describe runtime-normalized content, not raw provider
responses. The native provider bridge builds `response_preview` from parsed
`ProviderResponse.content` (or visible streaming text), collapses whitespace,
and limits the generated and caller-supplied previews to 240 characters.
Streaming accumulates only this bounded preview. Structured requests project
plain text blocks, never serialized native messages or binary content.
A tool-only response contributes names without arguments. Only model spans
use `request_preview` and `response_preview`. The generic trace writer maps
them to its input and output columns. All four decision paths derive usage and
context-window measurements from the returned `ProviderUsage`. Missing usage
leaves the measurement unknown. Both the decision and each dispatch record
the effective reasoning depth resolved by the request dialect. The decision
includes retry waits in elapsed time. Each dispatch records its own latency.
Caller metadata cannot override these values.
A model span has one token breakdown, `input_tokens` and `output_tokens`.
The trace writer and cost projection read the same fields. The cost projection
owns translation into the usage ledger's prompt and completion columns.
Neither the preview nor the run-event projection is an archive of the
original SDK response. For provider-format diagnosis, full-content diagnostic
logging records `LLM_RAW_RESPONSE` / `LLM_RAW_CHUNK` before normalization in
`llm_calls.log`, with credentials redacted and binary payloads omitted.

Persona trials and scoped draft adjustments bind usage-only diagnostics
for their request. They detach any ambient stream sink, omit message and
response previews, suppress raw provider capture even during full-content
diagnostics, and account for usage independently of a real chat turn.

The desktop gateway proxies chat history and trace-detail reads to this
canonical Python projection. It must not maintain a second SQL-to-trace
projection in Rust, because that duplicate would have to reproduce run-event,
plan, and schema evolution semantics.

The journal is an observability source, not a second prompt archive. Manifests
and `CONTEXT_PREPARED` events never copy system prompts, conversation messages,
rendered memory/persona/skill context, tool schemas, or attachment bytes. They
store deterministic digests, encoded sizes, counts, and stable source IDs. The
chat-owned Model Context Log retains reconstructible foreground context; an
explicitly persisted background handoff checkpoint may retain the model-facing
context required for headless continuation. Chat forgetting removes both through
their owning session or origin-turn boundaries.

Chat history and the recent-tool view share the same bounded cache lifetime
and use the pair of user and session identifiers as the key. Neither identifier
is parsed or concatenated. Only chat owns the key. Runtime contexts carry
the original identifiers and the selected history.

Visible transcript truth and model-context truth both live in `chat.db`, but in
separate schemas with separate consumers. Execution plans and intermediate
runtime state are not duplicated as visible chat messages. Runtime notifications
are best-effort wakeups. A trace update carries only its user, session, turn
and refresh flag. A tool refresh follows its diagnostic write. Progress
without a turn identity cannot trigger a chat notification. Reload reconstructs
from durable stores.

The backend text log also emits privacy-safe `agent_run.*` breadcrumbs for
manual diagnostics: run start/resume/terminal, step boundaries, requested and
finished tools, safe-boundary input injection, completion decisions, reasoning
escalation, context-layer materialization, and model-capability or attachment-
grounding outcomes. Context-layer breadcrumbs report only whether world state
was emitted and the character counts of the runtime/working layers. These
records include stable IDs, reason codes, counts, tool names, and policy state,
but never user message bodies, tool arguments, tool results, prompts, or
attachment observations. Ordinary failure logs use error types and counts.
Function-calling diagnostics never serialize the execution or replay envelope.
Provider payload inspection belongs to the separate opt-in raw logger, while
authenticated trace details keep their own session-scoped projection.
Tool and reply notifications read only the asynchronous turn summary.
The final notification reads it after acceptance. It never loads the private
model context, and missing diagnostics cannot prevent delivery.

## Persistence Boundaries

- `chat.db` — sessions, turns, visible messages, attachments, reply/label state,
  accepted-turn delivery ledger, the append-only Model Context Log, immutable
  surface revisions, the Session Accepted Surface pointer, per-run Working
  Surface pointers, model-call epochs/boundaries, named boundary summaries, and
  projection intents;
- `runtime_trace.db` — run manifests/events/plans, normalized execution traces,
  and live notification records;
- `message_queue.db` — durable command admission and delivery attempts;
- `background_tasks.db` — background specifications, attempts, effect ledger,
  completion intents, and budgets;
- memory databases — governed memory facts and lifecycle state, never the
  source of truth for active execution recovery;
- `scheduler.db` — schedules, target state, execution records, and source jobs.

Runtime commands, plugin ingress and source sync wake consumers after committing work.
Each consumer snapshots the notification generation before its durable claim. A producer
can wake it from another loop even when a commit races with an empty result. Idle
consumers recheck SQLite every ten seconds for external writes and recovery. An empty claim also returns the earliest eligible plugin or source retry deadline,
or the next command lease expiry. The consumer waits until that deadline when
it falls before the external-write recheck, including on its first scan after restart.

The retired `orchestration_id` column has been removed from chat, trace, and
background current schemas and the host delivery model. `run_id`, `parent_run_id`, turn identity, and task
identity are the only execution ownership seams.

## Prompt History And Context Capacity

Model capacity metadata travels with the scenario-resolved adapter. Main-loop
calls leave `max_tokens` unset; required fields belong to the provider adapter.
The resolved model and capacity are pinned for one run, including its retries
and final response. Model configuration changes take effect at the next run so
the capacity guard and actual provider request cannot use different models.
Each concurrent run binds its own adapter, bridge, capacity and compactor through
a run-local context; successful completion, errors and cancellation all restore
the caller's binding without serializing other runs.
Context planning reserves up to 65,536 generation tokens, bounded by the model's
output capability and one quarter of its context window (8,192 when output
capability is unknown). This is planning headroom, not an output request or a
claim about the provider's default. Input compaction still measures the complete
provider prompt, including system instructions, tools and images.

A provider output-limit stop (`length`, `max_tokens`, or Responses
`max_output_tokens`) raises a typed failure before any partial tool call is
returned. The main loop retries only that model generation at most twice with
an expanded explicit cap, clamped by model capacity and remaining prompt space
with a 1,024-token estimation margin. Each retry checks cancellation, consumes
another task LLM call and gets a fresh trace request ID. Streaming preview text
is reset before regeneration. Partial tool calls stay in the provider bridge.
A question appears only after the control plane admits the interaction.
Previous tool results stay in the unchanged request history. Truncated attempts retain usage in failed trace spans. Other
provider errors are not treated as output exhaustion, and exhausted recovery
must not be accepted as a completed answer.

Built-in SDK clients disable implicit retries. The generation loop owns bounded
recovery for interrupted streams and transient transport failures (up to two
retries), and rate limits (1/2/4/8-second backoff). All causes share the attempt
index. Retries consume task capacity, carry a fresh request ID and reset the
preview. Backoff checks cancellation. The host never retries an entire tool step
or a local deadline as a network failure. Tool-generation retries reserve additional capacity without spending
the prepaid final-answer call. If no retry capacity remains, the run uses that
reserved call for a no-tools final response instead of executing another tool
decision with no capacity left to explain its result. In the chat tool loop,
a first Chat Completions attempt ending in an explicit `stop` with blank raw
text can retry once before committing a message or dispatching tools. The
bridge checks the original response or every stream chunk. A refusal, filter
signal, tool fragment, nonblank text removed by sanitization or unrecognized
extension prevents this retry. The warning reason is `blank_chat_retry`.
Another blank response remains a generation failure.

On an answer-only request the provider bridge rejects an unexpected native
call, even if accompanied by plausible completion text. Across both answer and
tool requests, an action stop without a structured call or a legacy function
field cannot become a text answer. Provider refusals and output limits keep
their own terminal semantics. A stream resets provisional text on an unexpected
call. The plugin adapter commits a single final result after the stream closes
and rejects an announced action missing from that result. Closing a partial
answer propagates to the underlying provider immediately. Known usage still
belongs to the failed attempt. There is no second decision to request prose or override the caller's output format.
Transport recovery stays within the same decision and shared budget.

Only native structured provider calls or explicitly governed host operations can
enter the dispatcher. A batch needs unique, nonempty IDs, named calls and
complete object arguments before any call is announced as complete. Truncation
and refusal take precedence over executing partial arguments. Printed XML and
JSON calls have no execution authority. The normalized provider response owns
display text separately from native assistant messages and tool arguments.
Chat previews and completed responses use the same incremental projection.
It drops protocol blocks and single-line call envelopes, even in examples,
without collapsing nearby whitespace. Stream chunks cannot expose the start
of a private block before its closing tag arrives. An unclosed block is
discarded at the boundary and does not affect a retry. Suppressed printed memory lookups
produce a non-executable signal with no arguments. Models without
native tool capability receive no functions and cannot satisfy tool-required
requests via examples or a prose fallback. The loop selects the plain response
protocol for an empty catalog, including streaming. A native request requires
a nonempty catalog and a capable transport. Missing capability fails before
provider dispatch. A native action on the plain channel cannot publish a tool
preview or execute, even if the response contains valid prose as well.

The OpenAI provider requests [streamed usage](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create/)
for Chat Completions. Other compatible endpoints can supply usage without
receiving unsupported flags. A missing usage trailer is unknown. For
[stateless Responses](https://developers.openai.com/api/docs/guides/reasoning),
the transport sends `store=false` and replays returned encrypted reasoning,
assistant commentary and function calls in their original order. A model or
endpoint change drops the private continuation. An item ID alone cannot
reference an unstored reasoning item.

Stream completion must be explicit: Chat Completions requires a finish reason,
Anthropic requires its stop reason and message-stop event, and Responses requires
the completed response event. EOF alone is an incomplete-stream failure; no tool
from that generation may execute. Provider refusal text remains a valid visible
response in streaming and non-streaming calls instead of becoming an empty-response
execution error.

Chat prompt assembly combines:

- the active run's ordered Working Surface when it exists, otherwise the
  Session Accepted Surface, loaded from `chat_model_context_*`;
- the Stable Prompt Epoch, changed-only Runtime World State, and current
  run-local Working Context and launch-only snapshot as separate typed inputs;
- the current typed turn and reply target;
- managed attachment references;
- bounded recent tool-state continuity within the active runtime;
- memory retrieval and persona plan;
- explicit inline skill context;
- the current tool schemas only on calls that send tools.

Prompt assembly also records memory capability facts separately from retrieval
results: whether bounded memory retrieval is available, whether it was
retrieved, empty, bypassed, unavailable, or failed, and whether `memory_query`
is exposed. An empty bounded result is never represented as proof that the user
has no relevant history, and a retrieval outage does not fail an otherwise
valid chat turn.

Before each foreground model call, the loop synchronizes the exact provider-
neutral message list into that run's Working Surface and atomically records a
boundary referencing the matching system/tool epoch and immutable revision.
After an assistant tool-call response, each tool result, attachment-grounding
observation, compaction, and repair control, it commits the updated Working
Surface before any later call can depend on it. Raw image bytes are not copied
into SQLite; stable attachment handles remain resolvable by the chat domain.

The Working Surface is never accepted merely because a model produced text.
Visible assistant delivery and model-context promotion share one transaction.
Promotion removes the current run's Working Context and launch-only context,
unaccepted assistant drafts, and superseded Runtime World State snapshots, then
appends the exact visible assistant outcome for a successfully completed turn.
Only the latest host-owned snapshot is retained; memory recall, persona steer,
attachment extraction, parent launch snapshots, and other run-local material
are not.

Once a personal read contributes private evidence, newly produced internal
items depend on that live use context. This includes later tool arguments,
observations and compactions. The chat adapter marks their lifetime in item
metadata, never in user or model text. Both recovery and promotion drop them
and any incomplete protocol groups. Earlier ordinary tools, original user
messages and the separately committed visible answer retain their existing
semantics. The chat context assembler owns a bounded projection keyed by the
user and session pair. It copies short summary and error fields, reusable
identifiers and timing directly from the execution observation. It never
retains the result object, request or arguments, or publishes a separate tool
interaction event. While a live memory use is required, it retains only tool
name, status, turn and duration. Exact call snapshots remain available for governed
audit. A restored execution must repeat any required private lookup.

Agent-run terminal status is preserved across the chat turn, delivery control,
and canonical trace, including exceptions caught by the outer chat executor
before a structured loop outcome is available. Those exceptions return an
explicit failed outcome rather than the default completed result. A visible
failure or blocked message is a presentation
surface, not an accepted assistant answer: failed and blocked turns create no
assistant-memory projection and promote an explicit runtime outcome instead.
Cancellation and delivery recovery use the same canonical terminal-outcome
mapping. Recovery may close an unfinished delivery ledger, but it must not
reinterpret a terminal error surface as assistant history. Each turn owns at
most one accepted outcome item, regardless of whether recovery repeats the
promotion boundary. Pipeline exception finalization follows the same rule: an
already-durable complete assistant surface may still be accepted, but a newly
created retry/error surface closes the turn as `failed` and promotes only a
runtime outcome. Corrupt-delivery quarantine also promotes a failed runtime
outcome rather than replaying either the retry copy or the original user text
as assistant history. The SDK storage contract owns the terminal vocabulary
and model-context mapping. Chat and trace readers share the host-specific
receipt projection in `core/chat_read_models.py`.

Terminal promotion canonicalizes the provider-neutral
transcript at this ownership boundary: an assistant tool-call message survives
only when the immediately following tool results answer every declared call ID
exactly once. Both function calls and native assistant tool-use blocks declare
IDs. The provider boundary translates tools, groups parallel results into one
Messages user turn and maps cache positions after grouping. Native response
blocks retain their order and signatures across replays. Private reasoning
stays out of summaries and cross-provider requests. See the Messages
[tool definitions](https://platform.claude.com/docs/en/agents-and-tools/tool-use/define-tools)
and [result ordering](https://platform.claude.com/docs/en/agents-and-tools/tool-use/handle-tool-calls).
An incomplete assistant/tool group and any orphan tool result are
removed before the runtime outcome is appended. The model boundary enforces the
same invariant defensively before every provider call and records only privacy-
safe repair counts, so an interrupted historical run cannot poison a later
turn. Cancellation persistence owns Accepted Surface promotion and closes the
run's Working Surface; after observing cancellation, the Agent Loop may journal
its terminal state but must not attempt a second Working Surface commit. If any
terminal chat write fails, both visible delivery and the Accepted Surface pointer
roll back, leaving the Working Surface and its call boundaries available for
exact retry. A recovered run loads its Working Surface by `run_id` and replaces
the current user payload in place when richer attachment bytes are available; it
never appends the same user turn after an assistant/tool tail.

Cancellation tokens latch the request before process-local run cleanup, so their
state remains observable after the active-run record and registered control have
been released. The chat Model Context adapter translates only the typed
"run already closed" store condition into a runtime port signal. The unified
loop converts that signal to `cancelled` only when its own latched cancel token
confirms that cancellation won; unrelated revision conflicts remain failures.
This handshake applies to every Working Surface commit boundary, including
pre-call snapshots, attachment grounding, assistant/tool journaling, and fallback
finalization.

Display-history pagination never defines model context. Under pressure, the
runtime compactor creates a new immutable Working Surface revision while the
prior revision and its model-call boundary remain readable until governed
deletion. Compaction keeps complete protocol groups and tool-call identifiers.
The compaction prompt renderer includes visible text, tool calls and results.
The system prompt owns preservation rules. The first user payload contains only
a delimited transcript. Each later chunk has its own boundary and the prior
partial summary. A formatting request cannot appear as a user task in the
transcript.
Native reasoning, signatures and opaque extension data stay out of summary
requests. Inline images become markers, including inside native tool results.
The producer marks runtime observations, repair and progress controls, and
summaries by semantic kind. Provider role and rendered labels do not establish
authorship. The kind survives working-surface replay and private checkpoints.
Provider adapters strip the internal marker. Quoted labels in user, assistant
or tool content never change the kind. Private control messages are not promoted
to accepted dialogue. Compaction counts only actual user inputs when locating
the active task and keeps its user corrections, controls and attachment
observations together. Earlier summaries and observations retain their source
when summarized again. They cannot enter parent dialogue, recall hints or
attention exchanges as original user statements.

The runtime compactor owns retention and summary budgets. It reserves space for
the system prompt, tool schemas or answer-only instructions, active state and
the boundary. Both the summary and truncation paths then retain a suffix of
complete groups within the model's recent-history token budget. The newest
group remains intact. There is no separate message or round limit. A previous
summary alone does not trigger another summary call. If there is no history to
discard, the host emits no truncation marker. The full input still has to fit
the model's hard capacity before dispatch.

The compactor excludes runtime-owned context envelopes from summary input, retains only the
latest Runtime World State, current Working Context, and active launch-only
context as raw typed messages, and places them after the new compaction boundary.
Before each ordinary model boundary, a changed Runtime World State replaces all
older snapshots in the active Working Surface; an unchanged snapshot is reused
without another message. The model therefore never receives contradictory host
dates, workspaces, or environment facts in one call.
Consequently, superseded host state is dropped, launch context remains removable
after reindexing, and run-local recall cannot leak into a durable compaction
summary that would survive Accepted Surface promotion.
The active model's input/output limits determine the capacity decision, and
provider-facing prompt measurement occurs before every model call.

`chat_context_summaries` is an explicitly named boundary-summary cache, currently
used for persona-switch continuity. Persona boundary detection and retained-tail
rendering consume canonical Model Context events and their persona provenance;
they never rebuild from visible chat rows. The active tail retains its tool
calls, results and runtime controls. A switch can summarize only original user
task messages from the older segment. Neither assistant replies, tool output,
working context nor earlier compactions enter that handoff. Cache reuse checks
the exact ordered source messages. An unsigned assistant, different persona or
missing identity cannot confer earlier authorship. With no user evidence or on
failure a boundary notice replaces the older segment. A message containing the
notice text cannot bypass the host check. The handoff has no authority over
permissions, personal agreements or relationship history. The summary cache is not the normal prompt-history owner and has no
implicit `token_budget` mode. L0 is a disposable semantic-attention projection;
it may contribute to the current run's Working Context but never stores either
model conversation frontier.

Ephemeral onboarding persona preview uses the same three rendered artifacts and
projects Runtime World State and Working Context as typed messages before the
preview user's current message. It does not rebuild dynamic persona steer into
the system prompt or introduce a preview-only prompt path.

There is deliberately no import from historical transcript rows into the Model
Context Log. A pre-cutover session therefore starts with an empty Context Surface
and Accepted Surface on its first new turn. This project is pre-release and does
not carry a legacy
fallback that would create two competing prompt histories.

## Background And Scheduled Execution

The background manager owns the enabled policy for the lifetime of the
service. Disabled startup settles queued attempts as cancelled in the same
transaction as recovery of lost attempts. It reconciles and pauses batch
manifests without starting a dispatcher. History and cleanup remain available.
Admission, grouped launches and retry all require an accepting manager.

One structured `RunTrigger` records the requester, priority, correlation
and ingress for each background spec. A chat handoff retains the admitted
trigger. Forked skills use `user_command`. Child runs record the parent run
and its interactive origin explicitly. Budget identities only attribute and
limit consumption. The task view exposes the trigger type and derived model
priority. Live guards continue to own schedule and batch authorization.
Migration validates the task and its frozen completion together. If the
origin cannot be established, the task remains in history with an unverified
origin. It cannot dispatch, retry or publish completion content. Interrupted
work in this state needs a new user instruction. Historical counters survive.
Continuation inputs must retain each owner message and the original revision,
along with the scope of each blocked attempt. Migration never infers them
from model messages or line breaks. A stale completion snapshot alone
cannot invalidate a verified task or release the previous response.

A protected run cannot be retried with only a persisted grant marker.
Restart cancels queued attempts whose in-process grant has expired before
notifying any attempt listeners. Batch and scheduled runs require a matching
trigger, origin, preset and live authority at admission and dispatch. An
absent authority blocks the attempt and never enables manual task retry.
A blocked completion preserves its category, any user-facing explanation
and the number of iterations. The manager rejects direct retries for
uncertain effects, effects without a trusted receipt and commands still
running, including when finalization had no repair budget. Exception
messages are not forwarded as task errors.

The REST task list, item, cancel and retry responses and the terminal SSE
notification use the same closed task view. Only the store and completion
outbox serialize the recovery specification. The view exposes the manager's
retry decision, visible task metadata, status and counts. It excludes
checkpoints, host and skill prompts, raw tool failures, attachments, trigger
payloads, authority references, paths and event payloads. It never uses
assembled child, batch or skill instructions as a task goal. The task-query
tool also withholds protected results that would reintroduce private material
in a later model request. A new retry still requires a fresh admission check.
A forked skill publishes one pending chat record with the durable task ID
between admission and queue dispatch. A blocked admission cannot produce a
placeholder. Publication failure cancels the admitted task before execution.
Shutdown drains in-flight publication before disposing of the manager.
A protected completion never authorizes another model call for notification
wording. Failures, cancellations and partial outcomes use local language
templates. Raw errors and cancellation reasons stay outside notification
text. The inbox records a single item per successful, partial or failed
attempt. Chat and task details share the same status labels. Partial work
retains its warning and cannot appear as a successful completion.
Terminal notices close task attention without creating a chat turn.

Background tasks, scheduled agent tasks, fork-context skills, and child runs all
call the unified loop with explicit presets and durable budgets. A fork-context
skill is a background root task so the foreground chat remains available; it is
not represented as a child owned by an unrelated active foreground run. Child
lineage is reserved for work launched by a parent through the `agent` tool.
Child environment prompts follow the same clock rule: they carry local date and
timezone, while exact wall-clock time comes from the resident `current_time`
tool.
A detached chat has a deterministic local task identity per root. At the
start of execution the host checks current authorization and the snapshot
origin, then consumes a single-use claim in the chat budget transaction.
Only one device can run that checkpoint. Waiting for an answer retains this
attempt. A cancelled or failed checkpoint cannot be retried from the task
list, including when a commit or dispatch acknowledgement was lost. The
terminal receipt remains available for human review. Ordinary child branches
share their parent's counters without consuming this handoff claim.

The executor derives model priority on admission from the persisted source,
preset and trigger. User-initiated background work runs at medium priority.
Scheduled, batch and non-interactive origins run at low priority. The provider
bridge honors this ceiling across nested and streaming calls. The scheduler
and executor bind the shared priority context in `core/model_priority.py`.
Only the provider layer acquires model capacity. Budget snapshots
include the effective priority and, for a timed attempt, the source and
remaining milliseconds of the current monotonic deadline.
Each attempt takes an explicit positive `timeout_seconds` from its target, or
inherits `agent.background_tasks.default_task_timeout_seconds` (1,800 seconds
by default). The executor starts one monotonic deadline at the durable running
transition. Queueing consumes no attempt time. Dispatch, model and tool waits,
questions and backoff share that deadline. Expiry cancels the running body and
persists failure with `timeout` after cleanup. A concurrent durable cancellation
takes priority. Late returns cannot become successful delivery.

User questions accept waits of 1–3,600 seconds, bounded by the remaining
operation time. The control service supervises opening, publishing and waiting.
Stopping during any of these stages removes both waiters and closes only the
matching pending question.

A background attempt parks only after its exact question and durable wait
transition have been recorded. This releases its execution slot. Returning
from the broker must acquire a slot again, validate live access, then move
the same attempt from waiting to running. An answer that arrived in time
does not expire while queuing for readmission. The original attempt deadline
still includes this wait. Cancellation, a changed question or attempt, and
lost authority prevent further work. Terminal listeners run outside the slot.

Background completion is stored before delivery fan-out so startup can resume
pending completion intents without rerunning the model task.
On worker restart, interrupted `running`, `cancelling`, and
`suspended_waiting_user` attempts become failed with `backend_restart` and a
durable completion intent. Their coroutine and pending question cannot survive
the process; users may explicitly retry instead of leaving an unresumable wait.
Startup restores every pending task ID in FIFO order without a row-count cap.
The in-memory queue holds IDs only; dispatch rereads durable state and still
respects the configured concurrency limit.

The model-facing schedule tool derives owner, session and resolved workspace
from the host. The same scope restricts discovery, execution history, updates,
manual runs and removal. Other conversations, system jobs and desktop-created
definitions remain outside this tool. Creation uses a durable identifier
receipt. Mutations compare revisions and handler admission checks the active
revision inside the transaction. A manual run cannot override a user agent
payload. A one-time ISO datetime must specify its offset.
The scheduler validates unattended tool selections on the task target when
created, updated and loaded for execution. The schedule capability receives
one operation for the authenticated conversation. A lookup opt-out restricts
returned definitions and activity to identifiers, timing and status, including
responses to updates and manual runs.

Only immutable scheduler metadata carries chat ownership. The task page can
create local desktop plans without a conversation. The public API cannot
supply a conversation or replace its workspace. Scheduled runs cannot inherit
private recall or attachment access from a past turn. They use the unattended
read set, rechecking the bound directory at dispatch. Recreate plans disabled
by scheduler v7 from the intended conversation.

Scheduler availability for user agent tasks includes live background
admission. While unavailable, existing timing and definitions survive in a
paused job, new enabled definitions are refused, and manual execution cannot
report success. System reminders have their own readiness.

Scheduler targets own timing and enqueueing. The background runtime owns model
and tool execution. Successful user-facing results are projected back to the
originating chat as ordinary assistant outcomes while background rows remain
available for audit.

The authenticated task details show the last observed shared model charge
and limit, validated effect counts and a public stop category. The charge is
a logical allowance snapshot after branch refunds. It may include sibling
reservations and is distinct from billed usage. Cancellation retains these
counts without retaining the late answer. Raw stop text, request identifiers
and tool payloads do not cross this projection. Uncertain effects take
precedence over quota and timeout messages.

The background executor attaches the work origin to model calls. The
provider bridge uses the same attributed request kind for the optional
daily token check and the usage event. A daily block is distinct from
task exhaustion and unavailable usage is distinct from zero. Neither
condition issues provider I/O. Batch settlement pauses the job and returns
unreported items to pending without consuming their retry allowance.

The scheduler restores deadlines before it starts dispatch. Automatic
handlers run with low model priority and manual handlers with medium priority.
This includes model work inside maintenance and explicit watch handlers.
Missed ticks coalesce to one. A recurring user agent request is stale after
its execution timeout (the configured background default when omitted), or
one interval if sooner. This prevents a late periodic check from starting
fresh work on wake. One-off requests, reminders and incremental maintenance
retain their catch-up semantics.

Recurring runs retain the schedule revision and cadence. Admission and
dispatch compare the stored request against the enabled instruction read
from the scheduler. Removing, editing or pausing it revokes queued work.
One-off schedules are consumed after enqueue and keep their admitted scope.
Neither type can be restarted from the generic background retry action.

For a scheduled agent run the background store also coalesces ticks while
a previous task for that owner, session and schedule is pending, running,
waiting for input or cancelling. The check and admission share the same
write transaction. The scheduler reports the existing task ID and a
coalesced flag. A terminal attempt releases the slot. Independent schedules
and ordinary chat turns cannot block one another through this rule.

Batch work has one explicit per-item prompt. The optional tools list selects
approved reads, with an empty list allowing only item reporting. The driver
does not invoke skills. Each launch uses the background deadline and the
durable task identity for ownership.

Batch runs persist the job ID in the trigger's single correlation entry. The
host allocates a background task ID before claiming items and uses that same ID
as the lease owner. The manager rehydrates its pending queue, reconciles claims,
then starts its dispatcher. A pending owner keeps its slot until its durable task is settled. Missing owners can be reclaimed. A terminal owner can
settle only its own lease once. Inspection is read-only.

The manifest freezes its model-call allowance on first admission. Each
original batch of pending items contributes one unattended run allowance,
including a final incomplete batch. Retries share that total. Claiming items
reserves at most one run's share, and each model decision updates the lease
and job counters in one transaction. The terminal callback releases only
unspent capacity. A restarted or orphaned task cannot reset the job count.
Untouched items take priority over retries. When there is no remaining
capacity or active lease, pending items enter review with reason
`job_budget_exhausted`. Status returns used and maximum model calls. The v4
migration pauses running jobs with unmetered attempts for explicit resume
and moves unconfirmed in-flight items to review.

The driver validates owner, session, origin turn and current lease before
dispatch. Only the matching host task can submit item outcomes. A stale or mixed
write is rejected atomically. Reported items keep the slot until the owner exits.
The job is finalized only after all owners have released their claims. Explicit
cancellation records unconfirmed items for review and prevents direct background
retry. Interrupted cancellation stays cancelled after restart. Failed attempts
still use the item retry budget. Handler prompts never determine ownership.

Creating, reviewing or resuming a batch requires an accepting manager before
any command is persisted. A dispatch failure returns the durable job ID and
fences runnable work for inspection. An interrupted enqueue releases only
claims without a durable task. Status remains available while disabled.

Creation, review, resume and status report `requested_concurrency` (the durable
request) and `effective_concurrency` (the current per-job lease cap, or null
while background admission is unavailable). These count independent runs,
each of which may hold several items. The driver and the report share the
same calculation. A job leaves one slot in the shared pool when possible and
can still run in a one-slot pool. A two-slot pool therefore allows one run
per job. Status also reports actual lease owners as `active_runs`. A lower cap
does not revoke existing leases or guarantee immediate free capacity.

Only the originating foreground conversation can inspect review payloads or
change job state. The host registers `batch_control` for paged status, whole-job
pause and explicit resume. A pause fences claims before cancelling current
owners. Resume waits for them to drain and leaves unconfirmed items for review.
`batch_review` applies approve, override or skip to the exact version shown by
status. The transaction both records the decision and marks the job runnable,
unless explicitly paused. The driver immediately replenishes or closes the job
and recovers a missed wake from durable status on startup. The next handler
receives the reviewed decision in the item payload.
Item reports use one nested schema for model export and admission. They carry
a native result object. Strings, control states and caller-provided lease
owners invalidate the whole report before storage.
Finalization checks that all owners have settled and retryable work is
exhausted in the same transaction that decides the manifest status.
Conflicting result keys identify items for versioned review with their
reported results retained. Unresolved reviews stay in reconciliation.
Exhausted failures yield a partial or failed job according to whether
other items succeeded. A batch notification takes its version, owner and
counts from one settled manifest snapshot. Reports awaiting review are
partial. The local renderer shows the counts without invoking a model.

`BatchDriver` and its event-driven runner are the only batch execution path.
Each lease starts a bounded background run; the terminal listener replenishes
pending work or reconciles the manifest. Retry bounds come from item attempts,
without a second inline driver or a separate reconciliation-round limit.

## Delivery, Recovery, And Privacy Boundaries

Chat acceptance is a single chat-domain transaction covering the session/turn,
first user message, attachment ownership, and initial delivery record. Runtime
queue admission is durable at-least-once; execution side effects are not
globally atomic with that queue.

The accepted final chat surface is idempotent by stable turn and delivery
attempt. A stale attempt cannot close or overwrite a newer run. Assistant memory
projection begins only after the visible outcome is durable.

Explicit deletion and full clear establish barriers before active work,
recovery workers, plugin ingress, projections, and memory writes may continue.
L0 does not persist active runs or pending run input. Accepting a visible assistant
outcome also records an eligible chat-owned post-turn intent in the same
transaction. A runtime reply must carry its original delivery attempt and
command ID. Both success and failure carry a typed input owner through
the storage boundary, including the expected user and session. Only the
managed user command in the failed batch can write a retry surface.
Passive events cannot borrow a root from the current session, fact history
or the delivery ledger. Before presentation it checks the selected fact, session, owner and
admission. The chat coordinator owns both the synchronous live-run check
and the single transfer of unconsumed inputs. Reply planning and acceptance
must refer to the same live root command. Only the durable release of those
inputs is asynchronous. The chat transaction checks the attempt again.
A bootstrap opening has a dedicated insert operation. It requires an active
empty session owned by the caller and a fresh turn identity. The completed
turn, opening message, history version and assistant memory projection commit
together. Only that receipt can trigger an opening notification. An opening
creates no user interaction or post-turn understanding work. A visible final
message or a complete rhythm precludes any further acceptance for the turn.
Both success and failure finalizers may replace an incomplete set only when
all of its rows can be retired in that transaction and none has an outbound
delivery. A non-message presentation cannot discard incomplete rows.
Notification uses the exact committed records. Missing storage stops
delivery. A failed segmented commit may select
a single reply only while the same turn is open. A lost acknowledgement must
never hide committed segments or publish them again.

Live acceptance wakes the bounded recovery worker without passing a second
transcript or manufacturing a turn-level outcome key. The same worker leases
complete batches at startup, on notification and after interruption.
`PostTurnUnderstandingService` owns admission, recovery and per-session ordering.
`PostTurnBatchProcessor` renews each lease and settles personality, memory and L0
effects. `PostTurnAttention` binds those L0 effects to source turns and orders
terminal task updates against newer attempts.
Batch membership, model analysis and destination acknowledgements are durable;
replay uses the original persona and per-destination outcome receipts so a crash
after an effect commits does not apply that effect twice. Five unsuccessful
attempts leave a visible failed batch for explicit recovery. Source deletion,
visibility changes and memory-clear barriers revoke retained work before it can
reapply forgotten content. Durable clear markers fence readiness, claiming, lease
renewal, completion and explicit retry before physical source deletion finishes.
This handoff does not reconstruct Model Context from
visible transcript rows.

External reply destinations and content are frozen before final acceptance and
committed with the visible assistant messages. `delivery/worker.py` drains these
per-target intents through the current channel registry, independently of native
SSE publication. Runtime restart resumes pending work without reading changed
preferences. Before attempting or settling an intent, storage matches its lease
to the frozen message, session, user and endpoint. Successful settlement also
requires a receipt for this channel, session and delivery ID. Each segment waits
for confirmed delivery of earlier segments at the same endpoint. A failed,
uncertain, expired or cancelled predecessor retires that endpoint's unsent
tail at claim time. Other endpoints remain eligible. Each call has a bounded
timeout and a stable delivery ID. Only adapters with provider-backed idempotency may retry an attempted
send. Other interrupted or unconfirmed sends remain `uncertain`; this is not an
exactly-once guarantee. Channel shutdown, clear and retraction share the external
operation boundary. Successful receipts remain available for retraction after
message hiding; their message content is scrubbed.

## Layer Ownership

- `agent/execution/` owns the unified run request, loop, journal, capability
  policy, reasoning state, effect evidence, completion gate, context-port
  contract, and checkpoints;
- `agent/workers/` owns bounded child-run mechanics and presets;
- `agent/task_agents/` owns generic task-agent hooks and handler contracts;
- `chat/task_agent/` owns the chat adapter for the Model Context Log, typed
  context-layer assembly, session/run admission, safe-boundary input, presentation,
  post-processing, and transcript outcome policy;
- `commands/` and `skills/` own typed slash resolution and expansion;
- `control/` owns permissions, asks, plan state, run control, and user-content
  clear coordination;
- `runtime_trace/` owns durable execution observability and read projections;
- `bootstrap/` only composes these owners.

The agent layer must not import chat presentation or persistence implementations.
Chat supplies narrow protocols and constructs `AgentRunRequest`; the loop returns
a domain-neutral execution result.

## Cost And Latency Consequences

| Scenario | Current model calls | Runtime consequence |
| --- | --- | --- |
| Simple chat | one main call | no serial router latency |
| Ordinary tool task | main loop calls only | stable initial capability resolution is local; discovery expands only on model request |
| Inline skill | skill expansion plus main loop | no additional intent call |
| Child decomposition | parent calls plus child calls | fan-out occurs only when the parent requests it |
| Validation repair | additional main repair calls | paid only after observed evidence requires repair |
| Model reasoning request | no routing call | may raise effort on a later step only if policy approves |
| Active-run replacement | no classifier call | old run cancels before the durable replacement becomes root |
| `fast` / `deep` | same call count | changes reasoning effort/budget, not route shape |
| Model-context durability | no additional model calls | one atomic local transaction before each model boundary; changed surfaces allocate an immutable revision and reuse unchanged events |
| Accepted-surface promotion | no additional model calls | joins the terminal chat transaction; failures roll back both surfaces rather than leaking draft state |
| Persona switch | bounded summary generation only for original user messages across a boundary without an exact cache hit | operates on canonical model context and preserves the retained protocol tail |

The architecture removes one serial auxiliary LLM call from every ordinary
turn. It may spend extra calls when capability recovery, child work, or repair
is actually needed. Those costs are evidence-driven and visible in runtime
metrics.

## Files To Read First

- `backend/src/magi/chat/task_agent/turn_admission_service.py`
- `backend/src/magi/chat/task_agent/coordinator.py`
- `backend/src/magi/chat/model_context.py`
- `backend/src/magi/chat/task_agent/model_context_port.py`
- `chat-storage/src/magi_chat_storage/model_context.py`
- `backend/src/magi/chat/task_agent/persona_boundary.py`
- `backend/src/magi/agent/execution/function_calling/run_input.py`
- `backend/src/magi/agent/execution/function_calling/loop_runner.py`
- `backend/src/magi/agent/execution/function_calling/responses.py` (terminal step projection and local exhaustion receipts)
- `backend/src/magi/agent/execution/function_calling/model_capability_flow.py`
- `backend/src/magi/agent/execution/function_calling/run_journal.py`
- `backend/src/magi/agent/execution/function_calling/step_tool_batch.py`
- `backend/src/magi/agent/execution/function_calling/tool_batch_journal.py`
- `backend/src/magi/agent/execution/capability_resolver.py`
- `backend/src/magi/agent/execution/completion_gate.py`
- `backend/src/magi/agent/execution/reasoning.py`
- `backend/src/magi/control/tools/reasoning_depth_tool.py`
- `backend/src/magi/agent/execution/journal.py`
- `backend/src/magi/agent/workers/worker_manager.py`
- `backend/src/magi/chat/task_agent/run_input_queue.py`
- `backend/src/magi/runtime_trace/chat_trace/run_event_projection.py`
- `backend/src/magi/runtime_trace/run_events.py`

## Contributor Rules

- Do not add a semantic pre-router for ordinary turns.
- Add a deterministic branch only for protocol, ownership, safety, permission,
  effect, budget, or persistence invariants.
- Do not create a second direct/chat/code/explore loop.
- Add capabilities through registry metadata and runtime resolution, not phrase
  dictionaries in the chat driver.
- Keep current plans in `run_plans` and intermediate lifecycle in the run
  journal/read projection, not the chat transcript.
- A child execution feature must use `ChildRunCoordinator` and the unified loop.
- Every new effectful tool must declare effect/replay metadata and have a
  validation story.
- Tests should prove the current contracts. Delete tests whose only purpose is
  to preserve retired routes, fields, or compatibility behavior.

### Desktop service ownership

Desktop log installation owns protection of both the client data directory and
the log directory before opening a log file. Protection failure aborts setup
without opening the logger or changing files outside those owned roots. On Unix,
new log files are created with owner-only read/write permissions (0600).

The desktop no longer constructs Axum, connects Python IPC or polls the center's
SQLite notification table. The desktop `main.rs` composes the native window,
plugins and command registration; `connections/runtime.rs` owns active connection
state, readiness probes, profile switches and session renewal. Its Tauri commands
are `connect_active_profile`, `poll_connection_startup`, `disconnect_service` and
`read_connection_startup_diagnostics`. A remote disconnect releases client state
without stopping the remote service. A gateway `client_auth_required` response
invalidates only the rejected short-lived session, even before its recorded
expiry. Renewal is shared across concurrent requests, validates server identity,
and cannot cross connection generations. Failed renewal is throttled for five
seconds. Axios and streaming fetch retry authenticated GET/HEAD once after
renewal; writes and uncertain network failures are never automatically replayed.
Provider authentication errors do not trigger gateway session renewal.
Downloads use generation-bound snapshots
instead of accessing the connection mutex directly.

`service_host.rs` launches the same `magi-server`
artifact used by console deployment and closes a private stdin pipe on stop.
A native monitor checks the owned service child every second, including while
the window is hidden. Crashes retry after 2/4/8 seconds, then a 60-second
cooldown; 60 healthy seconds restores the budget. Recovery uses the original
launch configuration, verifies the stable center identity and emits a
credential-free event carrying the previous/new service PIDs. The WebView
rebuilds its connection only when the event matches its current local profile
and previous PID. Native download generations are invalidated as well.
Disconnect/profile-switch/quit invalidates an in-flight recovery; a late service
is stopped instead of installed into a new connection. The new service waits
within a bounded deadline for an orphaned predecessor worker's lease to release.
Remote connection activation starts no worker. Native lifecycle operations are
serialized with profile switches and session renewal; process-name scans and
installer-wide worker termination have been removed. The connection response
reports only `localServicePid` for an owned local service; the desktop does not
own or report a Python worker PID. Remote readiness is shown as connecting, not
as launching a local backend. Desktop tests run independently in CI so Cargo
feature unification with the server cannot hide missing desktop dependencies.

### Desktop audio ownership

`frontend/src/lib/audio/recorder.ts` owns the microphone stream, AudioWorklet and
AudioContext. It acquires only after an explicit start, mixes input channels,
captures at the actual device rate, and normalizes to mono PCM16 WAV at 16 kHz.
Both the worklet and controller enforce 60 seconds; raw capture is bounded to
96,000 samples/second for that duration. Cancellation closes tracks immediately,
including permission grants arriving after cancellation. Stop waits for the
worklet's final partial block with a bounded flush timeout, then releases the
device before normalization. Normalization uses an eight-pole 6.4 kHz low-pass
at the source rate before downsampling; browser resampling alone is not assumed
to suppress aliasing. Web Audio low-pass Q uses decibels, as documented in
[BiquadFilterNode.Q](https://developer.mozilla.org/en-US/docs/Web/API/BiquadFilterNode/Q).

`player.ts` accepts complete PCM16 WAV segments, each at most 2 MiB and 60
seconds, with one or two channels at 8–96 kHz. The SDK independently checks the
same file contract. The player admits at most two queued/decoding segments in
addition to the active segment. It preserves sequence even when decoding
finishes out of order, rejects repeat sequence numbers, and completes only
after `finish(session)` and the last source's end event. Pause suspends the
context; stop silences its source, clears the queue and invalidates late decode,
resume and finish operations. The `begin()` session token must accompany enqueue
and finish so an old producer cannot close a new playback session.

`useAudioIO(scopeKey)` releases both controllers on unmount or scope change.
Feature callers own their connection/conversation/epoch key and network request
cancellation. Focus is local to one WebView: recording preempts playback, and
playback cannot preempt recording. This provides no cross-window or remote
device exclusivity. Current desktop playback is initiated by the current client;
server-controlled desktop output must establish its own authenticated ownership
before being exposed as a Channel. ASR/TTS engines, model installation, job
persistence and audio HTTP routes are not part of this I/O layer.

`tts-controller.ts` composes the authenticated TTS API with this player. It calls
`begin()` inside an explicit user action before hashing message revisions or
awaiting the network. Each operation captures the runtime generation and owns
an AbortController and request UUID. The controller accepts at most two segments
including the active one, so only one additional WAV can be prefetched. Pause
prevents further admission; stop clears local playback before cancelling by
request UUID, including a create response that has not arrived. A lost create
response can only be reconciled by reading that receipt, never by resubmission.
The service rechecks receipt ownership after asynchronous message validation;
full content clear retires even requests that were already waiting on that read,
so they cannot publish a receipt or audio back into the cleared generation.
The service's completed state means generation finished; desktop completion
requires the final source's end event. The player publishes completed/failed
atomically without an intermediate stopped notification.

`useTTS` owns conversation, connection, content-clear and unmount cancellation.
`TTSChatProvider` admits automatic playback only from this client's newly
submitted turns, separately from pending turns recovered from history. It
uses an explicit new-submission callback from ordinary and inline-skill sends;
pending/recovered notifications cannot grant eligibility, and allowing chat
interjections does not disable this callback. It
deduplicates committed visible message IDs for the enable/session cycle; a
revision change stops old audio without automatically speaking the correction.
Realtime disconnection invalidates automatic eligibility before reconnection
can deliver replayed messages. These playback decisions are local preferences,
not server-side desktop Channels or authorization grants.

macOS bundles declare `NSMicrophoneUsageDescription` and the hardened-runtime
audio-input entitlement. Those declarations and browser probes do not prove
packaged WKWebView/Windows WebView2 permission behavior. Release acceptance must
exercise allow/deny, missing/disconnected device and resource release on both
platforms. The optional `frontend/scripts/probe-audio.mjs` runs an isolated
Chromium with a fake microphone and muted output, checks 44.1/48/96 kHz tone
normalization and actual AudioWorklet/playback lifecycles. Run it with an installed
Playwright package and Chromium, optionally passing the package path and browser
channel; it does not use a personal browser profile or a real microphone.

### Speech recognition ownership

`backend/src/magi/speech/asr/` owns file transcription, independently of chat
execution and audio-output channels. The authenticated Python routes under
`/api/speech/asr` receive a complete, bounded 16 kHz mono PCM16 WAV directly.
The Rust gateway forwards it over IPC; no chat attachment or persistent speech
asset is created. The SDK revalidates the container and sample limits.

An ASR worker admits at most four pending/running jobs and retains at most 64
receipts. A single compute permit serializes recognition; the local recognizer
uses two CPU threads and unloads after 120 idle seconds. TTS separately admits
one native call with two threads, bounding concurrent speech inference to four
configured CPU threads; WebView audio focus stops playback when recording starts. Cancellation retires
results immediately, but a native call retains its permit/model lease until it
actually returns. Provider requests have no automatic retry or redirect. Their
model, endpoint, language and credentials are frozen at admission. The recording
client echoes the configuration revision it displayed before capture; changed
settings reject admission rather than sending that recording to another provider. Responses
are bounded before parsing. Transcription text and audio are never logged. Remote recognition and model
downloads use the configured application proxy and ignore ambient proxy variables.

Receipts are scoped to the gateway-authenticated device, service data epoch and
an ASR runtime nonce. The same timestamped request ID and WAV reconcile to the
same job; different audio conflicts. A cancellation tombstone also wins if it
arrives before the upload. New requests expire after 120 seconds. Terminal
results remain for 120 seconds (receipts also cover the admission window), then
the periodic sweep removes them; active jobs are never evicted to free capacity.
Worker restart invalidates the nonce instead of replaying uncertain remote work.
Full content clear cancels jobs, waits for native leases, erases receipts and
rotates the nonce. Worker shutdown also cancels downloads and unloads the model.

Managed Paraformer files use a fixed Hugging Face revision and per-file SHA-256
checks before atomic publication under `cache/models/asr/`. Downloads are
explicit, cancellable and time bounded. The bounded catalog contains int8 and
float32 variants of one model family; each has its own installation directory,
download task and mutation lock. Listing or mutating one installation does not
replace another installation's state. The single cached recognizer is keyed by
model ID and is unloaded before loading a different variant. Queued jobs retain
the model selected at admission, even after settings change. Selected or leased
models cannot be deleted, including cancelled native calls that have not returned.
Deleting an unrelated installation must not unload a recognizer during another
local call. Runtime libraries (`sherpa-onnx==1.13.8`, including its core package)
ship with desktop releases through the shared `speech` dependency extra;
headless installations may omit local inference. Weights are downloaded separately. Model catalog status
is experimental: source-level macOS inference is verified, while packaged
macOS/Windows microphone and quality acceptance remains a release gate.

### Maintenance admission ownership

The service owns maintenance admission independently of the HTTP request. Once
dispatched, an admission task finishes publishing its durable marker even if the
requesting client disconnects. Closing the database gate and recording the
operation must not be left halfway through by request cancellation. The same
operation ID remains retryable and its completed receipt prevents repeated work.

System alert arbitration lives at the Rust transport boundary. The authenticated
`/api/server/notification-policy` and `/api/server/notification-claims` routes
share the center authentication database (schema 3), while Python continues to
own durable message and notification content. Claims bind the current server/data
generation and authenticated client ID. Single-device mode serializes claims
across all devices; all-device mode deduplicates per device. A claim is committed
before a best-effort native popup and does not acknowledge or mark the underlying
message read. The bounded claim table is coordination metadata, not an offline
push queue. See the product guide for retention and failure semantics.

## Typed input origin

Every newly admitted chat input captures an SDK `IngressContext`: an immutable
`EndpointRef` origin/reply address, the admitted turn identity, and the external
channel clear generation when applicable. External dispatch resolves its address
from the host-owned session binding and validates connection and user ownership;
plugin metadata cannot replace that address. Native input receives the authenticated
client ID forwarded by the gateway, never a device identity from the request body.
The gateway already strips caller-supplied identity headers before forwarding.

Chat persists this context with its command envelope. `UserMessagePayload` and
`RunTrigger` preserve it through fact conversion, run serialization and background
handoff. A source channel name alone is not an output destination. Device identity,
connection identity, external thread and Magi session remain distinct. Non-chat
triggers may have no reply address. These contracts do not merge sessions or
expand device permissions.
### Explicit output destinations

`delivery.routing.DeliveryPlan` freezes concrete `EndpointRef` addresses before
provider invocation. Conversation synchronization uses the session's native SSE
endpoint; external replies use the recorded ingress `reply_to`. Additional
destinations use `user.preferences.delivery_targets`, containing explicit
connection, contribution, recipient and optional thread/device identities. A
scheme-only `delivery_channels` preference cannot identify a recipient and is
rejected until reconfigured. Channel implementations must not infer recipients
from an empty target or broadcast to all connected accounts.

Ask and permission prompts use the originating session binding, including its
thread. Permission prompts remain transient authorization requests; they are not
general notification broadcasts or recoverable permission grants.

Control questions persist before publication. Each broker waiter carries its
control-owned answer commit operation, so HTTP and channel replies share the same
first-answer decision before execution resumes. The question repository rejects
expired, replaced and already answered requests. After a process restart, pending
questions close because their coroutine continuation is gone; this does not restore
permission prompts. Chat deletion invokes the control owner's cleanup through the
runtime forgetting boundary rather than depending on an HTTP-only side effect.

Question notification routing is fixed at `ControlSessionStore.open_ask`: the
channels-owned planner resolves the conversation binding once, and the control
repository commits the target and content with the question. The channel recovery
worker uses the same delivery attempt engine as final assistant messages. It never
reconstructs a send from an event payload or current binding. Closed questions and
expired deadlines fence later attempts; process-local duplicate caches are not
part of delivery correctness.

`runtime_structured_storage` owns channel/outreach, L1 event and chat repository
selection plus logical transfer ports. `runtime_chat_storage_exports` publishes
the selected chat writer and reader before `runtime_chat_store` assembles the
conversation log, workspace claims and delivery services. These early exports are
process-critical. `runtime_memory` receives the preselected event repository.
The early storage plugin runtime outlives these consumers and owns selected workers.
Shutdown unpublishes repositories, closes provider sessions, then stops workers.
Normal plugin activation adopts the same storage instances; it never duplicates them.

Native chat requests may supply explicit `delivery_targets`. Only omission reads
the configured additional destinations. An explicit list replaces the defaults
even when those defaults are invalid. An empty list selects no additional targets.
The authenticated API validates selected endpoints against the catalog before
admission and ignores attempts to inject this field through generic metadata.
Ingress persists the selection in the accepted request fingerprint and command.
Typed user-message payloads carry it into the root run trigger, so recovery and
outbox creation retain it. Origin replies and shared transcript synchronization
remain present. A follow-up steering an already running task keeps that root
run's original route; it does not redirect an in-flight output. Frontend retry
storage retains the exact selection, including an explicit empty list.

Before a host-initiated personal fact check, the chat coordinator resolves the
effective delivery plan, including any inherited destinations. Only a plan
limited to the current user's native conversation permits the automatic read.
The turn retains that immutable plan through response persistence, so changing
the defaults mid-turn cannot forward the resulting answer to a new destination.
An external or unresolved plan disables this automatic read. Explicit commands
and model-selected tools retain their existing policies.

Speech output uses the same committed per-endpoint outbox as text. The channels
composition selects a messaging sender or a speech sender from the current registry.
Speech synthesis is shared through the bootstrap-owned runtime, and produces one
bounded clip before the audio adapter is invoked. Audio acceptance evidence stays
in the delivery receipt; non-idempotent playback is not replayed after uncertainty.
The service clear boundary invalidates pending synthesis and the channel operation
boundary prevents a late send from crossing content deletion.

Device operations remain immediate, authorized plugin invocations, bounded by
`OperationSpec.timeout_seconds` and invocation cancellation. There is no offline
device-command queue: reconnecting a device does not revive a failed or uncertain
operation. Any later action needs a new authorized invocation and still passes
the existing effect-ledger replay checks. This keeps stale commands out of the
durable output queue; messages and playback have their own delivery deadlines.

The cross-owner acceptance contract is exercised by
`backend/tests/integration/test_smart_home_storage_flow.py` against dedicated MySQL
and Chroma services. It composes selected chat, channel and L1 owners, routes a
phone-origin result to phone text plus one speaker, reopens service objects and
driver pools, and verifies that a confirmed tool effect is not repeated. An offline
phone resumes independently of accepted or uncertain audio. History clear removes
pending output visibility, and authoritative memory rejects deliberately reinserted
stale vector candidates before index rebuild.

That test uses controlled device adapters, deterministic embeddings and a generated
PCM fixture. It proves host transaction/recovery boundaries, not physical hardware,
a vendor's playback behavior, an LLM's device selection, or a deployed desktop build.
Native conversation SSE remains synchronization; desktop alert claims and local
speech preferences retain their separately documented device policies.


### Personal retrieval tool boundary

The builtin `memory_query` uses a host-only personal-retrieval capability assembled
in bootstrap. Its `recall` envelope carries answerability, source checks and
freshness alongside findings. Function-calling context uses
`personal_recall_result`; chat compaction reads the same envelope. Source text is
explicitly untrusted and partial coverage forbids unsupported absence/count/current
state claims. The local memory query capability remains separate for automatic
context and plugin host services; invoking either does not trigger source I/O.

The host retains the lookup's revocable source dependencies in the authenticated
use context. It never serializes an allow decision into the prompt. After a
personal lookup the loop buffers the answer until its final authorization
check. A model-selected tool also rechecks the context after parameter
validation, including when approval or validation suspended the invocation.
See [source withdrawal](memory-system/source-deletion.md).

For both explicit lookups and model-selected calls, the dispatcher can supply
up to four prior user or assistant messages for conversational references.
It excludes the current question, runtime-owned context layers, system messages,
tool calls and tool results before applying that limit. Runtime ownership uses
typed metadata so that quoted tags in user text remain valid dialogue. These
turns guide retrieval routing. Answer evidence comes from governed records.
Only the private host context carries these anchors. The tool schema rejects
undeclared selectors including caller-supplied conversation turns and identities.
Hooks, permissions and traces receive the requested arguments without an
injected copy of the prior conversation. The registered capability can only
execute one pre-bound lookup. The host pins the owner, validated selectors,
source restrictions, policy and context before dispatch. Discovery renders
summary categories from the live plugin projection without mutating or
caching a deployment-specific schema on the registered instance.


Operations can declare `max_request_age_seconds` independently of their execution
`timeout_seconds`. Admission and the final handler boundary both reject expired
commands. The composition root resolves model/chat provenance from the original
persisted turn's `created_at_ms`; recovery never refreshes it. Direct user actions
receive a host timestamp in their invocation identity. Other producers must carry
their original acceptance timestamp; missing provenance rejects freshness-bound
operations. Device providers choose their validity policy explicitly, without
host guesses based on operation names, device types or natural-language text.
