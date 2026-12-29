# Tool And Plugin Management

[Product Configuration Guide](../product-configuration-guide.md)

`environment_query` distinguishes the interaction client from the Magi service
host. Desktop/browser message sends attach only an advisory OS family and IANA
timezone. These facts live in the accepted turn's delivery envelope, not the
visible message, L1 evidence, or personal memory. Retries retain the first
accepted snapshot; a new turn captures new context. Snapshots expire after
30 minutes, never confer device access, and cannot be borrowed from another
user, conversation, or turn.

`current_time` uses a fresh client timezone when available and otherwise labels
its answer as service-host time. `target=client` requires a fresh client zone;
`target=service` explicitly selects the host, and an explicit IANA `timezone`
supports questions about other places. Missing user context must not be inferred
from the host timezone or location.

The environment tool's location section reads existing Wi-Fi/IP samples only.
Each observation retains its source, age, expiry and estimated precision; it
does not perform new collection or return raw coordinates. Host samples do not
establish the user's current city, and IP observations may describe a network
exit. Unknown or stale context stays explicit. Current-content sharing continues
to use chat attachments, and long-lived preferences use governed memory; this
capability adds no screen capture, device inventory or parallel profile store.

The read-only `task_query` tool answers questions about actual background work
using the same durable tasks shown by the task page. It defaults to the active
conversation; `scope=user` includes other conversations owned by the current
user. Queries expose bounded status, summary, failure and waiting-for-user
facts, never internal prompts, checkpoints, or raw execution payloads. Empty
results are distinct from unavailable service or inaccessible task errors.
The tool does not start, retry, or cancel work, and a running state does not
provide a completion percentage or estimated finish time. Future schedules
remain owned by `schedule`, child-run control by `agent`, and execution detail
inspection by `trace_query`.

Tool management covers:

- builtin tools
- provider-backed tools
- external skills
- plugin-contributed tools
- plugin package lifecycle

Expected product behavior:

- users can inspect discovered plugin packages in a dedicated Plugins area
- users can install, inspect, reload, rescan and uninstall packages
- after installing source plugins from Settings, offer **Configure now** or
  **Later**. Configuration opens the exact installed plugin under Data sources;
  grouped installs offer each newly installed source once after the batch.
  Installation alone never creates or enables a connection. The guided source
  connection journey already includes configuration and does not repeat this prompt.
- visually grouped marketplace packages expose entry-level management. Removing
  one entry disconnects only that package's connections and uninstalls only that
  package; source content already imported into memory is retained until the user
  deletes it through the source or memory lifecycle.
- users create named connections and enable or disable each connection separately;
  multiple accounts of the same package never share settings, credentials or progress
- source, channel and installed-plugin configuration shares the Settings footer's
  Save, Discard, dirty indicator and close guard. Drafts survive navigation between
  categories and accounts. Each connection retains its own revision and write
  boundary; a global save captures all submitted drafts before any asynchronous
  work, retains failed drafts, and advances only confirmed baselines. New edits
  during a save remain unsaved. Background refresh never rebases a dirty draft.
- source switches stage that source's flag within its connection; connection
  switches stage enablement of all its contributions. Initial setup, authorization,
  synchronization, clearing content and disconnecting remain explicit operations.
  Actions that use persisted configuration wait until local edits are saved or
  discarded. Creating a connection never happens merely by opening settings.
- a sole connection opens directly; multiple accounts require a selection. Normal
  operation has no reload-list button: state refreshes automatically, with Retry
  on loading failures. Source settings show a compact status summary; other
  available sources and connection-management operations are disclosed on demand.
- plugins declare normal sections for common fields and `advanced_settings` for
  editable technical parameters, collapsed by default. Privacy exclusions remain
  visible. Internal `advanced` controls and first-run `activation` fields are not
  ordinary connection settings. This is shared host UI, with no per-plugin pages.
- switching a source configuration tab preserves unfinished tag input for fields
  that stay visible on the same connection. Only pressing Enter or the add button
  adds the tag to the settings draft. Hidden controls unmount, secret visibility
  resets, and local input is never transferred to another plugin or connection.
- the shared connection dialog uses a single-column form without a generic form
  introduction or a redundant lone section title. Plugin purpose, field help,
  section notes and multi-section headings remain visible; access approval and
  required-field validation retain their existing boundaries.
- opening a connection dialog from Settings keeps the settings workspace mounted
  underneath, preserving its selected page, scroll position and unsaved drafts.
  Moving focus to another dialog is not a settings-close request. Closing the
  connection dialog reveals the same settings page; explicit settings dismissal
  still uses the unsaved-change guard.
