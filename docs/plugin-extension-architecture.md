# Unified Plugin Extension Architecture

## Purpose

This document describes the current unified plugin runtime in Magi.

It is the implementation-facing guide for:

- maintainers evolving plugin loading and registration
- contributors wiring new tools, timeline sources, channels, or plugin ingress handlers
- frontend contributors building settings surfaces for plugin-backed capabilities

The SDK is the public authoring boundary. It supports tools, operations, sources,
channels, skills, hooks, history importers, and replaceable providers. The host
owns registration, invocation authority, scheduling, memory admission, and UI.

## Design Goals

The plugin runtime exists to solve three problems:

- stop hardcoding registration paths separately for tools, sources, channels, and ingress handlers
- let built-in and external plugins use the same discovery and lifecycle model
- expose a declarative settings contract that the frontend can render without loading plugin-owned UI code

## Runtime Model

A package is installed code that its owner may edit locally. A connection is one
account, folder, or independently configured instance of that package. A source
object has a stable identity and immutable revisions. An invocation records the
caller, trigger, connection, and execution identity. These identities are never
interchangeable.

| Extension | Public SDK surface | Host responsibility |
| --- | --- | --- |
| Tools and operations | `get_tools()`, `get_operations()`, `OperationSpec` | Shared authorization, schema checks, effect ledger, cancellation and progress |
| Sources | `get_sources()`, `Source`, `PullSource`, `SourceSpec`, `SourceChangeBatch`, `ResourceRef` | Durable revision journal, checkpoint acceptance, governed L1 writes |
| Source objects | `Source.object_store`, `magi_plugin_sdk.objects.ObjectStore[SourceObjectRef]` | Authorize one live source revision, validate bounded reads and dispatch release to its owner |
| Channels | `get_channel()` returning a messaging or audio output adapter | Shared connection lifecycle; messaging owns ingress/session delivery, audio owns explicit playback targets and receipts |
| Skills | `get_skills()` and packaged `SKILL.md` | Shared index, loader, execution and owner-safe removal |
| Hooks | `get_hooks()`, `HookContext`, `HookDecision` | Validated JSON events and existing decision precedence |
| Providers | `get_providers()` and SDK provider requests/events | Search, model and external-agent adapters; bounded streams |
| Storage | `get_storage_providers()` and SDK storage requests/results | Startup selection, repository injection, recovery ordering and active-connection lifetime protection |
| History imports | `get_history_importers()` | User-selected bounded input and host memory governance |
| Configuration | Manifest fields, setup actions, resources and UI blocks | Forms, write-only credentials, optimistic revisions and setup authority |

The runtime publishes exactly five SDK hook events. `UserPromptSubmit`
accepts decisions on input and additional context. `PreToolUse` and
`PreSkillUse` run before the corresponding dispatch. `PostToolUse` and
`PostSkillUse` observe results. Unsupported events invalidate the connection's
registration atomically. Each matcher and its lifetime belong to one
registration, including when several registrations share a handler.

A source registers an optional `object_store` on its instance in `get_sources()`.
The store shares that source's connection, replacement and disposal lifetime.
`read(ref)` returns bytes and media type or no result. `release(ref)` reports
`removed`, `absent` or `retained` according to the implementation's ownership
policy and must be idempotent. A failed operation raises. Source references
contain the connection-local object ID and immutable version. Reads also receive
the original journal evidence (up to 512 KiB), while release receives an empty
evidence map. They are internal to the host and that source. Workers expose only
a pull stream (512 KiB chunks, 16 MiB total) and release on a target bound to
the source slot. There is no path lookup or object deletion API for clients.

For one representative image per source revision, set `domain_payload.media_object`
to `{"kind":"image","role":"photo"}` with an optional `location`. A host-defined
role restricts how the original may be used. The timeline derives its
locator from host-stamped event and revision identities. The owner must verify
the object against its current selection at read time. For example, Apple
Photos re-resolves a visible UUID in the configured library and Local Photos
checks the configured folders, exclusions and scan identity. Both retain the
original on release. A source tombstone or exact memory withdrawal revokes
the host reference first and then notifies an available, still-authorized
store. A blocked or failed notification cannot restore access. Bulk clear and
disconnect use the existing connection lifecycle and user-content cleanup
contract. A source must not depend on individual release delivery to erase
its own cache.

Storage contributions use the versioned `StorageOpen`, `StorageOpened`,
`StorageCall`, and `StorageResult` SDK values. Their worker dispatch exposes only
`open`, `invoke`, and `close`; repository operations accept bounded JSON values,
never SQL connections or host objects. Domain repositories remain host-owned
contracts. Storage bindings pin their connection until its consumers have
drained, so normal contribution disposal cannot replace an active storage owner.

`storage_ports` and `storage_models` in the SDK contain the public chat, channel and
event persistence signatures, values, and deterministic index normalization.
Host domain ports consume these contracts; ingestion policy, scheduling and
external side effects remain in their host layers. A repository dispatcher
validates arguments and results against the explicit method table rather than
allowing arbitrary attribute access. Logical snapshots cross the same transport
in bounded chunks; the destination validates length, checksum and snapshot schema
before its atomic import. An interrupted transfer never activates a binding.

The built-in `storage-sqlite` contribution is assembled by the host. External
`storage-mysql` runs in the existing supervised worker. Early storage packages
contribute only storage and are self-contained; they cannot depend on the normal
plugin activation graph, which starts after repositories. The normal manager
adopts these instances without starting or stopping them a second time. Selected
connections and durable bindings reject ordinary update, disable and removal;
storage failures never trigger a silent fallback to SQLite.

Chat uses invocation-scoped callbacks for asset validation, workspace identity
and read enrichment. The host checks the original user/session, payload and
workspace before responding. No callback can choose another connection or expose
an arbitrary host operation. Snapshot transport uses bounded frames and checksums;
the current logical snapshot is materialized in memory and capped at 1 GiB.

Installation records package integrity and user consent. It does not create an
account. The user creates a connection, supplies configuration or runs an
explicit setup action, and enables the connection. Setup workers expose only
user-triggered actions and resources declared with `requires_enabled=false`;
they do not register normal collection or messaging contributions.

External packages run in supervised Python workers. Only SDK values cross the
bounded protocol; Python objects, host registries and database handles do not.
Workers start with isolated imports and without Python site initialization.
When the configured interpreter belongs to a virtual environment, dependency
paths use that environment's platform installation scheme, including on macOS
framework builds; system-wide site packages must not replace its dependencies.
macOS framework builds launch their real interpreter directly and grant read
access to its framework library, without permitting an extra launcher process.
On macOS, trusted workers check their Launch Services registration before
importing plugin code. They keep an existing background-only registration or
switch to it when needed. Native libraries such as the Apple Photos reader may
load Cocoa without creating a Python Dock icon or an unserviced foreground
application. Restricted workers retain their confinement and do not register
with graphical services.
Bundled host code remains in-process under host-authoritative discovery.
Contribution registration is transactional and each connection has an exact
cleanup owner. Enabling, stopping, clearing, and disconnecting are separate
operations. Application shutdown drains all active and setup workers.

On Unix each external worker has a standard-library-only process owner and group
guardian outside the plugin confinement boundary. The owner watches the host's
lifetime pipe; the guardian watches the owner's lifetime pipe. The worker shares
the guardian's process group. An owner crash triggers guardian cleanup; a guardian
crash triggers the owner's cleanup while it retains the unreaped group leader PID.
macOS observes child exit with a native kqueue process watch; other Unix targets
use non-reaping waitid. This keeps group identity reserved until cleanup without
depending on Python's macOS waitid wrapper, which is absent before Python 3.13.
Neither supervisor imports plugin code. Diagnostics report the outer owner PID,
and a dedicated host monitor detects its exit without waiting for stdout EOF.
Only the trusted supervisors retain inherited runtime instance leases. Group
termination is issued before releasing these leases; plugin code cannot access
or unlock them. The outer owner waits for its group leader before exiting.
Ordinary descendants stay in that group; explicitly detached native helpers must
use the SDK's managed-subprocess recovery contract. Windows uses kernel Job
ownership instead. The confined worker still cannot launch extra processes.

Every asynchronous host callback belongs to an invocation or an explicit
connection subscription. Cancellation revokes admission and cancels its actual
host task, including progress and channel callbacks. Request completion and
connection shutdown wait for cancellation cleanup; closing the callback thread
pool alone is not a drain. If a host task ignores cancellation beyond the drain
deadline, the connection fails and reports an uncertain outcome. Already
committed external effects cannot be undone by cancellation. Abnormal worker
exit notifies its exact connection owner; intentional shutdown does not report
a crash.
Synchronous scoped credential callbacks cannot be interrupted midway; their
dispatch completion is also included in draining, so connection cleanup cannot
finish while such a callback is still mutating its credential store.
The operation handler waits on the invocation cancellation signal. During
shutdown the worker sets an idle event when its last admitted request leaves
the pending map. The host waits for that event within the drain deadline.
Repeated cancellation and nested tool timeouts defer their outcome until this
bounded cleanup settles. The operation deadline retains its handler task through
cleanup, including when an outer tool deadline expires during that cleanup.
Subscription stop retains ownership after revoking
access, so a cancelled caller or a concurrent retry cannot abandon a watcher.
The host reports an uncertain failure if cleanup exceeds its deadline.
Worker callback waits preserve cancellation even when a reply completes in the
same event-loop turn. Replies arriving after callback cancellation are discarded
without stopping the protocol reader; they cannot prevent subscription stop or
subsequent requests from completing.

Watch-capable sources implement `Source.watch(context, emitter)` as a coroutine
that lives until cancelled. The host starts it under a distinct subscription
bound to the exact connection and registered source, independent of the request
that started it. `SourceEmitter.emit`, `create_resource`, and `read_resource`
are typed operations; their resource authority is derived by the host. Stopping
the subscription revokes its token, drains host callbacks, and awaits watcher
cleanup. Old tokens cannot be reused after restart. Unexpected watcher exit
fails its worker connection. An arbitrary background task created inside a
one-shot invocation does not inherit a persistent capability grant.

The source scheduler starts enabled `watch` subscriptions, including push-only
sources, and creates no recurring pull schedule for them. Repeated refreshes do
not duplicate watches; instance or settings replacement stops the old watcher
first. Sources without watch support use interval fallback only if they support
pull sync. Full-content clear suspends and drains watchers before exclusive
plugin admission, then resumes only after a successful clear and after that
admission boundary opens. Failed clears keep watches suspended. Runtime shutdown
stops watchers before the source executor.

## Scan Paths

The plugin manager scans two roots by default:

- repository built-ins: `plugins/`
- host-managed user installs: `~/.magi/plugins/`

Additional development roots may be configured outside the managed user
directory. Unrecorded packages must not be copied or linked into the managed
root.

These roots are persisted in:

- [models.py](../backend/src/magi/config/models.py)

under:

- `plugins.scan_paths`

## Package Structure

A plugin package is a directory containing:

- `plugin.toml`
- a Python entry module, currently `plugin.py` by default

Official built-in examples live in:

- [core-tools](../plugins/core-tools/plugin.py)

External plugin examples live in the separate plugin repository (`github.com/asukaonly/magi-plugins`):

- `chrome-history/` — full-featured source with entity hints, batch policies, and metadata extraction
- `telegram/` — bidirectional channel adapter
- `screen_time/` — source plus plugin ingress handler pair backed by local host events

## Manifest Contract

External tools use `ToolExecutionContext.host` for typed `memory_search` and
`ask_user` calls. Each call requires the corresponding manifest permission,
current install consent, a live tool invocation and an injected host service.
The host pins the invocation, turn, connection revision and service for the
callback and checks live authorization before dispatch and release. An
installation grant cannot override a turn that prohibits memory or a preset
that excludes memory queries. Memory search returns bounded governed evidence.
An incomplete identity check returns `incomplete`, with insufficient evidence
and no findings. Asking uses the existing conversation interaction flow. Plain operations, setup, providers
and Sources do not receive this tool-specific authority. Rich trace, chat,
delegation, image-generation, background and detach adapters belong to bundled
host tools in `magi.core.tool_capabilities`, not to the public SDK. No live
service handle crosses the worker boundary. The original tool deadline bounds
interactive callbacks; authors must budget enough time for the user response.

Connection registration is transactional. A registration must match the
manifest's declared contribution types; duplicate identifiers fail without
replacing another owner. Disposers are tied to an exact registration, so stale
cleanup cannot remove a replacement. Each connection owns its loaded instance
and contribution identifiers. Reload, package replacement, and shutdown drain
the previous instance before publishing a replacement. Package removal requires
disconnecting its connections first. Bundled host tool instances release their
owned resources before plugin shutdown; a cleanup failure blocks replacement.
External process connections release resources through their worker lifetime,
without requiring an RPC to an already exited worker.

