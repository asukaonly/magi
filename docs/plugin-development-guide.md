# Plugin Development Guide

## Purpose

This guide explains how to build a Magi plugin package with the current unified plugin runtime.

Use it when you want to:

- add a built-in extension under `plugins/`
- author an external plugin in a separate development scan directory
- contribute new tools, timeline sources, or channels

## Prerequisites — Plugin SDK

All plugin contracts (`Plugin`, `SourceSpec`, `ExtensionFieldSpec`, …) live in the
**`magi-plugin-sdk`** package (`sdk/` in this repository).  Install it before
developing plugins:

```bash
# External plugin author — install from PyPI
pip install magi-plugin-sdk

# Working inside this monorepo — install in editable mode
pip install -e sdk/
```

`magi-plugin-sdk` depends only on `pydantic`.  You do **not** need the full Magi
backend runtime just to write or type-check a plugin.

For plugin-local logging, prefer the SDK helper instead of backend logging utilities:

```python
from magi_plugin_sdk import get_logger


logger = get_logger(__name__)
```

This keeps plugin code portable when only `magi-plugin-sdk` is installed.

Import host and worker contracts from `magi_plugin_sdk`. Relational storage
providers can also import the separately packaged `magi_chat_storage` workflows.
Both libraries run without the host backend. The current contract is SDK
`0.2.13`, protocol `2`. The Source naming and host-service
boundaries are part of this unreleased contract. There are no old-name aliases,
protocol-1 branches or historical data migrations. Both host and worker compare
`min_sdk_version` numerically and still require exact SDK agreement with each
other at handshake.

## Authoring Surface

The SDK owns public models for tools, source changes, resources, channels,
hooks, skills, operations and providers. Host registries, database stores,
scheduling, final memory writes and frontend components remain private.
Unsupported declaration fields fail validation, including nested schemas.

Every connection has a separate plugin instance. The host calls
`configure(manifest=..., connection=..., context=...)` before use. Read settings
from `self.settings`, identity from `self.connection`, credentials from
`self.context.credentials`, private progress from `self.context.state_dir`, and
retained content from `self.context.resources_dir`. Do not derive paths from
HOME or a package name. Never read another connection's directory.

The install manifest must describe `settings_fields`, `activation_flow`,
`settings_actions`, `settings_resources` and `settings_ui_blocks` before code
runs. These manifest sections are the static source of truth. Runtime settings
views copy them instead of redefining fields, actions or activation flows in
Python. In the companion repository, `scripts/export-settings-fields.py` exports
validated JSON without importing plugins or touching manifests; use `--check`
for validation. The output is independent of OS support, local files and enabled
settings. A setup
action or resource must explicitly set `requires_enabled=false` to be available
on a disabled connection after package consent. This permits OAuth/QR setup
without starting collection or messaging.

## Quick Start

A plugin package is a directory with:

- `plugin.toml`
- `plugin.py`

Minimal example:

```text
my-plugin/
├── assets/
│   └── icon.svg
├── plugin.toml
└── plugin.py
```

## 1. Create `plugin.toml`

Example:

```toml
[plugin]
id = "example-plugin"
name = "Example Plugin"
version = "0.1.0"
protocol_version = 2
min_sdk_version = "0.2.0"
execution_mode = "trusted_process"
description = "Sample Magi plugin package"
author = "Your Name"
icon = "lucide:package"
entry_module = "plugin"
entry_class = "ExamplePlugin"
official = false
contribution_types = []
```

Declare exactly the contribution types you actually expose. A mismatch is a
registration error. `trusted_process` requires explicit trust in native Python
code; it is not an operating-system sandbox. Restricted execution currently
requires verified macOS confinement and fails on unsupported platforms.

Use `history_importer` for a one-shot parser of a declared platform export. Do
not model a bounded archive as a Source contribution merely to reuse polling
infrastructure; an importer has user-selected input and a completed lifecycle,
while a Source owns ongoing collection state.

### Plugin icons

Choose one of two icon forms:

- use `icon = "lucide:<icon-name>"` for a generic symbol bundled by the host
- use `icon = "asset:assets/icon.svg"` for a brand or product icon shipped with
  the plugin

Brand icons belong in the plugin package. This lets marketplace listings,
installation prompts, installed-plugin pages, and source rows use the same
image without adding brand-specific code to the host.

For a grouped listing, set `[plugin.display_group].icon` to a packaged asset
as well, for example `asset:assets/group-icon.svg`. Include the same group
artwork in every member package so the group stays recognizable regardless of
which member is installed. Keep the top-level icon specific to that member.
The registry embeds the safe group image in `display_group.icon`; installed
responses resolve it from the member package using the same validation rules.

Packaged icons may be SVG, PNG, or WebP and must be no larger than 64 KiB. SVG
icons must be self-contained: scripts, embedded remote content, event handlers,
external links, and styles that load URLs are rejected during registry
generation and again when the host discovers the installed plugin. The desktop
also revalidates registry-embedded icon data before exposing it to the UI:
base64, size, image signatures, and SVG safety must all pass. Non-asset
fallbacks must use a short lowercase `lucide:<name>` identifier; invalid values
are dropped.

## 2. Implement the plugin class

Every plugin must inherit:

- [Plugin](../sdk/src/magi_plugin_sdk/base.py)

Example:

```python
from magi_plugin_sdk import Plugin


class ExamplePlugin(Plugin):
    def get_tools(self):
        return []

    def get_sources(self):
        return []

    def get_settings_resources(self):
        return []
```

The runtime binds `self.manifest`, `self.connection`, `self.context` and a copy
of connection settings before registration. A package may have many instances.

### User-content clear contract

Every plugin and every `Source` contribution inherits an async
`clear_user_content(context)` hook. The default implementation is an idempotent
no-op and is suitable only when that object retains no user content of its own.

Override the hook when the plugin or source keeps any local copy of raw source
items, prompts, queries, fetched bodies, generated results, derived indexes,
temporary files, pending batches, or background-run state. The host invokes both
the plugin-level and source-level hooks during **Clear all data**, including for
installed plugins that are currently disabled, so each hook must delete only
the files and records that object owns. A disabled plugin is instantiated only
for deletion and then shut down; it is not enabled and none of its contributions
are registered. If it contributes a channel, the host also enters that
channel's existing local-only `inbound_clear_boundary`; channel plugins must
keep that boundary idempotent and independent of provider availability.

```python
from magi_plugin_sdk import Plugin, UserContentClearContext


class ExamplePlugin(Plugin):
    async def clear_user_content(self, context: UserContentClearContext) -> None:
        cache_dir = context.runtime_paths.plugin_cache_dir(context.plugin_id)
        # Delete only this plugin's retained user-content files here.
```

The contract is deliberately narrow:

- deletion is local-only; the hook must never call a provider, revoke a remote
  account, or delete source data from the user's device or online service
- preserve the installed package, plugin configuration, credentials, connected
  account state, permissions, and source cursor/watermark
- treat `context.plugin_settings` as a recursively read-only snapshot captured
  before deletion; use it only to locate plugin-owned content
- make the hook safe to run more than once for the same generation, because a
  process interruption or one failing peer causes the whole generation to be
  replayed at the next safe opportunity
- stop or join plugin-owned background writers before returning; no task may
  recreate deleted content after the hook completes

The request's clear generation comes from the host's shared full-clear record.
Plugins must not create, persist, or compare a separate generation counter.

The `Plugin` base class also exposes safe no-op defaults for host-consumed optional hooks such as:

- `get_channel()`
- `get_channel_fields()`
- `get_settings_resources()`
- `read_settings_resource()`
- `get_settings_actions()`
- `start_settings_action()` / `poll_settings_action()` / `cancel_settings_action()`
- `build_temporal_summary_features()`
- `get_plugin_ingress_registrations()`

Only implement the hooks your package actually contributes.

## 3. Install the plugin in a scan path

Supported roots:

- built-in repository plugins: `plugins/`
- user plugins: `~/.magi/plugins/`

For local development, use an additional configured scan root outside the
managed install directory. An explicit local-directory install may also copy a
package into the managed root while recording it as a development package. Do
not manually place an unrecorded package under `~/.magi/plugins/`.

The managed user root has a strict layout: one direct child directory named
exactly after the plugin id, containing `plugin.toml` directly. Root-level
manifests, extra nesting, mismatched directory names, and symlinked package
directories are not treated as managed installs. Additional development scan
roots may be configured, but packages found there are source packages rather
than host-owned installs: Magi may load or disable them, but uninstall will not
delete their files. Remove the scan path or delete those files yourself.

## 4. Create And Enable A Connection

Rescan installed packages with `POST /api/plugins/rescan`. Create one account
with `POST /api/plugins/{plugin_id}/connections`, supplying `display_name`,
settings and write-only credentials. Run any declared setup actions on that
connection, then enable with `PATCH .../connections/{connection_id}` using its
current `expected_revision`.