- an absent connection-field default remains omitted, including an SDK default
  serialized as null. Concrete defaults such as false or zero retain their value.
- connection editors share field validation between inline feedback and the submit
  boundary. Disabled drafts may omit required setup fields; enabling requires the
  active required fields. Explicit values, including hidden fields, must retain
  their declared types and ranges, and invalid values never trigger a save request.
- built-in tool settings remain in Tools; packages do not own account settings
- users must see a plugin's declared system and data access before installing it;
  trusted process execution also discloses access under the local user's OS permissions
- the shared installation review leads with the selected plugin's icon and purpose;
  dependency versions and file paths are available in expandable details. Access
  purposes, network destinations, and native execution remain visible before approval.
  Onboarding identifies the connection and explains why its connector must be installed.
- uploaded/local packages require an explicit digest-bound execution review in
  Installed Plugins before connection setup or enablement; authorizing a package
  does not create or enable any connection
- marketplace installs and updates require approval of the complete package plan;
  updates expand package details by default, including affected dependencies and consumers
- uploaded plugin archives must be uploaded once, inspected from a backend-owned
  temporary copy, and installed only by confirming the same short-lived
  candidate and content digest; cancellation, expiry, success, and failure must
  clean up that temporary copy
- archive filenames must never select local write or cleanup paths, and archive
  extraction must reject traversal, links, special files, ambiguous manifests,
  path collisions, oversized manifests, and bounded-size violations before
  installation; archive inspection and installation must use a bounded,
  dedicated work queue
- archive inspection reviews structure and declared access, not the code's
  actual behavior; package trust must be granted before running any setup or
  active worker, and installing alone never enables a connection
- file installation must reject an id that is already installed instead of
  silently replacing code or inheriting an existing account; the package
  remains inactive until an explicit connection is enabled
- official badges must come from the maintainer-controlled registry rather than a plugin's own claim
- plugins with third-party Python dependencies must pass exact-version,
  hash-verified, prebuilt-package installation before they are enabled; source
  builds, direct URLs, local paths, and installer directives are not accepted;
  dependency count, lockfile size, installation disk usage, filesystem entry
  count, and retained installer output must all have explicit host-owned limits
- plugin-provided settings are rendered from backend field metadata rather than custom plugin frontend code
- dynamic field values enter the UI as unknown data and are checked against the declared field kind before saving. Installation and activation use the same validation and conditional-visibility rules as the settings fields. Hidden required fields do not block unrelated activation choices. Numeric blanks are never converted to zero; invalid JSON stays in the draft with a field error until corrected. A native picker failure is visible and retryable.
- tool surfaces should continue to reflect runtime-registered tools rather than hardcoded frontend lists
- `/api/tools/{tool_name}/config` owns tool enablement, provider selection, credentials, and web-fetch network policy; `/api/config` does not expose or write a second tool configuration model
- skill selection remains a separate `skills` field in system configuration, persisted only to the runtime `tools.skills` path
- `system-settings` accepts explicit `app.<field>` and `tool.<name>.<field>`
  addresses for reads and writes. Bare paths and empty segments are invalid.
  The only `app.tools` entry is `app.tools.skills`. Tool configuration goes
  through the registered owner, and settings outside its published surface
  remain with the product settings flow. Only declared leaf fields and
  existing mapping keys are addressable. Plugin trust and consent, storage
  bindings, owner-channel identity, external memory use and privacy filters
  are read-only in this tool. Host authorization and the live registration
  are rechecked before saving. The center compares the typed snapshot under
  its configuration write lock, pauses affected embedding rebuilds and
  verifies the actual saved field. Secret values are masked on reads and
  writes. A runtime refresh failure preserves the committed effect and blocks
  automatic repetition.
- general settings and persona research retries use the same tool API for the web-fetch fake-IP setting; saving unrelated settings must preserve every previously saved tool value
- tool configuration responses omit sensitive values, while system configuration responses mask only their own LLM and proxy credentials
- settings save baselines come from confirmed server state: plugin updates use the returned package, and tool writes require a successful acknowledgment followed by canonical readback. A partial failure preserves the unsaved drafts without relabeling them as saved; each completed resource retains its confirmed baseline. Duplicate save and plugin actions are guarded while pending.
- saving captures a submitted draft per resource. A confirmed response advances
  its saved baseline but replaces the editable draft only if that draft still
  matches the submitted snapshot. Edits and theme previews made during a save
  remain unsaved and survive completion; Discard restores the confirmed baseline.
