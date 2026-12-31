# Layered Agent Architecture

## Purpose

This document is the backend boundary source of truth for Magi.

Use it to answer three questions:

- which layer owns a piece of code or runtime behavior
- which dependencies are allowed across layers
- where lifecycle assembly stops and business logic begins

Read it together with [Project Overview](./project-overview.md), [Task-Agent Runtime Architecture](./task-agent-runtime-architecture.md), and [Unified Plugin Architecture](./plugin-extension-architecture.md).

## Core Rules

The default dependency rule is:

- upper layers may depend on lower layers
- lower layers must not depend on upper layers
- same-layer modules should communicate through typed contracts, registries, or the message bus rather than ad hoc reach-through

API and chat read services share their DTOs and page-boundary error types through
`core/chat_read_models.py`. SQL pagination and history projection belong to
`chat-storage/src/magi_chat_storage/relational_read/`. The host keeps its actual
database adapters, asset operations and plugin bridge in `chat/storage/`.
Adapters and implementation tests import shared storage workflows directly.
The API depends only on the response contract.

The composition root is a special case:

- it may assemble all layers
- it should stay thin
- it should not absorb business logic on behalf of the layers

One practical rule follows from that:

- `bootstrap/` is outside the numbered layer stack
- layer-owned lifecycle logic should live in the owning package
- `core/` should stay focused on infrastructure concerns
- runtime-domain code should prefer explicit collaborator injection over service-locator style access

## Enforcement & debt status

CI enforces three import contracts in `backend/.importlinter`.

- `layers` orders the packages below. No product edge is exempt. The
  dependency container and bootstrap assembly are the structural exceptions.
  Inject a collaborator or lower a shared value contract when a dependency
  would point back up the stack.
- `plugin-isolation` forbids direct imports of the entire `magi` package from
  `tools/builtin` and `tools/code_agent`. Each implementation may import its
  own internal modules. SDK contracts and injected ports are the only bridge
  to the host. The backend smoke suite independently checks both packages,
  the SDK and bundled plugins, including imports inside functions, annotations
  and dynamic module loaders. The core tools plugin imports only the bundled
  class inventory from Magi. The skill engine belongs to the host graph.
- `chat-write-storage` keeps chat applications, agent execution and product
  surfaces behind repository contracts. Storage adapters stay outside those
  callers.

`bootstrap/plugin_system.py` assembles the plugin system. Skill registration
belongs to `skills` and source content coordination belongs to `awareness`.
The plugin operation registry requires an injected agent invocation callback
and effect ledger. Registration alone conveys no execution authority.

The API consumes a command catalog and a typed command runner from
`bootstrap/api_dependencies.py`. Each request resolves the current chat
repository and recovery state. `core/command_models.py` owns the wire responses
and conflicts shared by these layers. `commands` owns invocation and approval,
`chat/command_transcript.py` owns durable input and outcome rows, and
`chat/surface_writes.py` owns background placeholders and opening messages.

`magi_plugin_sdk.workspace_paths` owns path normalization and deny-only traversal
filters. `magi_plugin_sdk.file_validation` owns byte digests and format checks.
The host matches names and arguments against workspace policy at admission
and again after validation and any suspended dispatch checks. Capability code
cannot extend scope by changing search filters. File listings report
matches and truncation. An extension count does not direct the caller to
start a batch or imply that a run has a fixed round limit.

The host selects the task limit. In-process tools and adapters use the
same monotonic deadline from `magi_plugin_sdk.deadline`. Nested operations may
shorten this limit. A new operation cannot extend an inherited deadline,
including when the operation was prepared before its caller started.

The runtime tool registrar owns plan mode, todo, reasoning depth, agent,
batch, personal tasks and watches. Unloading a capability plugin leaves these
tools in place. Batch orchestration receives its typed inventory explicitly.
The item reporter has no registry dependency. Startup rollback and shutdown use per-registration identities
to release only entries still owned by that registration.

## Current Package Mapping

The current codebase maps to the layered model like this.

### Composition root

- `bootstrap/`
	Thin assembly boundary for lifecycle orchestration, bootstrap context slices, and exported runtime bindings

This package is not a numbered business layer.

The `magi/` package root should only contain `__init__.py`. Runtime
code belongs in an owned package so import-linter and the root-module
boundary test can see its architectural position.

### L1. Application Infrastructure

Responsibilities:

- logging
- dependency injection container
- runtime paths
- workspace path overlays and private workspace buckets
- database initialization
- maintenance dependencies
- shared infrastructure exports
- persistent scheduler engine (timing, target dispatch, durable execution bookkeeping)
- runtime run-journal persistence (manifests, lifecycle events, plans, spans,
  LLM calls, tool calls, and execution observability)

Primary packages:

- `core/`
- `scheduler/`
- `personal_tasks/` — durable personal-item state and commands, independent of
  memory inference and Agent execution. Tool adapters depend on the SDK; the
  composition root wires scheduler and notification side effects. Source
  ingestion may submit bounded inbox proposals through this owner.
- `runtime_trace/`
- `identity/`
- `db/` — Alembic migration environments + runner for the runtime SQLite databases (owned by `DatabaseMigrationModule`, which runs migrations after `core` initializes runtime paths and directories)
- `utils/` — shared leaf helpers (runtime paths, packaged-path resolution, message text); imported across every layer, imports none