The public SDK is version `0.2.13`, with plugin protocol `2`. Disk manifests
declare `protocol_version = 2`, `min_sdk_version`, and an execution mode
(`restricted_process` or `trusted_process`). A package is distinct from its
host-issued connection instances. The SDK wire contracts in
`magi_plugin_sdk.runtime` define connection identity, invocation authority,
resource references, versioned source changes, operation results and readiness.
The Source naming change stays within this unreleased SDK line / protocol
`2` contract. No old-name aliases, historical protocol support, or data-layout
conversion is part of the redesign.

Both manager and worker apply the same numeric minimum-SDK validator. A
protocol-2 package is admitted when the runtime SDK meets `min_sdk_version`;
host and worker still require exact SDK agreement with each other at handshake.
The host dependency floor covers the scoped channel and effect contracts,
authoritative source metadata, strict hook decisions and chat storage ports.
Use the shared chat workflows from version `0.1.2` with this SDK. This
unreleased contract includes typed delivery attempts, committed follow-up
messages and cancellation receipts. The shared workflow owns their transaction
for both relational providers.
The handshake version field is not restricted to one patch release. This does
not admit protocol 1. Default Source identities hash canonical named JSON keys,
preserving value types and field boundaries; missing or empty identity keys
fail instead of merging unrelated records. Sources may explicitly implement
their own stable identity rule.

Public declaration fields are checked rather than silently discarded.
Numeric settings use `minimum` and `maximum`; unknown extraction-profile
fields cannot alter memory policy. Connection and invocation identities are
issued by the host, never accepted from a plugin's business input.

The manifest is parsed into `PluginManifest`.

Important fields:

- `id`
- `name`
- `version`
- `description`
- `author`
- `entry_module`
- `entry_class`
- `official`
- `contribution_types`
- `permissions.capabilities`
- `dependencies`
- `depends_on`
- `kind`

The typed contract lives in:

- [contracts.py](../backend/src/magi/plugins/contracts.py)

## Base Plugin Contract

Register tools with the SDK's `ToolSchema` or contribute typed operations.
A connection-bound operation captures the host invocation and connection revision
before hooks. Permission and evidence checks attach to that exact execution
context. Validation RPCs carry the same invocation as execution and result
processing. Host policy rechecks the registered operation, connection, grants
and request age before calling a contributed validator and again on handler
entry. A host refusal before entry proves no effect. Interruption or an invalid
output after a write handler starts leaves an uncertain outcome.
Provider function definitions are outbound projections of registered tools.
The host does not turn a provider definition into a plugin or infer its
validation contract from a subset of schema keywords.

Tool results and model observations have separate SDK fields. Since SDK 0.2.1,
tools may supply `ToolResult.model_text` and operations may supply
`OperationResult.model_text` alongside canonical `data` / `value`. The typed
worker transport and operation adapters preserve both. Output schemas validate
canonical values; optional presentation text cannot bypass those checks or
change the recorded execution status. The function-calling postprocessor owns
the final message budget and error representation. No plugin-specific renderer
is registered in the host; plugins declare their observation in the result.

Every plugin entry class must inherit:

- [Plugin](../backend/src/magi/plugins/base.py)

The base contract exposes the current authoring hooks consumed by the runtime:

- `get_tools()`
- `get_sources()`
- `get_channel()`
- `get_channel_fields()`
- `get_plugin_ingress_registrations()`
- optional `build_recall_artifacts()` for source-owned answer-facing recall refs

A single plugin package may implement any combination of these.

The manager binds two pieces of runtime state before registration:

- parsed manifest
- persisted plugin settings

## Runtime Services

The plugin manager is the package lifecycle owner, but it does not act as the execution surface itself.

Instead, lifecycle work is split across runtime services:

- `PluginManager` owns package discovery, package state, enable/disable/reload coordination, and plugin instance lifetime
- `PluginInstallService` owns registry install, upload install, update, uninstall orchestration, dependency closure resolution, and install-time registry metadata persistence
- `PluginContributionRegistrar` owns host registry registration and unregistration for tools, sources, channels, and hooks
- `PluginSettingsService` owns plugin settings resources and settings action sessions
- `PluginProjectionService` owns plugin-provided memory summary, extraction profile, and recall artifact projection
- dedicated runtime modules own execution after registration, such as tool execution, source sync, channel delivery, memory projection, and plugin ingress processing

### Full-clear lifecycle

Plugin-owned files and databases participate in the product's **Clear all data**
operation through the shared SDK `clear_user_content()` lifecycle. The host
captures one stable snapshot of every installed non-library plugin, its sources,
and its settings, then calls every plugin hook followed by every source hook.
Loaded plugins reuse their registered instances. Disabled plugins are
instantiated temporarily without changing enabled state or registering any
contribution; their source hooks and channel inbound-clear boundary are included
before the temporary instance is shut down and unloaded again. Loaded channels
remain owned by the composed channel clear boundary, avoiding nested entry of
the same live adapter. An untrusted, broken, or
dependency-incomplete package is reported as a failed clear target instead of
being silently skipped. A failing
hook does not prevent later hooks or the remaining global stores from being
attempted; the API still reports the aggregate failure instead of claiming that
the clear succeeded.

The plugin operation boundary drains active installs, lifecycle mutations,
callbacks, and settings actions before hooks begin and blocks new ones until the
global clear finishes. Archive, preparation, lifecycle, and callback execution
retain that boundary until their underlying threads finish, even after repeated
request cancellation. Work still queued in a thread executor is cancelled before
it starts; running work is drained rather than treated as stopped when its awaiter
is cancelled. The source sync executor is stopped and joined before the
snapshot is taken. Existing full-clear boundaries continue to block runtime
commands, scheduler claims, tool execution, channels, and plugin ingress, so
there is one composed deletion transaction rather than an independent plugin
clear path.

The runtime command queue's shared clear generation is the only generation
authority. `message_queue.db` stores a plugin-specific applied checkpoint; it is
not a global clear completion ledger. The API advances this plugin checkpoint
only after every plugin/source hook, every other global store, and
diagnostic-log erasure complete. Source collection restarts in a paused state, the checkpoint is
written, and only then is job claiming released, so collection cannot recreate
content before durable completion exists. The checkpoint is not advanced on
hook failure, cancellation, a later global-clear failure, incomplete log
erasure, or source executor recovery failure. In those cases collection stays
stopped. A later
successful retry in the same process may resume it. After a process restart,
the plugin lifecycle detects a pending shared generation and blocks later
source, channel, scheduler, and ingress startup. It deliberately does not replay
only plugin hooks and then claim that a possibly interrupted cross-store clear
finished. Hooks are still required to be idempotent for the full-clear recovery
owner that replays the complete transaction.

The SDK context includes runtime paths, plugin and optional source identity, and
a recursively immutable settings snapshot. Its policy is local-only deletion:
hooks remove plugin-owned user content and pending/derived artifacts while
preserving package files, settings, credentials, connected accounts,
permissions, and source progress. Remote deletion or account revocation is not
part of this lifecycle.

### Sideload Package Boundary

Installing a plugin from a local archive is a two-step, single-upload flow:

1. the desktop uploads the archive once to `POST /api/plugins/install/candidates`
2. the backend writes it to a server-owned path, checks the archive and manifest,
   and returns a short-lived candidate id, the uploaded-file digest, and the
   canonical digest of the complete extracted package
3. the consent surface shows the declared access from that candidate
4. confirmation starts a job with the candidate id and the same uploaded-file
   digest; the candidate can be claimed only once, and installation repeats
   extraction and requires the complete-package digest to remain identical
5. cancellation, expiry, install completion, and install failure remove the
   backend-owned candidate files

The original upload filename is display metadata only and never selects a
filesystem destination. Candidate records live for at most 15 minutes. The
desktop upload boundary accepts at most 8 MiB of compressed data. One process
keeps at most 16 upload reservations or candidates in total, and registered or
claimed candidates hold at most 64 MiB of archive data. Reservations and
candidates expire without requiring another request. If a timer fires before
the wall-clock deadline, it re-arms for the remaining duration so clock adjustments
or early wakeups cannot leave an abandoned upload indefinitely retained.

Archive inspection and installation use the same extraction policy. Only
regular files and directories are accepted. Links, special files, absolute or
traversing paths, duplicate or cross-platform-conflicting paths, ambiguous
package roots, and multiple manifests are rejected. A package must contain
exactly one `plugin.toml`, either at the archive root or inside one sole
top-level directory. The extractor accepts at most 4,096 entries, 64 MiB per
file, and 256 MiB in total expanded file data, with separate bounded handling
for compressed TAR streams and extended metadata. `plugin.toml` has a separate
256 KiB limit. Archive inspection and installation share one dedicated,
process-wide worker so expanded archives cannot multiply disk usage or occupy
the application's general background worker pool.

Plugin ids and dependency ids are limited to 1–64 lowercase ASCII letters,
digits, hyphens, or underscores. Python entry module and class names must each
be one plain Python identifier. Install destinations are resolved and verified
to remain inside the user plugin root, including when symbolic links already
exist on disk. Names that collide with the split plugin index or portable
device-file names are reserved.

Inspection validates package structure, manifest fields, icons, and declared
access. It does not prove what arbitrary plugin code will do. A sideloaded
package remains disabled and untrusted after installation; code is loaded only
after an explicitly authorized setup action or connection enable. The untrusted installation metadata,
reviewed access, and complete-package digest are persisted before the package
directory becomes visible to startup scanning. The digest covers every
distributed regular file's normalized relative path and content. File
permissions are enforced by extraction policy instead of entering the digest,
because desktop filesystems do not preserve one portable executable-bit model.
The framing, source and installed profiles, portable path rules, and streamed
digest builder are owned by `magi_plugin_sdk.package_identity`; registry
publishers and the host must reuse that contract instead of implementing local
variants. `PackageFile.executable` remains publication metadata and is excluded
from the content identity, while version-history validation separately binds
the sorted executable-path set for each published version.
Installation staging lives outside plugin scan roots, and discovery
ignores hidden transaction directories as a second startup guard. Sideloading
never replaces an existing or host-reserved package with the same id. If
installation or persistence fails, the new package, temporary data, runtime
state, and partial configuration are rolled back together.

Sideloaded and local-directory packages must be self-contained at the Magi
package layer. A non-registry package with a non-empty `depends_on` declaration
is rejected during inspection or before staging, because a single uploaded
archive has no reviewed registry snapshot that can bind the identities of
separate library packages. Ordinary third-party Python packages remain
supported through the hash-locked `dependencies` / `requirements.lock` flow.
Supporting multi-package sideloads in the future requires a separate contract
that reviews the complete package graph and commits it atomically.

Dependency locks accept only ordinary package requirements pinned to one exact
version with SHA-256 hashes. Direct URLs, local paths, installer directives,
version ranges, and source builds are rejected in the normal install path;
dependency installation uses prebuilt wheels only. A manifest may declare at
most 128 dependencies. A lockfile is limited to 1 MiB and 1,024 entries, while
the temporary installer workspace plus the published plugin-local dependency
directory are limited to 256 MiB and 50,000 filesystem entries. Downloads do
not use pip's shared cache, subprocess output is retained only as a bounded
64 KiB tail, and installation runs from a host-owned working directory with
plugin-controlled Python startup paths removed from the environment.

One registry workflow shares an additional 512 MiB, 100,000-entry, and
10-minute budget across all extracted source trees and dependency-install
output for every package in its closure. Each extracted package is charged
before the next package is prepared. The remaining workflow deadline is passed
into repository downloads and dependency subprocesses; a timed-out dependency
process is terminated rather than left running. At most eight install
workflows may be active process-wide, and the same target package may have only
one active workflow.

Package copying, archive checks, and dependency preparation run outside the
runtime lifecycle lock in bounded workers. The final identity check, directory
publication, configuration change, scan, load, and rollback form one short
serialized commit. If the target package or any dependency identity changes
while preparation is running, the commit is rejected without publishing the
prepared package. Archive operations remain single-file, while ordinary
package preparation is limited to two concurrent workers.