- Enter-based submission in chat, persona preview and manual memory input respects
  IME composition. Confirming a candidate word never submits the unfinished input.
- launch-at-login configuration and its system application are distinct outcomes.
  Native errors or readback mismatches stay visible across Settings reopenings;
  retry reapplies the confirmed preference without repeating an unchanged config
  write. Discarding edits cannot claim a failed system operation has succeeded.
- source and installed-plugin fetch failures have explicit retryable errors and preserve the last snapshot. Older responses and callbacks after unmount cannot overwrite newer state. Registry refresh failure remains visible separately from installed source availability.

Tool-specific expectations:

- users can enable or disable supported builtin or plugin-provided tools
- A web fetch gets one `timeout_ms` for address checks and all provider attempts
  (1,000–120,000 ms, default 15,000). Each fallback receives the remaining time.
  Verification subprocesses and file searches also respect outer limits. Shell
  foreground waits are distinct from stopping or verifying a live shell job.
- MCP initialization has one positive `init_timeout_ms` limit covering transport
  startup, handshake and initial discovery. `call_timeout_ms` sets the registered
  tool limit, including fractional seconds. Sending and receiving a request share
  the remaining time. The client closes the POST stream on reply, timeout or
  cancellation. A timeout does not prove a remote write was rolled back.
- MCP servers expose all discovered tools only until the user pins an explicit
  per-server selection; after that point, newly advertised tools remain hidden
  until selected, while runtime approval continues to use the shared permission
  gateway rather than a separate MCP-specific prompt path
- tool-specific configuration is shown only when relevant
- built-in tool enable switches are enforced at execution time, not just displayed in settings
- registered and enabled web-search and web-fetch are included in ordinary chat's initial tool catalog, subject to feature and model availability; users do not need a tool-discovery step before searching or reading a page. This exposes the capability without automatically making network requests or changing tool permissions and network policy.
- weather defaults to keyless Open-Meteo for global first-run usability; QWeather remains available for users who prefer it and requires an API key, with API host kept as an optional override when the default endpoint is not accepted by the account
- weather, search and fetch share the host provider catalog used by tool
  settings. Only native transports accept center provider credentials or proxy
  URLs. Endpoint settings reject embedded credentials and query strings.
  Changing the connection, provider, credentials, network policy or execution
  audience invalidates cached search and page results. Every fetch renews its
  address checks before a cache hit can release content.
- web search starts with the configured default provider and may fall back to other configured providers in a deterministic order; tool results should expose the actual provider and whether fallback was used, and an identical successful query can return a deep copy of the full provider result within the same agent, owner and session for 15 minutes, including on a repeated call in one turn. Query case, spacing, date bounds and provider selection are distinct
- web-search accepts either, both, or neither of `start_date` and `end_date`; each supplied date must be a valid ISO date, and the start must not follow the end when both are present. Omitted bounds stay open rather than defaulting to today. Bounds are forwarded as `after:` / `before:` query hints, with only the supplied bounds recorded in `date_range_applied`; filtering remains provider-dependent. Invalid dates fail before provider execution and can be corrected in the same run.
- web-search request pacing is shared across workers for providers with account-level request ceilings; Brave requests reserve process-wide one-second slots, and an HTTP `Retry-After` response extends the shared cooldown before that provider is used again while other configured providers remain eligible for fallback
- DuckDuckGo is the keyless default for web search, but its availability depends on user network conditions and anti-bot checks; Brave, Tavily, and Perplexity require user-provided API keys; SearXNG is available when the user provides a trusted self-hosted instance URL
- DuckDuckGo anti-bot challenge responses are terminal for the current turn; the assistant should ask the user to configure another supported search provider instead of retrying the same provider loop
- web fetch selects a transport per request. Automatic mode tries direct HTTP first and falls back to browser rendering or curl when needed. There is no persisted provider selection or base URL for these transports. The tool API accepts only declared provider fields, enablement and the three fetch network settings
- web fetch can directly read a known URL from the user, prior context, or search results when page details, verification, or source text are needed; a prior web-search call is not required
- model-facing web results use concise source lists or page text; provider diagnostics remain in structured execution records. Search snippets are distinguished from full-page reads. Fetch results report content truncation even when provider metadata is disabled, and the runtime's bounded observation budget may further shorten a page with an explicit notice.
- web fetch is primarily for public web content and may reuse successful fetch results from a short-lived in-memory cache; localhost, private-network, link-local, multicast, reserved, and otherwise non-globally-routable targets are blocked before provider execution unless the user explicitly enables private-network fetch and allowlists trusted hostnames, host:port values, IPs, or CIDR ranges
- direct HTTP and curl use the numerical addresses approved by the network policy while preserving the original HTTP host and HTTPS certificate name. HTTP revalidates each redirect. A destination policy denial ends automatic fallback, and cached results are scoped to the network policy and configured proxy. A user-configured upstream proxy owns its onward connection and must enforce the intended destination restrictions there.
- direct browser rendering runs Chromium offline. The host supplies public-page GET and HEAD responses through the same checked HTTP transport, including redirects and cross-origin resources. The renderer forwards content-negotiation headers and limits each decoded resource to 5 MiB. Pages that depend on login cookies, form submissions, service workers, or live connections can render incompletely. Configuring an upstream proxy uses Chromium's native networking through that proxy.
- hostname resolution through the RFC 2544 benchmark range (`198.18.0.0/15`) is enabled by default for Clash, Surge, or sing-box TUN fake-IP DNS without enabling general private-network access; users may disable this compatibility setting, literal benchmark-range URLs, RFC 1918 addresses, loopback, link-local, and metadata targets remain blocked, and persona reference research should offer an inline enable-and-retry action if the setting was disabled and this exact compatibility problem is detected
- file read should stay low-friction inside the active conversation workspace; reads outside that workspace are allowed only through the existing permission flow, with sensitive user paths such as SSH, cloud, CLI credential, and netrc files classified as higher risk
- file permission checks share path expansion with the file tools (whitespace, home directory, and environment variables); workspace and sensitive-path checks also resolve symbolic links before classifying access
- model observations for file reads, directory listings, glob/grep matches, file diffs, command output, and text attachments use bounded readable text. They preserve resource identities, match line numbers, command status, and truncation/continuation signals. Programmatic tool results, write receipts, validation reports, settings, and task or asset handles remain structured.
- Native Bash or PowerShell starts disabled. Enable the registered dialect in
  built-in tool settings. The switch applies to discovery, exported schemas,
  slash commands and each dispatch. A command still requires its own permission
  decision. Disabling new commands leaves existing jobs observable and stoppable.
