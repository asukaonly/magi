# Desktop settings and lifecycle

[Product Configuration Guide](../product-configuration-guide.md)

## Desktop navigation

The 232 px sidebar keeps the active persona, new chat, Conversation, Timeline,
Memory, Tasks, recent conversations and Settings available across pages.
Conversation returns to the selected session and shows the total unread count. The title bar button
or Cmd+Backslash (Ctrl+Backslash on Windows/Linux) toggles it independently of
the current route. Memory and Tasks share the middle of the window title bar for
module navigation, including when the sidebar is collapsed. The task canvas
starts with its view toolbar. Stories and Episodes share a mode switcher, with
story categories and their counts alongside it on the story page. Operator destinations follow the
existing developer-mode preference. Opening a non-chat page loads recent
conversations without creating an initial session. Reopening Timeline, Memory or
personal tasks displays the last confirmed page for the same center and filters
while the page refreshes. These snapshots live in process memory and are cleared
when the center changes or its content is reset. Source availability is confirmed
again on each visit.

## Settings Page

Saving a preference on a running center writes the affected configuration file.
Model and network changes refresh the LLM runtime. Channel adapters refresh when
their provider, core model selection, network or plugin configuration changes.
A deferred runtime still initializes when settings are saved.


The settings page is the persistent configuration home after onboarding.

It should provide a stable place where users can revisit and update:

- preferences
- model and provider settings
- conversation settings
- personality settings
- memory settings
- code agent settings
- timeline settings
- plugin settings
- tool settings
- relevant system/runtime settings

Expected behavior:

- settings are grouped by category
- Application settings use focused sub-sections for interface and language,
  desktop and notifications, center connections, network and proxy,
  diagnostics and logs, and About Magi instead of one long form
- Model Settings has two navigation entries: Service Connections and Model Selection.
  Service Connections owns provider addresses, credentials and enabled capabilities.
  Model Selection groups Text & Images, Speech Recognition and Speech Synthesis
  within the page. Online models use configured connections; local models can be
  downloaded without adding a connection. No introductory banners or reciprocal
  jump buttons duplicate this navigation. Direct speech-model links select the matching category within
  Model Selection and keep the same sidebar entry highlighted.
- Voice & Devices owns the speech-input and automatic-reading toggles and microphone/speaker test,
  with direct links to model configuration. Moving between those pages preserves
  the general-settings draft. Automatic reading remains a device preference that saves immediately.
- Speech Synthesis has one model picker, grouped by Local model (Server model
  when connected remotely) and saved service connections. Voice, speed and
  expression controls follow the selected model's declared capabilities.
  The interface does not require users to understand internal center terminology.
- Model status and download actions remain visible; resource provenance and
  installation details belong in documentation. Speech Synthesis retains its
  dedicated revision-aware save action and hides the unrelated general-settings
  footer. Preview activates browser audio on the click and passes a validated
  draft snapshot to synthesis without saving. Save alone changes the persistent
  selection. Local preview requires downloaded resources. Playback controls hide
  after completion or confirmed stop; failures and uncertain cancellation remain visible.
- version information and update controls belong under About Magi rather than
  desktop behavior settings
- changes are validated before save
- invalid general-settings values return a client error before persistence; storage and runtime failures remain server errors
- save success and validation errors are visible to the user
- language switching remains available from settings
- desktop conversation settings can include a default chat workspace directory used when creating new conversations
- persisted editable values should continue to load through the main configuration document instead of ad-hoc menu-specific payloads
- settings must wait for a successful configuration read before exposing editable values. Read failures show retry and close actions. A save is acknowledged only after a successful response containing the normalized configuration; explicit rejection preserves the draft and cannot update the saved baseline or desktop preferences.
- read-only registries, templates, and runtime status payloads should stay on dedicated domain endpoints rather than being embedded into the main configuration document

## Preferences

The preferences area owns user-facing behavior toggles that are not model-specific.

Current product expectations:

- users can switch the device interface language at any time. It does not select a persona, translate stored messages or change the center's conversation preference.
- Companionship & Chat → Personality Selection and Conversation share the same Chat language preference and unsaved draft. Auto, 中文 and English apply to the center. On the selection page, changing it exposes the settings footer. Saving settings is separate from saving a persona. The editor enables Save persona only for changed content, so an unchanged localized view stays managed. Only a confirmed save updates the active and historical persona displays, relationship and memory portrait. A refresh keeps the current chat, first-contact state and unsaved editor drafts. Other devices reconcile these views on center configuration updates.
- Unsaved edits are isolated by center, content epoch and persona ID for this window session. Returning to a draft restores its own original edit version. A newer center version shows a conflict. Loading an incomplete response does not fill in missing content. The editor accepts a save only when the center returns the requested ID, a newer version and the submitted content after normalization. If a connection drops during a write, a read on the same center can acknowledge the exact submission without repeating the write. Successful save or explicit reload clears only that draft. A separate new-persona draft retains the hand-edited fields, pinned language, description, source choice, research permission, job identity and accepted dossier. Switching away pauses the form. Resume returns to the same draft, including an in-flight job. Discard drops it, and a late result cannot recreate it.
- Both persona creation entry points identify references and confirm them before generation. Settings uses the selected chat language, including an unsaved selection. Auto follows the center default. The first form edit or submission pins the authoring language. Changing the device interface only relabels controls. Saving a new persona neither activates it nor saves unrelated settings. Generation brings the draft summary and its Save persona action into view. The editor identifies missing required fields for hand-written drafts. Cancelling an edit to the description or prototype restores the previous result and source details together.
- Appearance offers Follow System, Light and Dark. Light uses the apricot palette
  and is the default. Dark uses warm charcoal surfaces with apricot accents.
  Follow System updates immediately when the device changes
  appearance. Settings previews the selection before saving it on this device.
  All surfaces and portaled controls follow the resolved class on the document
  root, including Tailwind dark variants. A device preference change must not
  override a manually selected theme.
- desktop users can choose whether closing the main window hides to tray or exits
- Voice → Speech input includes a microphone and speaker test. Recording starts only
  after an explicit click and is limited to 60 seconds. Listen, pause, resume,
  stop and cancel operate on this device. Audio stays in memory and is discarded
  when the user leaves the section; this test does not upload audio or invoke a
  speech model. It uses the same capture/player controllers intended for ASR and
  TTS. Recording preflight distinguishes insecure contexts, missing microphone
  access APIs, missing audio-processing APIs, and unsupported device sample rates
  before requesting microphone access. Chat and the device test share localized
  audio errors; desktop errors never suggest switching to the desktop app.
  Permission denial remains separate from unavailable APIs. Failures log the
  specific API or sample rate through the local diagnostic bridge without audio
  samples or device identifiers. No silent capture fallback is attempted.
- desktop system notifications for new messages should default to enabled, with notification previews also enabled by default
- local diagnostic logs expose a `full_content_logging_enabled` preference under
  the `diagnostics` configuration section; it defaults to disabled (`false`) to
  avoid storing sensitive conversation or memory payloads in local logs, and
  takes effect immediately after a successful Settings save when enabled for
  troubleshooting
- full-content logging may retain textual prompts, replies, tool content,
  retrieval context, and source text needed for debugging, but inline
  image/file bytes are always omitted
- with full-content logging enabled, native OpenAI-compatible and Anthropic
  calls record `LLM_RAW_RESPONSE` (non-streaming) or ordered `LLM_RAW_CHUNK`
  records in `llm_calls.log` before Magi parses or separates text and reasoning.
  These contain the SDK response fields, including complete text, tool calls,
  and usage, with credential redaction and binary omission still applied; they
  are not byte-for-byte HTTP captures. Function-calling records share the
  existing `request_id` with `LLM_RESPONSE`; `capture_id` separates provider
  attempts and `chunk_index` orders stream events. Disabling full-content
  logging suppresses these records. Plugin-owned transports and adapter-only
  fallbacks do not expose SDK responses at this boundary.
- failed model calls emit `LLM provider call failed` from the shared LLM bridge
  in the application log for plain/tool calls and their streaming variants.
  Records include provider/model, request kind, correlation IDs, HTTP status,
  provider error code, provider request ID and retryability. Full-content
  diagnostics also include the provider message, response body and headers,
  with credential redaction and binary omission; they do not dump request prompts.
  Model connection tests use this same error boundary. L2 extraction logs retain batch/job
  context and retry decisions, linked by `request_id`, without repeating the
  upstream response or traceback. Unexpected pipeline errors retain tracebacks.