Scan, final install commit, uninstall, enable, disable, reload, and settings
changes cannot interleave their lifecycle state transitions. Async product routes
also dispatch plugin metadata reads, settings target resolution, and response
projection to bounded workers: a read that waits for the lifecycle lock must not
block the Python event loop or its health probes. Resolving a disabled connection's
settings can start its setup worker, so it uses the serialized lifecycle lane.
Thread work preserves the caller's context, including its requested UI language.
The package metadata index is authoritative. Account settings exist only in
the connection store; orphaned per-package files are never read or migrated.
Package deletion preserves transactional rollback of the host configuration.

This file-install boundary is not an external data-ingestion API. A future
browser extension or collector must still use its own paired, revocable
capability and source-specific ingestion contract rather than reusing plugin
installation or the desktop WebView credential.

## Marketplace Registry Distribution

The public marketplace registry is authored in the external `magi-plugins`
repository, but the runtime default reads the current `registry.json` directly
from GitHub:

- `https://raw.githubusercontent.com/asukaonly/magi-plugins/main/registry.json`

The mutable `main` index deliberately avoids a long-lived CDN cache so newly
published plugin metadata, including packaged icons, becomes visible within
the host's five-minute registry refresh window.

The host keeps a five-minute memory cache and a durable offline fallback, so
normal marketplace browsing does not issue one raw-file request per surface.
Operators can still override the URL with `plugins.registry_url` or add backup
index mirrors via `plugins.registry_fallback_urls` for internal mirrors, staged
registries, or future cache-invalidation-aware CDN endpoints. Only the canonical
official registry URL (`DEFAULT_REGISTRY_URL`) paired with the official
repository URL may grant official authority; fallback third-party index mirrors
never escalate to official status.
An index response is limited to 4 MiB and 4,096 entries. Remote index reading
has a 60-second end-to-end network deadline in addition to per-operation HTTP
timeouts, so a slow byte stream cannot hold the marketplace request forever.
The durable cache is an envelope bound to its exact primary registry URL,
serving URL, and schema version (`3` for registry v5). Legacy caches and caches
written by another registry URL are ignored.

Plugin downloads prefer each entry's per-plugin `archive_url` (with optional
pre-extraction `archive_sha256` verification) and fall back to repository
archives served from non-API archive hosts (`archive_urls`, deriving
`codeload.github.com` for GitHub repositories instead of rate-limited
`api.github.com` tarballs) on transport or HTTP failures. Regardless of download
transport, the host always verifies the extracted package tree against the
entry's immutable `package_sha256`.

First-context and empty-source recommendations reuse this same registry client
and cache rather than maintaining a separate catalog connection. When neither
the remote index nor the disk cache is available, the installable-source API
reports an installed-only catalog so product surfaces can keep local plugins
usable while explaining that the marketplace is temporarily unreachable.

## Plugin Ingress Events

Some plugin-backed capabilities depend on local host events that are produced outside the Python plugin package itself.

The current host-side ingress flow is:

1. a local producer such as the Tauri desktop shell appends an event into `runtime_trace.db.plugin_ingress_events`
2. the runtime worker claims pending ingress events through the shared `PluginIngressProcessor`
3. the processor routes each event to a plugin-owned handler by `(plugin_target, event_type)`
4. the handler reduces the raw ingress event into plugin-domain state or normal runtime outputs such as `L1` events

Important rule: `plugin_ingress_events` is an append-only fact log for observed local events. It is not a replacement for the runtime command queue and should not be used for API-to-runtime control flow.

### Tool Registry

The official `core-tools` plugin contributes bundled capability tools.
The host registers control tools separately. Both use the same registry,
authorization and invocation service.

#### Local File Reply Boundary

When a plugin wants the assistant to send back local files such as photos, keep the ownership split explicit:

- source plugins own domain resolution and selection
- the host runtime owns chat attachment import, persistence, and display

Current flow:

1. a source plugin returns compact `asset_refs` and records its source-owned resolver tool when later resolution is supported
2. a follow-up turn calls the recorded source resolver to obtain current local file paths or source evidence
3. the host-owned `prepare_chat_attachments` tool imports those files into managed chat attachment storage for the active turn
4. the assistant response persists `attachments` payloads and the frontend renders them like other chat history attachments

For follow-up turns, tool results may also return an `assistant_payload` object. The host runtime persists that object into the assistant message payload after sanitization. The current reusable host contract is:

- `asset_refs`

These references are intended for reply-turn reuse, not direct frontend file access. Source plugins may include candidate identifiers, event ids, source item ids, capture timestamps, and original names, but the host runtime should strip raw local file paths before reinjecting the payload into LLM context or reply-context summaries.

For historical recall, a plugin may implement `build_recall_artifacts(*, source_type, events, query, query_mode)` to return `entity_refs` or `asset_refs` for the displayed evidence. The host sends the optional callback to the plugin worker asynchronously after ranking and pagination. Only events from its declared source and matching connection with a versioned evidence reference are eligible. Set `resolver_tool` to the local name of a tool the plugin provides. The host binds the name to the originating connection so a follow-up can resolve the asset there. A failed callback leaves the ordinary memory findings available. Memory and chat retain persistence ownership.

Plugins return resource identities, never desktop session credentials, private
resource tickets, or directly renderable local file URLs. The host performs the
final import or private-resource ticket exchange and keeps those temporary
grants out of plugin state. Browser extensions and external collectors likewise
require a separately paired, revocable ingestion capability; they do not share
the Magi WebView credential.

This boundary keeps source-specific metadata layouts out of the chat domain and avoids treating raw local file paths as the long-lived chat protocol surface.

### Source Registry

A `Source` is an ongoing data-collection contribution. Its `source_id`
identifies the contribution, `source_type` describes the semantic category,
and `connection_id` identifies an account, folder, or independently
configured instance. The host scopes external registration IDs by connection
and preserves the package-declared ID as `metadata.local_source_id`. A
semantic source type alone cannot select an account.

`Plugin.get_sources()` returns `(source_id, source_instance, SourceSpec)`
tuples. Sources are registered into `SourceRegistry` with:

- source instance
- `SourceSpec`
- owning `plugin_id` and explicit `connection_id`

The host resolves contributions from `SourceRegistry` for source status and
scheduling. Timeline builds its views from retained memory events.

For each output the ingestion gateway awaits one
`Source.prepare_ingestion_metadata` call, both in process and across the
worker boundary. The frozen `SourceIngestionMetadata` carries the version
fingerprint, optional idempotency key and L2 policy, and both localized labels.
A host reservation supplies its own key. Identity and policy helpers run
inside the source. The projection renderer uses only resolved data. A missing
or malformed result fails before memory commit and event publication.

An enabled connection publishes its source catalog even when an individual source's `enabled` switch is off. Connection enablement controls all registered contributions; a source switch controls only that source, preserving sibling sources in the same connection.

The authoring contracts and host registry live in:

- [SDK sources.py](../sdk/src/magi_plugin_sdk/sources.py): `Source`, `PullSource`, `SourceSpec`, `SourceSyncContext`, `SourceOutput`, and `SourceOutputMetadata`
- [Host sources.py](../backend/src/magi/plugins/sources.py): `SourceRegistry` and registered contribution ownership

#### First-Context Activation Metadata

The onboarding first-context panel reuses the same activation flow as Settings, but
it may need a lighter initial sync than the long-term source defaults. Plugins can
declare a first-run item cap under
`activation_flow.first_context.max_items_per_sync` and other first-run-only
settings under `activation_flow.first_context.settings_overrides`. The host
frontend applies them only when the shared install/connect panel is opened from
first-context onboarding. The item cap defaults to 200 when a plugin omits it;
that value is a safety fallback rather than a plugin policy. Without other
overrides, the host preserves the user's submitted activation settings instead
of special-casing plugin ids. Source scheduler mode and interval are explicit user
choices: they remain available during first-context setup, and submitted values
take precedence over metadata overrides. The dialog requires confirmation before
creating a connection even if every other field has a default.

Plugins that should be offered during onboarding opt in through
`suggestion_descriptor.surfaces.first_context`, which owns the order, rationale,
and the initial read scope shown in the connection dialog. App lists use the
manifest description to explain which records the plugin provides. Empty-source recommendations use the corresponding
`suggestion_descriptor.surfaces.empty_state` declaration. The host groups
siblings by suggestion category and does not own plugin-specific names, icons,
copy, or recommendation lists. The explicit `/api/plugins/source-catalog` browse
endpoint instead lists all source packages without category suppression. It
preserves unavailable entries with their availability reason, uses installed
manifest metadata in preference to registry metadata, and keeps packages without
onboarding activation metadata discoverable for later setup. This endpoint
retains the same official-registry authority restriction on device probes.
The onboarding UI filters this catalogue to available and connected entries,
including connections completed in the current session. Unsupported, missing,
unverified, and Settings-only entries are not onboarding choices.

Uninstalled suggestion candidates retain the registry snapshot's source
authority. Only candidates from the canonical official registry may run
descriptor-provided local availability checks or appear proactively. Custom
registry entries remain visible for manual review in Marketplace, but suggestion
surfaces never execute their file, executable, or application probes. Installed
plugins use their persisted local manifest and the normal installed-package
availability path.

The first conversation prompt uses recent L1 evidence by event timestamp. Import
time is not a substitute for source time when the event already has a real
timestamp, so a newly imported historical photo or history item should not appear
as first-contact context solely because it was just backfilled.

#### One-Shot History Imports

Plain Markdown history import is host-owned because file selection, durable
per-file inclusion, preview, authorship confirmation, progress, retry, deletion,
first-contact use, and memory governance must remain consistent. The generic
Markdown path accepts personal writing only and treats each file as one authored
document; it never infers chat messages or participant identity. The same host
flow is available during onboarding and later under Memory → Sources. That page presents completed or
active imports in a separate, secondary history-import section rather than in
the ongoing source ledger. It is not modeled as a Source contribution: an import has a
bounded input, an explicit user confirmation, and a completed lifecycle rather
than an ongoing polling schedule.

Platform-specific chat import plugins use the `history_importer` contribution.
Each importer declares its accepted file extensions and export-help URL, then
adapts one known export format into independently selectable sources containing
stable session, message, speaker, source-order, parent-message, and timestamp
semantics. Importers are parser-only: they must not write memory, decide which
participant is the user, invoke an LLM to guess archive structure, or own preview,
progress, retry, or deletion. The host validates the selected paths, renders the
normalized preview, asks the user to identify their own participant, assigns
memory authority, and owns durable/idempotent handoff. An importer package may be
grouped visually with a related live source, but one-shot archive import and
continuous polling remain separate contributions and lifecycles.

External history parsers return the same SDK result to the worker. The host
pulls a dedicated `parse` stream under a single 60-second deadline. Each pull
fits the negotiated frame budget (at most 4 MiB), including its envelope and
binary encoding. Records can span frames. The receiver verifies ordered chunks,
source and record counts, text budgets, the SHA-256 trailer and end of stream
before returning a result. The normalized JSON lines also have an aggregate
320 MiB transport cap. Limit failures are distinct from an empty month range.
The host closes the stream on cancellation or failure and never persists an
incomplete response.

Raw participant identifiers are not host identity keys. The default contract
scopes them to one source, and the host persists an opaque namespaced identity.
An importer may opt into export-global participant scope only when its official
format guarantees that identity across all returned sources. Source kind is
persisted explicitly, and platform adapters cannot claim host-reserved document
author identities.

Importer execution is bounded by the host rather than trusted to run inside the
memory-clear boundary. The host fingerprints the complete selected input before
and after parsing, rejects a selection that changed while it was being read,
runs both synchronous and asynchronous parsers in worker threads, applies a
deadline that also covers waiting for one of two parser slots, validates bounded
normalized output, and only then enters the governed memory operation to persist
the preview. Timeout or request cancellation does not stop Python thread work,
so the host retains that slot until the real worker exits instead of admitting
an unbounded queue of replacements. The worker performs a known-schema budget
walk before deep output validation, rejecting aggregate source, record, warning,
or text limits without first expanding the complete plugin object graph on the
service loop. Shutdown advances a host lifecycle generation before a bounded
worker drain, so a late parser result cannot create a preview after its owning
service has stopped. A parser thread remains cooperative. External parser
execution is isolated in the supervised worker, whose own invocation deadline
and cancellation grace period still apply.
Repeated previews of the same snapshot resolve atomically to one active job.

The bounded preview contract keeps up to 5,000 normalized sources selectable
and renders them in UI pages; it never silently truncates or chooses a subset on
the user's behalf. Record count and normalized text size remain separately
bounded, so a high source count does not expand the host's total memory budget.
Exports beyond the bounded complete-preview contract fail explicitly. A future
larger-scale path must be host-owned cursor or page scanning with durable
selection, rather than adapter-owned sampling.