- normal shell exits, including failed tests, remain available as execution results for repair and a new invocation. Long commands return a job handle instead of being killed at the foreground wait limit; the assistant can inspect or stop the job, and explicit background startup is distinct from command completion.
- completion follows the operation: document saves require complete content checks, settings require saved-value readback, deletion requires absence, and rollback requires matching the restored snapshot. A read-only diagnostic may report problems without being forced to modify the target. Empty files can be read successfully before an authorized overwrite.
- external skills are discoverable from the backend rather than hardcoded
- Settings and operator tooling expose more of this surface than first-run onboarding

The exact tool list may change over time, but the product should preserve these principles:

- clear enable/disable state
- explicit provider configuration where required
- separation between builtin tools and externally loaded skills

## Direct tool commands

The picker reads the service catalog. Submitting a tool calls
`POST /api/commands/run` with the active session and workspace and a required
`idempotency_key` (1–128 ASCII letters, digits, underscores or hyphens).
Keep this key and all inputs on a transport retry. The dialog keeps the key
per argument set while open. Opening a new dialog starts a distinct operation.
On HTTP 409 or an uncertain effect check the original session and target
before starting another operation. The result includes the effective outcome
and message references. A preflight rejection has a null invocation reference.

## Local shell hooks

A service owner can explicitly install trusted commands in
`$MAGI_HOME/config/hooks.json`. The file is optional. The service loads it at
startup. Other applications' settings and project files are never imported.
Commands run as the service user and can receive private contents of an event,
including prompts or tool arguments. Review each command before enabling it.
Use the event names in the [hook contract](../plugin-extension-architecture.md)
as keys. Each list runs in order. A matcher is a case-sensitive substring of
the tool, skill or submit event name. Omit it to match the whole event.

```json
{
  "PreToolUse": [
    {"matcher": "bash", "command": "/usr/local/bin/check-shell", "timeout_s": 5}
  ]
}
```

The host writes one SDK `HookContext` as JSON to stdin using a minimal process
environment. A successful command may return a single `HookDecision` in JSON,
for example `{"outcome":"deny","reason":"Approval required"}`. Empty stdout
continues execution. Exit 2 denies the request even if stdout says otherwise.
Other errors, missing or invalid entries, malformed output, and timeouts are
diagnosed and skipped. Use the host permission policy for mandatory controls.
The gateway also limits each handler to 60 seconds. Calls, cancellations, and
shutdown use the SDK process-tree lifecycle. Only complete output is parsed.