Connection creation and settings-action start require `X-Magi-Request-Id`
(`<issued_at_ms>-<uuid>`) and `X-Magi-Data-Epoch`. Persist the request ID before
sending; reuse it with identical inputs after a lost response. Query
`GET /api/plugins/requests/{operation_id}` with the same data-epoch header to
confirm the authenticated device's original attempt. A concurrent duplicate
returns HTTP 202 with `running`; a completed duplicate replays its original HTTP
status/body. A worker replacement or unconfirmed failure returns `uncertain` and
must never automatically execute again. Other mutations retain their own revision,
turn, candidate, or job contracts; this is not a generic offline command queue.

The Settings page renders the same connection flow from the manifest. Package
installation and integrity records remain in host config; account settings and
credentials live under the selected runtime root's `plugin-connections/`.

### Package an archive for file installation

Use `.zip`, `.tar.gz`, or `.tgz`. The archive must have exactly one of these
shapes:

```text
plugin.toml
plugin.py
assets/...
```

or:

```text
my-plugin/
├── plugin.toml
├── plugin.py
└── assets/...
```

Do not add a second manifest, sibling files beside the single top-level plugin
directory, nested wrapper directories, links, device files, or other special
entries. File installation rejects ambiguous layouts and unsafe archive paths
before writing the package into the user plugin directory. Keep `plugin.toml`
at or below 256 KiB.

Keep `plugin.id` and every `depends_on` value between 1 and 64 characters and
use only lowercase ASCII letters, digits, `-`, and `_`. `entry_module` and
`entry_class` must each be one Python identifier, not a path or dotted import.
Do not use `index`, Windows device names such as `con`, `aux`, `nul`, or `prn`,
or numbered `com1`–`com9` and `lpt1`–`lpt9` names as a plugin id.

The desktop uploads a file-install package once, shows its declared access, and
then confirms that exact checked copy. Installation does not enable it. The
user must perform a separate enable action before its code runs, and it never
inherits settings from an older package record. File installation also refuses
to replace an installed or host-reserved package with the same id; updates must
use the managed update flow.

The same no-overwrite rule applies to local-directory installation.
Marketplace updates are source-bound: the current registry URL and repository
must exactly match the source that originally installed the package. To move a
plugin between registries, uninstall it first and then perform a fresh install.
An external package with the same id cannot inherit settings, access consent,
trust, or official status from another source.

`depends_on` is available only to marketplace-managed package graphs. Uploaded
archives and local-directory installs must keep it empty because those flows do
not provide one reviewed registry snapshot for every referenced package.
Sideloaded plugins must therefore be self-contained at the Magi package layer.
Use `dependencies` plus the generated `requirements.lock` for ordinary Python
libraries. A future multi-package sideload format would need to review and
install the complete graph atomically rather than weakening this rule.

## Declaring Access And Safe Dependencies

Every plugin should disclose the system and data access it needs. Declare one
entry per access type in `plugin.toml`:

```toml
[[plugin.permissions.capabilities]]
capability = "filesystem_read"
scope = ["~/Documents"]
optional = false
reason_i18n = { en = "Read documents selected by the user", "zh-CN" = "读取用户选择的文档" }
```

Supported capability names are:

- `screen_recording`
- `accessibility`
- `calendar`
- `photos`
- `contacts`
- `system_media`
- `filesystem_read`
- `filesystem_write`
- `network`
- `subprocess`

Use `scope` to narrow file roots, network hosts, or executable names. Use
`optional = true` only when the plugin still works without that access. Keep the
English and Simplified Chinese reasons aligned because users see them before
installation.

These declarations are disclosure and review metadata, not a sandbox. They must
match what the plugin actually does. The companion plugin registry rejects
unknown capability names.

Official status is maintainer-owned. Setting `official = true` in an external
plugin manifest does not grant an official badge; the companion registry derives
that value from its reviewed `official-plugins.json` allowlist. The desktop
honors that unsigned result only for the canonical Magi registry URL and
canonical repository URL. Custom registries and mirrors are always
non-official.

For Magi package sharing, declare reusable code as a registry entry with
`kind = "library"` and reference its `plugin_id` through `depends_on`. A
user-selected entry must remain `kind = "plugin"`; every transitive dependency
must be a library, and libraries may depend only on other libraries. Cycles are
rejected. Keep each `depends_on` list at or below 8 entries and the complete
target closure at or below 16 packages.

The host binds every library to the approved registry snapshot and the
canonical digest of its complete contents. Do not assume an unrelated package
already present under the same id will be reused: its registry source,
repository, package digest, and nested dependency digests must all match.
Package tooling must calculate this digest through
`magi_plugin_sdk.package_identity`, which is the shared authority for framing,
profiles, streamed file records, and portable paths. Executable permission is
carried as `PackageFile.executable` publication metadata but deliberately does
not create a second content identity; published-version history separately
locks the sorted executable paths.
After dependency installation, the host records the digest of the complete
local result, including `.deps`, for later installation transactions. Runtime
loading does not compare files to that digest. You may edit an installed
plugin's source, local dependencies or shared-library code and then reload its
connections or restart Magi. All consumers of an edited shared library need to
reload. Local edits retain existing consent but do not authorize additional
host access declared in an edited manifest; use the package's permission review
button to approve newly requested scopes. Install/update checks still reject
modified packages where an exact published release is required; preserve your
edits before replacing or reinstalling a package. Shared libraries are removed
automatically only after their final installed consumer is removed.

When `dependencies` is non-empty, the distributed plugin must include a
generated `requirements.lock` with exact versions and hashes. In the companion
`magi-plugins` repository, refresh generated artifacts after every distributed
file change:

```bash
bash scripts/refresh.sh <plugin-directory>
```

Commit the refreshed lockfile, package digest history, and `registry.json` with
the package change. Do not hand-edit generated files. Once a plugin id and
version have been published, changing any packaged file without increasing the
version is rejected. Versions must use canonical numeric `MAJOR.MINOR.PATCH`
form; aliases, prerelease labels, and build suffixes are not accepted. A plugin
with dependencies but no lockfile is rejected
during normal installation. Each lock entry must be an ordinary
package name pinned to one exact version with SHA-256 hashes. Direct URLs,
local paths, editable installs, package-manager directives, version ranges,
and source-only distributions are rejected. Runtime installation accepts
prebuilt wheels only. A reviewed wheel may be distributed in `wheels/` when
upstream has no binary artifact; it must be a regular `.whl` file, and its hash
must appear in the generated lock. Keep the verified upstream source hash,
license and reproducible maintainer build recipe alongside the package but
outside `wheels/`. The published artifact is covered by the package digest;
neither end-user installation nor lock checking runs source builds.
Keep the manifest at or below 128 dependency declarations
and the generated lockfile at or below 1 MiB and 1,024 entries. Installation
also enforces a combined 256 MiB and 50,000-entry limit across its temporary
workspace and the plugin-local dependency directory. Installer output is
truncated to a bounded diagnostic tail, so lock generation and validation
must not depend on parsing unbounded install logs. A marketplace install also
shares a 512 MiB and 100,000-entry budget across every extracted package source
and dependency-install output in the complete package closure.

Marketplace installs and updates review the complete package plan before
execution. If a shared library changes, publish newer releases of every
installed consumer that needs the new library identity; the host includes
them in one coordinated upgrade. Missing consumer releases or unverifiable
installed packages block the plan. The confirmation lists all versions,
reasons and declared access. Any change to the approved registry or installed
graph requires a new review. Handled failures restore the previous graph;
forced-process-kill and power-loss recovery are not journaled yet.

## Tool Plugins

Tool plugins return normal Magi tool classes from `get_tools()`.
Declare inputs on the schema and use `validate_parameters` for pure checks.
Pre-tool hooks belong to the host hook registry. The worker exposes validation,
execution, result processing and user-content clear. The proxy requires the
host-issued identity of its own plugin and connection for execution and result
processing. A runtime agent name never establishes a caller's identity.

SDK 0.2.1 adds optional `ToolResult.model_text` (and `OperationResult.model_text`)
for a model-facing plain text or Markdown observation. Keep `data` / `value`
as the complete canonical result; `output_schema` validates that value, not the
observation. Set the package's `min_sdk_version` to `0.2.1` when using this field.
The text survives worker RPC and the operation/tool adapters without requiring
host registration of a formatter or knowledge of the plugin's tool names.
The host uses nonblank text only on success, bounds it to the observation budget
with an explicit truncation notice, and journals the exact message. Failure
status, error codes and recovery remain host-owned. Missing/blank text uses the
host's default renderer. Include necessary IDs, paths, source identity, missing
items and partial-result limitations; omit duplicated UI payloads and provider
diagnostics. `after_execution` changes the execution result itself and is not
required to provide this separate observation.