For chat sources, `source_order` is authoritative within each returned session.
The host uses each session's maximum event time to choose recent sessions for the
quick stage, maps `source_order` to `session_seq`, imports a bounded forward
prefix, and continues the remaining records in that order. L2 batches preserve
the same sequence. Provider timestamps remain evidence and may rank separate
sessions, but a regressing timestamp never reverses turns inside one
conversation. Non-chat documents retain event-time ordering.

Stable message identity supports later exports that append messages to an
already imported conversation. Once any message from a session has entered
memory, its existing stable message-key sequence is an immutable prefix. An
export that inserts, removes, or reorders earlier messages is not merged in
place, because doing so would leave previously persisted L1 sequence metadata
ambiguous. The product asks the user to delete the earlier import and import the
new complete archive instead. The host makes that replacement actionable rather
than cosmetic: deleting the final confirmed membership performs cross-layer
cleanup and removes the import-owned replay barriers, memberships, orphaned
source plaintext, and sensitive job payload before the next explicit import.
This narrowly scoped replacement policy does not weaken permanent replay
barriers used by ordinary memory forgetting.

The first supported platform adapter reads official ChatGPT data-export ZIP or
conversation JSON files. It linearizes only the archive's declared active branch,
keeps each conversation independently selectable, and degrades unsupported
non-text content with warnings rather than inventing text or relationships.

### Channel Registry

Channels are bidirectional messaging adapters that connect Magi to external platforms (e.g. Telegram).

A plugin contributes a channel by implementing `get_channel()` and `get_channel_fields()` in its `Plugin` subclass. The channel lifecycle module discovers channel plugins from `PluginManager` and starts/stops them as part of the runtime lifecycle.

Every channel declares one inbound clear strategy. Host-internal delivery uses
`internal`; external platforms with trustworthy provider event times use
`provider_time`; polling platforms that can replay backlog without trustworthy
event times use `durable_cursor`. Every external channel implements the SDK
inbound clear boundary. Entering it is strictly local-only: pause ingress, clear
buffered events and transport message maps, and durably record the requested
host generation without contacting the provider. Provider-time channels can
resume after the boundary. Cursor channels remain paused until a background
reconciliation advances remote backlog and marks that generation applied. The
host runs local preparation after advancing its generation and before deleting
conversations, and repeats missed preparation per channel before startup.
Failure during an active user clear aborts it; startup failure disables only the
affected channel. Inbound capture carries the channel type, stable polling
stream ID, and exactly one matching proof. All later host mutations revalidate
the durable generation.

Channel contributions have their own settings surface in the frontend under "接入渠道 / Channels", following the same expandable sub-nav pattern as sources.

## Source Memory Integration

### Data Flow

Source outputs flow through the memory system via the following chain:

```
Source.build_output(item)     -> SourceOutput (activity, narration, provenance)
Source.extract_metadata(item) -> SourceOutputMetadata (entity hints, tags, relations)
Host projection renderer          -> L1 content + timeline title/summary + embedding head
IngestionGateway.ingest()         -> MemoryEvent with metadata_json
L1 EventStore                     -> persisted fact event
L2 Pipeline                       -> cognition (graph, entities, assertions)
```

### SourceOutput

`SourceOutput` is the domain-neutral output produced by all sources:

- `source_type`: semantic data category, not an account or contribution ID
- `source_item_id`: stable item identity within the source; the host scopes accepted revision identities to the connection and contribution
- `activity`: source-owned semantic truth (`source`, `action`, optional `object`, optional `qualifiers`)
- `narration`: source-owned factual narration (`body`, optional `title`)
- `content_blocks`: auxiliary content anchors for downstream processing
- `tags` / `entities`: classification
- `provenance`: source metadata such as `source_id` (the contribution ID), domain, and visit ID; host ingestion adds the connection and revision evidence
- `domain_payload`: extra structured data for downstream consumers

`domain_payload` may include source-level cognition hints such as `promotion_key`.
For high-volume passive sources, `promotion_key` should identify the stable
aggregation unit (for example, a browser domain) so L2 batching and derived
assertion rules can evaluate repeated evidence instead of one-off events.

`domain_payload.source_facets` is the preferred contract for source-owned
structured recall keys. It is a list of small field objects:

- `name`: stable facet name such as `photo.location_name`, `browser.domain`,
  `music.artist`, or `music.play_count`
- `text`: optional exact text value for lookup
- `numeric`: optional numeric value for counting or summing
- `timestamp`: optional source timestamp
- `json`: optional compact structured payload when text/numeric/timestamp are
  insufficient

Plugins should emit facets only for stable source facts that can be rebuilt from
the source item or plugin cache. The host owns the `L1` facet index and the
query-side expansion logic; plugins should not import memory internals or decide
whether a total-count claim is safe.

Source detail uses a host-owned presentation vocabulary. A plugin contributes
facts through the same facets and can implement `Source.object_store` for one
representative image. It supplies no client component, markup, path, remote
thumbnail or executable action.

| Presentation | Declared facets | Image |
| --- | --- | --- |
| Photo | `photo.primary_location` or `photo.location_name`, `photo.count` | `photo` for source, timeline and linked experience members |
| Music | `music.track`, optional `music.artist` and `music.album` | `album_art` from that same revision, for the source card only |
| Browser | `browser.title`, `browser.domain`, `browser.visit_count` | None |

Card titles, artists, albums, domains, primary locations and counts are single
values per revision. Exact repeats are harmless. Conflicting declarations
discard the card, even when punctuation or case normalization would merge the
values for retrieval. Track aliases and location names may repeat with different
values. A primary location takes precedence, and only one distinct location name
may stand in for it. Grouped locations may also be omitted.

`GET /api/memory/l1/source-records` reads active originals through
`PersonalHistory` for one source and optionally one exact connection. Its
continuation is bound to the device, filters and governance state. The page
contains no raw provider metadata or unfiltered count. Each record keeps its
original text and connection identity. Ambiguous, corrected or unsupported
data falls back to text. A single recognized fact family determines the role
of a valid evidence-bound image. If supplied, `media_object.role` must agree
with that family. Standalone images require an explicit `photo` role. An
unknown or conflicting role cannot create a usable image reference. Only
personal photos qualify for timeline clusters, time windows, experience covers
and chapters. The host verifies the presentation and source binding again
after reading bytes. Roles never grant permission to read a source.

The canonical `browser.url` facet serves grouping and retrieval only. To offer a
user-initiated link, supply `domain_payload.browser_navigation.url` separately
from the exact observed visit. This field is not a facet. The host checks HTTPS,
the declared domain or its `www` host and a 4096-character limit. Omit credentials,
explicit ports, fragment parameters and ambiguous targets. Preserve paths, trailing
slashes, queries and fragment routes verbatim. An absent or rejected destination
leaves the record readable without a link. Never reconstruct it from a group key.

The image locator derives from the host-stamped revision described above.
It grants no access by itself. Clients use the existing authenticated timeline
asset flow, which rechecks the original and source authorization when reading
bytes. Never substitute a different account, load a remote album cover or
turn a preview into evidence for a separate event.

Important ownership split:

- plugins own `activity` and `narration`
- plugins may own stable source facets for exact recall expansion
- the host runtime owns final human-facing display text and retrieval-oriented embedding projections
- `L1` does not treat plugin-authored display strings as the source of truth for external activity

The host renders three projections from one `SourceOutput`:

- `L1 content`: canonical persisted event text
- `TimelineEvent.title` / `TimelineEvent.summary`: UI-facing timeline text
- `projection.embedding_head`: compact dense-retrieval hint stored in `MemoryEvent.metadata_json.projection`

The host persists only the minimum stable semantic envelope needed for later filtering and audit:

- `activity.source_code`
- `activity.action_code`
- optional `activity.object_code`
- optional `activity.qualifiers`
- `plugin_id` / `source_id`
- `projection.renderer_version`

Static alias lists or multi-language label tables should stay in plugin i18n resources or the SDK contract, not be duplicated into every `L1` event row.

### SourceOutputMetadata

`SourceOutputMetadata` is extracted separately from the raw source item and carries:

- `entities`: structured entity hints (list of dicts with `mention_text`, `entity_type`, `canonical_name_hint`)
- `tags`: classification/search labels, not fact evidence
- `fact_hints`: preferred source-owned structured facts for L2 cognition
- `relation_candidates`: domain relation projection hints; not a direct L2 persistence API

Entity hints are passed through the ingestion gateway as `structured_entity_hints` in `MemoryEvent.metadata_json`. In the L2 pipeline, these hints are injected into the Phase 1 LLM prompt as **context anchors** — they help the LLM resolve entities to consistent canonical names and types, but are NOT automatically materialized into the entity catalog. Only entities that the LLM independently extracts in Phase 1 output become persisted entities.

`fact_hints` are the preferred L2 structured-fact path. They let the source describe high-confidence SPO-style facts while the host still owns evidence classification, profile allowlists, conflict handling, and persistence. Passive observations should normally emit interaction evidence (`VIEWED`, `LISTENED`, `USED`, `VISITED`) rather than direct preference claims.

The gateway carries domain relations only in `SourceEventEmitted.relation_candidates`.
The host derives structured hints from source entities, explicit `fact_hints` and
filtered relation candidates. Display metadata cannot supply or restore those
hints. An explicit fact takes precedence over a candidate for the same subject,
predicate and object. Both paths require L2 admission.

Tags are never a substitute for fact evidence. A tag, page category, or weak co-occurrence may help search or UI grouping, but it must not be promoted into a user preference unless the source has a stable, explainable signal such as an explicit favorite/subscription list, configuration export, or repeated interaction that is later aggregated by host-owned derived rules.

### Target Semantic Enrichment Contract

The long-term plugin-facing contract should evolve from “entity hints + ad hoc rule edges” into a source-owned semantic enrichment envelope.

Important boundary:

- plugins and sources should expose structured facts through awareness-layer contracts
- they should not import or depend directly on `memory.l2` pipeline internals
- ingestion and `L2` remain the only owners of graph admission, conflict handling, and persistence

The target shape of `SourceOutputMetadata` is:

- `entities`
  Structured entity hints for canonicalization and resolution
- `fact_hints`
  Structured facts supplied by the source integration
- `tags`

Fields declared as `secret` are write-only at the host API boundary. Package,
source-status, and settings-action responses return `***` for configured values
and never return the stored value or a secret default. Submitting `***` keeps
the stored value, a non-empty value replaces it, and an explicit empty value
deletes it. Secret-like setting names receive the same protection even when a
plugin declaration is incomplete.
  Classification labels
- `relation_candidates`
  Domain relation projection hints; L2 cognition uses `fact_hints` and host admission

Recommended `fact_hints` payload fields:

- `subject_ref`
- `subject_type`
- `predicate`
- `object_ref`
- `object_type`
- `fact_kind`
- optional `origin_mode`
- `confidence`
- `observed_at`
- optional `evidence_text`
- optional `attributes`

Recommended `origin_mode` values:

- `source_explicit`
- `source_structured`
- `heuristic`
- `llm_inferred`

When a fact depends on page or payload shape, plugins should put the strongest stable discriminator under `attributes`. For browser-style integrations, `attributes.page_kind` is the preferred field for distinguishing:

- creator / profile / channel pages
- content detail pages
- subscription or follow list pages

The intent is that plugins provide what they know with high confidence, while runtime layers decide whether that fact becomes:

- a persisted rule-backed graph candidate
- a structured hint only
- or a rejected candidate

Plugins can also contribute `ExtractionProfileSpec.derived_assertion_specs` for host-owned graph-derived assertions. These specs do not let plugins write assertions directly. They declare how accumulated graph evidence can be aggregated later, and the host validates predicates, assertion families, trait namespaces, source types, source tiers, and conflict behavior before writing any assertion.

#### Ownership Model

Deterministic extraction should be owned by the source or modality that best understands the raw payload:

- browser history integrations understand URL, host, page type, and account/profile pages
- calendar integrations understand organizer, attendees, and meeting locations
- photo and media integrations understand EXIF, album structure, capture time, and GPS
- map / POI integrations understand venue identities and normalized location metadata

This avoids pushing source-specific parsing into `L2` itself. `L2` should consume a normalized semantic contract, not a growing collection of source-private parsing rules.

#### Plugin-Facing Constraints

Plugins may emit facts for stable object topology or user interaction evidence, but they should be conservative about preference facts.

Recommended interpretation by `fact_kind`:

- `public_topology`
  Stable object-side structure such as platform presence or geographic containment
- `interaction_evidence`
  User-side evidence such as viewed, visited, used, or followed
- `stable_preference`
  Explicit preference only when the source itself is semantically strong enough to justify it