Native eSpeak conversion lives in `utils/espeak.py`, shared by Kokoro and bundle
validation without importing the speech domain into build infrastructure.

All Python log sinks share one leaf-level redaction helper under `utils/`,
configured by L1 logging. Configuration loading and MCP transport setup
register currently known credential values with that boundary. The desktop
sidecar also protects direct standard output before Rust persists it, and the
frontend protects browser and desktop console output before forwarding it.
The diagnostics setting controls only whether higher layers may include full
textual content. Secret redaction and binary-payload omission remain active
regardless of that user preference.
- `hooks/` — hook registry, gateway, and shell-hook handlers; a low cross-cutting substrate consumed by `agent`/`api`/`plugins`, depending only on `core`/`config`
- `location/` — location sample store, geocode cache, WiFi/IPGeo sources, and the read-side resolver (`LocationModule`); a low provider whose write (pollers) and read (viewport) sides are both driven by `timeline` (L13)
- `media/` — media source registry and the shared projection of source labels and image roles from a single revision. Memory, timeline and source cards share this projection without depending on the event bus for image selection.
- selected infrastructure helpers in `bootstrap/exports.py`

Notes:

- the scheduler engine is infrastructure, even if bootstrap starts it later in dependency order
- bootstrap order and ownership layer are not the same thing
- `runtime_trace/` stores durable execution facts and observability data; it is
  not semantic memory and does not participate in L7 recall
- `runtime_trace/` also owns shared model-usage span publication and media-counter
  normalization. Speech, image generation and embeddings call this lower-layer
  boundary; pricing rules and usage aggregation remain owned by `llm/`.
- workspace storage is an infrastructure facade: `core` owns workspace identity, path safety, generated directory creation, and state manifests; upper layers receive scoped paths instead of constructing `<workspace>/.magi` paths directly
- code-delegation path validation and exact filesystem/git cleanup are shared
  infrastructure, but chat owns the durable artifact registry and decides when
  a message, turn, session, history clear, or full conversation clear releases
  that private state. Tool code reaches that registry only through the SDK
  delegation-artifact port.
- `db`, `location`, `media`, and `hooks` are structurally L1 (they depend only on `core`/`scheduler`/`config`) even though their *consumers* live higher — `db` is driven by the composition root, `location`/`media` feed `timeline` (L13), and `hooks` is actuated by `agent`/`api`. Layer = dependency position, not consumer position.
- `identity/` owns the canonical user-id authority (`MagiUserID`, `IdentityResolver`, the `user_identity_bindings` table). Every upper-layer ingress site (channels dispatcher, api dispatch, source_hub, session_mapper) canonicalizes external identifiers through it before downstream stores see them; see [Identity Architecture](./identity-architecture.md) for the boundary contract

### L2. Configuration

Responsibilities:

- application config
- provider config
- memory config
- personality selection config
- plugin scan paths and tool and skill config

Primary packages:

- `config/`
- `i18n/` — localization string catalogs and lookup; depends only on `config`

### L3. Message Bus

Responsibilities:

- event transport
- event persistence
- retry and replay coordination

Primary packages:

- `events/`

### L4. Control Plane

Responsibilities:

- session execution-control state (ask/question, plan-mode, todo, detach) and its store
- interaction registry (pending-interaction futures; the `InteractionBroker` core) and timeout semantics
- permission gateway, rules, and risk state (execution gating)
- typed action requirements shared by input, plan objectives and proposed replies in
  `control/actions/`. Recognized wording adds proof obligations only. It cannot
  select a tool, grant permission or establish that an action happened.
  Dispatch and receipt checking share the same explicit field constraints.
  Free-form instructions identify the objective across revisions without
  dictating the spelling of the task title or the background prompt.
- control-event emission (state changes published on the message bus)

Primary packages:

- `control/`
- `control/tools/` (host runtime-control tools: `plan_mode`, `todo_write`)

Notes:

- the control plane is shared substrate: tools (L8) actuate it, the agent runtime (L12) reads/drives it, and chat/transport (L14/L15) observe and feed it — so it lives low, depended on downward by all of them
- it depends only on L1 infrastructure and L3 events; it must NOT import upward (no `chat`, `transport`, `agent`, `tools`, `llm`, `memory`)
- transcript rendering of control state is the CHAT layer's job: `chat` subscribes to control events and writes state messages itself (downward); the control plane does not reach into `chat`/`transport`
- `control.tool_interaction` binds the question to the original caller, applies background rules and checks cancellation. `ControlAskService` opens questions, waits on the interaction broker, handles answers and timeouts, publishes control events and resumes suspended callers.
- external ask delivery is the CHANNEL layer's job: channels subscribe to `CONTROL_ASK_REQUESTED` and fan out pending asks to the origin channel; control does not call channel delivery directly.
- questions and their origin-delivery intents are durable control-owned records. Channel delivery claims each intent before sending and preserves uncertain outcomes across restart; an unconfirmed external send is never blindly replayed. Answers use a persisted compare-and-set before resolving the waiter, so only the first answer wins. Conversation deletion cancels its questions and pending notices; startup forgetting recovery explicitly depends on the initialized control plane.
- interaction answers flow downward: `transport` delivers user answers into the control interaction registry (`transport → control`)
- `run_control` (detach signal / `current_detach_signal`) belongs here, not in the agent runtime
- Bundled `ask_user_question` and `detach_to_background` receive one-shot SDK operations. External plugins can request `interaction.ask` with an active host grant. They receive no detach handle or access to control state. The host registers `plan_mode` and `todo_write` in `control/tools/` and child execution in `agent/runtime_tools/`. These registrations are closed to plugins.