Example:

```python
from magi_plugin_sdk import Plugin
from magi_plugin_sdk.tools import Tool, ToolExecutionContext, ToolResult, ToolSchema


class HelloTool(Tool):
    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="hello-tool",
            description="Return a greeting.",
            category="utility",
            effect_replay_policy="read_only",
            parameters=[],
        )

    async def execute(self, parameters: dict, context: ToolExecutionContext) -> ToolResult:
        return ToolResult(success=True, data={"message": "hello"})


class ExamplePlugin(Plugin):
    def get_tools(self):
        return [HelloTool]
```

Guidelines:

- treat tool implementations exactly like other Magi tools
- declare `effect_replay_policy` accurately. Use `read_only` only when repeated
  execution cannot mutate local or remote state; use `idempotent` when the
  operation itself is repeat-safe; use `idempotent_with_key` together with
  `effect_idempotency_key_parameter` when a provider key makes it repeat-safe;
  use `non_idempotent` when it must never replay automatically; and use
  `reconcilable` when external state can be checked before a later explicit
  retry. The default `unknown` is intentionally fail-closed after an ambiguous
  attempt
- when returning a failure before the tool body has produced any effect, set
  `ToolResult.metadata["effect_state"] = "none"`. When a remote effect is known
  committed even though the overall result is a failure, set it to
  `"committed"`. Omit the field when the outcome is ambiguous
- use the plugin only as the registration container
- if the tool needs settings, expose them through plugin contribution fields rather than custom frontend UI
- if a long-lived tool instance keeps user queries, prompts, fetched content,
  results, or background-run state, override `clear_user_content()` and erase
  that state there while preserving configuration and credentials. Normal
  `execute()` calls are sealed and drained before this hook runs, so tools must
  not launch untracked work that can write retained content after execution
  returns
- import tool contracts from `magi_plugin_sdk.tools`; external unknown effect/replay declarations are rejected before registration
- for plugin-local logging, use `magi_plugin_sdk.get_logger` rather than `magi.core.logger`

## Channel Plugins

### Audio output channels

SDK 0.2.2 adds `magi_plugin_sdk.audio.AudioOutputChannel`. A plugin can return
this output-only adapter from `get_channel()` instead of a messaging `Channel`;
declare `min_sdk_version = "0.2.2"` when using it. It shares connection
registration and lifecycle, but is excluded from chat reply/control fanout and
does not implement inbound sessions, clear generations or typing indicators.

Implement `start`, `stop`, `play_audio(target, clip, request_id)`,
`get_playback(receipt)`, `stop_playback(receipt)` and `clear_audio`. Targets are
explicit `AudioOutputTarget(channel_type, target_id)` values; the host qualifies
the channel type with the connection identity, and the worker sees its local
channel type. The plugin validates its own target IDs. No target is inferred
from a chat session or an incoming text message.

`AudioClip` contains a validated complete PCM16 WAV, at most 2 MiB and 60 seconds,
with one or two channels and a sample rate from 8 to 96 kHz. Both constraints
apply: high-rate audio may reach the byte limit before 60 seconds. The bounded
bytes fit the existing 4 MiB plugin frame after base64 encoding, so no public
file URL, host path or asset-reading capability is needed. Oversized audio must
be segmented by its producer. Raw compressed chunks and continuous audio streams
are not supported by this contract.

Return `AudioPlaybackReceipt` with the same target/request identity and a stable
playback ID. `accepted`, `playing` and `completed` are distinct evidence;
`stop_requested` does not prove the device stopped. Return `unknown` when the
device cannot confirm its outcome. The host does not automatically retry play
and does not promise durable deduplication or exactly-once delivery. Synthesis
and any application-specific durable jobs belong to the invoking feature.

`clear_audio` must idempotently invalidate local buffers, retained audio and
in-flight result generations without waiting for an offline device. It must
not claim remote sound was stopped. Host content deletion calls this hook for
both active outputs and disabled outputs temporarily loaded for cleanup;
`stop` also releases the adapter's resources. Network device integration,
including Home Assistant, belongs in an external plugin. The core provides the
SDK/worker transport and explicit `AudioDeliveryRouter`, not a device service.

### Messaging channels

Channel plugins return a configured channel adapter from `get_channel()` and declarative settings fields from `get_channel_fields()`.

Example:

```python
from contextlib import asynccontextmanager
import time

from magi_plugin_sdk import ExtensionFieldSpec, Plugin
from magi_plugin_sdk.channels import (
    Channel,
    ChannelInboundClearStrategy,
    ChannelInboundClearRequest,
    ChannelMessageDispatcherProtocol,
    ChannelSessionMapperProtocol,
    ChannelTarget,
    OutboundContent,
)
from magi_plugin_sdk.delivery import DeliveryReceipt


class ExampleChannel(Channel[OutboundContent]):
    inbound_clear_strategy = ChannelInboundClearStrategy.PROVIDER_TIME

    def __init__(self) -> None:
        self._session_mapper: ChannelSessionMapperProtocol | None = None
        self._message_dispatcher: ChannelMessageDispatcherProtocol | None = None

    @property
    def channel_type(self) -> str:
        return "example"

    def bind_session_mapper(self, session_mapper: ChannelSessionMapperProtocol) -> None:
        self._session_mapper = session_mapper

    def bind_message_dispatcher(self, dispatcher: ChannelMessageDispatcherProtocol) -> None:
        self._message_dispatcher = dispatcher

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def deliver(self, target: ChannelTarget, content: OutboundContent) -> DeliveryReceipt:
        external_id = await self._send_all(target, content)
        return DeliveryReceipt(
            channel_id=self.channel_type, external_message_id=external_id,
            delivered_at_ms=int(time.time() * 1000), magi_session_id=target.magi_session_id,
            delivery_id=content.delivery_id,
        )

    async def _send_all(self, target: ChannelTarget, content: OutboundContent) -> str:
        raise NotImplementedError("Confirm all parts with the provider before returning")

    async def send_typing_indicator(self, target: ChannelTarget) -> None:
        _ = target

    @asynccontextmanager
    async def inbound_clear_boundary(self, request: ChannelInboundClearRequest):
        # This example keeps no local inbound cache. Real channels pause local
        # ingress and clear local transport state here, without network I/O.
        _ = request
        yield


class ExamplePlugin(Plugin):
    def get_channel(self) -> Channel | None:
        return ExampleChannel()

    def get_channel_fields(self) -> list[ExtensionFieldSpec]:
        return [field.model_copy(deep=True) for field in self.manifest.settings_fields]
```

Guidelines:

- prefer `magi_plugin_sdk.channels` for `Channel`, `ChannelTarget`, and related DTOs
- route `/help`, `/new`, and `/reset` through the host control port before normal chat dispatch. Display its localized acknowledgement, including reset failures. An addressed group command such as `/help@MyBot` should reach the host as `/help` after the provider confirms the addressee
- treat the injected session mapper as a host-provided dependency and type it as `ChannelSessionMapperProtocol`
- treat the injected inbound dispatcher as a host-provided dependency and type it as `ChannelMessageDispatcherProtocol`
- declare exactly one `ChannelInboundClearStrategy` on every channel. Use `INTERNAL` only for host-owned channels, `PROVIDER_TIME` only when the provider supplies a trustworthy event time, and `DURABLE_CURSOR` for polling streams that can replay backlog without such a time
- capture a host inbound context before creating mappings, handling commands, storing attachments, or dispatching chat. Capture requires the channel type, a stable account/polling-stream ID, and exactly one `ChannelProviderTimeEvidence` or `ChannelCursorClearProof`; pass the returned context unchanged to every host call for that event
- never substitute local poll, receipt, parsing, or queue time for provider occurrence time
- every external channel must implement `inbound_clear_boundary(request)`. Entering it must use local state only: pause ingress, clear buffered events plus transport context/message maps, and durably record `request.clear_generation`. It must never contact or wait for the provider, must be idempotent, and must keep ingress paused until at least context exit
- provider-time channels may resume after context exit; if a provider event omits or supplies an invalid occurrence time, reject it terminally instead of substituting local time
- durable-cursor channels must persist a local pending generation during the hook and remain paused after exit. Advance the provider-native cursor asynchronously when the provider is available, then atomically mark that generation applied; only the applied generation may be sent as `ChannelCursorClearProof`
- before starting any external ingress loop, compare local clear state with `await dispatcher.read_current_clear_generation()` and finish missed local preparation. A cursor poller must start provider reconciliation in the background rather than block channel or application startup while offline
- for inbound messages, pass stable transport identifiers in metadata as `external_chat_id` and `external_message_id`; also pass `account_id` when one channel type can have multiple connected accounts. The host uses these fields to make transport retries idempotent even when the adapter does not provide `client_turn_id`. If the transport has no reliable per-message identifier, omit `external_message_id` rather than inventing one.
- an adapter-provided `client_turn_id` remains authoritative and must be stable, unique within the adapter's external message scope, and safe for storage (`A-Z`, `a-z`, `0-9`, `_`, `-`, at most 128 characters)
- stable message identity deduplicates retries that reach the current host
  conversation state; it is not a remote-history watermark. A full local clear
  deliberately removes channel mappings and delivery ledgers, so an old
  platform item delivered to Magi for the first time after that clear is
  indistinguishable from a new item by stable ID alone