For passive sources such as browsing history, plugins should prefer:

- `VIEWED`
- `USES`
- `VISITED`
- `FOLLOWS` only when the page or payload clearly represents an account / profile / subscription relationship

Runtime admission may further tighten these facts by combining `fact_kind`, `predicate`, `origin_mode`, and source-specific attributes such as `page_kind`. Plugins should therefore emit the strongest available provenance rather than assuming every `fact_hint` will become a persisted graph edge.

They should not emit `LIKES` or `DISLIKES` unless the upstream source is explicit enough to justify a stable preference fact.

#### Internal-Only Graph Semantics

Some graph concepts are required for correct retrieval and constraint handling but should remain system-facing rather than LLM-facing.

Current target examples:

- internal type: `presence`
- internal predicates:
  - `PRESENCE_OF`
  - `ON_PLATFORM`
  - `LOCATED_IN`

Plugins should normally provide these through structured hints. They remain part
of the single canonical registry, while extraction profiles may exclude them from
model extraction and allow them only for source-owned structured hints. Internal
topology predicates must not be exposed as ordinary free-form relationship choices.

See also:

- [memory-system-design.md](./memory-system-design.md)

### L2 Projection Batch Policy

Sources can influence how durable L2 projection jobs are grouped for worker
execution by returning an `L2BatchPolicy` from `l2_batch_policy(output)`:

```python
@dataclass(slots=True)
class L2BatchPolicy:
    owner: str | None = None
    max_events: int | None = None
    max_estimated_tokens: int | None = None
    max_wait_seconds: int | None = None
```

- `owner`: stable key for durable projection grouping. Chrome history uses `chrome_history:{profile}:{domain}` to batch by site rather than mixing all browsing into one execution group.
- `max_events`: preferred batch size for this source (e.g., Chrome uses 20 instead of the global default 12).
- `max_estimated_tokens`: optional token cap per execution batch.
- `max_wait_seconds`: how long an underfilled bucket may wait before it becomes ready.

These values are advisory. L2 remains the final owner of batching decisions: it
first claims durable projection rows, then decides how already leased work is
grouped under backpressure and when a forced projection flush may bypass waiting.
The policy cannot enqueue a raw event or create an in-memory ingestion path.

Conversation events with a session are grouped by session. Events without a session are grouped by
normalized source, optional plugin owner, and user together. A plugin owner therefore refines a
source batch; it never replaces source or user isolation. Every event in a flushed batch keeps its
own evidence policy and structured hints, even when multiple events share one owner bucket.

The ingestion gateway propagates these hints into `MemoryEvent.metadata_json` as
`l2_batch_owner`, `l2_batch_max_events`, `l2_batch_max_estimated_tokens`, and
`l2_batch_max_wait_seconds`. After L1 commit has created a durable projection row,
the L2 worker reads them while grouping claimed, leased projection jobs.

### Extraction Profiles

Each event source is mapped to an `ExtractionProfile` that constrains Phase 1 extraction, host materialization, and optional summary wording:

```python
@dataclass(slots=True, frozen=True)
class ExtractionProfile:
    profile_id: str
    source_types: frozenset[str]
    event_types: frozenset[str]
    allowed_entity_types: frozenset[str]
    allowed_predicates: frozenset[str]
    structured_allowed_entity_types: frozenset[str] | None
    structured_allowed_predicates: frozenset[str] | None
    materialize_unreferenced_entity_hints: bool | None
    allowed_assertion_families: frozenset[str]
    allowed_assertion_traits: frozenset[str] | None
    allow_graph: bool
    allow_assertion: bool
    extraction_instructions: str | None
    derived_assertion_specs: tuple[dict[str, Any], ...]
```

Key fields:

- `allowed_entity_types`: LLM-extracted entities with types outside this set are filtered out before catalog registration.
- `allowed_predicates`: LLM-extracted graph edges with predicates outside this set are dropped.
- `structured_allowed_*`: allowlists for source-owned structured hints. Each omitted list inherits its model-facing counterpart. An explicit empty list permits no values. Grounded model claims use the model-facing lists even when structured hints have different permissions.
- `materialize_unreferenced_entity_hints` controls whether a structured entity hint can enter the catalog and Phase 1 context without a same-event graph reference. Passive external activity defaults to deferring these hints. An authoritative catalog plugin can opt in with `true`. Type and passive display-text checks still apply.
- `allow_assertion`: master switch for direct Claim-to-Assertion materialization from this profile. Host-owned graph-derived rules remain separate and must be declared through `derived_assertion_specs`.
- `allowed_assertion_families`: canonical assertion families this source may materialize or derive. Current families are `stress`, `mood`, `engagement`, `trigger`, `relationship_shift`, `group_atmosphere`, `public_sentiment`, `identity_profile`, `communication_profile`, `preference_profile`, `interest_profile`, `project_profile`, `goal_profile`, `routine_profile`, and `state_profile`.
- `allowed_assertion_traits`: optional exact or namespace allowlist (`music.*`) for assertion trait names.
- `source_types`: normalized event sources routed to this profile.
- The SDK accepts general `extraction_instructions` and a more specific `phase1_instructions`. The registry selects the nonblank Phase 1 value when supplied and stores only the effective `extraction_instructions`. Authorship guidance is applied when resolving the event.
- `derived_assertion_specs`: plugin-declared graph-derived assertion specs. The host compiles these into validated rules and runs them in the L2 derive schedule; plugins never bypass assertion lifecycle, source-tier, or conflict protection.

Assertion families and assertion trait/schema identifiers are assertion-only. They must not be emitted as graph predicates, graph object refs, or concept nodes; graph admission validates this boundary before persistence. `preference_profile` covers explicit affinities and tastes, while `interest_profile` covers attention and interests; `routine_profile` covers repeated behavior rhythms and habits. Family policy is host-owned and determines default lifecycle/decay, snapshot placement, and value-localization expectations. Trust and governance decisions remain source-tier controlled, so plugin-derived inference cannot overwrite user-authored assertions.

Profile mapping uses the normalized event source. Source-specific profiles are contributed by loaded plugins through `Plugin.get_extraction_profiles()` using the SDK `ExtractionProfileSpec` contract. The host owns ontology, schema validation, prompt assembly, and final write guards. Profile IDs use the `source.*` namespace for external/source-specific events so they are not confused with the product Timeline surface. External sources without a matching plugin profile use `source.default`. The host adds passive-activity entity guidance to both default and source-specific profiles for external-authored activity.

The packaged `backend/configs/l2_extraction_profiles.yaml` owns the five
host profiles for chat, onboarding, imported documents, imported chat and
unmatched external activity. A missing or invalid host policy fails loading.
Plugins declare their own sources through the SDK. They cannot replace a
host profile. Invalid source declarations are skipped individually.

Plugin-contributed profiles include examples such as:

- `source.chrome_history` - selective entity types, no assertions, detailed extraction instructions
- `source.git_activity` - software/project focused
- `source.screen_time` - software/activity focused

### Entity Quality Controls in L2 Pipeline

The L2 pipeline applies several quality controls beyond extraction profiles:

- **Type filtering**: entities with types not in `allowed_entity_types` are rejected at registration time.
- **Alias validation**: `_is_valid_alias()` rejects generic platform names (like "抖音", "YouTube") as aliases for non-software entities, and filters out very short aliases for long canonical names.
- **Cross-type entity resolution**: when type-scoped alias resolution fails, the pipeline tries cross-type resolution against compatible type groups (e.g., `software`/`product`/`technology` are considered mergeable) to prevent type fragmentation.
- **Hint-as-context**: structured entity hints from sources are injected into the LLM prompt but not auto-materialized, keeping the LLM as the quality gatekeeper for entity creation.

## Declarative Settings Contract

Frontend settings do not load plugin-owned React code.

Instead, plugins expose `ExtensionFieldSpec` metadata, which describes a field declaratively.

Supported field types today:

- `switch`
- `select`
- `input`
- `number`
- `secret`
- `path`
- `tags`

Important field attributes:

- `key`
- `type`
- `path_kind` (`file` or `directory`) for a scalar `path` field that should use
  a native picker; array-valued path fields continue to use the multi-directory
  picker
- `label`
- `description`
- `default`
- `required`
- `options`
- `section`
- `surface`
- `order`
- `placeholder`

The frontend consumes these fields through:

- [plugins.ts](../frontend/src/api/modules/plugins.ts)
- [PluginSettingsFields.tsx](../frontend/src/components/settings/PluginSettingsFields.tsx)

## Plugin Settings Resources

Some plugin-backed settings need dynamic runtime data that cannot be expressed as a fixed field option list.

Examples:

- calendar account / calendar-list selection after authorization
- repository pickers for git-backed sources
- mailbox or album selection for source-specific sync scopes

For these cases, plugins may expose read-only settings resources through the backend plugin contract.

The host API remains generic. It does not add per-plugin endpoints.
The API delegates settings reads and settings action sessions to `PluginSettingsService`;
it does not inspect loaded plugin instances directly.

The current shape is:

- plugin hook:
  - `get_settings_resources()`
  - `read_settings_resource(resource_name)`
- host API:
  - `GET /api/plugins/{plugin_id}/settings/resources/{resource_name}`

This keeps plugin-specific logic inside the plugin package while letting the host own routing, auth, and error handling.

## Host-Rendered Custom Settings Blocks

Plugins still do not ship frontend React code.

When a plugin needs richer UI than plain declarative fields, it may declare host-rendered settings blocks in contribution metadata.

Current direction:

- plugin declares a typed block spec such as `resource_picker`
- plugin binds that block to a settings resource name and a persisted config key
- the host frontend maps approved block types to built-in React components

This gives plugin-backed settings more expressive UI without turning the plugin system into a dynamic frontend bundle loader.

The first intended use case is calendar source selection:

- backend plugin resource returns grouped calendars
- host frontend renders a calendar-list picker
- selected ids are persisted into normal plugin settings

## Plugin Settings Actions

Some plugin-backed setup flows require an imperative step rather than a static
field or read-only resource. Examples include QR-code login, OAuth device-code
authorization, or a provider-specific connection test.

These flows use plugin settings actions. The host API and UI remain generic:

- plugin hook:
  - `get_settings_actions()` declares host-rendered actions
  - `start_settings_action(action_id, session_id, field_values)` starts a session
  - `poll_settings_action(action_id, session_id, field_values)` polls a session
  - `cancel_settings_action(action_id, session_id)` cancels a session
- host API:
  - `POST /api/plugins/{plugin_id}/settings/actions/{action_id}/start`
  - `POST /api/plugins/{plugin_id}/settings/actions/{action_id}/sessions/{session_id}/poll`
  - `POST /api/plugins/{plugin_id}/settings/actions/{action_id}/sessions/{session_id}/cancel`

The plugin owns protocol details and temporary provider state. The host owns
session ids, routing, status polling, generic QR-code rendering, and optional
persistence of plugin-returned `settings_updates` when the action spec sets
`persist_settings_on_success=True`.

Core Magi code must not add provider-specific routes such as a Weixin login
endpoint. A Weixin plugin declares a QR-code settings action; another provider
can reuse the same host surface with its own plugin implementation.

## Plugin Temporal Summary Features

Plugins may also contribute structured temporal-summary features to the host memory system.

This is intended for source-specific aggregation that would be awkward to infer only from raw L1 events.

Examples:

- browsing domain concentration and revisit patterns for browser history
- calendar density and recurring-event distribution for calendar sources
- repository focus shifts for git activity

The boundary is:

- plugins provide structured features and summary hints
- the host L3 pipeline remains the only component that produces final summary records

The current hook shape is:

- plugin hook:
  - `build_temporal_summary_features(source_type, events, summary_category, period_start, period_end, budget=None)`
- host runtime:
  - loaded plugins are asked for features during temporal summary generation
  - the host may pass only a bounded event pool, not every L1 event in the window
  - `budget` is a `TemporalSummaryFeatureBudget` reporting source-level total, available, selected, omitted, and policy information
  - returned feature payloads are attached to the temporal evidence pack
  - the generic L3 summarizer consumes those features alongside the normal event evidence

Recommended return shape is either a plain dictionary or `TemporalSummarySourceFeatures` from the SDK contract:

```python
def build_temporal_summary_features(
    self,
    *,
    source_type: str,
    events: list[dict[str, object]],
    summary_category: str,
    period_start: float,
    period_end: float,
    budget: TemporalSummaryFeatureBudget | None = None,
) -> TemporalSummarySourceFeatures | dict[str, object] | None:
    ...
```