### L5. Plugin Registration Layer

Responsibilities:

- plugin discovery
- plugin install, update, upload, and uninstall orchestration
- plugin loading
- contribution registration
- plugin package settings metadata

Primary packages:

- `plugins/`

Notes:

- this layer owns package lifecycle only
- tools and sources return to their owning runtime layers after registration
- plugin install/update decisions are owned by `PluginInstallService`, while API routes and background jobs only submit install commands
- plugin-provided memory summary and recall hooks are exposed through `PluginProjectionService`, not through the lifecycle manager

### L6. LLM Runtime

Responsibilities:

- provider routing
- scenario-specific model selection
- chat and generation adapters
- usage-event publication

Primary packages:

- `llm/`

### L7. Memory Layer

Responsibilities:

- `L0` short-term conversation attention
- `L1` event memory
- `L2` structured cognition
- `L3` reflection summaries
- `L4` procedural memory
- retrieval across those layers

Primary packages:

- `memory/`

L1 event admission, filtered queries, evidence identities and session-window
reads use `MemoryEventRepository`. Evidence
classification, timezone enrichment, facet extraction and embedding scheduling
remain in the memory service. The repository owns event deduplication, sequence
allocation and the transaction containing the event and its side records.
Driver rows and persisted JSON are decoded into `MemoryEventRecord` inside
the storage adapter. A duplicate admission does not schedule another embedding.

### L8. Tools And Skills Layer

Responsibilities:

- built-in tools
- provider-backed tools
- built-in and external skills

Primary packages:

- `tools/`
- `skills/`
- `mcp/` — MCP server bridge; registers MCP-backed tools into the shared registry. A host integration (like `plugins`/`skills`), NOT plugin-implementation code — see the "Tool sources are host integrations" note below

Notes:

- **Tool taxonomy (ADR-0002):** two tool species share one origin-agnostic registry — **capability tools** (do work; depend only on `magi_plugin_sdk` + host-injected capability ports; first-party ≡ third-party; extensible) and **runtime-control tools** (drive agent execution state; host-owned, closed; live in `control/tools/` (L4) and `agent/runtime_tools/` (L12), registered via the composition root). The `plugin-isolation` contract governs only capability-tool code (`tools/builtin`, `tools/code_agent`): SDK-only, never host internals.
- **Capability ports:** the host hands capabilities to tools via a `ToolCapabilities` bundle on `ToolExecutionContext` (SDK Protocols the host implements): trace, delegation-events, delegation-artifacts, background, session-cache, chat, memory-query, image-gen, interaction (ask), detach. A tool depends on the Protocol, never the host package. The delegation-artifact port registers the exact chat/session/workspace cleanup identity before a code tool creates logs, diffs, branches, or a temporary worktree; the capability tool must not import chat persistence to do this itself.
- **Tool sources are host integrations:** the plugin manager (`plugins/`, L5), the MCP bridge (`mcp/`), and the skill-execution engine (`skills/`) all register their tools into the single registry. These integration packages are HOST code (`magi.skills` runs sub-agents via the orchestrator, like `magi.mcp` and `magi.plugins`) — so NONE are in the `plugin-isolation` source scope. Only third-party *content* (plugin / skill / MCP-server code) follows the plugin contract; it is loaded dynamically and runtime-guarded, not statically import-checked.

### L9. Personality Layer

Responsibilities:

- persona schema, presets, registry-facing persona config, and persona generation contracts
- personality state
- subjective user interpretation from the personality perspective
- relationship depth, milestones, and persona-specific dynamic state
- persona runtime planning: selecting register, quiet-hour clamps, signature triggers, layer modifiers, and dynamic-state modulations for a turn
- tone and style behavior as an output of a structured per-turn plan, not as a global prompt filter

Primary packages:

- `personality/`

Notes:

- L9 owns `PersonaTurnPlanner` and the `PersonaTurnPlan` contract described in [Persona Runtime Architecture](./persona-runtime-architecture.md).
- L9 owns reference-research policy and its search/fetch ports; runtime-tool adapters live in the L14 application-service layer and are injected into those ports.
- L9 may consume task/runtime hints from L12 and profile/memory state from lower layers, but persona-specific trigger interpretation must not be duplicated in chat handlers, context rendering, or post-processing.
- post-processing may update future relationship and dynamic state; it should not be the primary place where the already emitted turn's persona mode is chosen.

### L10. Sources Layer

Responsibilities:

- inbound sources (domain-neutral `Source` and `SourceOutput`)
- source memory policy (`SourceMemoryPolicy`) controlling durable event routing,
  cognition eligibility, and retention; sources do not write L0 attention