- log redaction is independent of the full-content switch and always active:
  credentials saved in Magi, structured authorization fields, sensitive URL
  parameters, private keys, and high-confidence provider token formats are
  masked before file or console output
- packaged desktop builds should expose a manual update surface that checks the latest published stable GitHub Release, downloads signed updater artifacts, and prompts for restart after installation
- packaged desktop builds run a delayed background update check shortly after startup using the device network; they never use the center proxy settings or credentials
- global network proxy settings should support optional username and password credentials for authenticated HTTP and SOCKS5 proxies
- system configuration responses treat model keys and proxy passwords as write-only fields: a configured value is returned only as `***`; submitting `***` keeps the stored value, a non-empty replacement rotates it, and an explicit empty value deletes it
- built-in outbound request tools, including web search, web fetch, weather, and shell subprocess networking, should use the global network proxy only when it is enabled. Shell processes never receive authenticated proxy settings. Use the dedicated web tools for that connection. Disabled proxy settings must not imply the default `127.0.0.1:7890` endpoint
- desktop chat surfaces should show the active conversation workspace and allow per-session overrides
- when neither a global default nor a per-session override is set, desktop chat should fall back to a managed local workspace under `~/.magi/chat-workspace`
- desktop chat attachments should be uploaded into managed local runtime storage before a turn is sent
- desktop chat should support image, text-like, and PDF attachments with backend-side normalization metadata
- desktop chat composers should present selected attachments as removable blocks before send and preserve them in message history
- desktop chat composers should separate attachment chips, message input, and toolbar controls so attachment UI does not shift the text caret region
- image attachments preserved in message history should render as thumbnails on desktop chat surfaces
- shared Markdown surfaces must not request `http`, `https`, or protocol-relative images until the user chooses to load that individual image; protected local attachments and relative local images continue to render normally
- desktop chat history thumbnails should open a larger local preview when clicked
- chat thumbnails, timeline images, and user-uploaded avatars should keep stable resource identities in product state and obtain short-lived read access only while rendering; expired access should renew transparently without changing history or requiring the user to reload
- parsed text and PDF attachments should be injected into the chat prompt as active attachment context for the current turn
- parsed text and PDF attachments retain their complete derived text. Prompt previews and individual reads stay bounded; `read_chat_attachment` can page through the remainder with `offset`, and cached reads preserve extraction/truncation metadata. A preview limit must not make the attachment tail inaccessible or report an incomplete extraction as complete.
- Only an authorized turn on a vision-capable core model can include pixels from a new or explicitly referenced image. Turning permission off applies to subsequent turns, keeps local previews, and leaves text and PDF input available. History and background handoffs keep image references without resending pixels.
- conversation preferences should default to allowing the assistant to inspect prepared image attachments for grounded replies when needed; media grounding must remain disabled unless the selected core model exposes vision capability
- The switch edits the user's permission independently of model capability. When permission is on and the core model lacks vision, show the inactive state in the hint. Switching models must not overwrite permission or prevent revocation.
- conversation rhythm is controlled by one boolean preference and may split a conversational assistant turn into several natural chat bubbles when enabled; it takes precedence over streaming output for that turn, must remain presentation-only, preserve one canonical answer for memory and trace, keep technical or structured content intact, and fall back to a single message when segmentation is unavailable or invalid

### Desktop Startup Diagnostics

Startup timing is recorded without credentials, resource URLs, or conversation
content. Desktop `desktop.log` includes `[startup]` spans for connection setup,
worker readiness, maintenance recovery, offline snapshot confirmation and config
loading, followed by first chat/persona/avatar milestones. Native
`Startup stage:` entries separate predecessor shutdown from spawning the service
and receiving its listener. Python `backend.log` includes worker entry,
private-data audit and module import durations before the existing DI, storage
and lifecycle-module timings. Supervisor `service.log` records total worker
connection time. Frontend `elapsedMs` is relative to WebView navigation, native
durations to service launch, and worker durations to worker entry; they are not
one shared clock. A successful management connection does not imply that optional
Agent or plugin activation has finished.