Feature payloads should include source-local facts such as `summary_lines`, `top_entities`, `top_tags`, `time_buckets`, `representative_event_ids`, `total_event_count`, `covered_event_count`, `omitted_event_count`, and `coverage_ratio`. They should not include unbounded raw records or imply that the plugin saw every event when the budget says the host compacted the window.

The public SDK types live in:

- [contracts.py](../sdk/src/magi_plugin_sdk/contracts.py)

Plugins must not bypass the host L3 store by writing standalone summary records.

This keeps summary generation source-aware without splitting L3 into per-plugin summary pipelines.

## Plugin Display Metadata

Plugin manifests own their visual identity through one of two icon declarations:

- `asset:assets/icon.svg` for a brand or product image packaged with the plugin
- `lucide:<icon-name>` for a generic icon from the host's bundled Lucide library

Registry generation validates packaged SVG, PNG, or WebP files, enforces a
64 KiB size limit, and embeds the safe image as `icon_data` so marketplace and
consent surfaces can display it before installation. Installed-plugin,
suggestion, and source APIs resolve the same file from the installed package.
The frontend renders validated image data or looks up any named Lucide icon;
it does not contain plugin-specific brand mappings.

Display groups follow the same package-owned artwork contract. Each member
ships the shared artwork under `display_group.icon = "asset:assets/group-icon.svg"`.
Registry generation embeds the validated image directly in `display_group.icon`;
the host revalidates that inline data for marketplace responses and resolves
the package file for installed responses. Both lists prefer group artwork,
while entry selection and source rows retain each member's own brand identity.
Install verification compares the registry's embedded group image with the
validated package bytes, preserving the registry-to-package metadata binding.

SVG assets must be self-contained. The registry and runtime reject scripts,
embedded content, event handlers, external references, entities, and URL-based
styles. Asset paths must stay inside the plugin package and cannot be symlinks.
The backend revalidates every registry-provided inline icon before returning it
to Marketplace or suggestion clients: data must be strict base64, decode to at
most 64 KiB, match PNG or WebP magic bytes, or pass the SVG sanitizer. Text icon
fallbacks accept only a short lowercase `lucide:<name>` grammar. Invalid icon
data is discarded, with a valid Lucide declaration used as the only fallback.

## Settings Surfaces

The current settings UI is intentionally split between global config and plugin-owned config.

### Global config remains in `configApi`

Examples:

- LLM settings
- memory layer toggles

### Plugin-backed settings now use `pluginsApi`

Examples:

- per-connection enable / disable and per-package reload
- per-source settings within a connection
- per-channel settings

Frontend surfaces:

- [Settings.tsx](../frontend/src/pages/Settings.tsx)
- [PluginsSection.tsx](../frontend/src/components/settings/PluginsSection.tsx)
- [SourceConnectionEditor.tsx](../frontend/src/components/sources/SourceConnectionEditor.tsx)
- [ChannelsSection.tsx](../frontend/src/components/settings/ChannelsSection.tsx)

## Configuration Persistence

Package integrity, installation source, trust and consent live in
`~/.magi/config/plugins/index.yaml`. There are no per-package settings files or
automatically seeded external packages. Libraries use verified installation
metadata and never own an activation flag or account. Only bundled host code
is trusted by discovery. Registry installation records reviewed package trust;
local and uploaded packages remain untrusted until the user reviews their
capabilities and execution mode and authorizes the current manifest.
Authorization checks the installation record and compares the current
capabilities and execution mode with the consent dialog's snapshot, including
when a rescan occurred while the dialog was open. It does not start code.
The submitted package digest identifies the installation; it does not require
locally edited code to match the download.
Connection settings, enabled state, revision, readiness and opaque credential
references live in `runtime_dir/plugin-connections/state.json`. The host writes
this fresh schema under an interprocess lock using atomic replace and fsync.
Credentials are private host state, never returned in API payloads or field
defaults. Each connection has separate state and resource directories.

`runtime_dir/plugin_sources.db` stores source revisions, retained resources,
accepted checkpoints and L1 receipts. A checkpoint advances only after the
complete batch has confirmed governed memory outcomes. Source deletes retire
source objects; they are not a user-forgetting operation.

Clearing one connection removes retained local content while preserving its
settings, credentials, source progress and previously imported memory.
Disconnecting fences source writes, drains the worker, then removes private
connection state and credentials. Global user-content clearing continues to use
the existing durable clear generation and barriers, including the source store.
No historical plugin or configuration migration is provided.

## API Surface

The unified plugin management API lives in:

- [plugins.py](../backend/src/magi/api/routers/plugins.py)

Current endpoints:

- `GET /api/plugins`
- `POST /api/plugins/rescan`
- `GET /api/plugins/registry`
- `GET /api/plugins/updates`
- `POST /api/plugins/install/candidates`
- `DELETE /api/plugins/install/candidates/{candidate_id}`
- `POST /api/plugins/install/candidates/{candidate_id}/jobs`
- `POST /api/plugins/install/registry/plan`
- `POST /api/plugins/install/registry`
- `POST /api/plugins/install/registry/jobs`
- `GET /api/plugins/install/jobs/{job_id}`
- `POST /api/plugins/{plugin_id}/update`
- `POST /api/plugins/{plugin_id}/update/jobs`
- `DELETE /api/plugins/{plugin_id}`
- `POST /api/plugins/{plugin_id}/reload`
- `POST /api/plugins/{plugin_id}/trust` with the reviewed package digest
- `GET, POST /api/plugins/{plugin_id}/connections`
- `GET, PATCH, DELETE /api/plugins/{plugin_id}/connections/{connection_id}`
- `POST /api/plugins/{plugin_id}/connections/{connection_id}/clear`
- `GET /api/plugins/connections/{connection_id}/settings/resources/{resource_name}`
- `POST /api/plugins/connections/{connection_id}/settings/actions/{action_id}/start`
- `POST /api/plugins/connections/{connection_id}/settings/actions/{action_id}/sessions/{session_id}/poll`
- `POST /api/plugins/connections/{connection_id}/settings/actions/{action_id}/sessions/{session_id}/cancel`

Source status and collection operations use `/api/sources`:

- `GET /api/sources/status`
- `GET /api/sources/today-summary`
- `POST /api/sources/{source_name}/sync`
- `POST /api/sources/{source_name}/flush-state`
- `POST /api/sources/{source_name}/authorize`
- `GET /api/sources/{source_name}/memory-readiness`

Here `{source_name}` is the semantic `source_type`. Sync, flush,
authorization and memory-readiness requests also require an explicit
`connection_id` query parameter to select the account or configured instance.
These are authenticated product routes registered through the public-router
allowlist. Connection updates and deletion require the current
`expected_revision`.

The connection panel reads two distinct counts from memory readiness. First-context
onboarding can start a conversation when the source has visible L1 records.
The memory organization step reports the selected connection's L2 projection
jobs across all syncs. Its total is the sum of completed, outstanding and failed
jobs. L1 records without a projection job do not count as organized. When the
queue drains with failures, the panel shows the outcome and keeps the source
connected. Projection failures use the memory failure-management workflow.

Operational status is owned by the [Sources API](../backend/src/magi/api/routers/sources.py);
the [Timeline API](../backend/src/magi/api/routers/timeline.py) serves downstream read models.

## Built-In And Example Plugins

The current repository includes the built-in `core-tools` plugin package.

Most source and channel examples currently live in the separate `magi-plugins`
repository and are installed as external plugins during development or marketplace flows.

## Operational Rules

Current behavior rules:

- newly discovered external plugins default to `enabled=false`
- external plugins must become trusted before loading
- built-in official plugins may default to enabled and trusted
- disabling a plugin unregisters its contributions from all registries
- reloading a plugin unloads and re-registers all of its current contributions

## Timeline Integration

The plugin runtime directly affects timeline behavior.

Current rules:

- timeline reads the L1 source events for the requested viewport
- source definitions and source settings cards are derived from `SourceRegistry`
- sources may still declare `domain="timeline"` when their outputs should participate in timeline-oriented downstream projections
- per-source settings belong to the explicit connection; semantic source type does not identify an account

Global timeline switches still remain in the root config because they control timeline behavior at the domain level rather than at one plugin contribution.

## Shared Operation Execution

Tools and settings actions are authoring adapters into `PluginOperationRegistry`.
Its invocation uses the existing `ToolInvocationService` and durable effect
ledger. External tools must declare both effects and replay policy. Read-only
replay requires an explicit read-only effect. Register external reads and
writes as separate operations. Only the host can narrow an effect for a
declared read action after hooks have produced the final arguments. Schema
validation rejects remote JSON-schema references.

Actions that time out after possible external effects return `uncertain` rather
than inviting an automatic retry. Progress is persisted through the runtime
trace notification path with the host-issued invocation identity. Settings
resources use the same authorization boundary as read-only operations.

Unloading or replacing a provider invalidates model caches and tool bindings.
The SDK provider protocols define the supported calls. A web search
provider implements `is_ready()` and `execute(WebSearchRequest) -> WebSearchResult`
on an instance bound to its own connection. The request carries only the
effective query and requested result count. The host keeps native service keys,
proxy credentials, recipient selection and process-wide pacing. The response
contains bounded search hits and cannot set tool controls or provider
identity. Model and external-agent providers exchange SDK requests,
results and events.
An external-agent choice is bound to a specific tool registration, provider
registration and active connection revision before permission is evaluated.
The host issues the invocation identity and binds artifact registration,
delivery and cancellation to the current turn. The adapter receives a single
provider. Its stream must implement asynchronous close. A revoked stream
cannot publish a successful result or a patch.

## Plugin Marketplace

External plugins are hosted in the `magi-plugins` repository (`github.com/asukaonly/magi-plugins`).

### Registry

The marketplace index is a `registry.json` object at the repository root. Its
required `registry_version` is `"4"`; clients reject missing, older, and future
contract versions instead of guessing how to interpret them. Its `plugins`
array contains `PluginRegistryEntry` objects:

- `plugin_id` - unique identifier matching the plugin's `plugin.toml`
- `name` - display name
- `version` - canonical `MAJOR.MINOR.PATCH` numeric version
- `package_sha256` - canonical digest of every distributed file in this exact
  plugin version
- `path` - subdirectory path within the repository
- `description` - short description
- `author` - plugin author
- `icon` - packaged asset reference or generic Lucide icon declaration
- `icon_data` - registry-generated, validated image data for packaged icons
- `official` - whether the plugin is maintained by the Magi team
- `contribution_types` - array of declared contribution types supported by the current contracts (`source`, `channel`, `tool`, `skill`, `hook`)
- `capabilities` - user-visible access declarations copied from the plugin manifest
- `kind` and `depends_on` - package-library and plugin dependency metadata when present
- `platforms` - array of supported platforms (`macos`, `windows`, `linux`)

### Registry Authority And Install Consent

Marketplace trust is not self-declared by a plugin package.

- the external registry derives `official` from the maintainer-controlled
  `official-plugins.json` allowlist
- an external plugin's `official = true` manifest value is ignored unless its
  plugin id is in that allowlist
- built-in packages may use their bundled manifest value; uploaded packages are
  always treated as non-official
- the desktop honors unsigned `official` metadata only when both the registry
  URL and normalized repository URL are the built-in canonical pair; custom
  registries and mirrors are always presented as non-official
- registry installs persist the registry-derived value, and installed-plugin
  responses read that persisted value rather than trusting a local manifest

Plugins declare user-visible access under
`[[plugin.permissions.capabilities]]`. The external registry validates each
capability against the shared known set and copies the declaration into
`registry.json`. Every marketplace install and update reviews the complete
installation plan, even when permissions are unchanged. The review shows each
package's own declared access and execution mode alongside its version and
reason for inclusion. Approval is bound to that full plan, and consent is
persisted separately for each changed package; one package's previous consent
cannot authorize another package. Uploaded packages retain their inspected,
single-use candidate approval flow.

The shared review leads with the selected plugin's icon and purpose, not its
dependency order. Onboarding names the connection being added and explains that
it needs a Magi connector. Declared access purposes, network destinations,
host-service scopes, and additional packages' declared access remain visible
before approval. Native execution is disclosed once for the entire plan without
implying that permission declarations confine native code. For plans whose native
packages are all official, this general disclosure lives in installation details.
Any third-party native package, including a dependency, keeps the notice visible
above the purposes. Uploaded native packages always show it, regardless of any
self-declared official flag. Official status comes from the existing verified
registry provenance, not from the display name. Expandable installation
details retain every package's identity, version, inclusion reason, execution mode,
and exact declared scopes. Updates and coordinated upgrades expand those details
by default. Presentation order does not change the approved plan or fingerprint.
Uploaded-package and execution-trust reviews use the same access presentation.
The compact review uses one purpose line per declared capability, with category
labels retained in the expanded details. Spacing and aligned icon columns group
the content; the summary labels the purpose list "Plugin uses". When required, a
subtle filled notice precedes that list. The notice is titled "Before you install"
("Before you enable" for execution trust) so users can distinguish the general
runtime disclosure from a plugin's
stated purposes. It is not an individual permission request or grant control.