- polling and backfill channels must persist their provider-native cursor and
  the matching host clear generation atomically; stable message IDs alone do
  not prove that remote backlog was crossed
- keep transport-specific SDKs inside the plugin package so the core SDK stays lightweight
- route inbound messages through the injected dispatcher instead of importing `magi.api.services.message_dispatch_service` directly
- channel contracts are imported only from `magi_plugin_sdk.channels`

## Plugin Settings Actions

Use settings actions when setup requires an imperative provider interaction that
plain fields cannot model, such as QR-code login, device-code authorization, or
connection testing. Declare the action before implementing its handler:

```toml
[[plugin.settings_actions]]
action_id = "qr_login"
label = "Scan Login"
button_label = "Start Login"
presentation = "qr_code"
contribution_type = "channel"
persist_settings_on_success = true
requires_enabled = false
```

Example:

```python
from magi_plugin_sdk import Plugin, PluginSettingsActionResult, PluginSettingsActionSpec


class ExamplePlugin(Plugin):
    def get_settings_actions(self) -> list[PluginSettingsActionSpec]:
        return [action.model_copy(deep=True) for action in self.manifest.settings_actions]

    async def start_settings_action(self, action_id, *, session_id, field_values=None):
        if action_id != "qr_login":
            raise KeyError(action_id)
        return PluginSettingsActionResult(
            status="pending",
            message="Scan the QR code.",
            data={"qr_code_url": "data:image/png;base64,..."},
        )

    async def poll_settings_action(self, action_id, *, session_id, field_values=None):
        if action_id != "qr_login":
            raise KeyError(action_id)
        return PluginSettingsActionResult(
            status="succeeded",
            message="Connected.",
            settings_updates={"account_id": "example"},
        )
```

Guidelines:

- keep provider-specific protocol details inside the plugin package
- use `presentation="qr_code"` only when the returned `data` contains a QR image or URL
- return `status="pending"` for sessions that need frontend polling
- return only safe settings in `settings_updates`; do not echo secrets to the frontend
- set `persist_settings_on_success=True` when the host should save returned settings automatically

## Ingress Plugins

Ingress plugins register host-routed event handlers through `get_plugin_ingress_registrations()`.

Example:

```python
from magi_plugin_sdk import Plugin
from magi_plugin_sdk.ingress import (
    PluginIngressEventRecord,
    PluginIngressHandlerRegistration,
)
from magi_plugin_sdk.sources import PluginRuntimePaths


class ExampleIngressHandler:
    def __init__(self, *, runtime_paths: PluginRuntimePaths) -> None:
        self._runtime_paths = runtime_paths

    async def handle_event(
        self,
        event: PluginIngressEventRecord,
        payload: dict[str, object],
    ) -> None:
        _ = event, payload, self._runtime_paths


class ExamplePlugin(Plugin):
    def get_plugin_ingress_registrations(
        self,
        *,
        runtime_paths: PluginRuntimePaths,
    ) -> list[PluginIngressHandlerRegistration]:
        return [
            PluginIngressHandlerRegistration(
                plugin_target="example",
                event_type="example_event",
                handler=ExampleIngressHandler(runtime_paths=runtime_paths),
            )
        ]
```

Guidelines:

- prefer `magi_plugin_sdk.ingress` for handler registrations and ingress event typing
- type `runtime_paths` as `PluginRuntimePaths`; current external ingress usage only needs `plugin_cache_dir(...)`
- keep event handlers host-agnostic; queue claiming, dispatch, and persistence stay in backend runtime modules
- ingress contracts are imported only from `magi_plugin_sdk.ingress`
- event typing uses `magi_plugin_sdk.ingress.PluginIngressEventRecord`; backend imports are not part of the external SDK

### Receiving durable background facts

To accept `/api/delivery/events` plugin facts, register an ingress handler with
`replay_safe=True`. This is an explicit promise that handling the same host
`event.event_id` again is safe after an interrupted attempt. Store an effect
receipt together with the domain write where possible, or pass an idempotency
key to the external provider. Do not opt in an arbitrary tool/action executor.
Handlers without this capability are rejected at background admission. The
capability is carried through the supervised plugin worker registration protocol.
Handlers are registered and disposed with their owning plugin connection. Reloading
a connection replaces its handlers without restarting the center. Unload seals new
admission and waits for in-flight admission/processing before shutting down the worker.
Stopping a connection retains queued work without consuming its failure budget.
Clearing content rotates a durable connection epoch before erasure; disconnecting
removes the connection. Neither permits delayed observations from the old scope.
Use versioned `event_type` values when the payload schema changes; the receiver
plugin owns validation/normalization of that schema.

A producer must persist before advancing its collection checkpoint and keep its
event UUID stable across uncertain retries. `magi-delivery::Outbox` provides the
native producer queue. Desktop native callers use `enqueue_background_event`
with destination `scope` (`profile_id`, `server_id`, `data_epoch`), connection
`generation`, `event_id`, `stream`, `policy`, and a typed payload:
`{"kind":"plugin_event","plugin_target":"example","event_type":"observation.v1","data":{...}}`.
Read server identity/epoch from the authenticated connection, not user input.
Plugin payloads also require the host-issued `connection_id` and `connection_epoch`
from `GET /api/delivery/connections/{connection_id}`. Capture these when collecting
and retain them through retries; never relabel old observations with a fresh epoch.
The gateway supplies the authenticated device identity separately from the producer
UUID, so different devices cannot collide in the receipt or stream namespace.
Accepted enqueue means saved locally. HTTP receipt `accepted` means saved by
the server, not that memory processing has finished. `/api/delivery/status`
reports processing backlog/failures; `/api/delivery/retry` retries quarantined
work explicitly. Unsupported handlers are retained as failed producer records
until installation/configuration is corrected and the user retries.