Chat loads active and historical persona identities independently. The greeting
read uses the persisted active persona registry, available after storage startup,
so display identity does not depend on optional persona runtime initialization.
An absent active persona reports not-ready rather than a successful default
identity. Avatar image completion is logged separately from identity data.

When the desktop cannot finish startup, its failure screen includes the failed
stage, start/failure times, duration, app/system version, connection mode and,
for an owned local service, process ID and exit code when available. Each connect
or automatic recovery owns an independent attempt; late results cannot replace a
newer attempt's report. Frontend failures after native readiness retain their own
stage and timing, including maintenance recovery and readiness timeouts.

Local service log excerpts start at the byte boundary captured immediately before
spawning the child (or reusing it on retry), after the predecessor has drained.
Reads include at most 64 KiB. Rotation or truncation that invalidates the boundary
is explicitly labeled as a fallback tail; an empty current attempt never falls
back to older startup output. File identity comes from the opened handle on both
Unix and Windows, so replacement does not depend on distinct creation timestamps.
Remote reports never read local service logs.
Displayed and copied reports use the shared credential redaction rules and mask
common macOS, Linux and Windows home-directory paths. Arbitrary log content is
not guaranteed to be anonymous; review a report before sharing it publicly.

Startup loading, data-clear recovery, and diagnostic failure surfaces must keep the standard desktop title bar available so the frameless window remains draggable and exposes platform-appropriate window controls before the routed application shell mounts.

The desktop continuously monitors only its owned local service child, including
while hidden to the tray. It automatically recovers crashes with bounded backoff
and reconnects the WebView using the replacement service session. Explicit quit,
disconnect and profile switches cancel recovery. Remote service restarts renew
invalid sessions and reconnect reads/event streams without replaying writes.
The service monitors critical transport tasks and Python event-loop responses;
model/plugin readiness remains separate. Repeated worker failures enter a
reported cooldown before retrying. Shutdown budgets propagate from the worker
to the service and desktop/system owner. Service startup diagnostics are read only
for local profiles. A remote connection failure must not display unrelated local
backend logs. Packaged workers redirect tracebacks to the service-owned backend
log instead of displaying a PyInstaller exception dialog.

During normal use, temporary connection loss, readiness timeouts and automatic
service recovery do not show global banners or reconnect alerts. Event streams
retry with bounded backoff and refresh mounted snapshots when they reconnect.
Explicit authorization rejection and missing or invalid core-model configuration
retain actionable prompts; startup diagnostics and maintenance recovery remain
visible when the live application cannot safely open.

Read failures belong to the affected page. Background tasks, schedule configuration,
schedule activity and personal tasks show a persistent inline error with retry,
retain loaded rows, and never present a failed read as a successful empty list.
Schedule activity reads the scheduler execution ledger. A pending source sync
occupies its execution’s row and can be cancelled while queued. The selected
time window includes ongoing work; counts cover that window before type and
status filtering, and pagination applies to the filtered rows.
Persona list, active-persona and detail failures use the same inline recovery
pattern. An unloaded persona does not expose a default or previous persona editor.
Retry and background recovery reload missing data without discarding unsaved
persona edits or new-persona drafts; the explicit editor reload still discards edits.
Send and save failures continue to be reported at the operation that failed.

Current log ownership:

- Center Python: `<data-dir>/logs/backend.log`, owned and cleared by center maintenance.
- The Mac LaunchAgent sends service diagnostics to `<data-dir>/logs/service.log`
  using `run --log-file`; foreground console runs keep their terminal output.
  Each native output log keeps an 8 MiB current file and two 8 MiB backups.
  The service drains Python output even if the log cannot be written, and stops
  its worker output readers before clearing logs during maintenance.
- Desktop: OS app log directory, with `desktop.log` (50 MB rotation) and
  local-service supervisor output in `service.log`. On Mac, the service owns the
  same 8 MiB/two-backup rotation for this file; only stderr is captured so the
  desktop listener handshake remains on stdout.
- Desktop log clearing cannot truncate center Python logs or another connection's data.