Capability declarations describe requested access. A host-issued capability grant
is separate, revocable authority for a scoped callback. Native-code confinement
is determined by execution mode, never by a declaration alone.

### Dependency Integrity

A plugin that declares Python dependencies must ship a generated
`requirements.lock` containing exact versions and hashes. The installer uses
that lock with hash verification and refuses ordinary installation when the
lock is missing. `MAGI_ALLOW_UNLOCKED_PLUGIN_DEPS=1` exists only as an explicit
developer-mode escape hatch and must not be treated as a normal distribution
path.

When an upstream dependency has no wheel, a maintainer may include a reviewed
prebuilt artifact in the plugin's fixed `wheels/` directory. The package digest
covers that artifact and its provenance; the exact wheel hash also appears in
`requirements.lock`. Installation adds only that verified package directory
as a wheel search source and retains `--only-binary=:all:` and
`--require-hashes`. Symlinked directories, links, subdirectories and non-wheel
files are rejected. Source archives are never built during installation or
lockfile checks. Maintainer build recipes, fixed source hashes and licenses
belong outside `wheels/` and travel with the package.

The companion plugin repository regenerates lockfiles, complete-package
digests, and `registry.json` together. Its CI checks all generated outputs for
drift. It also records the digest first published for every plugin id and
version, so changing any distributed file requires a version bump instead of
silently replacing an existing version. The current registry entry must remain
at that plugin's highest published version; it cannot be moved back to an older
release.

### Host Package Dependencies

`depends_on` describes Magi package dependencies and is intentionally narrower
than Python package `dependencies`.

- a user-selected marketplace target must be `kind = "plugin"`
- every package below that target must be `kind = "library"`; a runnable plugin
  can never enter through another plugin's dependency closure
- libraries may depend on other libraries
- cycles are rejected
- one manifest or registry entry may name at most 8 direct package
  dependencies, and the full closure may contain at most 16 packages

The complete closure is resolved from one normalized registry snapshot before
any package is installed. Registry and extracted-manifest fields must match for
every package. The host also requires the canonical digest of every extracted
package to match `package_sha256` before dependency installation or plugin code
loading. It persists the exact registry URL, repository URL, upstream package
digest, and direct-dependency package digests for each installed package.

There is only one upstream package identity: `package_sha256`. The host also
creates a local installation seal after installing hash-locked Python
dependencies. That seal covers the published package plus the complete
platform-specific `.deps` tree and is checked by install, update, reuse and
rollback transactions, not by runtime discovery or execution. It is not a
second marketplace identity: it records the exact local result produced from
the approved package. Python `__pycache__` directories are removed before
sealing and verification; loose bytecode and every source, native extension,
script, and data file remain covered.

Package hashing compares file identity, type, size and modification time across
directory scans and opened handles. Change time is also checked before and
after reading the same handle and between directory scans. On Windows, path
stat reports creation time as `ctime` while handle stat reports change time,
so that field is not compared across the two APIs. Link, reparse-point and
hard-link rejection still applies before reading package content.

The registry snapshot fingerprint identifies the marketplace view and source.
The installation plan adds the requested target, operation, complete dependency
closure and current installed identities, and hashes that complete review as
`plan_fingerprint`. Every install or update requires this plan approval; a
registry-only fingerprint is never accepted. Neither fingerprint is stored as
another package identity. A package digest prevents repository
branch drift from changing approved files, but it is not a publisher signature
if an attacker can replace both the registry and repository. Signing the
maintainer-owned registry remains future supply-chain work.

An installed library is reusable only when all of that provenance still
matches and its full nested library closure remains valid. The same recursive
check runs again under the final lifecycle lock and when a consumer loads after
startup or reload. Concurrent installs that discover the same identical
library reuse it without a second publication. A different library identity
requires a coordinated upgrade reviewed as a complete package graph.

The planner expands a changed library to all installed direct and transitive
consumers. Each affected consumer must have a newer release in the same
verified registry, including packages discovered only through persisted
references. Uninspectable consumers, missing releases, source mismatches or
unverified installed content block the plan before any package changes.
The review shows every package's current and proposed version, reason,
execution mode and declared access, including reused libraries.

Coordinated upgrades claim the full graph, stage and seal all replacements,
then stop active and setup connections. The host revalidates the approved
graph after draining and under the final lifecycle lock before replacing any
files. It preserves connection identities and settings, and retains previous
packages until the entire graph reloads. Failure or cancellation before commit
restores packages, configuration and connections; success after the commit
point remains success even if a late cancellation arrives. A rollback failure
is reported distinctly and retains backups for recovery.

This rollback covers handled runtime failures and cancellation. It does not
provide a durable transaction journal for power loss or a forced host-process
kill during a multi-package replacement.

Before an install decides which packages are already present, it claims the
complete library closure from the approved registry snapshot in dependency-first
order. These process-wide in-flight claims include libraries that another
workflow has just published. Workflows may share a claim only when the plugin
id, registry URL, repository URL, and complete-package digest are identical;
any cross-source or cross-version identity conflict fails before package
preparation begins. A runtime should have one active `PluginManager`; runtime
replacement must cancel or drain install workflows before retiring the previous
manager.

If an install fails or is cancelled, rollback considers only libraries newly
published by that in-flight claim group. The final claimant checks them in
reverse dependency order and removes a library only when its frozen package
generation, persisted provenance, complete-package digest, and dependency
digests still match and no runtime or managed on-disk consumer exists. Normal
runtime cache files do not change the package generation. If ownership,
identity, configuration, or consumer state is stale or ambiguous, rollback
keeps the library rather than risk deleting a package that another workflow
now uses.

Two lower-priority lifecycle gaps remain explicit:

- a hard process crash can leave a provisional library behind because startup
  orphan reconciliation is not implemented yet
- a successful update that stops depending on an old library does not yet
  garbage-collect that newly unused dependency automatically

Uninstall treats libraries as shared, reference-counted packages. Removing a
consumer recursively removes only now-orphaned libraries. Shared and diamond
dependencies remain installed until their final consumer is gone, and cyclic
metadata cannot cause recursive deletion.

Package identity is bound to both ownership and source. Builtins win discovery
conflicts, then the managed user root wins over development scan roots.
Managed packages are discoverable only at the exact
`~/.magi/plugins/<plugin_id>/plugin.toml` path; root manifests, nested
manifests, mismatched directory names, and symlinked packages are ignored.
A marketplace package retains its installation trust while its persisted
source and managed manifest path identify that installation. Startup discovery,
connection loading and shared-library imports check installation metadata;
they do not purge caches, hash the package tree or reject local source and
dependency edits. Restart or reload the connection to use edited code.
Recorded digests describe the installed release, not a claim that current
local files still match it. Capability declarations do not expand recorded
consent: newly requested host access still requires explicit authorization.
This runtime policy does not attempt to detect compromise of the user's OS
account. Install and update transactions still verify approved downloads and
exact reused or replaced packages; changed local files stop those transactions
from silently treating edits as the published release. Distributed source
packages containing dependency directories or bytecode products are rejected.
A same-id package from another scan root cannot inherit its enable state,
settings, consent, provenance, or official status.

Fresh marketplace installs never replace an existing package. Marketplace
updates are accepted only from the exact registry URL and repository that
installed the package, and the advertised version must be newer; switching
registries requires uninstalling first.
Uploaded archives and local-directory installs also never replace an existing
or host-reserved id. Destructive uninstall is limited to exact, non-symlinked
managed package directories. A package discovered through another scan root
must be disabled or removed from that scan path instead of being deleted by
Magi.

### Installation Flow

The [registry transaction](../backend/src/magi/plugins/registry_transaction.py) stages an approved dependency closure. [Package preconditions](../backend/src/magi/plugins/package_preconditions.py) identify the package and its dependencies before publication. The plugin manager drains active connections before a [package swap](../backend/src/magi/plugins/package_publication.py) and [package removal](../backend/src/magi/plugins/package_removal.py) checks managed dependents.

1. Before a marketplace install or update, the frontend requests
   `POST /api/plugins/install/registry/plan` with `plugin_id` and `update`.
   The public router exposes the complete plan without loading plugin code.
2. The user reviews every affected package and grants approval. The frontend
   then starts the job with the returned `plan_fingerprint` and polls its
   `job_id`. The host recomputes the complete plan and rejects changed targets,
   operations, registry content or installed identities. Local archive uploads
   retain their separate single-use inspected-candidate approval flow.
3. The backend job reports `status`, `stage`, `progress_pct`, installer
   messages, and bounded install logs while work continues in the background.
   One log entry is limited to 4 KiB, retained logs to 240 entries and 256 KiB,
   and the terminal error to 16 KiB
4. `PluginInstallService` owns the install or update workflow and delegates registry reads/downloads to `RegistryClient`
5. For registry installs, `RegistryClient.fetch_index()` fetches `registry.json` from the remote
   repository, persists the last successful index under the local plugin cache, and falls back to
   that cached index if the remote registry is temporarily unavailable
6. The host checks the normalized registry and source again after validating
   extracted packages. Coordinated upgrades also revalidate installed state
   after worker drain and immediately before replacement. Changed approval
   inputs return the user to review.
7. `RegistryClient.clone_plugin()` downloads the per-plugin archive when the
   entry supplies one and verifies its advertised archive digest. If download
   fails and the entry supplies a repository path, the client can use the
   snapshot's repository archive. A digest mismatch stops the installation.
8. The host validates archive paths, links, types, collisions, entry counts and
   expanded size before extracting the package. The extracted contents must
   match the approved package digest before dependency installation.
9. `PluginManager.install_plugin_from_directory()` stages the package and
   publishes it into `~/.magi/plugins/<plugin_id>/` only after the final
   lifecycle validation succeeds; the published tree is checked again before
   it is activated
10. Python dependencies declared by the plugin are installed from its hash-verified `requirements.lock` into the plugin-local `.deps/` directory; pip output is attached to the install job logs. Source/dev runs use the active backend Python. In a packaged service, the supervisor passes the bundled interpreter to the worker through `MAGI_PLUGIN_PYTHON`. On macOS its path inside the desktop app is `Contents/Resources/server-dist/plugin-python/bin/python`.
11. The host removes Python bytecode caches and seals the full platform-specific
    installation, including `.deps`, before publishing it
12. Fresh installs publish package metadata without executing plugin code.
    The user creates a connection, completes setup and explicitly enables it.
    Updates preserve existing connection identities and settings, drain old
    workers and revalidate each enabled connection against the new package.
13. Startup and reload validate the persisted ownership record, including the
    managed manifest path and the presence of both digests. The full content
    check belongs to install, update and rollback. Reload picks up local edits
    within the capabilities already authorized for the connection.