For device data, use the separate `source_observation` envelope and declare
`SourceSpec.metadata.remote_collection` as a capability object. The generated
`contracts/api/frontend-device.json` describes the request and response models.
`GET /api/delivery/collector/{connection_id}` exposes the source schema and binding;
`POST` claims it with `capability_id`, `protocol`, `schema_id`, `schema_version`,
and the captured `connection_epoch`.
Package versions are never part of this agreement. The server chooses the installed
receiver; the device cannot select a plugin target. The independent Git collector
provides an executable example. Do not opt in a source that requires server access
to paths on the device, resource references, or watch-only callbacks. See
[Explicit device collection](./plugin-extension-architecture.md#explicit-device-collection).

When `metadata.default_settings` declares `processing_consent`, require the
connection owner to opt in explicitly and expose the runtime collection capability
only while the source is enabled and consented. The host checks the live setting
on scope lookup, claim, admission and processing, including deletes. Keep the
manifest and setup catalog available while consent is off.

The host validates each upsert against `payload_schema` before admission and
processing. Two optional top-level JSON Schema annotations express constraints
across fields. Set `x-magi-object-id` to the name of the property that must match
`change.object_id`. Set `x-magi-interval` to an ordered pair of numeric property
names such as `["start", "end"]` to require a nonnegative duration. Each named
property must be declared in `properties`. Deletes must carry no payload.

The desktop still has no general collector/plugin host. Do not assume that an
Apple Photos plugin installed on the server can read a client's photo-library
paths. A client collector sends portable facts to the declared service receiver;
assets need a separate upload contract. Existing Source
poll/watch implementations continue using the host's source journal/checkpoints.

## History Importer Plugins

History importers return tuples from `get_history_importers()`:

- `importer_id`
- an async parser implementing `HistoryImporter`
- `HistoryImporterSpec`

SDK 0.2.13 adds optional calendar filtering. Set `month_timezone` to the fixed
IANA zone used for the archive's monthly sessions and implement
`MonthRangeHistoryImporter.parse(paths, *, start_month=None, end_month=None)`.
Both bounds are inclusive `YYYY-MM` strings and either may be omitted. With
a bound, discard out-of-scope and undated records before building sources, applying
total budgets, or resolving parents. Keep message and session identities stable
across all range selections. Unbounded imports include undated records. Raise
`HistoryImportEmptyError` on empty output and `HistoryImportLimitError` on a
budget overflow. Neither failure persists a partial preview. Importers that
do not declare a zone receive only the path list.

The parser receives host-validated user-selected paths and returns
`HistoryImportParseResult`. One archive may produce many independently selectable
`HistoryImportSource` values. `source_id`, `session_key`, and `message_key` must be
stable across later exports containing the same conversation; display names,
archive filenames, byte fingerprints, and list positions are not sufficient
message identities. Use `parent_message_key` when the export declares reply or
branch structure. Preserve missing/approximate time through
`timestamp_confidence` instead of manufacturing an exact timestamp.

The record timestamp contract is strict:

- `exact` and `inferred` both require `occurred_at`; use `inferred` when the
  export supplies a deterministic approximate time rather than an exact instant
- `source_order` and `unknown` require `occurred_at=None`; ordering metadata is
  not itself a timestamp
- the host may assign an internal ordering anchor to an untimed record, but it
  preserves the declared confidence and product surfaces must not render that
  anchor, or an `inferred` timestamp, as exact history

Participant identity is source-scoped by default. The host converts every
adapter `speaker_id` into an opaque participant ID that also includes the source
identity, so a local member ID reused by unrelated conversations cannot merge
people. Set `participant_identity_scope="export"` only when the declared export
format guarantees that one raw speaker ID has the same meaning across every
source in the selected export. Adapters must never use host-reserved participant
IDs such as `__document_author__`; platform sources are always persisted with
their explicit source kind rather than inferred from a speaker value.

The host owns the picker, preview, participant-to-user mapping, idempotency,
progress, retry, deletion, and memory writes. An importer must never write host
memory, choose the user's identity from a role label, or use an LLM to infer
speakers, ordering, timestamps, or missing messages. Unsupported content should
produce warnings and fail closed when structural identity is unavailable.

`display_name` and `description` are required fallback strings. Put translated
variants in `display_name_i18n` and `description_i18n` using bounded BCP 47-style
locale keys such as `en` and `zh-CN`. The host selects from these maps at render
time, so changing the application language does not require reloading the plugin.

The parser must return within the host deadline and keep its output inside the
SDK collection and text limits. It should bound warnings while parsing instead
of accumulating an unbounded list. The host runs every parser in a worker thread
(with a private event loop for an async parser) and admits at most two at once.
The deadline includes waiting for a worker slot; timing out does not forcibly
terminate Python code, and the occupied slot is not reused until `parse`
actually returns. The host verifies the selected files before and after `parse`,
so an importer must treat them as read-only and must not rewrite, extract beside,
or otherwise mutate the selected archive.

For an already imported session, a later export may reuse the existing stable
message-key prefix and append new messages. It must not insert, remove, or
reorder messages inside that prefix. Such a structurally revised export is a
replacement snapshot: the user must delete the earlier import before importing
the complete replacement.

Example:

```python
from pathlib import Path

from magi_plugin_sdk import (
    HistoryImporterSpec,
    HistoryImportParseResult,
    Plugin,
)


class ExampleArchiveImporter:
    async def parse(self, paths: list[Path]) -> HistoryImportParseResult:
        return parse_declared_export(paths)


class ExamplePlugin(Plugin):
    def get_history_importers(self):
        spec = HistoryImporterSpec(
            importer_id="example_export",
            display_name="Example history",
            display_name_i18n={"zh-CN": "示例历史"},
            description="Import an official account export.",
            description_i18n={"zh-CN": "导入官方账户导出文件。"},
            accepted_extensions=["zip", "json"],
            format_version="example-export-v1",
            export_help_url="https://example.com/export-help",
        )
        return [(spec.importer_id, ExampleArchiveImporter(), spec)]
```

## Source Plugins

A `Source` is an ongoing data-collection contribution. It produces
domain-neutral records for host ingestion; memory retention and timeline
presentation remain host responsibilities. A one-shot archive parser uses
the separate `history_importer` contribution.

Keep these identities distinct:

| Field | Meaning |
| --- | --- |
| `source_id` | Stable contribution ID, such as `timeline.example_source`; it must match the tuple ID and `SourceSpec.source_id`. |
| `source_type` | Semantic data category, such as `example_source`; declare it on the source and in `SourceSpec.metadata`. It does not identify an account. |
| `connection_id` | Host-issued identity for one account, folder, or independently configured instance. Multiple connections may expose the same source type. |

Source contracts live in `magi_plugin_sdk.sources`
([SDK sources.py](../sdk/src/magi_plugin_sdk/sources.py)): `Source`,
`PullSource`, `SourceSpec`, `SourceSyncContext`, `SourceOutput`, and
`SourceOutputMetadata`. `Plugin.get_sources()` returns
`(source_id, source_instance, SourceSpec)` tuples. The host scopes external
registrations by connection and retains the declared ID as
`metadata.local_source_id`; plugins do not invent connection identities.

Registration example (collection and output construction are omitted):

```python
from typing import Any

from magi_plugin_sdk import ExtensionFieldSpec, Plugin, SourceSpec
from magi_plugin_sdk.sources import Source, SourceOutput


class ExampleTimelineSource(Source):
    source_id = "timeline.example_source"
    source_type = "example_source"

    async def build_output(self, item: dict[str, Any]) -> SourceOutput:
        ...


class ExamplePlugin(Plugin):
    def get_sources(self) -> list[tuple[str, Source, SourceSpec]]:
        source = ExampleTimelineSource()
        spec = SourceSpec(
            source_id=source.source_id,
            display_name="Example Source",
            description="Example timeline source",
            domain="timeline",
            surface="timeline",
            sync_mode="interval",
            fields=[
                field.model_copy(deep=True) for field in self.manifest.settings_fields
                if field.key.startswith("sources.example_source.")
            ],
            metadata={
                "source_type": "example_source",
                "default_settings": {
                    "enabled": True,
                    "sync_mode": "interval",
                },
            },
        )
        return [(source.source_id, source, spec)]
```

Guidelines:

- use `domain="timeline"` when you want the source to appear as a timeline source
- set `metadata.source_type` to the same semantic category as the source instance; routing and scheduling also require the owning `connection_id`
- provide a `default_settings` object when the contribution needs stable defaults
- store settings under a stable subtree such as `sources.<source_name>.*`
- keep the source contribution visible when the source-level `enabled` setting is false; disabled sources should stay configurable in Settings, with runtime sync gated by the saved setting instead of disappearing from discovery
- when first enablement needs an OS permission prompt, expose an `activation_flow` and set `authorize_on_confirm=True`; the host will call the source authorization endpoint before flipping the source to enabled
- when a source needs lighter first-run behavior for onboarding, declare `activation_flow.first_context.max_items_per_sync` for its initial read cap and use `settings_overrides` for other settings that apply only in the first-context panel; the host uses 200 only as a safety fallback when the cap is absent
- opt into first-context or empty-source recommendations through `suggestion_descriptor.surfaces.first_context` or `suggestion_descriptor.surfaces.empty_state`; the plugin owns its name, icon, copy, scope, and order, so do not rely on the host frontend hardcoding the plugin id

### Pull Collection

A pull-capable Source implements the SDK `PullSource` protocol: set
`supports_pull_sync = True` and implement
`async collect_items(context: SourceSyncContext) -> SourceChangeBatch`.
`SourceSyncContext` carries the explicit `connection_id`, semantic
`source_type`, manual-sync flag, last accepted cursor and success time,
item limit, scoped runtime paths, and plugin settings. Return versioned
changes for that connection and source type; only the host acknowledges
cursor progress after durable ingestion.

Changes to this boundary are checked by `scripts/run-backend-type-gate.sh`.
It runs Ruff's bugbear and async checks on the source SDK, process proxy and
host ingestion path, and strict mypy on the batch ingestor, projection, gateway
and memory committer using their imported types. The paired Chrome worker
check exercises English and Chinese projections from synthetic visits.


### Persistent Watch Collection

Set `supports_watch_mode = True`, expose `sync_mode = "watch"` in the manifest,
and implement a coroutine that runs until cancellation:

```python
from magi_plugin_sdk import SourceEmitter, SourceChange, SourceSyncContext

async def watch(self, context: SourceSyncContext, emitter: SourceEmitter) -> None:
    async with self.reader.subscribe() as changes:
        async for item in changes:
            await emitter.emit(SourceChange(
                object_id=self.source_item_identity(item),
                version=self.source_item_version_fingerprint(item),
                payload=item,
            ))
```

The host starts one subscription for each enabled connection/source. It stops
the old subscription before settings replacement, disable, clear or shutdown.
Use `finally` or an async context manager to release external watchers and let
cancellation propagate. Returning or raising ends the watcher and fails its
connection. A watcher may emit after its startup request returns; an arbitrary
background task spawned by `collect_items()` cannot use that completed request's
authority. `emitter.create_resource(content, media_type=...)` returns a scoped
`ResourceRef`, and `read_resource(reference)` reads owned content. The host
chooses the source and connection; neither can be supplied in emitter calls.

Watch-only sources do not need `supports_pull_sync`. Sources advertising no
watch support retain polling fallback only when pull sync is supported. Full
content clear pauses watches before acquiring exclusive plugin admission and
resumes only after successful completion; a failed clear leaves them paused.

For the default `source_item_identity`, declare nonempty `update_key_fields`.
The SDK hashes canonical JSON with field names and value types; missing or empty
key values fail. If the upstream service has a stable opaque ID, an explicit
`source_item_identity()` override may return it. A mutable version or display
name should not become the object's identity.

### Source Hooks

Sources inheriting `Source` from `magi_plugin_sdk.sources` have access to the following hooks that control memory routing and L2 cognition behavior:

**Core contract:**

- `build_output(item)`: convert a source item into a domain-neutral `SourceOutput` (required)
- `extract_metadata(item)`: extract `SourceOutputMetadata` containing entity hints, tags, and relation candidates
- `collect_items(context)`: returns `SourceChangeBatch` with immutable object revisions, explicit upsert/delete changes, next cursor, watermark and stats. Use `build_change_batch()` when deriving revisions from normalized payloads; never reuse a revision for changed content.
- `fetch_item(item)`: optional pre-processing/enrichment before `build_output`
- `clear_user_content(context)`: remove source-owned local raw, derived, pending,
  and temporary content while preserving settings, credentials, connected
  accounts, and source progress. For plugin-managed state files, use
  `magi_plugin_sdk.fs.read_managed_text()`,
  `magi_plugin_sdk.fs.atomic_write_managed_text()`, and
  `magi_plugin_sdk.fs.remove_managed_file()` so clear hooks replace or remove
  links themselves instead of following them into user-owned files.

`SourceOutput` is now a source-truth contract, not a final display-string contract.

Required truth fields inside `SourceOutput`:

- `activity.source` / `activity.action`: stable semantic facets with `code` and `i18n_key`
- optional `activity.object`: optional semantic object facet when it materially changes retrieval or display
- optional `activity.qualifiers`: stable low-cardinality qualifiers such as capture mode or session type
- `narration.body`: factual event narration without host-owned source/action prefix
- optional `narration.title`: short source-owned headline that the host may reuse in timeline titles
- optional `timeline_presentation`: display policy for the primary timeline surface
- optional `recall` from `magi_plugin_sdk.sources.SourceRecall` (minimum SDK
  `0.2.10`), resolved once by the host at capture. For example, on a library
  loan with an edition, account and stable item number in `provenance`, pass
  this value to `self._build_output(..., recall=recall)`.

```python
from magi_plugin_sdk.sources import SourceRecall

recall = SourceRecall(
    detail_fields=("edition",), include_title=True,
    object_fields=("item_number",), scope_field="account",
    label_en="Loans", label_zh="借阅",
)
```

Use up to eight named top-level provenance fields for short authorized details.
`index="hybrid"` adds the sanitized details and tags to lexical and vector
input. `"lexical"` keeps these supplemental terms out of the embedding text.
The original narration still follows host indexing and privacy policy. This is
not a cloud privacy control. `SourceMemoryPolicy.retention_class` remains the
retention request. The host owns lifecycle, access, deletion and physical
placement. Plugins cannot request custom SQL, indexes, storage tiers or
additional access through these hints.

For exact matching, emit `domain_payload["source_facets"]` as a list such as
`[{"name": "music.artist", "text": "A"}, {"name": "music.play_count", "numeric": 1}]`.
Only declare a metric when the observation establishes it. The index accepts
up to 128 entries per observation. Names begin with an ASCII letter and allow
letters, digits, dots, hyphens and underscores (96 characters maximum).
Text and serialized JSON values are limited to 4096 characters. Numeric and
timestamp values must be finite. Provide primary places as
`photo.primary_location`, aliases as `photo.location_alias` and translated
search terms as `photo.retrieval_term`. A new provider can use established
field names without runtime registration. A new aggregate domain still
requires a host operation that defines its units and coverage semantics.

Use `object_fields` only when every part (up to four) names a stable identifier.
The optional `namespace` separates different object types sharing an ID space.
The host hashes the values and applies source, connection and optional
`scope_field` boundaries. Use the generic `object` kind unless a predefined
explanation (`url`, `track`, `github`) is accurate. Page providers must supply a
scope and validate page identity before declaring a URL key. `relation` defaults
to `standard`. Use `distinct` for independent items, `page` for templated pages,
`landing` to exclude home pages from topic offers and `reading` for meaningful
pages eligible for cross-script comparison. A relation never proves membership.

`label_zh` and `label_en` supply short fallback names. With `fold_label`, the
host compacts episode evidence using the captured title or `fold_field`.
`duration_field` optionally names a positive integer number of seconds per
row, aggregated by that field's group before rounding to minutes. Invalid
groups remain verbatim. For offline temporal summaries, a source may return
`summary_lines_zh` alongside `summary_lines` through its existing summary
feature hook. The host will not interpret private feature keys to construct
localized lines.

Important ownership rule:

- plugins own `activity` and `narration` truth
- the host runtime owns final `L1` text, timeline title/summary, and embedding projection
- plugins should not pre-compose final `{source} {action} ...` display strings inside `narration.body`

`timeline_presentation` lets high-volume evidence sources keep the raw evidence
available without flooding the primary timeline:

- `full` (default): timeline summary and L1 content both use the host-rendered full narration
- `compact`: timeline summary uses the provided short `title` or `summary`; L1 content keeps the full narration
- `evidence_only`: same compact primary display, intended for raw evidence such as OCR, transcripts, or logs that should remain searchable and openable but not inline-expanded in the main timeline

For example, a screenshot source should put OCR/AX text in `narration.body` and
`content_blocks`, then set `timeline_presentation=TimelinePresentation(mode="evidence_only", title="App: Window")`.
The timeline will show the short app/window label, while search/detail paths can
still use the complete captured text.

Typical authoring pattern:

```python
return self._build_output(
    source_item_id="track:123",
    activity=self._build_activity(
        source=self._build_activity_facet(
            code="netease_music",
            i18n_key="activity.source.netease_music",
            fallback="NetEase Music",
            embedding_fallback="网易云音乐",
        ),
        action=self._build_activity_facet(
            code="listen_music",
            i18n_key="activity.action.listen_music",
            fallback="Listening",
            embedding_fallback="听歌",
        ),
    ),
    narration=self._build_narration(
        title="Track Name - Artist",
        body="在网易云音乐听了《Track Name》，播放了 3 分钟",
    ),
    occurred_at=occurred_at,
)
```

Use `fallback` for resilient display when a translation file is missing. Use `embedding_fallback` sparingly for a short dense-retrieval head; do not dump large alias lists or schema text into the event body.

**Dedup helpers:**

- `source_item_identity(item)`: producer-side stable item identity for dedup
- `source_item_version_fingerprint(item)`: content fingerprint to detect changes in already-seen items
- `idempotency_key(output)`: business-level idempotency key written to L1

**L2 cognition hooks:**

- `l2_batch_policy(output)`: return an `L2BatchPolicy` describing batching preferences:
  - `owner`: stable owner key for durable projection-job grouping (e.g., `chrome_history:Default:github.com`)
  - `catch_up_owner`: optional secondary owner key used only when backlog is large and L2 enters catch-up mode
  - `max_events`: preferred full-batch size for this source
  - `min_ready_events`: preferred smaller ready threshold for steady-state incremental sync
  - `max_estimated_tokens`: optional token cap for one execution batch
  - `max_wait_seconds`: how long an underfilled bucket may wait before it becomes ready

L2 remains the final owner of batching policy. Plugins suggest a tighter grouping
key or preferred execution shape, but the runtime first claims durable projection
rows and then decides how leased work is grouped under backpressure. This hook
cannot enqueue raw events or create an in-memory ingestion path.

For high-volume sources such as browser history, a practical pattern is:

- `owner`: semantic primary bucket such as `profile + domain`
- `catch_up_owner`: lower-fidelity shard used only for large backlog replay
- `max_events`: large target batch size for catch-up throughput
- `min_ready_events`: smaller steady-state threshold so routine incremental sync does not wait for the full catch-up size

### Entity Hints and Relation Candidates

`extract_metadata()` returns `SourceOutputMetadata` with three fields:

- `entities`: structured entity hints (list of dicts with `mention_text`, `entity_type`, `canonical_name_hint`)
- `tags`: classification tags for the event
- `relation_candidates`: rule-based graph edge candidates (e.g., `user:self VIEWED site:github.com`)

Entity hints are injected into the L2 Phase 1 LLM prompt as **context anchors** — they help the LLM resolve entities to consistent canonical names. Hints are NOT automatically materialized into the entity catalog; only entities that the LLM independently confirms in Phase 1 output are persisted.

Relation candidates are persisted as rule-based graph edges without LLM involvement.

### L2 Extraction Profiles

Each event source is mapped to an `ExtractionProfile` that controls L2 cognition behavior. Source-specific profile IDs use the `source.*` namespace so they remain distinct from the product Timeline surface. Profiles define:

- `source_types`: which normalized event source values use this profile
- `allowed_entity_types`: which entity types LLM may create (e.g., `software`, `media`, `person`)
- `allowed_predicates`: which predicates LLM may use (e.g., `USES`, `INTERESTED_IN`, `VIEWED`)
- `allowed_assertion_families`: which ToM assertion families are permitted (empty disables assertions)
- `allow_graph` / `allow_assertion`: master switches for graph and assertion writing
- The host uses `extraction_instructions` for the Phase 1 prompt. A nonblank `phase1_instructions` value takes precedence.
- `derived_assertion_specs`: host-validated graph-derived assertion specs for accumulated source evidence

Phase 1 instructions guide entity and grounded Claim extraction. The host then owns semantic routing and every Assertion field, including family, trait, slot, target, value, evidence, confidence, promotion horizon, lifecycle, and governance action. The host renders factual summaries directly from grounded Claims. Extraction profiles have no separate wording-model instructions. Plugins can declare derived assertion specs when they know source-specific accumulated evidence patterns, but the host still validates assertion families, traits, lifecycle, and source-tier governance.

Canonical assertion families are `stress`, `mood`, `engagement`, `trigger`, `relationship_shift`, `group_atmosphere`, `public_sentiment`, `identity_profile`, `communication_profile`, `preference_profile`, `interest_profile`, `project_profile`, `goal_profile`, `routine_profile`, and `state_profile`. Use `preference_profile` only for grounded likes and dislikes, `interest_profile` for grounded attention or interest without affinity, `project_profile` for active project work, `goal_profile` for concrete intentions, and `routine_profile` for repeated behavior rhythms and habits. Do not use assertion family names as graph predicates or graph object refs.

Personal-document profiles for `local_documents` and `obsidian_vault` allow
semantic self-reports through the full ontology with `allow_assertion=True`.
Their structured hints remain limited to concept/topic `REFERENCES`; links and
tags alone cannot establish preferences or intentions. The host adds shared
document attribution instructions and rejects structurally quoted/code evidence,
while the model must preserve the actual subject and `assertion_mode` in ordinary
prose. Search-only tiers remain ineligible for cognition. Opening the semantic
profile does not bypass confidence, promotion, time, review or retention rules.

Coding-history sources likewise allow the full ontology for semantic self-reports,
but retain narrow structured hint allowlists. Preserve sender roles, typed content
blocks, user-turn boundaries and source whitespace; do not flatten tool results or
assistant output into user prose. The host applies the author-prose filter to user
conversation evidence and preserves semantic assertion mode and subject checks.
History importers' `role_hint` is durable source provenance: assistant/other records
cannot be confirmed as self, and a stable message identity cannot change role on
reimport. Unknown human identities still require host-owned user confirmation.

Plugins contribute source profiles with `get_extraction_profiles()`:

```python
from magi_plugin_sdk import ExtractionProfileSpec, Plugin


class ChromeHistoryPlugin(Plugin):
    def get_extraction_profiles(self) -> list[ExtractionProfileSpec]:
        return [
            ExtractionProfileSpec(
                profile_id="source.chrome_history",
                source_types=["chrome_history"],
                allowed_entity_types=["software", "media", "person", "topic"],
                allowed_predicates=["USES", "INTERESTED_IN", "VIEWED"],
                allow_graph=True,
                allow_assertion=False,
                extraction_instructions="Treat browser history as observed page titles, not user-authored text.",
            )
        ]
```

Example (Chrome history):

```python
extraction_instructions=(
    "These events are browser history page titles, NOT user-authored messages.\n"
    "Predicate guidance:\n"
    "- USES: for tool/platform usage (GitHub, ChatGPT)\n"
    "- INTERESTED_IN: for repeatedly browsed topics\n"
    "- VIEWED: for individual content consumption\n"
    "Entity rules:\n"
    "- Be SELECTIVE: only extract entities that reveal user interests or tool usage\n"
    "- MERGE related content: multiple pages about the same topic → one entity\n"
    "- SKIP noise: error messages, email addresses, UI element names\n"
)
```

Example (graph-derived profile assertion rule):

```python
derived_assertion_specs=[
    {
        "rule_id": "chrome_history.content_interest",
        "source_predicates": ["INTERESTED_IN"],
        "source_types": ["chrome_history"],
        "object_types": ["topic", "media", "person", "group", "organization", "product", "technology"],
        "trait_family": "preference_profile",
        "trait_name_template": "interest.{object_slug}",
        "min_observations": 3,
        "min_distinct_days": 2,
        "source_domains": ["external_activity"],
        "value_strategy": "canonical_name",
    }
]
```

The host validates plugin-declared entity types, predicates, assertion families, and structured-hint allowlists against the backend L2 ontology before using a profile. Host-owned chat profiles remain in `backend/configs/l2_extraction_profiles.yaml`; source-specific profiles belong with the plugin that owns the source semantics. Unmatched external activity uses the restricted `source.default` profile. The host reserves this ID.

## Declaring Settings Fields

Frontend settings are generated from `ExtensionFieldSpec`.

Supported field types:

- `switch`
- `select`
- `input`
- `number`
- `secret`
- `path`
- `tags`

Important conventions:

- use stable dot-notated keys such as `sources.photo_library.source_path`
- for a scalar `path` field, set `path_kind="directory"` or
  `path_kind="file"` so the host renders the matching native picker; keep an
  array default for fields that accept multiple directories
- group fields with `section`
- choose the correct `surface`
- order fields explicitly with `order`

Typical surfaces:

- `extensions`
    plugin package level settings shown on the Plugins page

- `timeline`
  source settings shown in Timeline & Sources

- `tools`
  reserved for tool-facing settings surfaces

Declare the field in `plugin.toml`; Python runtime views select these fields
from `self.manifest.settings_fields`.

```toml
[[plugin.settings_fields]]
key = "sources.example_source.sync_mode"
type = "select"
label = "Sync Mode"
description = "How synchronization is performed."
default = "manual"
section = "sync"
surface = "timeline"
order = 10
options = [{ label = "Manual", value = "manual" }, { label = "Interval", value = "interval" }]
```

Settings presentation is declarative and shared across installed-plugin, channel
and data-source pages. Use sections such as `general`, `sync`, `filters` and
`privacy` for everyday controls. Use `section = "advanced_settings"` for editable
technical parameters; the host renders them in a collapsed Advanced settings
section. Keep privacy exclusions in their own visible section. `advanced` is
reserved for internal controls, and `activation` for first-run fields; neither is
an ordinary settings section. Preserve field visibility conditions, bounds and
explicit defaults. The renderer never infers importance from plugin IDs or field
names.

All existing-connection edits participate in the global Settings Save/Discard
workflow, including changes made while switching plugins. The host preserves
connection identity, revision checks, write-only credentials and failed drafts.
Setup/authorization actions and sync operations remain explicit immediate actions;
they must not run against uncommitted settings. A new plugin needs only these
manifest declarations and its backend implementation to reuse this UI. Use the
existing `settings_actions` and `settings_ui_blocks` presentations for QR login,
authorization and resource selection; a new presentation requires a shared host
extension, never a one-off plugin settings page.


## Reading Persisted Settings

Plugin settings are injected into `self.settings`.

Recommended pattern:

- choose one stable subtree per capability family
- merge persisted values over code defaults
- do not assume missing keys exist

Example:

```python
defaults = {"enabled": True, "sync_mode": "interval"}
current = dict(defaults)
current.update(self.settings.get("sources", {}).get("example_source", {}))
```

## Where Settings Persist

Each connection owns settings, opaque credential references, an enabled flag,
readiness and an optimistic revision. The host stores these privately under
`runtime_dir/plugin-connections/`. Resources and retained content are separate
from private account/cursor state. A local content clear preserves source
progress and imported host memory; disconnecting removes connection state and
credentials after runtime shutdown. Global forgetting is a separate host flow.

## Frontend Behavior

Magi renders manifest field, action and resource schemas. It never loads
plugin-owned frontend code. Numeric fields use `minimum`/`maximum`; credentials
are write-only and never appear as masked round-trip setting values. A saved
required credential can be explicitly removed, disabling the connection in the
same revision-checked update. Configure multiple accounts independently.


## Testing Recommendations

When adding a new plugin or contribution, validate at three levels when relevant:

- plugin manager behavior
  discovery, enable, disable, reload

- registry integration
  tool or source is visible in the correct runtime registry

- API or UI surface
  settings metadata is serialized correctly and appears in the expected frontend page

Useful existing references:

- Backend plugin tests under [backend/tests/plugins](../backend/tests/plugins)
- Backend plugin API tests under [backend/tests/api](../backend/tests/api)
- [settingsPage.test.tsx](../frontend/src/__tests__/settingsPage.test.tsx)

Validate companion packages against the real host registrars from a paired
checkout with the companion's pinned SDK and shared storage library installed.

```bash
python scripts/check-plugin-runtime.py \
  --plugins-repo ../magi-plugins \
  --python ../magi-plugins/.venv/bin/python \
  --report /tmp/plugin-runtime.json
```

The check starts two separate workers per executable package, validates actual
contribution registration and tool policies, and verifies independent cleanup.
It never invokes collection, channel startup, tools or settings actions. Worker
dependencies must be installed explicitly; the script does not fall back to an
unrelated system Python. Use `--package <id>` for a focused rerun.

## Built-In Examples

Use these as the primary templates:

- [core-tools plugin](../plugins/core-tools/plugin.py)
- `chrome-history` plugin in the companion `magi-plugins` repository under `plugins/chrome-history/` - full source with entity hints, L2 batch policy, and extraction metadata

## Common Mistakes

- forgetting to include `plugin.toml`
- returning raw dictionaries instead of typed specs
- using unstable setting keys that change between reloads
- exposing timeline sources without `metadata.source_type`
- trying to ship plugin-owned frontend code instead of field metadata
- assuming new external plugins auto-enable after discovery
- relying on `official = true` in an external manifest instead of the registry allowlist
- declaring dependencies without regenerating and committing `requirements.lock`
- omitting or understating user-visible capability declarations
- returning entity hints with types not in the source's `ExtractionProfile.allowed_entity_types`
- using full page titles as canonical entity names instead of concise subject names

## Related Documents

- [Unified Plugin Architecture](./plugin-extension-architecture.md)
- [Project Overview](./project-overview.md)

## Optional personal-task candidates from sources

A source may explicitly contribute `SourceOutputMetadata.task_proposals` as a
list of `{key, title, body_md}` objects. The host accepts at most twenty proposals
per source object. Keys must be nonempty, unique within that object, and stable
across revisions. Titles are limited to 300 characters; Markdown context to
100,000. No status, reminder, user identity or arbitrary mutation is accepted.

The host binds connection/source/object identity and the ingested evidence event,
then creates an inbox candidate. It never silently becomes an active commitment.
A repeated proposal is idempotent; source updates do not overwrite accepted or
edited candidates. Deleted candidates remain suppressed on replay. Contributions
are optional: ordinary notes, observations and history imports do not become
personal tasks just because their text mentions future activity. A proposal is
saved before the source receipt advances, so source retries can recover admission
without duplicates. The source must still follow the usual authorship and
attribution rules when deciding what to propose.

### Thread-aware channel bindings

A messaging adapter passes its provider thread identifier as `external_thread_id`
to session mapper `resolve_or_create`, `lookup` and `delete_mapping`. Omit it only
for an unthreaded conversation. `ChannelSessionMapping.external_thread_id` carries
the same identity on replies and controls. Connection ownership remains host-issued;
a plugin supplies its local channel name and cannot select another connection.
### Output device discovery

An audio contribution can implement `AudioOutputChannel.list_targets()` and return
bounded `AudioTargetInfo` values. The host validates connection ownership and scopes
each device to the installed connection before exposing it in the endpoint catalog.
Discovery reports availability, not authorization or proof of playback. Playing,
querying and stopping audio continue to require the exact target and request ID;
an uncertain playback result must not cause an automatic repeated physical action.

### Confirming durable message delivery

Every messaging channel implements `deliver`. The worker receives `OutboundContent`
with text, attachments, formatting and a stable `delivery_id` for durable sends.
The host keeps `DeliveryContent` for its own outbox and desktop rendering. A
messaging worker never receives the local trace, persona, UX plan or raw message
payload as part of a delivery or revision. A text-only callback is insufficient.
A channel must use the supplied `ChannelTarget` address (including thread), return
its own contribution ID, and echo `target.magi_session_id` and `content.delivery_id`
in `DeliveryReceipt`. The host scopes the channel ID to the plugin connection.
Return a receipt only after all requested text and attachments are confirmed;
raise on partial, missing or unknown confirmation. A failed formatting request
may be corrected only when the provider explicitly rejected it before sending.
Timeouts must not trigger an unkeyed fallback send.

`supports_idempotent_delivery` defaults to false. Set it true only if the provider
persistently deduplicates the complete delivery using the same delivery ID across
process restarts. The host then permits bounded retry with that exact key and
payload. Without that guarantee, interrupted sends stay uncertain for inspection.
This message outbox does not replay tool invocations or physical device actions.


### Time-sensitive operation validity

SDK 0.2.5 adds `OperationSpec.max_request_age_seconds` for operations whose
intent can become stale, such as a device action. Select the limit from the
operation's product semantics. `timeout_seconds` still limits handler execution;
it does not expire an old queued request. Both constraints apply independently.

The host supplies `InvocationIdentity.accepted_at_ms` from the original input.
Chat recovery resolves that time from the durable turn instead of the new tool
invocation. Non-chat host producers preserve their original acceptance time
across queues and restarts. Plugins and model arguments cannot extend it.
Freshness-bound operations reject missing provenance as
`COMMAND_ORIGIN_UNAVAILABLE` and expired intent as `COMMAND_EXPIRED` before the
handler runs. Operations without this policy keep their existing behavior.


## Storage providers

The bundled worker includes the independent `magi-chat-storage` package for
relational providers. Its SQL and transaction logic is shared by SQLite and MySQL.
Version `0.1.2` of the shared workflows requires SDK `0.2.12`. The ports
include message search, session-scoped attachment paging, idempotent
command transcript writes and atomic outcome commits. Storage providers
declare `contribution_types = ["storage"]`. A package
returns `(StorageProviderSpec, provider)` pairs from `get_storage_providers()`.
Each provider declares supported domains, a credential-free stable target identity
and contract version 1, and implements `open`, `invoke`, `close`. Repository
operations use the finite typed `storage_ports` method catalog; raw SQL and driver
objects never cross the worker boundary. Use `RepositoryDispatcher` for validation
and `SnapshotTransport` for complete logical export/import. Own each import in one
transaction and preserve idempotency, ownership, revision and deletion fences.

L1 providers expose `history_watermark` (clear generation and maximum event
sequence) and `query_event_history` for owner reads. Apply the owner, active
visibility, optional source and connection, half-open time bounds and sequence
watermark before ordering by `(timestamp, event_id)` in the requested direction.
Use a strict key comparison. Title/body matches must include short literal terms.
When `EventHistoryQuery.source_label_facets` is set, also select candidates
whose event-bound text in `SOURCE_LABEL_FACETS` or `media_object.location`
matches the literal. Apply this alternative inside the same scope and before
the page limit. The host rechecks original text, visible labels and current
read permissions on every page.

Early providers cannot contribute tools/sources or depend on other plugin packages.
They own their database clients and migrations and must work before normal plugin
activation. Maintenance opens with `migrate=False` must verify the existing owner
and cannot silently initialize a different schema. Package settings and secrets
use ordinary connection fields/credentials. Database replacement requires offline
transfer; a provider must never retry an ambiguous write or silently change targets.
The reference external implementation is `magi-plugins/plugins/storage-mysql`.

### Declaring historical source reads

A pull source opts into individual history windows through the list
`SourceSpec.metadata["backfill_scopes"]`. Valid choices are `last_7_days`,
`last_30_days`, `custom`, and `full`. Missing declarations offer no backfill.
Dated requests carry frozen Unix seconds in `initial_sync_start_ts` (inclusive)
and `initial_sync_end_ts` (exclusive) on every page. Filter original members
before grouping and populate `SourceChange.occurred_at` in seconds. The host
rejects unverifiable times and out-of-range pages. Calendar events may overlap
the start. Report failures as exceptions, never as a successful empty page.

The browser, music, media, calendar, photo and Git source contracts require
an observation timestamp on every incoming upsert, including live updates.
Browser visits also require their original URL. A missing field fails the
page before queueing or journaling, leaving its cursor available for a
corrected read. For a missing required timestamp, the pull executor ends
that job immediately with `failure.code = "missing_observation_time"` in
source status and sync history. Update the source plugin and start a new
sync. The host never substitutes a time from the payload or collection
clock. Transient collection errors retain their retry budget.
Policy exclusions can advance progress. Display names of
attached resources participate in the path policy. A source deletion must
carry neither a payload nor attached resources.