- source ingestion gateway (`SourceIngestionGateway`) for memory/timeline/graph routing
- source state management (cursors, fingerprint dedup)
- runtime event emission

Primary packages:

- `awareness/`

Notes:

- plugin-contributed sources are registered in `plugins/`, but runtime execution belongs here
- source implementations inherit from the SDK `Source` contract and produce `SourceOutput`; the owning `Plugin` exposes them through `get_sources()`
- `SourceIngestionGateway` routes outputs to memory (L7), timeline (L13), and knowledge graph

### L11. Context Layer

Responsibilities:

- prompt-context assembly
- recall shaping
- lifecycle-aware prompt rendering from typed context inputs, including the
  `PersonaTurnPlan` produced by L9

Primary packages:

- `context/`
- `user_profile/` — user-profile read model assembled from `memory`/`identity`; consumed by `context` prompt assembly and the API

Notes:

- L11 consumes the persona behavior plan and renders three explicit artifacts:
  the stable system prompt, Runtime World State, and run-local Working Context.
  It does not flatten recall, time, attachments, and persona steer into one
  durable conversation item.
- L11 should not classify registers, activate persona triggers, or evaluate relationship layers itself.
- scenario prompt storage should not become a second source of persona behavior truth; persona registers and trigger behavior belong in L9 persona config.

### L12. Agent Runtime

Responsibilities:

- task-agent lifecycle
- typed run requests and triggers
- unified model/tool execution
- capability, reasoning, effect, completion, and checkpoint policy
- bounded child-run execution management
- durable run lifecycle events

Primary packages:

- `agent/runtime/`
- `agent/task_agents/`
- `agent/execution/`
- `agent/workers/`
- `agent/runtime_tools/`

Notes:

- `agent/runtime/` is the correct L12 home for runtime control flow
- it is not a replacement for infrastructure and should not be described as a second `core/`
- `agent/runtime_tools/` holds runtime-control tools that need L12 services. The
  L8 registry cannot import L12, so the composition root registers them.

#### Agent runtime — current rings

The execution stack has three ownership rings:

1. **Unified run engine (L12).** `AgentRunRequest`,
   `FunctionCallingOrchestrator`, `FunctionCallingLoopRunner`, run journal,
   capability resolver, effect ledger, completion gate, reasoning policy, and
   checkpoints. This ring is domain-agnostic and chat-free.
2. **Generic task-agent framework (L12).** `TaskAgent`, common
   fact/request/result contracts, and `AgentRunHandler`. Ordinary user work has
   one model-facing handler; direct reply is the shortest successful path
   through that handler.
3. **Domain driver (its owning domain layer).** `chat/task_agent/` owns chat
   ingress context, deterministic admission, session/run state, safe-boundary
   input, prompt/history services, streaming, presentation, and durable
   post-processing. It constructs the generic request through injected
   protocols; L12 does not import chat.

Both seams are inverted and enforced by package-boundary tests. The engine consumes
generic request, tool, cancellation, attachment, journal, and checkpoint ports.
The chat domain owns its visible transcript, canonical Model Context Log,
immutable surface revisions, Session Accepted Surface, per-run Working Surface,
session, streaming, admission, and post-processing services. It injects a narrow
model-context commit port into the generic handler, so the generic engine can
durably materialize provider-neutral messages and atomic call boundaries without
importing chat persistence. Visible outcome persistence promotes the Working
Surface inside the same chat transaction; the generic engine cannot directly
advance the accepted frontier.

Driver rule: a domain driver may shape domain context, apply deterministic
admission rules, own surface state, and construct `AgentRunRequest`. It must not
choose an ordinary semantic route or assemble an alternative model-facing
executor. Tool use is the normal continuation of the same run.

Every run carries a typed `RunTrigger` such as `user_message`,
`external_inbound`, `scheduled`, or `batch`. Foreground chat keeps live control
state in process; detached and headless work persists the request and delivery
state required for recovery. `AgentRunRequest.headless(...)` structurally omits
chat-only collaborators.

Execution owns the root allowance, the control-loop safety bound and the
observation history used to detect stalled work. Drivers may tighten a branch
limit. A checkpoint carries its cumulative step index and accepted ceiling.
Background admission cannot issue a second allowance to a chat continuation.

Nested delegation uses `ChildRunCoordinator`, which creates bounded child runs
through the same engine and records parent/child lifecycle in the run journal.
It does not reintroduce a separate orchestration graph or a second top-level
executor.

### L13. Timeline Domain

Responsibilities:

- timeline read models (`TimelineEvent` is L13-internal, not exported)
- scale-aware viewport and context-bundle read models
- time-window queries for visible L1 source events and their period aggregates
- timeline normalization and insight extraction
- scheduled source sync policy

Primary packages:

- `timeline/`

Notes:

- `TimelineEvent` is an L13-internal view model; sources produce `SourceOutput` (L10)
- host projection is the sole owner of timeline display rendering from `SourceOutput.activity` + `SourceOutput.narration`
- timeline reads the persisted activity snapshot when presenting a retained L1 source event

### L14. External Services

Responsibilities:

- product-facing routers (dispatched via IPC from the Rust gateway)
- application services
- read and write service contracts
- chat domain persistence (sessions, turns, messages, attachments)
- task domain persistence (user-facing task tracking)
- external messaging channel adapters (Telegram and other platforms)