Desktop builds stage the [local service bundle](./project-overview.md#independent-service-development-entry) in `frontend/src-tauri/server-dist/`. It contains the `magi-server` executable, the worker in `sidecar-dist/`, and the interpreter for plugin installation in `plugin-python/`. Release CI runs `scripts/prepare-plugin-python-runtime.py` to download a python-build-standalone runtime for the target platform, requires the SHA-256 digest published in the GitHub Release asset metadata, verifies it before extraction, and rejects archive traversal, unsafe links, special files, duplicate files, and expansion beyond the host-owned limits. The script writes the validated runtime to `MAGI_PLUGIN_PYTHON_SOURCE`, and sidecar staging requires that source. Local development builds may omit the variable and use a local venv fallback. macOS signing scripts sign Mach-O files in both runtime resource roots before notarization.

### Frontend

The marketplace UI lives in the Plugins settings section under "插件市场 / Marketplace". It shows available plugins with manifest or registry icons, install/uninstall actions, version info, platform compatibility badges, and install progress with job logs. Visual display groups remain package-independent: their management dialog installs or removes one registry entry at a time, and entry removal disconnects that package before uninstalling it without deleting already-ingested host memory. Marketplace cards, the registry install panel and Timeline & Sources all use the same complete-plan review before starting an install or update job.

### Paired Runtime Validation

Both repositories run `scripts/plugin_runtime_ci.py` from the selected host
checkout on native Linux, macOS and Windows workers. Host CI pins a full
companion commit; companion CI resolves its exact host commit from the SDK
requirement in `scripts/registry-requirements.txt`. The gate records both
checkout identities, creates a worker environment containing only the public
SDK, exercises actual process lifecycle tests and installs each supported
official package's locked dependencies before worker registration. Workers publish each
source's declared memory policy with its descriptor. On supported platforms the
gate passes synthetic Chrome visits through the worker, host projection, and L2
admission to check that unique events promote by domain at the declared threshold. Unsupported
platforms are recorded explicitly. Simulated-platform declaration tests remain
a separate check and do not count as native collector execution.

Cross-repository publication must make every referenced commit reachable first.
Publish the reviewed companion artifact commit on a branch, then publish the
host that pins that artifact and passes the paired gate. Finally publish the
companion SDK pin selecting that host. The host can keep the preceding artifact
commit as its package fixture; it need not pin the later companion metadata
commit, which avoids circular commit references. Local results do not substitute
for the native remote matrix when publishing either repository.

## Execution Modes And Boundaries

`trusted_process` gives process lifetime isolation, dependency isolation,
bounded IPC and crash recovery. It is explicitly trusted native Python code
with the local user's operating-system access; declared scopes do not confine
that native access. All current companion packages declare this mode.

`restricted_process` currently uses a verified macOS Seatbelt profile. Startup
fails if the confinement probe cannot prove denial outside the granted roots.
The profile denies ungranted files, native network access and subprocesses.
Linux and Windows restricted execution are unsupported and fail closed. Windows
trusted worker trees use Job Objects, but their native execution requires a
Windows validation environment; the macOS development checks cannot prove it.

Host capability callbacks independently check exact connection, grant, scope,
expiry and invocation lifetime in both modes. Worker shutdown revokes them.
Only exact declared library roots are importable; package-parent paths are not
added to the external worker's import path. Plugins do not ship frontend bundles.
MCP remains a separate remote-tool integration and does not replace source,
channel, lifecycle or memory-projection ownership.

## Related Files

- [Plugin manager](../backend/src/magi/plugins/manager.py)
- [Plugin runtime exports](../backend/src/magi/plugins/__init__.py)
- [Registry client](../backend/src/magi/plugins/registry_client.py)
- [Config models](../backend/src/magi/config/models.py)
- [Plugins API](../backend/src/magi/api/routers/plugins.py)
- [Timeline API](../backend/src/magi/api/routers/timeline.py)
- [Source authoring contracts](../sdk/src/magi_plugin_sdk/sources.py)
- [Source base host import](../backend/src/magi/awareness/source_base.py)
- [Source output host imports](../backend/src/magi/awareness/source_output.py)
- [Ingestion gateway](../backend/src/magi/awareness/ingestion_gateway.py)
- [Extraction profiles](../backend/src/magi/memory/l2/extraction_profiles.py)
- [L2 pipeline](../backend/src/magi/memory/l2/pipeline/)

## Related Documents

- [Project Overview](./project-overview.md)
- [Product Configuration Guide](./product-configuration-guide.md)
- [Plugin Development Guide](./plugin-development-guide.md)
- [Memory System Design](./memory-system-design.md)

SDK bounded and managed subprocesses default to a minimal environment, with
absolute PATH entries and OS, home, temporary directory and locale settings.
When a child needs additional configuration, pass an explicit environment
built from `magi_plugin_sdk.process_launch.minimal_process_env()` and only
that child's settings. Bounded and managed launchers validate the executable
and pass the argument vector verbatim, including empty string arguments.
Managed subprocess orphan cleanup requires a live matching process identity.
If the operating system cannot provide that identity, the SDK keeps the registry
entry for a later check and does not terminate the process.
One-shot commands accept optional `input_bytes` over a private pipe, including
empty input for immediate EOF. Input transfer shares the deadline, cancellation
and process-tree cleanup with both output drains. Set `max_spill_bytes=0` for
sensitive exchanges and reject truncated output before decoding a reply.
One-shot subprocess completion receives the event loop's process-exit signal
independently of output pipe closure, then terminates remaining descendants before returning. A child
retaining stdout cannot turn a successful root exit into a command timeout.

### Explicit device collection

A connected desktop remains a management UI. It does not silently install or run
center plugins on the device. `magi-server collect` is a separate, lightweight
collector host: a private transport queue and one trusted plugin worker family,
without a gateway, agent loop, models or memory databases. Its trusted worker
supervisors retain the same directory lease as the collector host, so a replacement
cannot reopen plugin state before an exiting predecessor releases ownership. The first verified
package is Git Activity 0.3.7 on macOS.

For native clients, `plugin.device_collectors` is the static marketplace declaration
of required device capabilities: `source_type`, `capability_id`, `protocol`,
`schema_id`, `schema_version`, and device `platforms`. Package `platforms` still
describes the service's Python runtime. Install inspection and registry integrity
checks preserve this distinction. This declaration is discoverable before loading
Python and grants no access: a native client must have a matching bundled adapter,
obtain device permission and explicit upload consent, then negotiate the live
source capability and a separately scoped collector credential. An unavailable
adapter requires an app update; the marketplace never downloads native executable
code. New packages can reuse an existing compatible capability without an app
update. The native client must reject a mismatching identity at claim and delivery.

A pull source opts in through a `SourceSpec.metadata.remote_collection` object
containing `capability_id`, `protocol: source.change.v1`, `schema_id`, an integer
`schema_version`, `direction: observe`, `supports_resources: false`, and a
`payload_schema` (JSON Schema 2020-12). Schemas are bounded and may reference only
local definitions. Its collected `SourceChange` payload is portable, and its
center-side `fetch_item`, `build_output` and `extract_metadata` need only that
payload. They must not interpret client paths as center filesystem access.
Resource references, watch-only sources, shared plugin dependencies and plugin
credentials are outside this protocol. Photo collection needs a separate resource
upload contract before opting in.

The package version is independent of the observation schema version. Devices
negotiate the capability identity, then send `kind: source_observation` with
connection/source scope, capability identity and `change`; no plugin target or
package version is accepted in that envelope. The center resolves the receiver
from its registered source and validates upsert payloads before durable admission
and again before processing. Delete observations carry an object revision without
requiring an upsert body. Breaking data changes require a new schema version;
queued observations are never translated or relabeled implicitly. The existing
collector additionally checks the exact declared schema on startup and heartbeat.
A native client can implement this data contract without installing a Python plugin.
See [Client–Server Contract](./client-server-contract.md) for negotiation and receipts.

The center uses its normal connection trust/enable flow and keeps its plugin for
processing and presentation. A dedicated connection should represent one device
source. A collector grant permits only that connection and source; it cannot read
chats, change settings, create other grants or execute tools. The gateway strips
caller-supplied identity headers and injects the authenticated device and source.
Only one active collector credential may exist for each connection/source pair.
The source claim waits for current source execution, refuses unresolved source
batches, persists a host-owned binding, and disables center pull scheduling and
manual sync. Returning to center collection requires revocation and explicit
release. Disconnect removes the binding; a content clear preserves collection
ownership but rotates the observation generation.

The collector snapshots the explicitly trusted local package into its private
data directory, verifies its complete content identity on every launch, and passes
only local source settings to its worker. Gateway credentials stay in the
collector's private transport record, never in the plugin context or environment.
The worker disables bytecode writes so ordinary imports cannot change a sealed
package. This is trusted native execution, not a sandbox against malicious code
running under the same OS account.

Checkpoint advancement and enqueue of the entire collected batch share one SQLite
transaction. One stream has one in-flight event, stable producer/event/sequence
identities survive restarts, and a receipt must match the server, generation and
event before deletion. Overlapping source reads use a bounded 5,000-object local
revision cache; eviction may resend an observation, whose center source version
store remains authoritative for deduplication. The queue caps at 10,000 records
and 64 MiB and pauses collection before advancing when full. Retries use bounded
exponential backoff without exhausting a budget during network outages; permanent
rejection requires explicit retry or discard. A gateway restart renews the access
session using the persisted collector credential. Source/schema changes, revocation and content-generation changes stop
the collector without retargeting old records. Offline startup uses only its
previously captured scope. A newly paired collector must contact the center before
collecting. Recovery after a clear uses a new grant/directory and an explicitly
chosen initial sync scope; old queued observations are never relabeled.

Portable observations enter the existing durable plugin ingress and source
checkpoint/ingestion pipeline. The center allocates resource identities and commits
normal L1 facts and source events, feeding the existing memory processing and
timeline UI. Per-connection ingestion locking, plugin disable/disconnect leases,
clear fencing, failure diagnostics and retry controls apply to these observations
as well as local ingress.

Each ingress consumer owns a distinct claim identity. If storage fails after a
claim, that consumer must recover its abandoned claim before accepting more work,
retrying recovery writes until storage is available. Recovery never releases a
different consumer's active handler. Durable background observations replay with
the same event identity; uncertain non-replayable ingress is marked failed. A
completion already committed before a lost storage response is not replayed.

Plugin connection creation and settings-action start retain a device-scoped RPC
identity across lost replies. An uncertain or expired receipt opens an explicit
operator review: the user checks the connection or provider before closing the
attempt. Closing does not undo effects or issue a replacement action. The server
refuses to close a live attempt and durably fences a closed identity against late
requests. If a completed result is found instead, the client retrieves that result
on its next confirmation. Only a confirmed closure releases the client's saved
identity; any subsequent execution requires another user action. Cancelling the
review leaves the original identity intact. This recovery applies equally to
connection creation during onboarding and plugin settings actions.

The cross-language transport test starts the production Rust router on an isolated
loopback port and calls it through the actual Python collector transport. Its
Python environment is explicit because the Rust-only test environment does not
install backend dependencies:

```sh
MAGI_TEST_PYTHON="$PWD/.venv/bin/python" cargo test -p magi-gateway --test router_integration python_collector_uses_live_gateway_auth_and_delivery -- --ignored
```

This verifies pairing, access-session renewal, source delivery and denial of
administrator routes. Python collector/source tests separately cover real Git
worker execution, durable checkpoints, lost acknowledgments, long outages and
center materialization.


## Source queries and accepted coverage

SDK 0.2.3 adds an optional `SourceSpec.query_capabilities` declaration and
`QueryableSource.query_source(SourceQueryRequest) -> SourceQueryResult`. The
registered Source remains connection-owned; requests cannot supply credentials
or an alternate principal. Search, object reads and thread reads share typed
scope, field, pagination and evidence contracts. The worker catalog and bounded
transport carry these values, including the optional capability declaration.
Source queries are read-only observations and never acknowledge sync cursors.

`SourceChangeBatch.coverage` describes a precise scope, fields, check time,
optional snapshot boundary, consistency and completeness. A cursor, watermark,
or successful scheduler page alone proves none of these properties. An unfinished
batch cannot claim complete coverage. The host accepts coverage only in the same
transaction as the checkpoint after every upsert has a durable L1 outcome.
Governed omissions make local coverage partial. Empty successful checks may
advance freshness. Clear and disconnect erase coverage with retained content.


The host's personal retrieval coordinator uses this capability through
`SourceRegistry`, not the online provider/tool registry. Declaring query support
does not grant access: each read revalidates the bound connection and source's
`enabled` / `allow_query` settings. Search, object read and thread read are
optional operations. SDK 0.2.3 carries their typed requests/results through the
worker protocol. A source must state completeness for the entire requested scope,
including earlier pages, and must downgrade coverage when truncating content,
missing records, or observing a changing source. Claim snapshot consistency only
when the provider actually supplies the required consistency guarantee.

Mail is a semantic domain. External `mail_core` provides shared contracts and
source normalization, while provider plugins own OAuth, API translation and sync.
Each mailbox is a separate connection with its own scoped credentials and cursor.
Neither the agent nor memory core imports the Gmail implementation.

Chat storage providers share relational workflows through the separate
`magi-chat-storage` distribution. The SDK owns repository contracts and portable
values in `storage_ports` and `storage_models`. Host modules reference
public codec and model names only. Private codec helpers stay inside
the SDK. The backend type gate
checks the entire shared chat storage package against those contracts,
including the synchronous and asynchronous read adapters. Database drivers remain
provider-owned. The composition root supplies host effects for attachment
validation, workspace identity claims, cleanup inventory and trace enrichment.
External workers can request these effects only inside the originating repository
invocation and only for its exact user, session, attachment payload and workspace.
Asset mutation serialization and outbox wakeups remain host-owned; connection
handles and SQL are never sent over the storage protocol. Read connections and
blocking cleanup are drained before cancellation releases their owner.