The excerpt remains bounded to 64 KiB and does not replace retry or connection
selection.

### Clear device connections and cache

**App settings → Center connections** ends with **Clear connections and cache**.
The same action is available on the startup failure screen and offline reader,
so an unreachable service does not prevent device cleanup. The confirmation
requires explicit acknowledgement of losing text drafts and pending background
deliveries, and of needing to pair remote connections again.

This operation disconnects the client, stops only its owned local service, and
removes every remembered connection, device pairing credential, offline
attestation and delivery producer/queue. It clears all center-scoped conversation
caches, drafts and retry state in the current WebView origin's local/session
storage, then reloads into the welcome screen. Already dispatched requests may
have reached the service; cleanup does not recall them. Local and remote service
databases, model/personality settings, independent services, device appearance
preferences and diagnostic logs are preserved. This is not a complete OS-level
uninstaller or secure erasure of the WebView's entire disk profile; development
and packaged WebView origins may retain separate browser storage.

The application unmounts before cleanup, invalidates pending view owners, and
serializes native cleanup with connection/queue operations. A native marker
keeps incomplete cleanup out of normal startup until the user retries or the
next launch resumes it. Completion is recorded only after native stores and
browser content both clear successfully. Delayed pairing results cannot restore
discarded credentials; old delivery receipts cannot affect a new producer.

### Desktop uninstall

Desktop uninstall removes identifier-scoped application files according to the
platform installer. It does not delete the center's business data or kill
processes by executable name. Center data deletion is an explicit authenticated
maintenance operation. A local service follows its desktop owner pipe; an
independent center keeps its own lifecycle.

## Desktop Window Presence

Magi is a desktop-only application and should behave like a native background-capable desktop app instead of a browser tab wrapped in a shell.

Expected product behavior:

- the application may remain running after the main window is closed
- window-close behavior should be user-configurable from Settings
- the default behavior should preserve the local runtime and hide the main window instead of terminating the app
- the app should expose a persistent desktop presence entry point even when the main window is hidden

### Close-To-Tray Or Menu-Bar Preference

The Preferences surface should expose a desktop behavior toggle:

- `Close window to tray/menu bar`

Expected behavior:

- the toggle is enabled by default
- the preference is persisted with the rest of product settings
- when enabled, clicking the main window close control hides the main window and keeps the app resident
- when disabled, clicking the main window close control should follow the normal exit flow

Implementation boundary:

- the frontend owns the user-facing setting, copy, and confirmation dialog experience
- the desktop shell owns interception of native close events, visibility changes, and final process termination

### Platform-Specific Presence Surface

The product behavior should stay conceptually aligned across operating systems while still respecting system conventions.

- macOS
  Use a menu-bar status item as the persistent presence surface. Closing the main window should hide it, not terminate the runtime, when the close-to-tray setting is enabled.

- Windows
  Use a notification-area tray icon as the persistent presence surface. Closing the main window should hide it to the tray when the close-to-tray setting is enabled.

- Linux
  Use a system tray icon where the desktop environment supports it. Closing the main window should hide it to the tray when the close-to-tray setting is enabled.

The persistent presence surface should provide these actions:

- open
- settings
- quit

Expected behavior:

- `open` restores and focuses the main window
- `settings` restores the main window and routes directly into Settings
- `quit` performs a real application exit rather than merely hiding the window

### Exit Confirmation

When the user requests a real exit from the persistent presence surface, the product should warn that local runtime work will stop.

Expected behavior:

- quitting from the tray or menu bar should require confirmation
- the confirmation should explain that backend tasks and the local runtime will be terminated
- canceling the confirmation should keep the app resident
- hiding the window through the native close control should not trigger the quit confirmation when the close-to-tray setting is enabled
- the confirmation host must be mounted at the application root so tray/menu-bar Quit still works during startup, startup diagnostics, onboarding, and the normal application shell

### Runtime Ownership Rule

Hiding the window is not equivalent to shutting down the desktop runtime.

Important rule:

- ordinary close-to-tray behavior must not stop the Python backend processes or other desktop runtime services
- backend shutdown should happen only during an explicit quit flow or unrecoverable application termination