Primary packages:

- `api/routers/`
- `api/services/`
- `chat/`
- `tasks/`
- `channels/`
- `commands/` — slash-command handlers dispatched by the API surface; the chat-owned command transcript admits requests and commits their outcomes
- `outreach/` — proactive-messaging orchestration over `agent`/`chat`/`channels`; the top surface orchestrator (sits above the `api` line in the contract ordering)
- `system_suggestions/` — API-facing suggestion generation (uses `llm`)
- `notifications/` — API-facing notification helpers
- `availability/` — leaf availability read model exposed by the API
- `demo/` — offline edition reader and visit state. The isolated sample worker
  in `bootstrap/demo_worker.py` wires a dedicated API to this package. It consumes
  personal history, storage snapshot, timeline viewport and curation interfaces.
  Production domains and ordinary service startup have no dependency on the
  sample. See [offline sample ownership](product-configuration/onboarding.md#offline-sample-service).
- `chat_preview/` — leaf chat-preview helper exposed by the API

Notes:

- the Rust gateway (`crates/magi-gateway/`) owns authentication, transport,
  static/private files, operational metrics and execution-history reads, plus
  lightweight chat-session creation and presentation updates. Business reads
  for chat sessions, memory, schedule definitions/activity, provider templates,
  and embedding discovery use the Python domain owners through IPC. They share
  the same visibility, pagination, and availability rules as domain writes;
  the gateway does not maintain duplicate business queries. Message, session,
  and history deletion also use the Python chat-forgetting service.
- requests requiring the Python runtime are dispatched via IPC `api.forward` to FastAPI routers running as an in-memory ASGI app. The worker returns JSON responses as serialized text in `body_raw` with `body_encoding: raw_json`, so the gateway can forward the original response without rebuilding the document.
- Memory route handlers and their request-operation boundary resolve services
  through the same `api/routers/memory/dependencies.py` module. Tests replace
  that dependency directly; package exports do not forward test overrides, and
  production readers do not inspect mock types. Test doubles must declare
  unavailable layers explicitly and provide the request-operation guard.
- `chat/` owns visible transcript truth and reconstructible model-context truth
  as separate schemas in `chat.db`, including accepted and working frontiers,
  plus attachment storage, session workspace,
  code-delegation ownership references, and deletion-recovery registries; it is
  not the memory layer, and L0 never owns the model conversation frontier
- the visible transcript is a presentation/read surface, not a prompt-history
  fallback; `agent/execution` sees only the injected model-context port and must
  not import `chat` storage
- `runtime_trace/` owns the provider-neutral durable run-event protocol consumed
  by both the agent journal and trace projection; it must not import the upper
  `agent/` layer to recover those event types
- inbound user-message handling is chat-owned: API and channel surfaces should hand off to the active user-message dispatcher instead of assembling chat turns, attachments, and runtime queue commands themselves
- API and command surfaces must not assemble chat transcript rows directly; command, background-task, label/delete, and bootstrap assistant rows go through the chat-owned surface write service
- `chat/portrait/` owns persona-voiced portrait cards shown in the chat rail; it
  may consume neutral memory snippets but memory must not assemble chat/persona
  presentation
- `channels/` provides bidirectional adapters for external messaging platforms; each channel routes messages into the standard chat pipeline, while chat owns creation of chat sessions and storage of inbound chat attachments; channel-owned dispatchers own chat egress fanout, delivery preferences, delivery receipts, and delivered-message retraction
- `channels/` also registers optional one-way `AudioOutputChannel` adapters.
  `AudioDeliveryRouter` dispatches one bounded, validated WAV to an explicit
  target and preserves playback evidence without automatic retries. Audio
  adapters share lifecycle with messaging adapters but never participate in chat
  fanout or require chat ingress contracts. Registry shutdown retires all target
  lookups before awaiting adapter teardown so retained routers cannot submit new
  output. Synthesis, caller authorization and
  feature-specific recovery remain outside the output adapter. No generic
  speech database, remote desktop playback lease or public audio endpoint is
  required by this boundary; add those only when a concrete consumer needs them.
- Desktop audio I/O lives in `frontend/src/lib/audio/`, with lifecycle binding
  in `useAudioIO(scopeKey)`. Capture and physical playback stay in the current
  WebView, regardless of where the connected service runs. Recording preempts
  local playback. Feature callers must bind scope to their connection,
  conversation and content epoch, cancel their own network/model work, and drop
  late results. The local player is not a server-controlled Channel or a
  distributed device lease; only explicit client actions start it today.
- `speech/tts/` owns deterministic text cleaning, pinned model resources,
  inference and short-lived synthesis receipts. Engines return SDK `AudioClip`
  values and never call a player or Channel. The API resolves the canonical
  user's final visible message and checks its SHA-256 content revision before
  generation and resource reads. Gateway-injected client identity scopes all
  receipts and WAV access. External delivery may explicitly pass the same clip
  to `AudioDeliveryRouter`; desktop playback remains client-owned.
- TTS admits one segment per client POST instead of introducing a general task
  scheduler. Receipts precede inference; incomplete jobs become `unknown` after
  restart and never automatically retry. Cancellation by request ID records a
  tombstone even before admission. Full content clear seals admission, retires
  the TTS epoch and removes receipts/WAVs. Late results cannot recreate content;
  native inference keeps its execution slot until it returns.
- `outreach/` owns proactive intent identity, policy, durable pending work, and
  delivery convergence. It reads the current channel registry and session
  mapper through injected live views. The service verifies the fixed recipient
  again inside the channel operation boundary before claiming an attempt.
  Channel adapters receive explicit addresses and threads. Outreach does not own
  ordinary chat/`ask_user` delivery. The proactive outbox must not be reused as
  a shortcut for those paths: ordinary replies and asks need their own
  per-target recovery contract

### L15. Connection And Transport

Responsibilities:

- IPC server and command dispatch for the Python sidecar
- IPC transport app assembly and middleware
- HTTP and resumable SSE serving (owned by the Rust gateway)

Primary packages:

- `ipc/` (Python-side IPC server, dispatcher, protocol, handlers)
- `transport/` (Python-side in-memory ASGI app wiring and middleware)
- `crates/magi-gateway/src/api/` (Rust-side authenticated HTTP and SSE handling)
- `crates/magi-gateway/src/ipc/` (Rust-side IPC client and protocol)

Notes:

- the Python process runs no public HTTP server; external traffic arrives through the Rust gateway and crosses into Python over IPC (Unix Domain Socket on Unix-like systems, loopback TCP on Windows)
- `server/` is the CLI composition root; `crates/magi-server-runtime/` owns the gateway and worker lifetimes, instance leases, restarts, and center maintenance. Tauri starts this same service executable in local mode and starts no business runtime in remote mode
- Console prompts use `clap` and `cliclack` in `server/`; the console API adapter acquires short-lived operator authorization from the same-account management socket and calls the existing authenticated product APIs. Rust does not write business YAML or persona databases. Interactive foreground setup holds a private lifetime pipe to the ordinary headless owner; loss of the console closes that pipe and drains its service. Background setup delegates lifetime to the macOS login service. Explicit `run` remains non-interactive.
- `crates/magi-service-contract/` owns launch configuration, bootstrap messages and the protocol version without pulling in runtime, HTTP or database libraries. The desktop may depend on this contract, `magi-platform`, and the producer-owned `magi-delivery` outbox, but must not import service implementations or read center databases. `magi-delivery` owns only its private client queue; the Python ingress processor owns business consumption and retry-safe handler registration. Durable center-clear markers belong to `magi-server-runtime`, not the platform library. `scripts/check-rust-boundaries.py` enforces the workspace dependency direction.
- the Rust gateway owns pairing, revocable device authentication, exact WebView-origin checks, and short-lived access tickets for DOM-loaded private resources. The service stores credential hashes. The desktop keeps reusable credentials in the OS credential store and short-lived sessions in memory. Its native-only `connections/credentials.json` file maps profiles to credential references, has current-user permissions, and is replaced atomically. The desktop migrates existing plaintext entries on read. A missing credential requires pairing again.
- the Python agent, plugins, and business layers must not receive, persist, log, or place gateway credentials in resource URLs. The independent Python collector transport is a device-side authentication owner and stores only its scoped collector credential; it does not bootstrap the agent or expose that credential to its plugin context
- resource tickets are transport grants only; chat, timeline, and personality owners still decide whether the referenced resource exists, is active, and may be read
- every remote owner device pairs independently. Collector grants bind a separate revocable credential to one connection and source type. The gateway permits only service identity, that collection scope, and `source.change.v1` delivery for that scope; collectors cannot read chats, run tools, receive event streams, or manage the center. A source may have only one active collector credential. Revoke it before pairing a replacement. Authentication schema version 2 persists the role across restarts and prevents older servers from opening the database as unrestricted owner credentials
- `ipc/` owns the server, NDJSON protocol parsing, and method-to-handler routing
- `transport/` owns the in-memory FastAPI/ASGI app used for IPC request dispatch

## Boundary Contracts

### Bootstrap contract

- `bootstrap/` may assemble all layers, but it should not own business behavior from those layers
- lifecycle modules should live with the owning layer whenever possible
- exported runtime bindings are a boundary convenience, not a license for domain code to reach back into bootstrap

### Runtime binding contract

- `core/runtime_bindings.py` exposes only the command queue and agent-runtime roots.
  Named domain providers own scheduler/background/chat lookups; API and channel
  adapters resolve their injected chat capabilities through consumer-owned
  dependency modules. The container's shared binding resolver handles absent
  lifecycle bindings, without selecting domain services.
- `api/runtime_dependencies.py` declares the API's lifecycle collaborators.
  Bootstrap supplies a live factory, retires it on shutdown, and retains it on
  failed strict shutdown for safe recovery. API code never traverses bootstrap
  context slices. Readiness reads explicit adapter/recovery facts from this
  snapshot. Capability owners still control initialization and teardown.
- runtime-domain code should prefer explicit constructor or lifecycle injection
- Chat runtime assembly obtains `ChatTraceReadService` through its domain
  provider and injects the container-owned instance into post-processing.
  The storage host, API and trace capability use that same domain provider.
  Individual chat agents must not construct their own trace readers.
- adding a new runtime binding requires a clear ownership reason, not just convenience

### Scheduler contract

- the scheduler engine is infrastructure
- timeline and agent layers own scheduling policy and target registration
- scheduled execution should enter the owning layer through typed target handlers rather than scattered ad hoc loops

### Plugin contract

- plugins own discovery, package lifecycle, and contribution registration
- registries expose the registered capability surfaces
- plugin registration must not become a place where domain behavior is reimplemented

### Tool contract

- tools are agent-callable capabilities
- if outbound side effects are needed in the future, they should be modeled as channels or runtime pipeline hooks rather than a separate action abstraction
- concrete host tool-capability adapters are assembled by `bootstrap/tool_capabilities.py`, but runtime packages must not import that bootstrap module directly; they should call the tools-layer `tools/capabilities.py` provider, which bootstrap configures during runtime exports

### Personality versus memory contract

- memory should stay relatively factual and traceable
- personality may carry subjective or relational interpretation
- chat/persona presentation may turn memory snippets into persona-voiced cards,
  but the memory layer should expose only neutral retrieval/projection material
- configuration code should not reach through personality state when the same information can be read from owned config or runtime paths

## Practical Guidance

When placing new code, use this sequence:

1. decide which layer owns the behavior
2. put lifecycle logic in the owning layer or bootstrap assembly, not in a generic helper module
3. prefer typed contracts and injected collaborators over runtime lookups
4. only add a new boundary helper if multiple external-facing consumers genuinely need it
- the memory layer owns neutral or traceable event retention, cognition extraction, reflection, and retrieval
- the two layers may both describe the user, but they should not collapse into one undifferentiated profile store

### Source ingestion and timeline reads

- sources (L10) produce domain-neutral `SourceOutput` with per-source `SourceMemoryPolicy`
- `SourceIngestionGateway` (L10) commits accepted source facts through memory (L7) and publishes `SourceEventEmitted` with the confirmed event ID
- timeline (L13) queries retained events for the requested period when building its read model
- memory is the lifecycle system that retains, derives, summarizes, and retrieves durable knowledge from runtime and source inputs
- raw behavioral facts enter memory under the `SOURCE_EVENT` classification

### Context Assembly Contract

- prompt and context assembly should have a clear home in the context layer
- personality, memory, and agent runtime may contribute inputs, but prompt construction should not fragment across many layers without an explicit contract

## Naming Guidance

To reduce future ambiguity, prefer the following terminology:

- `Actions` instead of `Executors` when referring to outbound side-effect capabilities
- `Tools and Skills` instead of `LLM Tools`
- `Connection and Transport` instead of a vague external-connection label
- `Timeline queries` or `read models` instead of `data display`
- `Memory layers` for lifecycle/storage structure, and `memory content categories` for things like preference, tool experience, or persona-adjacent facts

## Package Mapping

The current codebase maps to the layered model like this:

- `bootstrap/` -> outer composition root, not a numbered layer
- `core/`, `scheduler/`, `runtime_trace/`, `identity/`, `db/`, `utils/`, `hooks/`, `location/`, `media/` -> L1 application infrastructure
- `config/`, `i18n/` -> L2 configuration
- `events/` -> L3 message bus
- `control/` (incl. `control/tools/` host runtime-control tools plan/todo) -> L4 control plane
- `plugins/` -> L5 plugin registration
- `llm/` -> L6 LLM runtime
- `memory/` -> L7 memory
- `tools/`, `skills/` -> L8 tools and skills (`skills/` is the host skill-execution engine; `mcp/` bridges MCP servers — both are host tool-source integrations like `plugins/`, NOT plugin-implementation code)
- `personality/` -> L9 personality
- `awareness/`, event emitter -> L10 sources
- `context/`, `user_profile/` -> L11 context
- `agent/` (incl. `agent/runtime_tools/` host runtime-control tool agent_tool) -> L12 agent runtime
- `timeline/` -> L13 timeline domain
- `api/`, `chat/`, `tasks/`, `channels/`, `commands/`, `outreach/`, `system_suggestions/`, `notifications/`, `availability/`, `demo/`, `chat_preview/` -> L14 external services
- `ipc/`, `transport/` and `crates/magi-gateway/` -> L15 connection and transport

The boundary rules above should remain stable even as package internals evolve.


### Runtime activation is independent of import layering

The capability lifecycle graph in `bootstrap/` does not renumber or reorder the
static Python layers. Layer-owned modules still declare their own startup and
shutdown hooks; the outer composition root selects a dependency closure for
management startup and resumes independent capabilities afterward. The LLM pool
and memory storage can be constructed before core inference is configured.
Model-dependent memory processing and Agent execution declare explicit runtime
dependencies. This is lifecycle composition, not permission for lower layers to
import higher-layer implementations; the existing import-linter contract remains
unchanged.

## IPC admission and execution ownership

The transport layer owns bounded request execution, independently of the Rust
caller's response timeout. One Python worker admits at most 64 business IPC
handlers and reserves eight separate slots for `ping`/`runtime.ready`. Capacity
is process-wide, including accepted writes whose gateway connection disappeared;
reconnecting cannot create another unbounded pool. Excess calls are rejected
before dispatch as `IPC_BUSY` (HTTP 503, `admitted: false`).
The Rust caller independently reserves the same 64/8 request capacities before
serializing or queueing frames. Control frames use a separate priority queue;
notifications have bounded, non-waiting admission. A stalled pipe therefore
cannot grow an unbounded collection of waiting request payloads. Read cancellation
stays ordered behind its request on the business queue.

Read-only forwarded GET/HEAD/OPTIONS calls have a 25-second execution budget.
Explicitly registered long POST reads have 300 seconds and report a read
timeout. Control calls have five seconds and writes have 300 seconds. The Rust caller
also sends best-effort cancellation for abandoned reads, and Python cancels reads
when its gateway connection closes. Accepted writes continue until completion or
their execution deadline. A write deadline returns `IPC_OUTCOME_UNKNOWN`, never a
promise that nothing happened; callers must reconcile durable receipts/state
before attempting another mutation. IPC cancellation does not replace the
domain's durable job ownership or idempotency rules. Non-cooperative native code
still requires the process supervisor; cancellation cannot undo external effects.

## Channel persistence ownership

`channels/session_mapper.py` owns external conversation binding policy and the
clear admission boundary. It receives `ChannelSessionRepository`; it never
opens databases or converts driver rows. `channels/persistence/session_mappings.py`
implements that port for SQLite, including row mapping and durable erasure.
`StructuredStorageModule` selects storage plugin contributions and exports typed
channel and outreach repository bundles. The early plugin runtime owns connection
lifetimes; structured storage owns repository sessions and
checks the durable storage selection before channel startup. Binding settings,
delivery receipts and proactive delivery state share that selection and clear
transaction boundary. Logical transfer contracts include this complete lifecycle
scope, with adapter-specific row and identity-key conversion kept in persistence.
Channel lifecycle passes the composed ports to its services. Consumers
receive SDK binding values, never a database connection or path. Architecture
checks forbid driver and concrete-adapter imports from the binding service.

Connection readiness asks the memory projection repository for counts scoped to
visible event IDs. Awareness does not open the memory database or reconstruct its
SQL visibility predicate. The projection owner applies status and governance
filters before producing the typed count read model.

Memory knowledge APIs consume the L2 owner's `MemoryPresentationRepository` and
`MemoryContextRepository` contracts. They do not retrieve a database path or
construct persistence helpers. The SQLite presentation adapter owns name
hydration, correction lineage lookup, and governance-aware history conversion;
its output must retain forgetting and content-redaction guarantees when a new
storage adapter is supplied. Context identity validation remains a repository
operation, including the existing correction request-id race check.

User profile and portrait persistence implement `ProfileRepository` and
`PortraitRepository`. Bootstrap composes one `UserProjectionRepositories` pair
and supplies it to the API, debounced refresh scheduler and correction job
handlers. Correction jobs update their source ledger through the memory-owned
`DerivationDependencyRepository`; the profile layer does not construct a memory
repository. Memory shutdown retires the exported repository pair together with
its scheduler. Storage adapters preserve revision/generation checks on cached
projections and reject stale writes.

Tentative portrait inputs follow the same owner boundary: L2 exposes a
`SelfReportRepository` returning `SelfReportEvidenceBatch`, including typed
candidate records, current/visible route keys and currently visible evidence
IDs. Its adapter owns SQL joins, stored JSON conversion, claim text hydration,
tombstone checks and freshness watermarks. The profile layer owns tentative
wording, conflict suppression and the prompt budget, and uses the presentation
port for assertion names. Neither builders nor freshness checks access database
paths. Missing configured repositories are errors, not a signal to fabricate
empty storage results.

Inbound message idempotency includes the provider conversation thread as part
of its channel/account/chat/message identity. Providers that reuse message IDs
between topics cannot collapse separate turns. Explicit client turn IDs remain
the caller's idempotency contract.


Chat mutation APIs are thin adapters over the Python chat owner. The Rust gateway
must not duplicate session creation, naming, workspace preferences, or label SQL.
Storage-independent chat conflict/not-found outcomes live in `core/chat_errors.py`
for API consumers; the workspace preference port belongs to chat and its JSON
implementation owns file decoding and atomic writes. Public route reachability and
gateway proxy tests cover this ownership boundary.

Image bytes cross the SDK `ObjectStore` boundary. Source workers resolve
their own opaque references under a live grant. For uploaded content the
memory lifecycle selects an `ImageAssetRepository`, which also supports writes
and full clear. The local adapter owns MIME conversion, paths and persistence.
Blocking operations run through the cancellation-draining `asset_io` runner.
Memory reserves uploads per device, checks visibility and schedules release
after the final owner disappears. Timeline rechecks access after reading.


Storage plugin contracts live in `magi_plugin_sdk.storage_ports` and
`storage_models`; domain services import their public values without importing a
plugin implementation. The SDK also holds shared driver-free chat relational
workflows. SQLite native adapters are assembled by the composition root for the
bundled contribution; external MySQL adapters and migrations belong to the
companion plugin repository. Neither storage implementation owns agent policy,
message delivery, memory cognition or host filesystem access. Scoped chat callbacks
retain attachment/workspace validation and trace enrichment in host owners.
