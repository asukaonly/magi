# Product Configuration Guide

## Purpose

This document describes the main product-facing configuration surfaces in Magi.

It is intended for:

- new contributors working on onboarding, settings, or configuration UX
- open source users who want to understand what the product can configure today
- maintainers who need one place to review the expected behavior of language, model, memory, and tool settings

## Configuration Areas

Magi currently exposes these major configuration areas:

- language and localization
- onboarding flow
- LLM provider and model settings
- AI personality and tone
- memory system
- tool management
- plugin management
- data source management
- settings page structure

These areas are closely related. Onboarding determines the first-run experience, while the settings page is the long-term place where users revisit the same configuration families.

## Alpha Product Focus

The current Alpha product path is **Chat with Memory + Evidence Trace**.

This means the most important first-run and everyday workflow is:

- complete onboarding quickly enough to reach chat
- configure an LLM provider and a usable default model
- choose or create a persona without needing file-system knowledge
- send messages and receive reliable replies
- ask explicit memory-recall questions
- see enough evidence to understand which memories informed an answer

Core surfaces for this path:

- chat conversation flow
- memory recall and answer evidence
- first-run setup
- settings for LLM, conversation, memory, and persona basics

Surfaces that remain supported but are not the Alpha polish target:

- timeline browsing
- plugin marketplace and plugin package management
- advanced memory/operator panels
- detailed runtime inspection surfaces

Expert and operator surfaces should stay available when they help development or diagnosis, but they should not be pushed into first-run onboarding or the ordinary chat path. Deep personality evolution, memory worker process isolation, and all-package backend typing strictness are follow-up work unless profiling or product validation shows they are required for the Alpha path.

## Language And Localization

Magi currently supports:

- Simplified Chinese
- English

Expected behavior:

- first launch uses the browser/system language when no language preference has been saved
- users can switch language at any time
- interface language is persisted on each device and survives center changes; center responses never overwrite it
- the application re-renders in the chosen language
- onboarding and settings must remain language-aware

Implementation notes:

- new user-facing UI copy should continue to use i18n keys rather than hardcoded text
- `zh-CN` and `en` resources should stay aligned
- language changes should keep local state, persisted preference, and document language in sync

## Console Setup

Running `magi-server` without a subcommand opens an English console flow. Its
five steps are service settings, setup method, Magi language, model configuration,
and default persona. Choosing desktop setup skips the last three and opens
device connection guidance. The console
interface remains English; the selected `zh`/`en` Magi language is saved in the
center and determines the builtin persona catalog and default conversation
language. It does not override any desktop's interface language.

The console uses the same server-side draft, revision checks, secret masking,
provider verification and persona activation APIs as desktop. Language and model
steps survive cancellation; completion is saved only after successful model
verification and persona activation. A resumed template includes the center's
saved language. Persona selection checks both locale and seed identity.

Directory and provider-address inputs validate before advancing. Failed model
verification retains the current attempt in memory: users may retry unchanged,
edit only the key, address or model names, or choose another provider. Unverified
attempts never replace saved model settings. Provider failures show actionable
categories without reflecting raw provider responses or credentials.
Password prompts disable terminal echo before displaying their labels, so an
immediate paste is hidden as well. The original terminal mode is restored when
the prompt succeeds or is cancelled.

The device connection guide (`connect`, or Connect another device in the menu)
asks whether desktop runs on this computer or another device. Local connections
use the actual loopback port. Other-device connections explain same-host HTTPS
proxy setup and probe the supplied HTTPS origin without sending any credentials.
The check requires valid TLS, rejects redirects and checks the public health
response; it proves reachability from the service host, not target-device access
or server identity. Pairing still verifies identity in desktop. The guide displays
the address and a single-use thirty-minute code, then lets the operator check
for a newly paired administrator device through the local management channel.
Skipping HTTPS or pairing explicitly leaves that stage pending. It never installs
a proxy, changes networking, or pairs a device implicitly.

Desktop device access settings show the connected service's address alongside
each newly generated pairing code, with separate copy actions. This address comes
from the active runtime connection, never from the webview development page.
Loopback addresses are labeled for the same computer and its iOS Simulator;
physical phones and other computers need the deployment's reachable HTTPS origin.

The default command first inspects the selected deployment without starting it.
A configured, running instance opens a management menu: change models or language
and persona, generate a pairing code, manage paired devices, inspect diagnostics
and logs, or exit. An incomplete instance offers continued terminal or desktop
setup using its saved draft. A stopped instance offers an explicit start using
its saved run mode. Merely opening or exiting the menu does not start, restart,
reconfigure or pair a device.

Starting and recovering instances expose bounded waiting with elapsed time and
supervisor phase. An active owner or verified login job whose management endpoint
is missing is shown as unreachable, with diagnostics and recovery actions rather
than automatic startup or waiting. Pairing and device revocation only require the
native management channel; model/persona configuration and collector enrollment
also require the Python configuration service. Failed or stopping runtimes do not
enter a fresh automatic wait. An occupied port alone never proves ownership.

`configure` edits a running center; completed setup offers individual configuration
areas instead of repeating the guide. `configure --from-stdin` accepts a
secret-bearing JSON setup document for automation without prompts or secrets in
command arguments. Non-interactive startup uses `init` then `run`, never the
interactive default entry. `run` starts a new foreground owner; it never restarts
an existing deployment. Before reserving the data directory or entering retries,
it checks management connectivity, existing leases, verified background ownership
and port occupancy. A conflict exits with a deployment-specific status command.
The verified background owner currently being launched may proceed only when
management, lease and port checks are clear. Existing owned-child recovery keeps
its supervision policy; the check applies when creating a new standalone owner.
`status` shows readable state in a terminal and JSON when piped; `--json`
selects JSON explicitly. Inspection works before initialization and while stopped
or unreachable. The readable status report leads with the overall outcome, then
separates process presence, local management connectivity, Python runtime,
configuration-service readiness, Agent readiness and the service identity file.
It follows with state-specific next steps and a single list of paths, marking
missing or unreadable paths explicitly. An active process is never presented as
proof that Magi is ready; an unavailable readiness request remains an unknown
result in the report. Missing identity data in an active deployment prioritizes
stopping and restoring or explicitly replacing data before restarting.
Next steps include copyable commands for the same deployment. Development commands
retain the development launcher, and custom configuration paths remain explicit
and shell-quoted. Packaged commands use the actual executable path, including
collector guidance passed through the Python process, without relying on `PATH`.
A missing identity file with a verified active background owner
offers `stop` first, then a manual data decision and reopening the console; it does
not offer an immediate `restart`. Unverified owners get inspection guidance only.
`status --details` adds raw errors, OS registration details and historical exit
codes labeled as previous-run information; it always prints readable text and
cannot be combined with `--json`. The development launcher does not duplicate
the deployment path above status output. Neither display mode changes lifecycle
or repairs data. `logs --lines <1..200> --source service|backend` reads a bounded
tail; `--follow` follows appends and rotation until Ctrl+C, without starting or
stopping a service. Missing logs are an empty state. Normal stopped/startup states
do not display missing management sockets as failures. Full details remain in
View diagnostics; the main menu shows a compact state summary.

Foreground setup stops only its own service on cancellation or terminal loss.
An existing service or an explicitly installed background service keeps running.
The final summary distinguishes configuration completion from Agent readiness.
The console owns terminal rendering throughout setup: installation and startup
return results to the step UI instead of printing JSON or service logs between
prompts. Service diagnostics go to the displayed data-root log directory; early
startup failures are displayed after the progress renderer has stopped. Explicit
service-management subcommands use readable English summaries in terminals.
All structured result commands share `--json` and `--text`: terminal stdout
defaults to readable text, redirected stdout to JSON; `--text` forces readable
output when redirected. Explicit `--json` suppresses lifecycle progress and emits
command errors as JSON on stderr with a nonzero exit. Argument-parser help/errors
retain normal parser text. Interactive guides reject `--json`; automation uses
explicit actions or `configure --from-stdin`.

Summaries cover initialization, deployment settings/validation/upgrade checks,
service actions, pairing, device access, collector connections/grants and stdin
configuration. They show an outcome, relevant context and deployment-specific
next steps. Success, pending, warning, information and error markers use a small
consistent set of icons with text fallbacks for basic terminals. Icons never
replace words. Start/restart acknowledgement is pending, not proof of readiness;
an allowed device is not necessarily online. Stop distinguishes already stopped
and not installed, and uninstall explains that data is retained. Missing login
registration does not imply a foreground or desktop-owned runtime was stopped.

Direct foreground startup prints a readable listener announcement in a terminal
and retains machine-readable announcements for scripts and the private desktop
startup protocol. Log commands remain plain log text; explicit `logs --json`
returns a bounded snapshot and cannot be combined with `--follow`. Device
collector commands follow the same output policy, including a read-only missing
queue state and separate queued/failed counts. Collector `init` still requires
private pairing-code input; JSON formatting does not make it unattended.

Explicit lifecycle commands show phase messages and elapsed time every five
seconds on terminal stderr in text mode. The interactive console
retains ownership of its own renderer. The development launcher exposes build
activity for lifecycle commands so a build wait is distinguishable from a stop.
OS service-manager calls have bounded output and deadlines. The stop deadline
includes the unload request itself as well as confirmation that the job is gone;
only the OS's explicit missing-job result counts as unloaded. A timeout reports
uncertain completion and a deployment-specific status command, without issuing
another stop or killing service processes by an unverified PID.
Background registration/start requests are not reported as service readiness.
Setup timeouts return to the menu with the latest management-channel failure or
supervisor phase and socket/log locations. Interactive restart, stop, uninstall
and device revocation require confirmation. Background lifecycle actions are only
offered for a registration whose disk configuration and loaded arguments match
this executable and deployment. A missing persisted server identity is called
out before an interactive background restart; it never triggers automatic data
restoration. Service startup creates missing log directories independently of
first-time installation.

Deployment settings (`config edit`, also available in the menu) expose run mode,
port, folders and an upgrade checklist. Run mode explains temporary foreground
versus background after login, including logout/sleep limits and why background
registration is unavailable. Switching mode requires explicit confirmation; it
can stop only this console's child or a verified loaded login service. An inactive
registration does not confer ownership of a separate foreground runtime.
Port changes confirm interruption, acquire data-root runtime leases before an
atomic configuration write, preserve business data and refresh an owned login
registration without implicitly starting it. Starting after the edit is a
separate choice. Concurrent configuration edits are detected rather than silently
overwritten. Advanced runtime paths and data migration remain deliberate offline
operations; changing a data path does not move existing data. `config upgrade-check`
reports current files, state and concrete backup/replacement steps without claiming
a backup or a future release has been validated.

Packaged deployments default to `~/.magi-center` for data and
`~/.config/magi-server/server.json` for deployment configuration. These paths
are rooted in the user's home directory, not the shell's current directory.
First-run setup records the chosen absolute data root in `server.json.data_dir`;
subsequent launches reuse it. The development script uses separate
`~/.magi-center-dev` and `~/.config/magi-server/dev.json` defaults.
See [server operator guide](../server/README.md) for deployment paths and commands.

## Onboarding Flow

The onboarding flow is the first-run configuration experience.

Current design expectations:

- the dedicated onboarding surface must retain draggable desktop window chrome and platform-appropriate window controls across loading, error, and active setup states
- if onboarding is incomplete, the application routes the user into onboarding
- if onboarding is already complete, the user enters the main application
- onboarding uses a dedicated layout rather than the main application shell
- partially completed onboarding progress should survive refreshes or temporary exits

Safety and configuration ownership rules:

- onboarding eligibility must come from a successfully loaded persisted status; a read failure is a recoverable error and must never be interpreted as incomplete onboarding
- completed installations must not render onboarding through direct navigation, refresh, or stale browser history, and onboarding-specific writes must be rejected after completion
- a failed or invalid onboarding template response must stop the flow and offer retry; the client must not substitute a fresh default configuration
- recovered progress cannot resume beyond model setup without a connection result from the current app session; saved persona and first-context choices may be retained, but the flow must return to model setup for verification
- the client persists onboarding as one versioned progress snapshot; unsupported or malformed snapshots fall back safely, while valid snapshots retain persona drafts, source progress, and first-context work without restoring transient request ownership
- onboarding configuration has one typed progress owner; model editors receive explicit values and change callbacks, without a second untyped form state or implicit field-binding wrapper
- the browser-owned progress snapshot contains UI progress, language, and user-authored onboarding drafts, but never LLM configuration or credential fields; the backend owns the complete LLM draft and credentials, persists it when model setup is verified, and returns only masked credentials when an unfinished setup is resumed
- changing the welcome-screen language is device-local; an explicit onboarding save sets the center default language alongside LLM configuration and completion flags; agent, memory, network, personality, tool, timeline, and unrelated preference settings must remain unchanged
- onboarding completion is server-owned state; ordinary settings saves must preserve it and cannot move a completed installation back into onboarding
- onboarding template and save responses carry a revision scoped to LLM
  configuration, center fallback language, and completion state. Draft and
  completion writes require the original revision, returning 428 when missing
  and 409 after another device changes the same settings. Installing a plugin or
  selecting a persona does not invalidate this revision. Only a confirmed save
  receipt advances the editor baseline; conflicts and save timeouts preserve the
  draft and offer explicit reload without resubmitting it. All configuration
  save receipts are captured under the persistence lock before runtime refresh.

First use begins with a device-owned welcome screen, followed by “Where would you
like Magi to run?” in the same guided layout. Both screens are available before
starting a local service or accessing center configuration. The welcome action
reveals two choices; it does not start the local runtime implicitly:

- **This computer** activates the local profile, then continues with model,
  persona, and first-context setup when that center is incomplete.
- **Connect to remote Magi** reveals the address and pairing form, or a
  saved center. After connection, a successfully loaded center onboarding status
  decides whether to open the app or continue configuration. An unavailable status
  is an error, never a reason to create fresh configuration.

Existing active profiles reconnect without repeating the device welcome. Center
configuration starts at model setup and marks runtime location as complete, so
the connection handoff never displays a second welcome. Model setup can return to
location selection; Previous from there returns to the welcome screen, so backward
navigation follows model setup → runtime location → welcome. Starting again and
selecting the same active center resumes the model draft without a reload.
Switching to another center reloads into that center's own state.
During remote center configuration, every guided step shows the connected
center's address and explains that models, personas, and data are saved on that
center and shared by its connected devices. This notice follows the active
connection mode, including an independently deployed center on loopback HTTP;
it is absent during local setup and device-owned location selection. The address
comes from the initialized connection, without an additional profile request.
Remote form values survive Previous/Next navigation in memory; pairing codes are
never saved in browser storage. Pairing is owned by one pending action, with
navigation disabled until it settles. Saved-center management remains available
from the application shell and startup recovery can return directly to location
selection.

After the welcome screen, onboarding uses one shared full-window frame: the
progress rail, content inset, heading typography, and footer action positions
stay consistent across device connection and center configuration. Step content
starts at the top rather than moving vertically with its length. A shared
maximum workspace width keeps headings and actions aligned on large screens.
The shared frame is the sole owner of step-content width: connection forms,
model fields, runtime-location choices, provider and persona pickers, persona
previews, all first-context routes, and completion panels fill that workspace.
The app-connection route uses a compact frame column shared by its heading,
search, and list. Its footer retains the same workspace width and action positions
as every other step, independently of the content column. Its list scrolls across
the full main pane, placing the scrollbar at the pane edge while the heading,
search, and footer remain fixed. Nested form or panel containers must not impose a narrower maximum width that
leaves an empty strip beside the content. Explanatory paragraphs may keep a
readable line length within their full-width parent.
Long forms scroll without displacing the footer, and preview conversations keep
their own scrolling area. Completion uses the same footer for Enter Magi instead
of introducing an action inside a separate card. The welcome screen remains a
centered introduction before the guided steps begin.

It focuses on:

- device language selection through the welcome screen and guided setup
- a first-run LLM setup surface that asks for one provider, an API key when the provider requires one, and only the minimal endpoint/model fields needed for OpenAI-compatible relays; local or private OpenAI-compatible custom endpoints may be configured without authentication
- model setup must verify the selected chat model before advancing; a successful manual verification is reused while the provider, API key, endpoint, billing plan, API format, and primary model remain unchanged, and any change to those connection settings requires verification again
- AI persona selection or lightweight persona creation
- custom persona creation starts from one sentence and uses a lightweight structured intent-resolution call before full generation; descriptions with no prototype continue automatically, while fictional/public/private references pause for the user to confirm or edit the detected name, work, version, and reference type
- ambiguous names must return multiple editable candidates instead of silently choosing one work or universe; the user's correction becomes authoritative generation input and must not be overwritten by a later model inference
- fictional and public references share three understandable fidelity choices: traits only, natural presence, and faithful presence. Expression intensity is derived separately so even faithful personas keep catchphrases, lore, titles, and iconic gestures contextual instead of repeating them in ordinary chat. Private-person references remain traits-only and may use only facts supplied by the user.
- confirmed fictional and public references default to public-source verification. The user may disable network research except when requesting faithful presence, may supply up to four public reference URLs, and can review or correct the canonical name, work, and version when public evidence changes or leaves the identity ambiguous. Original and private-person personas never send reference material to web tools.
- the research decision is based on requested fidelity, identity confidence, prior coverage, source volatility, explicit user preference, and supplied URLs. With research enabled, natural presence always performs representative behavioral research even when the model's existing profile looks complete; traits-only may skip behavioral research when confidence is sufficient, and faithful presence always requires full research. It must not branch on hand-maintained categories such as celebrity, streamer, actor, or animation character.
- trial chat must disclose whether the draft used verified public sources, only model prior knowledge, unavailable research, or insufficient evidence. Source titles and destinations remain inspectable, and refreshing research regenerates the same stable onboarding persona instead of creating a duplicate.
- persona selection defaults to the lightweight trial chat and offers an optional read-only detail view sourced from the same preset or generated persona config; switching views must preserve the trial transcript, and revealing closeness growth still requires explicit spoiler confirmation. After five user turns, trial chat shows non-blocking guidance toward the next step while keeping the composer available
- generated reference metadata remains visible and editable during trial chat; changing the reference regenerates the same onboarding draft and keeps its stable persona identity rather than creating a duplicate
- trial chat keeps persona adjustment separate from ordinary messages; applying an adjustment creates a new draft revision, preserves the previous answer for comparison, and re-answers the latest user turn without sending both answer variants back as conversation history
- the selected persona must be present in the registry and successfully activated before onboarding can leave the persona step; a failure keeps the user on that step with a retry path instead of silently selecting a default
- onboarding-generated personas must keep one stable identity across timeouts and retries so repeated or late create requests resolve to the same persona instead of adding duplicates
- unfinished custom descriptions, confirmed references, generation job IDs, generated drafts, and the visible persona subview must survive onboarding navigation and refresh; retaining a custom draft must not replace the selected persona preview when the user navigates backward and forward, and generation start requests use a stable request ID so a network retry cannot launch duplicate jobs
- a generation failure may clear its job and request IDs only when the server explicitly reports a terminal failed job; timeouts, lost start responses, and polling failures keep the known IDs so retry resumes the same work
- a dedicated first-context step that gives equal weight to answering one lightweight personal or ordinary-life question, importing past personal writing, or connecting optional user-approved activity sources
- a final completion handoff whose only job is to enter the main app; when the user answers a question, the answer starts the first real chat directly instead of showing a static success screen

Onboarding should not reuse the full Settings LLM editor as the default path. Expert fields such as service-specific endpoints, image generation services, per-scenario model routing, model metadata overrides, and detailed memory/tool settings should remain collapsed or move to Settings after onboarding.

The advanced core and auxiliary model fields use searchable catalogue selections for built-in providers, excluding hidden models. Custom providers keep editable model IDs.

The user-authored path should ask one concrete question at a time, allow the user to switch questions, and keep the answer optional. It starts with the lowest-effort personal anchor: the user's preferred form of address. Other questions are selected without repetition within each pass from interest and ordinary-life groups rather than presented as a questionnaire. If the user cycles through every available question, switching should start a new pass and must never become an inert action. One answer is enough to finish onboarding and enter the real chat. After Magi has responded, the chat may offer an optional "answer another" action: the next prompt should cover an interest before moving to an ordinary-life moment, and the product should make at most two such proactive follow-up offers. The user can stop at any point, and a dismissed follow-up must stay dismissed after refresh. The question pool should balance low-effort personal anchors, such as a preferred form of address or a current interest, with concrete ordinary-life moments. Questions must not assume that the user is employed, managing a project, or using Magi for work. A broad prompt such as "Who are you?" should not be the default because it asks the user to summarize themselves before the product has earned that effort. The submitted text must remain the user's exact visible chat message; the selected question is carried as hidden turn context so a short answer such as a nickname still makes sense without fabricating words in the transcript. The reply model must first decide whether the message actually answers the optional question. Relevant short answers may use the question for interpretation, while refusals, questions directed at Magi, topic changes, unrelated content, and meaningless input must ignore it and receive an ordinary in-persona response without pressure to return to onboarding. For a relevant answer, the reply should demonstrate attention through one grounded detail, preserve the active persona and relationship distance, avoid survey-like paraphrase or unsupported personality inference, and leave any additional onboarding prompt to the product UI. These personal anchors must not be written into onboarding-owned profile fields or parsed by a separate bootstrap path. Submission and optional follow-up answers use the normal chat persistence and memory pipeline, with one stable session and turn identity across retries. The server owns the canonical session identity. The client persists a separate session-creation idempotency key and reuses it until the server returns that canonical identity; retries of the same key must return the same active session without treating the key itself as a session ID. They must not run a second onboarding-only profile parser or claim that Magi has remembered something when the normal memory pipeline extracted no durable signal. A successful answer consumes the persona's first-contact state and opens that same chat, preventing a duplicate bootstrap greeting. Once submission begins, the question and visible answer stay locked until the outcome is known; after the server accepts it, they remain locked even if final onboarding completion fails, and retry performs only the completion handoff. Empty answers stay on the step, while runtime, network, or completion failures preserve the draft and allow a safe retry without duplicating the message.

The history-import path is a one-shot transfer rather than a continuous activity source. The host owns the Markdown picker, preview, per-file inclusion, authorship confirmation, progress, retry, deletion, and memory handoff. It accepts `.md` and `.markdown` files or folders and presents the task as importing journals, notes, or personal reflections rather than as a format-first workflow. Generic Markdown import supports personal writing only: it never guesses message boundaries, speakers, or participant identity from headings, colons, or timestamp-like text. Each selected file becomes one authored document, so headings, date-like headings, dialogue-shaped passages, and long sections remain structure inside that document and never create additional import records. The preview renders Markdown structure such as headings, lists, quotations, and code while leaving embedded HTML inert. The selected file subset is durable across navigation and refresh. Before confirmation, the user may append more Markdown files or another folder to the same preview job. Existing inclusion choices remain unchanged, newly discovered files are included by default, and exact duplicates are reported without being added again. A different file that collides with an existing source name is rejected explicitly instead of being silently merged. Clearing and choosing again remains a separate destructive preview action. Platform-export previews do not inherit this generic append behavior because their incremental and replacement semantics belong to the source-specific importer contract. The selection list stays compact, offers select-all and invert-selection actions, and treats confirming the selected files as the declaration that their ordinary author prose was written mainly by the user. Files dominated by quotations, saved articles, chat exports, or other people's writing must be left unselected. Long-document vector indexing may create internal retrieval chunks later, but every chunk remains attached to the same parent event and is collapsed back to that event for product-facing recall; chunks are not presented as imported content or separate memories.

Chat archives require a dedicated source importer for a declared platform export format. The history-import screen shows installed importers beside personal-writing import and may offer installation in place when a supported importer is available from the trusted registry. Installation and file selection are separate actions: after installation, the user chooses the export file, selects conversations, previews them in original order, and explicitly identifies which participant is themselves. The importer provides stable source, session, message, speaker, parent, order, and timestamp semantics; the host owns identity confirmation and every memory write. An LLM may analyze those normalized messages only after import and must not invent the structural facts needed to create them. Generic Markdown continues to reject chat as a supported scenario. The ChatGPT adapter accepts official data-export ZIP or conversation JSON files as a one-time local import and links to the platform's export instructions; it does not connect to the account or continuously synchronize it.
Large conversation lists remain complete and user-selectable within the bounded
preview contract, while the screen renders them in pages instead of mounting
the entire list at once. The product must fail explicitly when an export exceeds
that contract; it must never present an adapter-chosen recent subset as a
complete import.
If a later export only appends messages, Magi reuses the existing stable message
identities. If it revises the earlier order of a conversation, the UI must not
silently merge it; it explains that the earlier import should be deleted before
the complete replacement is imported. That explicit replacement workflow is
real deletion followed by a new import: deletion removes the old source and
derived memory without leaving a history-import replay barrier that would make
the replacement appear successful while silently skipping the same stable
messages.

Confirmation prepares a bounded recent raw slice for first-chat context without waiting for durable conclusions. The first-contact opening may use at most one low-sensitivity detail from this explicitly selected user writing, must treat archive text as data rather than instructions, and must not mention files, imports, memory, or sources. Thin, private, or ambiguous material is ignored rather than forcing personalization. The complete selection is then stored and submitted to the ordinary memory pipeline. Reader-facing progress distinguishes original-text persistence from durable L2 queue handoff: the product renders them as two labeled stages with independent counts and never presents source-text saving as an aggregate import percentage. An import can report that source text is saved while some records are waiting or need a retry before memory processing accepts them. Neither state claims that assertions, graph relationships, or portraits have already been derived. A document has only one document-level time: common frontmatter date fields, a dated filename, or file time as an explicitly approximate fallback. Body headings are content, not a document segmentation or timestamp contract.

After files are selected, the onboarding footer becomes the single confirmation action and cannot silently finish while the import is still waiting for confirmation. An explicit discard action remains available. Once the recent raw slice is ready, the footer changes to the normal completion action.

Import jobs are durable and idempotent for the same selected content, resume after interruption, and appear after onboarding under Memory → Sources with progress, retry, new-import, and whole-batch deletion controls. Deleting an import removes both its stored source events and memory derived from them without modifying the original files. Clearing all memory removes the import jobs and records as well.
After deletion, that job retains only a content-free deletion marker; its file
selection, participant choice, warnings, fingerprints, memberships, and orphaned
preview text are removed. An unconfirmed overlapping preview may keep the source
text needed for its own preview, but it has no authority to keep another job's
L1 or derived memory alive. Once confirmation commits a selection and participant
scope, that scope is immutable: repeated confirmation of the same normalized
payload is idempotent, while a different selection or identity is a conflict.

Plugin and source activation should stay progressive. The first-run flow may explain that data sources improve context and surface direct connection cards as an equal first-context option, but it should not require plugin choices before the user enters the main app. Before showing the first-context step, onboarding should persist the selected LLM configuration and allow the backend runtime to start so source sync jobs and the optional first-chat answer are actually consumed instead of only queued. These first-context cards should prioritize historical sources that can immediately backfill useful context; purely forward-looking incremental sources, such as continuous screen capture, belong in later suggestions or Settings. History-heavy sources should use a lightweight first-context sample by default and leave full backfill controls to Settings or later background work. The first-context connect flow should finish once the synced L1 sample count is available, because the first conversation only needs raw samples; L2/L3 organization and full historical backfill must not block onboarding. The connect flow should explain the lightweight first-chat sample and leave full-history guidance there rather than repeating it above the source list. Memory → Sources must show the shared install/connect recommendations directly only when the source ledger is empty. Once sources exist, it should replace inline recommendations with an Add source entry that opens the source catalog. Selecting a manual entry opens its own connection form using the installed manifest fields. Registry installation requires review before configuration. The catalog also links to the full marketplace. That source-originated marketplace opens on the source category and treats package installation as an intermediate step: after the user explicitly selects one or more entries, each entry continues through configuration and enablement, with initial sync for active pull-capable sources. Completing one entry returns to that source's detail view, while completing multiple entries returns to the source list. Opening the marketplace directly from Settings remains a package-management flow. After onboarding, each pull-capable source should expose a backfill action in both Memory → Sources and Settings → Timeline/Plugins; those actions should offer bounded ranges first, include an explicit custom date range when the source can honor date-bounded backfill, run in the background, and be idempotent for the same source/range so repeated clicks do not duplicate imports. Lightweight first-context import settings should be declared by the plugin activation metadata rather than hardcoded by plugin id in the host UI. The generated first conversation should sample recent L1 evidence by the event's own timestamp, not by when it was imported, so old photos or old browser items do not become first-contact context merely because they were just backfilled. Installable source suggestions should start loading before the first-context step so the page can show connection cards immediately. First-context recommendations must only render sources confirmed available on the service device and must never manufacture fallback cards. Present up to three distinct categories in a restrained, narrower list: app icon, name, one line of plugin-declared first-conversation rationale, and a neutral outlined connection action. Do not label the first result Recommended. A View all apps action opens a searchable source-only catalogue within the same step, without category merging or a three-item cap. Keep the shared onboarding footer aligned with the other steps, independently of the narrower content column. Onboarding only displays available and connected sources, retaining connections completed during the current session. Sources unavailable on the service device and sources requiring setup in Settings are omitted. Required file selection, accounts, and authorization remain part of the normal connect flow for available entries. Recommendations use the first-context surface rationale when provided; the full catalogue uses the manifest description to explain the available records. The initial time range and fields belong in the connection dialog. Source availability uses the service platform, including in remote mode, never the browser platform. The catalogue inherits official-registry probe rules and falls back to installed sources when the registry is unavailable. For first-context siblings, retain the connected representative once chosen; otherwise prioritize the surface order before connector installation state and estimated setup time. Plugin metadata prioritizes browsing, coding conversations, then calendar, with Codex ahead of the other coding-conversation source when both are available. Lower-priority notes, repository activity, and photos remain discoverable in View all apps and may fill unused recommendation slots. Other empty-state surfaces continue to prefer installed siblings. Availability checks do not imply measured usage frequency or nonempty recent records. Keep completed sources in place with a Connected status instead of removing them or adding a separate success banner. Use one short introduction; omit repeated optionality, availability, locality badges, and setup-time estimates from the list. Permission and external-access disclosures remain in the shared install/connect flow before authorization. The first-context connection dialog shows the plugin-declared initial read scope, required paths/accounts, and an explicit automatic-sync choice. Interval controls are available under Sync settings; optional first-import defaults stay hidden. Initial reading requires the Connect confirmation even when no fields are needed. User-selected sync mode and interval take precedence over first-context metadata defaults. The footer offers Skip for now until context is connected or imported, then Continue. While availability is loading the UI should show progress; on failure it should offer retry or skip, and a successful empty result should say honestly that no suitable source is available. A selected source finishing its connect flow should keep the user on the first-context step so they can add more sources; skipping the step or explicitly finishing it should mark the first-context prompt complete so the main app does not ask the same question again.

If the remote marketplace and its local cache are both unavailable, the first-context step must distinguish that degraded state from a genuine empty result. It should say that the plugin marketplace cannot be reached, keep any locally installed source cards visible, offer retry, and make clear that onboarding can continue.

The pre-context persistence described above must use the scoped onboarding save rather than replace the full configuration document.

After a first-context answer and its assistant reply, the continuation offer
shows at most two complete, current portrait items supported by that answer's
chat event IDs. It excludes stale portraits, review candidates, unrelated facts
and inferred traits; recent context is labeled separately from lasting traits.
The preview checks at most six times automatically, then offers an explicit
refresh without claiming that low-signal input became durable memory. Existing
evidence and correction controls remain the owners of source inspection and
editing. Follow-up actions only append a question to the composer and preserve
any existing draft; they never send a message automatically.

After the user enters the main application for the first time, there is no blocking post-onboarding modal; initial persona bootstrap waits only for session history resolution, and users who skipped first-context setup can add sources anytime from Memory → Sources. Missing vector-model guidance remains a non-blocking warning in first-run model setup and the first-context step.

Source connection errors must remain actionable. A permission denial ends the
current sync attempt immediately instead of consuming the transient retry budget.
The connect dialog surfaces a failed sync without waiting for the background
sync timeout, preserves the connection for retry, and allows skipping. The OS
owns permission prompts; Magi must not imitate an OS authorization dialog or
claim it can reopen a previously denied prompt. For macOS file access failures,
provide a Files & Folders settings link and a retry action. Other authorization
flows use the source's declared authorization callback. Remote connections direct
the user to the device running the service rather than changing client permissions.

Memory → Sources shows the current failure reason and expandable technical
details. Each connection has a paginated Recent syncs table with time, outcome,
attempt count, and error. This reads the existing scheduler job ledger, so a
successful retry clears the current error without erasing earlier failures.
A failed attempt must not appear as the latest successful sync time.

## Chat history and connection recovery

The conversation rail offers **Load more conversations**, and the transcript
starts with recent messages and offers **Load earlier messages**. Loading older
messages preserves the reading position. Background refresh reconciles the
loaded window without moving a reader back to the latest message.

Previously read chat content may appear from a bounded device-local snapshot
while the current center is checked. A saved-content label and last-checked time
distinguish stale transcripts; a failed read does not blank the conversation or
session list. Each center and content epoch has its own cache. Deleting chat
content or clearing memory also removes the corresponding local snapshots.
The cache holds at most eight recent history pages and one session-list page,
up to 1 MiB for seven days. It is a convenience for recent reads, not a promise
that every conversation is available offline. Initial launch attempts to verify
the center identity and current data epoch. If the connection is unreachable,
a previously verified profile offers **Open saved conversations**. This opens
a separate offline reader, with the connection name/address, last connected
time, snapshot time and clear stale-content notice. Missing history and
attachment files require reconnection; settings and server actions are absent.
Unknown or unauthorized profiles, identity/certificate errors and known pending
maintenance cannot use this fallback.

Offline mode can save plain text drafts for existing saved conversations. Drafts
also persist in the live composer, scoped to the center/content epoch/session,
for up to 30 days, 50 conversations and 100 KiB. They do not include attachments,
question answers or recall feedback. Reconnecting never submits a draft; the
user reviews and sends it. Failed persistence must show an unsaved notice,
even if the current process retains the text. The offline editor limits text to
20,000 characters to fit the bounded draft store.

The offline reader retries 30 seconds after a connection attempt completes and
also offers **Reconnect now**. It keeps the snapshot usable during a network
retry. Authorization rejection or another disqualifying result closes the
offline reader; a successful connection finishes identity/epoch checks and
pending cleanup before mounting the live app. Remote connection failure never
starts local Magi as a substitute. Writes continue to use their existing
explicit confirmation and retry flows.

## Settings Page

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

## Model downloads

Speech recognition, speech synthesis, embeddings, and reranking share the Python
transfer engine in `magi.utils.model_download` and the `DownloadProgress` contract.
Each job downloads at most four files concurrently through the configured network
proxy, with a 30-second request inactivity timeout, a 30-minute transfer deadline,
and up to three attempts for transient transport and server failures.

The shared engine uses HTTP range requests rather than Hugging Face's snapshot or
Xet downloader. This keeps cancellation, resumable files, integrity checks, and
publication under one owner across all four model families. Downloads expose real
byte counts, recent transfer speed, file counts, and an estimated remaining time
only when the measured speed is stable. Recovered bytes do not inflate speed.
The interface polls active jobs every 750 ms after the previous response, shows
connecting, downloading, retrying, and verifying separately, and does not invent
a percentage when the total size is unknown. Completed downloads collapse back
to the normal model controls; interrupted downloads retain their progress.

Cancellation waits for active writers to stop and retains the staging directory.
Starting the same download resumes its verified files and partial bytes, including
after a service restart. A manifest binds these bytes to the exact resource URLs,
sizes, and digests; a changed manifest discards incompatible staging data. A range
response must match the requested offset and total; a server that returns the
whole file causes a safe restart. Digest failures never publish a ready model.
Deleting a model removes both its installed assets and retained download data.

Speech resources use catalog-pinned URLs and digests and publish a verified
directory atomically. Embedding and reranking downloads first resolve a Hub
commit, verify LFS files with SHA-256 and ordinary files with Git blob SHA-1,
and publish the selected ONNX variant after its supporting files while preserving
other installed variants. Their start, status, and cancellation endpoints are
registered in the public Python route allowlist and remain authenticated at the
gateway. Reopening settings restores an active service download from model status.

## Speech input

Settings → Model Settings → Model Selection → Speech Recognition configures recognition.
Voice & Devices enables speech input and tests the microphone. Speech input is
disabled by default. The standard source installer (`scripts/install-deps.sh`
or `scripts/install-deps.ps1`) installs the required shared speech engine into the root
`.venv` used by the service and verifies its native import. Desktop release
builds also include it. Its settings own `speech.asr`, separately
from chat models and speech output. Local mode runs a managed recognition model
on the connected center: with a remote center, microphone audio crosses the
connection to that center. Remote mode forwards recordings through the center
to the explicitly selected provider's OpenAI file-transcription API. Provider
model, endpoint, key and timeout live once under `llm.providers.<id>.services.asr`;
blank service credentials inherit the provider credentials. Saving or listing
models does not prove that a remote provider supports transcription.

Fresh installations offer three local choices: SenseVoice Small (recommended
for everyday Mandarin, Cantonese, English, Japanese and Korean input), Qwen3-ASR
0.6B (30 languages and Chinese dialects), and Whisper large-v3-turbo (broad
multilingual transcription). SenseVoice is the default for new configurations;
an explicit saved model selection is never replaced. The recommendation reflects
download size and CPU cost, not a claim of the highest recognition accuracy.
Paraformer remains usable and manageable when already selected, installed or
downloading, but is absent from the fresh catalog. Its existing int8 and float32
resources are grouped into one family row.

Each family uses its dedicated sherpa-onnx recognizer and two CPU threads, with
no automatic switch to a different model or service. SenseVoice, Qwen and Whisper
detect the spoken language automatically. Windows and macOS share the catalog
and model weights. GPU acceleration
is not enabled. Runtime installation and bundle checks require all four
recognizer factories, including Qwen3-ASR and Whisper. The three featured models
use fixed int8 exports; quantization is an implementation detail rather than a
user choice. Settings display one compact row per family: name, language fit,
download size, state and action, with a recommendation badge only on SenseVoice.
Selection requires downloaded weights; download/cancel/delete feedback is adjacent to
that model, and in-use deletion guidance appears only on the attempted action.
Language descriptions state coverage, not a measured quality ranking.
Model Settings pages have no introductory banners or reciprocal navigation
buttons; use the sidebar and the model-purpose tabs. A connection action appears
only when the selected online speech mode has no configured service.

Paraformer uses [this pinned conversion](https://huggingface.co/csukuangfj/sherpa-onnx-paraformer-zh-2024-03-09/tree/906992d326ebf0c5171cde675aa0902be9e5bc6c)
and the upstream model card's Apache-2.0 license. SenseVoice uses
[this pinned conversion](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17/tree/2365baeacb507f821a0c8120fcee3d484dba7a07)
and the [SenseVoice model license](https://huggingface.co/FunAudioLLM/SenseVoiceSmall/blob/main/LICENSE).
Qwen3-ASR uses [this pinned ONNX conversion](https://huggingface.co/csukuangfj2/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25/tree/68818b2313fe77bd06f6a7c5068ff3ef59d02b8a)
under Apache-2.0. Whisper uses [this pinned ONNX conversion](https://huggingface.co/csukuangfj/sherpa-onnx-whisper-turbo/tree/2ca6ff69fc878651b770880507669577ac41c2ff)
under MIT. Each resource pins its repository revision, file sizes and SHA-256
hashes. Downloads publish all files together only after verification, including
Qwen's nested tokenizer directory; a missing or modified companion file makes
the installation unavailable.
Downloads are explicit; arbitrary ONNX files are not accepted because the decoder
and companion vocabulary must match the model architecture.

Select a downloaded model and save, or configure an online provider and model.
Then use the chat microphone for a real test. Recording
starts on click, stops after at most 60 seconds, and produces editable text;
users must send it themselves. There is no automatic local/remote fallback,
background listening, LLM rewriting, or execution of recognized instructions.
Qwen and Whisper process the complete recording in contiguous windows of at most
25 seconds, selecting quiet boundaries in the final five seconds of a window.
This avoids Whisper's native roughly 30-second truncation and bounds Qwen's
decoder cache. Every audio sample is covered once and nonempty results are
joined in order. Splitting does not provide streaming recognition or guarantee
perfect word boundaries during continuous speech. Paraformer and SenseVoice
continue to process the recording in one call.

Unchanged drafts receive text at the original selection. If the user edited the
draft (including edit-and-undo), recognition appears in a preview requiring
explicit insertion. IME composition is never overwritten. Sending, cancelling,
switching sessions/centers, or clearing content invalidates late results and
releases the microphone. A provider configuration change during capture rejects
the upload rather than silently changing where the recording is processed.

Upload, polling and cancellation carry `X-Magi-ASR-Runtime` and
`X-Magi-ASR-Config` in addition to the session credential and data epoch.
The gateway's CORS policy must allow these headers for the supported desktop
origins; otherwise the WebView blocks the request before Python receives it.
Gateway router tests cover the preflight for each operation and desktop origin.

Recordings are temporary and are not chat attachments, timeline records or
memory. Only manually sent text enters normal chat history. Server results have
short retention and the desktop requests their removal after consumption.
Model downloads verify pinned revision, sizes and SHA-256 hashes. In-use models
cannot be deleted; first select another downloaded model or disable local
recognition, then save and wait for pending recognition to finish. Download,
cancel and delete actions affect only their target model. Local models
remain experimental until packaged macOS/Windows and a broader recorded-speech
quality corpus pass acceptance. Public Chinese/mixed samples and a synthetic
English sample have verified local inference and the remote adapter over a real
self-hosted HTTP service. SenseVoice, Qwen3-ASR and Whisper have also completed
real CPU inference on five public Mandarin, Cantonese, English, Japanese and
Korean recordings with Python network access denied after download. This check
used sherpa-onnx 1.13.8 on an M3 Max Mac. Both new adapters recognized a distinct
English ending in a constructed 60-second recording, verifying that the tail
reaches decoding. The small sample set included transcription errors and
Whisper collapsed repeated phrases in the constructed recording; these results
do not establish a quality ranking or lossless transcription.
These checks prove adapter execution, not recognition accuracy, cloud-provider
compatibility or packaged microphone acceptance.
Both precision variants have also completed int8 → float32 → int8 service-level
switching and inference with Python network access denied. A small public sample
set establishes operation, not a general accuracy score. Packaged microphone,
external provider and broader quality acceptance are tracked in
[issue #157](https://github.com/asukaonly/magi/issues/157).

The [pinned conversion card](https://huggingface.co/csukuangfj/sherpa-onnx-paraformer-zh-2024-03-09/blob/906992d326ebf0c5171cde675aa0902be9e5bc6c/README.md)
identifies the ModelScope model and tag `v1.1.9`; that version's
[upstream model card](https://modelscope.cn/api/v1/models/iic/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8358-tensorflow1/repo?Revision=v1.1.9&FilePath=README.md)
declares `Apache License 2.0`. The catalog records that declaration and source
for both weight variants. Magi downloads weights on request and does not bundle
them in installers. Any future bundled redistribution must retain the applicable
license and notices; the model card declaration is not evidence of a completed
redistribution-package review.

## Preferences

The preferences area owns user-facing behavior toggles that are not model-specific.

Current product expectations:

- users can switch interface language at any time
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
- built-in outbound request tools, including web search, web fetch, weather, and shell subprocess networking, should use the global network proxy only when it is enabled; disabled proxy settings must not imply the default `127.0.0.1:7890` endpoint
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
- image attachments on vision-capable core models should be delivered as multimodal message blocks and routed through direct LLM execution
- conversation preferences should default to allowing the assistant to inspect prepared image attachments for grounded replies when needed; media grounding must remain disabled unless the selected core model exposes vision capability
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

## Conversation Settings

The conversation settings area owns conversation-scoped defaults that are not model-specific.

Current product expectations:

- desktop users can set a default chat workspace directory for new conversations
- the default configuration template should seed the managed local workspace path as `~/.magi/chat-workspace`
- clearing the saved default workspace should fall back to the managed local workspace behavior instead of breaking new conversations
- clearing the default chat workspace should fall back to provider-independent runtime defaults
- per-conversation workspace changes should not overwrite the saved global default
- assistant interjection should default to off until the user enables it
- Magi does not run a separate long-task classifier or expose an automatic-routing threshold; the active agent may request typed detach during execution when the task, remaining budget, and available background runtime justify it
- users can move an eligible active task to the background manually from the chat surface; both model-requested and user-requested detach pass through the same deterministic governance path

### Chat progress and activity details

Sending a message returns the chat to the bottom. While the reader stays there,
the viewport follows the waiting indicator, growing replies and composer size
changes. Scrolling up pauses this following until the reader returns to the
bottom or sends another message; loading older history preserves its visible row.

An active assistant turn has one lightweight progress surface. Before reply text
arrives it shows three dots, or the latest user-facing note supplied with the
main model's tool calls. Reasoning output never becomes a progress note just
because it contains text. Reasoning, prior progress notes, tool arguments,
execution plans and trace statistics are collapsed behind **View activity**;
new events do not reopen the details. No additional model request generates
status copy. The chat prompt encourages occasional concise, evidence-based
updates in the user's language, followed by continued execution.

Once reply text starts, the progress summary disappears. Completing a turn
collapses its details and removes interim announcements from the main transcript;
those announcements remain available in the reply's activity details. The final
answer must include important findings, completed actions, deliverables and
unresolved problems. Questions, permissions, attachments and background results
retain their own surfaces. Failed, cancelled, blocked and interrupted outcomes
remain explicit; available stop and background actions stay reachable while a
turn is active. Activity display is independent of the reasoning preference.
Live reasoning/tool narration follows the existing in-session stream retention;
reopening a conversation uses persisted interim messages and the retained trace,
not a new promise to persist every streamed reasoning fragment.

## Code Agent Settings

The code agent settings area controls whether Magi may hand larger code changes to installed external coding CLIs.

Expected behavior:

- this screen edits user defaults independently of the selected chat workspace;
  project TOML overrides still take precedence when a task uses that project
- changes stay in an editable draft until Save; failure retains the draft and
  successful saves display the validated canonical response
- code tool settings return a revision covering user defaults, project overrides,
  and workspace identity. PATCH and project reset require the original revision;
  a stale request returns 409, and a missing revision returns 428. All file writers
  share a guard through validation, persistence, and the returned receipt.
  Background center refresh updates pristine editors; dirty drafts retain their
  original version and conflicts require an explicit discard-and-reload action.
- detected executable paths are hints, separate from an explicitly saved override;
  clearing an override restores automatic detection
- timeouts must be whole seconds from 60 through 3600; writers validate the merged
  model before touching TOML and reject invalid adapters or unknown settings
- users can disable external code tooling from settings
- users can choose a preferred tool or let Magi automatically pick an installed tool
- the default preferred tool should be automatic selection
- detected executable paths should be visible and editable without exposing internal tool names
- global constraints such as blocked paths, git commit/push guidance, and default timeout should use the same form styling as the rest of settings
- a code delegation card must remain recoverable after reopening a conversation;
  the saved assistant message carries its explicit code-delegation identities
- ordinary background-task identities are a separate product concept and must
  never be interpreted as code-delegation identities
- deleting the owning message, conversation, session, or all memory removes
  unshared code-task logs, diffs, temporary worktrees, and private branches;
  edits already applied to the user's main project remain in place

## LLM Configuration

The local embedding idle timeout keeps blank input as an invalid draft instead
of silently restoring a default. It accepts at least 60 whole seconds (displayed
in minutes); both the field and Save validation explain invalid values.

The LLM configuration layer defines how Magi talks to language models.

Enabled plugin connections may contribute a model provider. The chat model
selector reads live provider metadata and saves its connection-qualified provider
ID plus an explicit model ID. The plugin connection owns its credentials; no
duplicate native provider configuration is created. The SDK does not enumerate
remote model catalogs, so model IDs are entered by the user. Unavailable plugin
providers remain visibly unavailable instead of silently switching providers.
Plugin model slots are for chat generation; embedding and image-generation
slots require their corresponding native service contracts.

Current product expectations:

- providers are explicit configured instances; a fresh config starts with no providers
- multiple provider instances can share the same provider type when they represent different accounts, gateways, or service scopes
- each provider instance stores provider-level default `api_key` and `base_url` values plus service-specific overrides under `services.chat`, `services.embedding`, `services.image_generation`, and future service blocks
- provider instances may select a backend-registry `provider_plan` when the same provider offers alternate commercial/runtime plans; a plan can override the default Base URL, default models, service model availability, provider fields, and registry pricing without becoming a separate provider type
- built-in `provider_plan` metadata currently covers Z.ai GLM CodePlan, Alibaba Cloud Model Studio Coding Plan and Token Plan, MiniMax M Plan, and Xiaomi MiMo Token Plan; each plan may expose selectable country/region endpoints such as China, Global, Singapore, and Europe, and changing the endpoint should update the provider-level Base URL while still allowing advanced manual Base URL overrides
- provider plans must declare their allowed runtime scenarios; the built-in coding/token plans are restricted to interactive chat, context decisions, and direct context compaction, and must not be used for background memory summaries, Timeline narratives, embeddings, or image generation
- background model work requires a normal API-backed provider instance; Settings and onboarding should prevent plan-only providers from being assigned to those scenarios and explain the boundary before save
- The Alibaba Cloud Token Plan uses its Beijing Token Plan endpoint and a dedicated subscription key. Its interactive chat presets include Qwen3.7 Plus, Qwen3.8 Flash and Qwen4 Max. The older Coding Plan recommends Qwen3.7 Plus. [Official endpoint and key configuration](https://help.aliyun.com/zh/model-studio/use-chat-client-or-development-tool/)
- provider image generation services should remain disabled by default until the user enables them
- The Anthropic SDK appends `/v1/messages` to its base URL. The official provider defaults to `https://api.anthropic.com`.
- service-specific API credentials and custom Base URLs are optional overrides; blank service fields inherit the provider-level defaults
- OpenAI speech includes `gpt-realtime-2.1-mini` through Realtime WebSocket sessions with bounded PCM output, cancellation, and the configured HTTP/SOCKS proxy; existing selections of the older Speech API models remain usable until their announced shutdown on 2027-01-06
- Qwen Audio 3.1 TTS uses `/services/audio/tts/SpeechSynthesizer`, supports speed and speaking instructions, and requires a service Base URL of `https://<workspace-id>.<region>.maas.aliyuncs.com/api/v1` (`cn-beijing` or `ap-southeast-1`); existing Qwen3 TTS models retain their provider-native endpoint
- Settings can expose more fields than first-run LLM setup
- provider/model metadata should come from the backend registry rather than hardcoded frontend lists
- the November 23, 2026 catalog offers 26 recommended chat models across ten standard providers. Defaults include GPT-6.2 Sol / GPT-6 Luna, Sonnet / Haiku 5.5, GLM 5.3, Gemini 4 Hydrogen / 3.5 Flash-Lite, Grok 4.7 / 4.3, DeepSeek Flash, Qwen3.7 Plus / Qwen3.8 Flash, Kimi K3.1 Pro, MiniMax M3.1 Flash, and MiMo V2.6
- The preset list controls new choices. Existing selections and manually added model IDs retain their catalog metadata, output limits, and prices. Coding-plan catalogs are verified independently of their providers’ standard API catalogs
- The built-in Grok chat catalog excludes the 4.20 Multi-Agent variant. It requires xAI's multi-agent Responses workflow and does not accept Magi's client-side tools. Existing selections of that ID need a standard Grok chat model. [xAI multi-agent limitations](https://docs.x.ai/developers/model-capabilities/text/multi-agent#limitations)
- unverified or time-dependent prices remain unset with a source note; published base, regional, promotional, and long-context rates are estimates under the documented conditions, not provider invoices
- each selected model can expose a capability profile such as vision, reasoning, tool calling, and embedding support
- the editable maximum output value describes model capability (including reasoning tokens), not the token budget sent on every request; it does not force longer answers
- main chat omits output-token limits by default. Adapters supply a capacity-bounded internal default when the API requires one; no additional user configuration is exposed
- explicit output limits use the field accepted by the endpoint. GPT-5 and o-series Chat Completions, Kimi K3.1, MiniMax M3, Grok 4, Qwen4 Max and MiMo V2.6 use `max_completion_tokens`. OpenAI Responses uses `max_output_tokens`. Anthropic Messages, DeepSeek, Qwen, GLM and Gemini use `max_tokens`.
- auxiliary limits remain purpose-specific: general summaries target 4,096–32,768 tokens, persona summaries 1,024–8,192, L2 extraction 32,768, L3 prose 16,384 / structure 32,768, and strategy/interaction batch extraction 8,192; model capacity and summary destination/merge space still cap these allowances. Short classifications retain smaller limits when thinking can be disabled; required-thinking models receive a 16,384-token generation floor, bounded by context-planning headroom and model capability. These are ceilings, not requested answer lengths
- context planning reserves practical generation headroom, not the entire advertised output capacity. Output-limit termination is a distinct failure: the runtime may regenerate the current model step at a larger budget up to twice, bounded by remaining context, model capacity, cancellation and task call limits. Truncated tool arguments never execute, completed tools never replay, and exhausted recovery remains an explicit failure
- reasoning settings are translated by model generation: adaptive-only Anthropic models receive effort controls without token budgets or sampling parameters; models that require thinking use their lowest effort when off is requested; GLM 5.3 and Kimi K3.1 use low/high/max effort; MiniMax M3.1 uses low through max effort; MiMo V2.6 uses its native thinking toggle and `max_completion_tokens`
- Gemini 4 Hydrogen and Neon map minimum effort to low and maximum to xhigh. Gemini tool signatures and Qwen4 Max encrypted reasoning are replayed with the corresponding tool call, including streaming calls. An Anthropic refusal ends the step with a visible notice and discards incomplete tool calls
- MiniMax H3 Image accepts text prompts and edits images referenced by attachment ID in the current chat. The adapter records text and image token usage for pricing
- GPT-6 family calls use the native Responses API for text, images in prompts, structured output, and tool execution; requests remain stateless (`store: false`), with encrypted reasoning retained locally for tool continuation; failed, incomplete, or disconnected streams must not execute partial tool calls
- GPT-5.6 connection tests use Chat Completions with reasoning explicitly disabled. Tool calls with reasoning enabled use Responses, including follow-up requests that replay encrypted reasoning. Gateways serving these models need to support the corresponding endpoints.
- model metadata can include provider-published cost values; chat models use input/output token pricing, embedding models use input token pricing, and image generation models use per-image pricing when the provider bills successful generations by count
- image accounting uses either successful output/reference image counts with resolution/region rates, or separate text/image token rates. Native image adapters preserve billing counters; Gemini thought tokens are separate from its response output and are charged once at the text-output rate. Missing modality breakdowns remain unpriced rather than substituting an advertised per-image equivalent
- remote speech emits one usage record per synthesis request, including previews. Character-priced models use provider-reported billed characters (including the provider's CJK/SSML rules); legacy OpenAI character-priced speech uses the submitted character count. Token-priced speech preserves text/audio and cached modality counts, including Realtime usage. The byte-only mini speech endpoint exposes no billable token counts, so its published prices are retained but its cost remains unknown. Local synthesis has no remote API charge and is not projected into paid usage statistics
- fixed-fee coding plans should not inherit pay-as-you-go token rates unless the provider publishes plan-specific token pricing; usage accounting may retain the plan source metadata while leaving calculated cost empty
- provider account quotas and rate limits must not be represented as fixed model metadata because they vary by account, tier, region, and live provider policy
- the configurable concurrency value is a local Magi safety limit, defaults to `4`, and is isolated by provider instance, plan, endpoint host, model, and request family so separate accounts or billing modes do not block each other
- usage accounting prefers valid provider-reported cost, then a request-time snapshot of the provider instance's model price override, then published registry prices in their native currency; missing prices or unsupported billing conditions remain unknown, not zero
- chat pricing subtracts cache reads and writes from total input before charging ordinary input. Default-TTL, one-hour and twelve-hour writes are mutually exclusive buckets; reasoning tokens already included in output are never added twice. OpenAI Responses write details and Kimi request TTL must reach the usage event, including when cache diagnostics are disabled
- pricing rules select whole-request input/output tiers (not progressive slabs), effective dates, endpoint regions, explicit/implicit caching, thinking mode and service tiers. Rules override specified rates in order, then matching multipliers compose; explicit null clears a rate. Price metadata records official sources and verification dates
- peak pricing uses the request dispatch timestamp in UTC, with published Chinese holiday exclusions. DeepSeek's bundled calendar covers 2026–2027; unsupported calendar years remain unpriced until the calendar is updated. Published future prices activate on their configured dates; expired promotions without a published successor become unknown
- endpoint-specific prices must not be applied to unverified gateways. MiMo uses one host for China and overseas accounts, so overseas accounts need their official USD model-price override. GLM 4.6 and MiniMax M2.7 China prices are currently unverified; international prices must not be substituted for China prices
- Gemini's implicit cache has no separately billed storage lifetime. Explicit-cache hourly rates are reference metadata: Magi does not create or manage those remote cache resources, and must never charge their storage on every cache read
- usage statistics retain provider charges in their original currencies. The desktop report can show CNY or USD estimates across the total, trend and breakdown. Conversion uses the usage day’s Frankfurter reference rate or the latest published within the preceding week. The service stores the chosen rates locally and sends only currency and date parameters. Missing rates leave the affected estimate unavailable. The detail view lists native charges and distinguishes failed calls without usage, successful calls without usage, and usage without a matching price. Persisted request costs are snapshots and are not retroactively recalculated when the bundled price table changes. Estimates exclude account-specific credits, quotas, taxes and discounts
- usage statistics group calls by their recorded request kind. The scenario table shows localized purposes and steps, reuses the Memory settings names for memory layers, and labels unrecognized steps in the current language
- usage statistics must distinguish a successful empty result from a failed or incomplete response; failures offer retry, and changing the time window must never display a previous window as the current result
- prompt-cache diagnostics should be lightweight and privacy-safe: they may record provider cache token counters, stable hashes, sizes, selected strategy, and bounded tool names for troubleshooting, but must not persist raw prompts, tool schemas, message bodies, or tool outputs
- users can review the active model capability profile during onboarding and later in settings
- first-run LLM setup should show whether the selected provider or provider plan includes a vector model; plan-level gaps should explain that the plan is for chat only, background memory and Timeline work need a normal API provider, and memory recall remains keyword-only until an embedding model is configured
- the post-onboarding first-context prompt should surface a one-time vector-model setup reminder before recommending data-source plugins when embeddings are missing
- users add or edit provider instances from provider templates or a custom-provider template
- custom providers may define manual chat model IDs and a selectable default model
- advanced users can override capability flags, context/output limits, model cost metadata, and provider-specific JSON options for the current model; local concurrency belongs to scenario runtime settings instead of model metadata
- provider and model catalogs should be delivered by dedicated LLM catalog endpoints that already merge saved provider instances, manual chat/embedding model IDs, and metadata overrides on the backend
- provider catalog entries should expose available provider plans and resolve selected plan metadata before returning default models, default Base URL, service model lists, and pricing-bearing model metadata to the frontend
- custom-provider creation fields and defaults should be delivered by a dedicated template endpoint rather than piggybacking on generic config responses
- image generation model catalogs should expose provider-owned capability metadata such as supported sizes, supported quality values, maximum image count, and native generation protocol
- image generation runtime configuration is not inferred from chat settings; it uses `services.image_generation` for timeout and native protocol, and uses service-specific API key/Base URL overrides when present before falling back to the provider-level defaults
- built-in native image generation adapters currently cover OpenAI Images, Gemini Nano Banana via stateless `interactions` (`Api-Revision: 2026-05-20`), DashScope multimodal image generation, MiniMax Image, and Z.ai Images; providers without verified native image generation should not expose image models
- image generation models must come from provider-owned registry metadata or native adapter support; manually marking a chat model as `image_output` must not create an image generation model
- generated image artifacts should be persisted into the active chat workspace and, when a chat session/turn is active, imported as managed chat attachments; provider-hosted image URLs are downloaded best-effort before falling back to the original URL
- image generation tool invocations are permission-classified as high risk because they trigger external generation and write local image artifacts

At a minimum, the product should support:

- adding, editing, enabling, disabling, and deleting provider instances
- provider-template selection
- provider-plan selection for provider templates that expose alternate plans
- provider-level API key and Base URL input
- collapsible service sections with service-specific API key and custom endpoint override input plus explicit inheritance hints
- service-local model catalog management in the provider editor, with connection testing available from the chat service section
- provider selection per scenario
- model selection
- manual chat model ID entry for custom providers
- model capability summary
- advanced capability override controls for the currently selected model
- image generation model selection constrained to models declared with native image-generation metadata

The exact provider list may evolve, but the product architecture should keep provider configuration extensible rather than hardcoding one vendor path.
The frontend may preview unsaved provider edits, but backend-owned catalog resolution remains the source of truth for how manual models, service-specific availability, and override metadata are interpreted.

## AI Personality

Magi supports configurable assistant personality behavior.

### Brand artwork

The canonical Magi mark is `frontend/src/assets/magi-mark.svg`. Onboarding and
the repository README use this transparent, path-only vector source. It uses a
smooth, symmetric rounded silhouette while retaining the crescent-highlight eyes
and smile. The body and face use tangent-continuous curves through the cheeks
and chin; keep these clean curves instead of retracing irregular raster edges.
Keep the named body, face, eye, and smile paths editable for future persona artwork.
Native desktop bundles continue to consume their platform-specific PNG, ICO,
and ICNS assets under `frontend/src-tauri/icons/`; SVG is the editable brand
source rather than a replacement for those packaging formats.

The Chinese and English builtin personas use editable SVG avatars under
`backend/personalities/avatar/`. The Chinese presets use `echo.svg`, `seven.svg`,
`sichen.svg`, and `sumen.svg`; the English presets use `nova.svg`, `jinx.svg`,
`halberd.svg`, and `ember.svg`. They share the canonical mark's exact head and
face outlines, with personality expressed through facial features and small
accessories. Keep the head-only proportions and black border consistent across
the series. Chat and sidebar persona images render without an added background
fill, so the transparent area outside the head shows the surrounding surface in
both themes. Seven's Tux-themed hair clip credits the original penguin creator, Larry Ewing, in the
asset description and `ATTRIBUTION.txt` alongside the artwork.

Bundled avatar files are served by the existing public `/static/avatars` mount.
The changed preset filenames participate in the normal startup bundle
fingerprint, so unedited builtin registry entries receive the new avatar paths
when the service restarts. Startup synchronizes the current language and every
already installed builtin language bundle, preserving persona IDs and the
active selection. Editing a builtin persona makes its settings user-owned; future
bundle updates preserve those edits. A deleted builtin stays deleted across
startup, settings visits, and explicit seeding. On upgrade, unrecognized existing
builtin configurations are preserved as user-owned. Custom personas do not cause extra language bundles to be
installed. Both language sets use the approved default expressions;
expression variants remain design studies and do not switch
automatically at runtime.

### Persona configuration

The durable architecture source of truth for persona runtime behavior is [Persona Runtime Architecture](./persona-runtime-architecture.md). Product configuration should treat persona as a structured behavior model rather than a single prompt-style filter.

There are two main ways to express personality:

- preset personalities
- custom personality prompt input

The product should also support a configurable tone layer, such as:

- casual
- formal

Design expectations:

- presets should be loaded from the backend rather than hardcoded into the frontend
- persona identity should flow through the persona registry APIs instead of filename-based UI state
- chat messages store the active `persona_id` as the persona snapshot for that turn; display names and avatars are resolved from the current persona registry record at render time
- chat response generation should also resolve prompt identity from the stored turn `persona_id`, so switching the active persona after enqueue does not change the persona used for that pending reply
- persona deletion is soft deletion. Ordinary persona lists hide deleted records, while historical chat rendering may use `include_deleted` registry lookups so old messages can still resolve their persona identity.
- personality content should remain language-aware
- persona behavior is planned per turn by the Personality Layer before prompt rendering; final response prompts receive a byte-stable cached persona head (above `SYSTEM_PROMPT_CACHE_BOUNDARY`) plus only the per-turn register, matched situational shifts (and serious clamps), closeness guidance, learned shared norms, and eligible session tone carryover in `working_context`
- onboarding persona preview reuses normal first-turn persona prompt assembly and reply rhythm for both presets and unsaved generated personas; it omits tools and durable writes, while unavailable history, memory, relationship, and carryover inputs remain naturally empty
- ordinary low-performance persona expression should be valid most of the time; personality should usually appear through attention bias, judgment, and conversational stance rather than constant catchphrases
- after the user confirms a fictional or public reference, generation first prepares a structured, explicitly unverified profile from model knowledge, then applies the shared research policy. Natural presence must attempt representative behavioral research rather than treating a complete-looking model prior as verified. When research is needed, discovery and page fetching run through the normal governed web-tool path, web content is treated as untrusted evidence, and only distilled claims with valid source IDs enter generation prompts.
- referenced generation passes only the relevant profile slice into each generation stage, gives verified source-backed claims precedence over model prior knowledge, keeps user-confirmed constraints authoritative, and leaves uncertain biography, relationships, expertise, and private details unknown. Natural and traits modes may continue with an honest unverified or degraded status when research is unavailable; faithful mode must fail clearly rather than silently downgrade when identity or evidence coverage is insufficient.
- the generated reference dossier, source metadata, identity status, evidence coverage, contradictions, and unknowns are stored with the stable persona registry ID. Onboarding persistence is versioned so drafts serialized under an older generation contract are discarded rather than guessed into the new schema.
- final generation quality checks must run again after integration; known assistant-role framing or configuration-language leakage should receive one focused repair and must not be returned as a successful result if it remains
- analysis, worker, and tool-result rendering use task or analysis registers instead of inheriting casual-chat performance
- first-run persona setup should stay simpler than the full editor

The custom personality editor exposes a streamlined, plain-language form:

- basic profile (name, card summary description, avatar)
- identity core (identity statement, likes, dislikes, attention biases) and baseline voice (`idiolect`)
- registers for `chat`, `analysis`, `task`, `emotional`, and `crisis` turns with block-based few-shot examples
- `situational_shifts` (`when`, `shift`, `serious_clamp` toggle) combining scenario shifts and serious-moment style restraint
- spoiler-gated `closeness_growth` (`familiar`, `close`, optional `turning_point`) without numeric thresholds or modifier tables
- appearance prompt (image-generation only)

On the persona page, saved personas also expose **Relationship & Shared Norms** (`GET /api/personas/{persona_id}/relationship`, `DELETE /api/personas/{persona_id}/relationship/norms/{norm_id}`), displaying the system-managed closeness stage (`Initial` / `Familiar` / `Close`), interaction counts and active days, and up to 5 learned shared norms (`style`, `boundary`, `shared_moment`) that the user can remove individually at any time.

### Persona runtime settings & thinking

Personality settings organize runtime switches into two clear groups:

1. **Thinking and interaction** — **Reflect in the background** and **Share thoughts proactively**, both off by default. Enabling reflection explains that already memory-eligible conversations and sources are sent to the configured background model and consume usage. The advanced limit is 1–12 reflection attempts per day, default 2; source management and model usage link to their existing surfaces. Changing notification permission does not enable either feature.
2. **Relationship growth & session tone** — two independent switches piggybacking on the existing post-turn batch understanding pass (no extra ordinary-turn model call):
   - **Relationship memory & closeness** (`state_memory_enabled`): tracks interaction counts, active days, closeness progression (`initial` → `familiar` → `close`), and learned shared norms.
   - **Session tone carryover** (`state_transition_enabled`): briefly carries over a shifted intra-session conversational tone (`engaged`, `playful`, `gentle`, `guarded`, `focused`) for 1–3 turns (30-minute idle expiry, automatically suppressed in serious or crisis turns). Can be enabled or disabled independently of `state_memory_enabled`.

Recent thoughts opens Thinking settings through the settings dialog navigation;
the model-usage shortcut selects the statistics section in the same dialog.
Section changes preserve unsaved configuration and leave the underlying page
unchanged. Settings has no standalone `/settings` route.

The persona page shows **Recent thoughts** with perspective, reflection and open
question labels. Users can inspect evidence, stop using an interpretation, or carry
it into a chat draft after selecting that persona. An empty list is normal; a failed
background run is distinguished from no material. No unread badges are generated
for internal thoughts. Application-only sharing observes its own daily limit and
never changes explicitly requested reminder behavior.
While chat stays visible and idle, an empty sharing check is retried every 30
seconds so newly available thoughts or newly enabled sharing do not require a
page reload. These reads do not invoke a model. Returning from a hidden page
starts a new 30-second idle period; unrelated notification changes do not remove
a displayed thought. Memory, persona, configuration and maintenance changes
still withdraw the displayed interpretation conservatively.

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

Bulk source forgetting requires a selected connection when multiple accounts are available.
Confirmation names the account and previews the distinct active and archived records in
that scope. History-only sources offer an explicit all-accounts confirmation. The API
requires either a connection ID or an explicit all-connections selection.

Recall separates current memory from Archived history. History supports keyword
search and blank browsing, labels source text and summaries as historical, and
shows original and archive times. Partial archive reads and incomplete semantic
searches offer retry and cannot claim exhaustive absence.
Open evidence and archive views discard cached content and pending reads when
memory governance changes. A missing record never falls back to a prior conclusion.

Memory overview and source pages preserve independently available snapshots when
a sibling request fails and show a partial-data notice with retry, including on
background refresh failure. Unavailable counts, runtime state and sync times remain
unknown. Source totals aggregate all connections; account-specific names, batch
sizes and sync timestamps are shown only when one connection owns the row.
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
- changing the active embedding model must run a save preflight: model or dimension changes for existing vectors require a strong confirmation and should prompt users to rebuild vectors; remote provider/base URL changes with the same model and dimension may show a softer provenance warning
- general memory settings should expose vector ready counts and a rebuild action backed by a persisted background job. Same-model rebuilds keep previous searchable material available while each current item is refreshed, let newer normal writes win over older rebuild work, and report cancellation or an embedding-identity change instead of claiming a partial mixed rebuild succeeded. Saving a vector-affecting configuration change must first stop and await the current rebuild and briefly prevent a new one from starting until the runtime has refreshed; ordinary embedding requests that started under the previous configuration must be discarded if they return after that boundary. The selected local embedding variant is part of this identity-affecting configuration and must round-trip through Settings. After switching to an incompatible embedding model, search coverage becomes complete progressively during rebuild; zero-gap atomic switching would require a separate shadow-index workflow and is not part of the current product contract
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

### Memory data management

Settings exposes one **Data Management** section under Memory in both Quick and
Expert mode. Backup, readable export, and restore are deliberately separate
actions with different guarantees:

- **Create backup** writes a format-v2 `.magibackup` with persisted L0–L4,
  archives, correction and forgetting records, and managed manual-entry assets.
  It also includes locally stored chats and attachments, personas, growth and
  emotional state, personal tasks, and user avatars when present. The package
  excludes device credentials, configuration, downloaded models and original
  plugin source data. Password protection is enabled by default.
- **Export readable data** writes a versioned, documented JSONL ZIP for people
  and external tools. It may include persisted L0 only when explicitly selected,
  excludes indexes and runtime jobs, and is never accepted by the restore flow.
  The export dialog resets its separate short-term-attention checkbox to off on
  every opening; the API also defaults to excluding L0 when the field is omitted.
- **Restore backup** first inspects an existing `.magibackup` and shows its
  creation time, Magi and format versions, encrypted state, scope, record counts,
  compatibility, and warnings. A password is requested only for an encrypted
  package. Confirmation replaces every category in the reviewed scope. An empty
  or absent category in the backup clears its current contents on the center.
  Magi first saves an unencrypted safety backup of the current data in the
  center’s private backups directory.

Full backup and restore require the center's active chat store to be the
bundled SQLite store. They stop if chat uses an external storage provider or
its storage transfer is pending. Readable memory export remains available
with external chat storage. All three operations use the selected L1 event store.

The ZIP64 format supports up to 16 GiB per member and 64 GiB total
uncompressed data, subject to free disk space and per-asset limits. The
Settings uploader and desktop download each accept files up to 2 GiB. A larger
backup remains in its destination directory on the center. Settings cannot
restore it through the file picker.

All three actions run as one mutually exclusive background operation with
persisted progress. Leaving and returning to Settings, losing a start response,
or restarting after an interruption must reconnect to the latest operation and
show its real terminal outcome. Restore may temporarily restart the memory
runtime; successful cutover queues a rebuild for every vector layer before it is
reported complete. A crash during replacement is resolved from the durable
restore journal on the next startup, either committing the validated replacement
or rolling back to the safety copy. Changing the configured archive directory
while Magi is running requires a restart before backup, export, or restore, so a
package can never silently use a different archive location from the live memory
store.

The destructive **Clear All Memory** boundary is exclusive with these actions and
also removes private inspection candidates, operation records, abandoned
snapshots, restore journals, and automatically created pre-restore safety
backups. It does not delete `.magibackup` or readable-export files that the user
saved in an external directory.

Important behavioral rules:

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
- `agent.memory.l2.experience_seed_llm_selection_max_per_run` bounds automatic experience-seed LLM selection during each consolidation run; seeds beyond the cap use local selection so background maintenance remains bounded.
- Profile-memory conflict notifications should be routed through the Pending memory page so users can either accept the newer inferred memory or keep the existing user-authoritative memory.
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

## Tool And Plugin Management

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
- MCP servers expose all discovered tools only until the user pins an explicit
  per-server selection; after that point, newly advertised tools remain hidden
  until selected, while runtime approval continues to use the shared permission
  gateway rather than a separate MCP-specific prompt path
- tool-specific configuration is shown only when relevant
- built-in tool enable switches are enforced at execution time, not just displayed in settings
- registered and enabled web-search and web-fetch are included in ordinary chat's initial tool catalog, subject to feature and model availability; users do not need a tool-discovery step before searching or reading a page. This exposes the capability without automatically making network requests or changing tool permissions and network policy.
- weather defaults to keyless Open-Meteo for global first-run usability; QWeather remains available for users who prefer it and requires an API key, with API host kept as an optional override when the default endpoint is not accepted by the account
- web search starts with the configured default provider and may fall back to other configured providers in a deterministic order; tool results should expose the actual provider and whether fallback was used, and repeat identical successful queries may be served from a short-lived in-memory cache
- web-search accepts either, both, or neither of `start_date` and `end_date`; each supplied date must be a valid ISO date, and the start must not follow the end when both are present. Omitted bounds stay open rather than defaulting to today. Bounds are forwarded as `after:` / `before:` query hints, with only the supplied bounds recorded in `date_range_applied`; filtering remains provider-dependent. Invalid dates fail before provider execution and can be corrected in the same run.
- web-search request pacing is shared across workers for providers with account-level request ceilings; Brave requests reserve process-wide one-second slots, and an HTTP `Retry-After` response extends the shared cooldown before that provider is used again while other configured providers remain eligible for fallback
- DuckDuckGo is the keyless default for web search, but its availability depends on user network conditions and anti-bot checks; Brave, Tavily, and Perplexity require user-provided API keys; SearXNG is available when the user provides a trusted self-hosted instance URL
- DuckDuckGo anti-bot challenge responses are terminal for the current turn; the assistant should ask the user to configure another supported search provider instead of retrying the same provider loop
- web fetch should stay simple in ordinary settings: the default tool mode automatically tries direct HTTP first and falls back to browser rendering or curl when needed
- web fetch can directly read a known URL from the user, prior context, or search results when page details, verification, or source text are needed; a prior web-search call is not required
- model-facing web results use concise source lists or page text; provider diagnostics remain in structured execution records. Search snippets are distinguished from full-page reads. Fetch results report content truncation even when provider metadata is disabled, and the runtime's bounded observation budget may further shorten a page with an explicit notice.
- web fetch is primarily for public web content and may reuse successful fetch results from a short-lived in-memory cache; localhost, private-network, link-local, multicast, reserved, and otherwise non-globally-routable targets are blocked before provider execution unless the user explicitly enables private-network fetch and allowlists trusted hostnames, host:port values, IPs, or CIDR ranges
- direct HTTP and curl use the numerical addresses approved by the network policy while preserving the original HTTP host and HTTPS certificate name. HTTP revalidates each redirect. A destination policy denial ends automatic fallback, and cached results are scoped to the network policy and configured proxy. A user-configured upstream proxy owns its onward connection and must enforce the intended destination restrictions there.
- direct browser rendering runs Chromium offline. The host supplies public-page GET and HEAD responses through the same checked HTTP transport, including redirects and cross-origin resources. The renderer forwards content-negotiation headers and limits each decoded resource to 5 MiB. Pages that depend on login cookies, form submissions, service workers, or live connections can render incompletely. Configuring an upstream proxy uses Chromium's native networking through that proxy.
- hostname resolution through the RFC 2544 benchmark range (`198.18.0.0/15`) is enabled by default for Clash, Surge, or sing-box TUN fake-IP DNS without enabling general private-network access; users may disable this compatibility setting, literal benchmark-range URLs, RFC 1918 addresses, loopback, link-local, and metadata targets remain blocked, and persona reference research should offer an inline enable-and-retry action if the setting was disabled and this exact compatibility problem is detected
- file read should stay low-friction inside the active conversation workspace; reads outside that workspace are allowed only through the existing permission flow, with sensitive user paths such as SSH, cloud, CLI credential, and netrc files classified as higher risk
- file permission checks share path expansion with the file tools (whitespace, home directory, and environment variables); workspace and sensitive-path checks also resolve symbolic links before classifying access
- model observations for file reads, directory listings, glob/grep matches, file diffs, command output, and text attachments use bounded readable text. They preserve resource identities, match line numbers, command status, and truncation/continuation signals. Programmatic tool results, write receipts, validation reports, settings, and task or asset handles remain structured.
- normal shell exits, including failed tests, remain available as execution results for repair and a new invocation. Long commands return a job handle instead of being killed at the foreground wait limit; the assistant can inspect or stop the job, and explicit background startup is distinct from command completion. No new user configuration is required.
- completion follows the operation: document saves require complete content checks, settings require saved-value readback, deletion requires absence, and rollback requires matching the restored snapshot. A read-only diagnostic may report problems without being forced to modify the target. Empty files can be read successfully before an authorized overwrite.
- external skills are discoverable from the backend rather than hardcoded
- Settings and operator tooling expose more of this surface than first-run onboarding

The exact tool list may change over time, but the product should preserve these principles:

- clear enable/disable state
- explicit provider configuration where required
- separation between builtin tools and externally loaded skills

## Timeline Source Management

Timeline source management uses plugin-contributed Sources (data sources).
Each Source belongs to a connection: the connection identifies an account,
folder, or independently configured instance, while `source_type` describes
the kind of data and `source_id` identifies the contribution. Sources of the
same type can therefore belong to different connections. Operational status
and sync actions use `/api/sources`; timeline consumes their ingested output.

Expected product behavior:

- the Data sources overview and navigation combine installed source packages with
  backend-registered Source contributions. Packages without a registered source
  remain visible as installed and needing setup, grouped by their declared display
  group. Their detail page exposes connection creation, configuration, authorization,
  and enablement, including the real state of existing disabled or failed connections.
- active source settings render backend-registered Source contributions with `domain="timeline"`
- the frontend should not assume a fixed source list when the backend can provide dynamic source contributions
- per-source controls govern collection, and the timeline displays retained events for the selected period
- per-source behavior such as sync mode, retention, and source-specific fields should be persisted through plugin settings

This split is intentional:

- source-specific runtime settings belong to the contribution within its owning connection

Timeline sync behavior is now backed by the unified scheduler runtime.

Expected product behavior:

- manual sync should enqueue a one-shot scheduler job for the selected source
- interval sync should register a recurring schedule when the source is enabled
- watch mode may be offered as a source capability, but a source without native watch support may fall back to interval semantics
- source status may expose scheduler-backed state such as last sync, next run, last error, and the latest sync operation's mode, requested backfill range, progress state, and terminal result; source pages should poll while a backfill is active, preserve the selected range across reloads, notify on completion or failure, and then return to the source's ordinary health status
- source actions must represent the next valid operation, not only static source capabilities: unavailable sources lead to their issue details, unconfigured sources lead to configuration, configured but disabled sources lead to enablement, and only operational pull-capable sources expose sync or historical backfill; active or retrying jobs must block duplicate sync requests, and the backend must reject sync requests for unconfigured or disabled sources

## Timeline Review Surface

The main timeline page is a semantic-zoom review surface for the user's own activity and state patterns.

Expected product behavior:

- the day page prioritizes a compact date/overview, chronological activity rows,
  and readable evidence; source icons use installed plugin artwork when available
- the primary timeline experience should support `month`, `week`, `day`, and `hour` scales without compatibility views for the older feed-style layout
- `month` shows up to three recurring themes, four to six intersecting week
  summaries, and up to three moments worth revisiting. `week` shows ongoing
  themes and seven daily summaries. `day` shows chronological activities
- day/week/month share a compact date picker, typography, source artwork, and
  reading width. The calendar opens from the date heading; it does not occupy a
  permanent sidebar. Scale changes keep the selected historical period in view
- month → week → day navigation keeps return breadcrumbs and restores the
  previous scroll position and focus. Evidence loads only after selecting a day
  activity
- week/month first reads contain aggregates and bounded short previews, never
  a complete event list or raw captured metadata. Existing L3 summaries provide
  the overview and themes; missing summaries leave a usable calendar outline
  with available previews and an explicit pending-overview label. Opening the
  page does not synchronously invoke a model
- `hour` should reveal raw evidence and fine-grained events
- selecting a day activity opens a wide detail column or a full-width reading
  view in narrower windows, backed by the shared context bundle. Back/Escape
  restore the list position and focus. Source links and captured requests are
  available within details, with a load-more action for long groups
- internal IDs, source keys, and injected runtime envelopes are not activity
  titles or user requests; missing source content is reported without fabrication
- experience organization is an optional detail action. A day does not need an
  experience status banner to be a useful record
- the product may add more source types over time, but the timeline surface should stay source-agnostic at the page-structure level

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

## Cross-Cutting Product Rules

These rules apply across onboarding and settings:

- first-run onboarding should optimize for speed and low cognitive load
- settings and operator surfaces should optimize for clarity and control
- configuration should be language-aware
- configuration changes should be persisted
- validation should happen before save
- advanced features should not be forced on new users too early

## Relationship To Runtime Docs

This document is product-facing.

For internal runtime implementation details, read:

- [Task-Agent Runtime Architecture](./task-agent-runtime-architecture.md)

For unified plugin loading and plugin-backed sources, read:

- [Unified Plugin Architecture](./plugin-extension-architecture.md)
- [Plugin Development Guide](./plugin-development-guide.md)

For a high-level repository and architecture introduction, read:

- [Project Overview](./project-overview.md)

### Center connections

First launch offers this computer or a paired independently managed center.
Connections to another computer require HTTPS. A center on the same computer
also accepts `http://127.0.0.1:<port>`; `http://localhost:<port>` is normalized
to that literal address before pairing. The HTTP exception does not resolve
arbitrary hostnames and native loopback requests bypass proxies. Pairing still
requires a one-time code generated on the center, and redirects remain rejected.
This is a paired external profile even on loopback: the desktop does not launch,
restart or stop that center. Startup validation, saved profiles, session renewal
and file downloads use the same address policy. The shared connection form
explains both same-computer HTTP and other-computer HTTPS addresses.
Pairing grants full single-owner management access; the form states this scope.
The desktop stores the reusable device credential in the OS credential store
(Keychain on macOS or Credential Manager on Windows). Its private
`connections/credentials.json` file holds the reference for each profile. The
desktop migrates existing plaintext entries on read and retries on a later read
if migration fails. Unix directories and files use `0700` and `0600`, and
Windows uses a current-user ACL. Long-lived credentials stay in native code,
and short-lived sessions stay in memory. Forgetting a connection removes its
local credential. A profile whose credential is missing requires a new pairing.
Connection switches and local background-queue persistence do not wait for remote
authentication or readiness requests. In-flight network results are accepted only
for the connection generation that started them.

Saved connections are managed under Settings → Application → Center Connections.
The page separates connections saved on this device from devices authorized to
access the current Magi. **Add remote connection** opens a focused dialog;
the address and pairing form are not shown until requested. Repair and Forget
live in each remote profile's action menu; only inactive profiles can be forgotten.
Dismissed setup dialogs clear the entered pairing code, and pairing failures keep
the form editable. Connection and access actions take effect immediately, so the
page shows the settings save footer only when other settings have pending changes.
A failed startup still allows selecting
another connection before the main settings surface is available. Selecting a
different saved profile or pairing a new center requires explicit confirmation
before Magi reloads its interface and rebuilds its runtime clients. The warning
states that unsaved settings and unsent content can be lost, while tasks on a
remote center continue running. This runtime reload is sufficient; switching
profiles does not require quitting and relaunching the native desktop process.
Remote plugins execute on the center computer; connecting a desktop does not
enroll it as a collector.
Plugin resource pickers and permission status read from that center and refresh
without changing the current selections. Remote permission blocks direct users
to System Settings on the center computer; they never open the client's system
settings as a substitute for center authorization. Web authorization links from
explicit plugin actions can still open in the client's browser.

### Device preferences and center settings

For an independently deployed center, deployment parameters such as the listener
port, data root, worker launch paths and supervision policy belong to the
operator's `server.json`. They are configured by the service CLI and edited on
the center host, outside the desktop settings editor. The packaged service's
README documents initialization, login startup and reconfiguration.

Once paired, a desktop configures models, provider credentials, personalities,
memory and plugins on the active center. An unconfigured center remains available
for pairing and management; the connected desktop completes its onboarding.
These edits persist under the center's data root and activate through its runtime
configuration API. They do not configure a separate Python process on the client.

Desktop close-to-tray, notification delivery/previews, autostart, minimized startup,
and quit confirmation belong to the client device. They persist in the device
preference store and are excluded from the center configuration API. Switching
centers or clearing center memory preserves these preferences. Changing only a
device preference does not update the center or restart its model runtime.
The settings editor composes center settings and device preferences for display;
its persistence boundary writes each to its owning store.

Desktop configuration reads and writes use the canonical `/api/config/` URL,
including its trailing slash. Authenticated desktop requests reject redirects;
callers must address the registered endpoint directly instead of relying on
FastAPI's slash redirect to another URL.

### Center filesystem selection

Workspace roots, plugin source paths, local model directories, archive directories,
backup destinations, and export destinations refer to the active center filesystem.
The shared path picker lists paths through authenticated `/api/files` routes in
both local and remote modes; it does not send a client-native path to the center.
It supports bounded listing, filtering, hidden entries, and explicit directory
creation. A connection reset cancels the selection. File input and download flows
must transfer contents when the source or destination is on the client device.
Center filesystem access has the paired owner's permissions, subject to the
center operating system's file and privacy permissions.

History imports and backup inspection upload selected device files first. Their
API requests contain center resource IDs, never native client paths. Uploads use
1 MiB chunks, acknowledge identical repeats, reject offset/content conflicts,
and reserve a bounded private staging area (8 GiB / 1,000 resources, 24-hour TTL).
History files are limited to 256 MiB each and backups to 2 GiB; domain-specific
parser limits still apply. Original relative names and modification times survive
staging. Full user-content clear removes staged uploads. Import progress remains
owned by the center after preview/confirmation; closing a client does not stop it.

Completed memory backups and exports offer **Save to this device**. The desktop
opens its native save dialog, reads authenticated 1 MiB chunks by operation ID,
and validates file version, offsets and checksums. It stages output beside the
chosen destination and replaces that destination only after complete receipt and
sync. Interrupted downloads leave the previous destination intact. At most two
downloads run concurrently, each limited to 2 GiB and one hour. Switching centers
invalidates a pending transfer; download access never uses a credential in a URL.

### Connected center access

The Settings connection section separates saved connection profiles from the
current center's device authorizations. The access panel lists paired devices,
requires explicit confirmation before revocation, and can generate a one-use
30-minute pairing code. Generating a code opens a focused dialog immediately,
with loading, failure/retry and expiry states. A wider dialog presents the code
in a compact, single-line field alongside its expiration time and a copy action;
the field scrolls horizontally on narrow displays. No page scroll or reveal
action is required. Connection guidance separates the current connection's
usable origin from private LAN/VPN addresses and the center's actual bound port.
The authenticated owner pairing response includes this network snapshot, read
from the center rather than the viewing device. Private addresses are reference
information: the service listens on loopback, so substituting a LAN IP does not
enable remote access. For a remote connection, the existing HTTPS origin and its
external port remain the copyable endpoint. For a local connection, the remote
HTTPS address is explicitly unknown; the client does not invent an endpoint,
probe public-IP services, or infer proxy configuration from request headers.
Codes stay in component
memory only while the dialog is open, are cleared on dismissal or expiry, and are
copied only on user action; they are never stored in browser persistence. Revoking the
current device disconnects its profile without stopping the center. The remote
quit prompt explicitly states that center tasks continue after closing the client.

Pairing asks separately for the saved center connection name and the current
device name. Only the device name identifies the authorization on the center.
Address guidance uses the deployment's actual port, without implying a fixed
development port. Pairing accepts the 64-character token value, not the CLI's
full JSON output. Invalid pairing codes, revoked device credentials and expired
sessions have distinct localized recovery instructions. Restarting the service
invalidates outstanding pairing codes even before their 30-minute deadline.

Mounted chat, persona headers, settings, and device access panels reconcile center snapshots after
change hints, focus/reconnect, and a 30-second fallback check while visible.
Reads are coalesced and paused during maintenance. Pristine values update in
place; dirty configuration, control, and tool drafts retain their original
baseline. Background refresh does not reset theme previews or remount editors.

General configuration writes must echo the revision from their read snapshot.
The center checks it again under the persistence lock after asynchronous
maintenance admission. A stale revision returns 409; an absent revision returns
428. The desktop preserves the rejected draft and offers an explicit action to
discard that configuration draft and load the latest center snapshot. Successful
saves advance the baseline even if the user has continued typing during the save.

Global and per-session execution safety settings use the same conditional-write
rule. A session revision includes its global policy and local override; changing
either invalidates an older session editor. The check and mutation share the
settings manager lock. Rejected global edits remain available until explicitly
discarded; the session safety popover reads the current policy on conflict and
stays open without replaying the rejected action. These safety policies retain
their existing runtime lifetime and are not persisted across service restarts.

Scheduled-task editors, toggles, and deletes send their displayed definition
revision. Conflicts preserve the editor and require an explicit reload before
saving. Creation retries reuse one identifier for the open create form. The
center keeps durable content-free receipts even after a one-off task executes
or a task is deleted. Schedule writes and queued cancellations go through the
Python scheduler; the Rust gateway retains direct reads. Pausing keeps the
definition, resuming registers it again, and a changed trigger recalculates its
next firing time. If the scheduler is unavailable, writes return an unavailable
error instead of saving a definition that the live scheduler has not accepted.

Chat reconciliation rereads session summaries and the active history without
replaying bootstrap or creating conversations. A late history response cannot
replace a newer history version; local pending turns remain in place. Only the
initial empty-center load may create the first session, using a shared durable
idempotency key derived from the center content epoch. Explicit New Chat remains
a separate user action. Transient reads retain the last confirmed session and
persona display snapshots.

Task lists, open background-task details, schedule configuration/activity, and
timeline views reconcile their current filters and pages in place. Background
reads retain confirmed data on failure and never submit actions or replace an
open schedule editor. Request ownership rejects responses from an earlier page
or selection, including navigating away and back to the same scope.
Background-task snapshots also carry a client cache version captured before the
read. A realtime update or dismissal invalidates that read and schedules a bounded
refresh; older task timestamps cannot undo newer status. Dismissed task IDs remain
retired until the connection cache resets, so late events cannot resurrect them.

Memory overview, pending review lists, portraits, experience lists/details,
summaries, and loaded memory-layer resources reconcile visible read snapshots.
Layer reads retain their last submitted filters and page; summary and pending
feeds retain the loaded depth. A failed background read keeps the confirmed
snapshot. Corrections and open editors stay mounted. Explicit recall queries,
content generation, and draft saves are not replayed by read reconciliation.

Installed packages, available source catalogs, plugin connections, and source
views reconcile center changes without resetting open editors. Background read
failures keep the mounted settings view. Source detail feeds retain their loaded
depth. Source-setting drafts capture the connection revision at the first edit;
saving cannot adopt a newer revision fetched afterward. Conflicts retain the
draft and provide an explicit reload action. Successful own saves advance the
baseline for any newer edits still pending on the same device.

Idle history-import lists also discover new work from other devices. Accepted
delete receipts invalidate older list reads, and background read failures retain
the last confirmed jobs. LLM usage statistics refresh the selected time window
without resetting provider/model filters. These reads never resume an import,
change its selection, or submit a mutation.

Tool configuration writes echo the original per-tool revision and return the
confirmed snapshot directly from the write boundary. Revisions include secret
configuration without exposing it, and unrelated tools have independent
revisions. A rejected draft remains until the user explicitly reloads that tool;
other tool drafts are preserved. Confirmed receipts advance the baseline for
newer local edits, and reads started before a receipt cannot roll it back. Tools
without a center configuration namespace reject configuration writes; plugin
connection configuration remains owned by the plugin connection APIs.
The response's required `configurable` flag controls whether the tool card offers
an enable switch and editable fields. Tools without independent settings show
their status and description without controls that cannot persist.


### Service readiness during configuration

Selecting this computer starts the local Rust service and its Python worker.
Configuration and connection management become available before optional runtime
activation finishes. An incomplete model selection does not reopen or replace
storage on every save: the service retains its live infrastructure and resumes
only capabilities whose requirements are now satisfied. Source collection can
run without a core model; model-dependent extraction and Agent tasks wait for
configuration. A remote desktop starts neither a local center nor a local
Python worker. Readiness errors must distinguish an unavailable management
service from an available service awaiting model configuration.

## Background sync diagnostics

Settings → Application → Diagnostics and Logs includes background sync status for the current Magi:
this device's pending/failed outbox records and the server's pending/failed
processing records. A temporarily unavailable server does not hide local queue
status. Users can retry failed records after correcting the connection or
receiver plugin. Queued work stays tied to its original connection; switching
connections does not move it. Fully exiting the desktop pauses sending until
the next launch. Forgetting a connection deletes its local queued data, while
clearing or restoring server data invalidates old delivery epochs.

Opening an unread notification saves the exact-ID read state locally first and
updates the display after that write succeeds, even while offline. A local
storage failure leaves the notification unread and shows a retry hint. Reopening
the notification center overlays pending read states over server snapshots.
Explicit mark-all-read, dismissals and notification actions still require a
successful direct request. Ordinary operations are not silently queued for later
execution.

### Running a device collector

Remote desktop connections do not automatically collect device data. For the
first Git Activity collector on macOS, install Git Activity 0.3.2 on the center,
create a dedicated connection, authorize its access, and enable the Git source.
The repository paths to scan belong to the collector's settings; the center does
not use those paths after collection is claimed. The connection's source enable
switch still controls admission and processing.

On the running center, find the connection ID and generate a restricted grant:

```sh
magi-server collector-connections --plugin-id git-activity
magi-server pair-collector --connection-id conn_<id> --source-type git_activity
```

Use `--config /absolute/path/server.json` for a non-default deployment, including
the development `~/.config/magi-server/dev.json`. These commands use the existing
same-account operator socket and authenticated API. The grant lasts 30 minutes,
is single-use, and is separate from the desktop administrator pairing code.

On the collecting computer, prepare a local settings JSON file:

```json
{
  "sources": {
    "git_activity": {
      "enabled": true,
      "repos": ["/absolute/path/to/repository"],
      "initial_sync_policy": "lookback_days",
      "initial_sync_lookback_days": 30
    }
  }
}
```

From the standalone service bundle, initialize and run the collector:

```sh
magi-server collect init --address https://your-magi.example --connection conn_<id> --plugin /path/to/git_activity --settings-file /path/to/source.json --trust-plugin
magi-server collect run
magi-server collect status
```

Initialization privately prompts for the collector pairing code. A same-machine
server may use its actual `http://127.0.0.1:<port>` address. The plugin path must
contain the same reviewed version as the center and any preinstalled locked
`.deps`; initialization does not download or install dependencies. The explicit
trust flag permits native code with the user's OS access. It snapshots the package
and settings into `~/.magi-collector` by default, independent of center and desktop
data. `magi-server --data-dir /absolute/dedicated/path collect ...` selects another
collector. Settings or trusted package changes require a reviewed new collector
directory and grant, preserving the old queue for inspection.

In a source checkout, replace `magi-server collect` with
`./scripts/dev-collector.sh`; it uses `~/.magi-collector-dev`, overridable with
`MAGI_COLLECTOR_DATA_DIR`. No local center or agent starts. `run --once` performs one
collection and a bounded delivery pass. Ordinary `run` continues until Ctrl+C;
restarting the same command resumes the queue and checkpoint. Network failures and
retryable server responses keep backing off (up to five minutes between attempts)
without exhausting a retry budget. Permanent rejections require explicit recovery.
It is a foreground
process; use an OS service supervisor when unattended startup is required.

`status` is read-only and can inspect a running collector. Stop it before
`retry` or `discard --confirm`; discard removes failed queued records only and
preserves sequence watermarks. Diagnostics never print record payloads or
credentials. Settings → Center Connections lists each device as administrator or
source collector with its restricted source identity. To replace a collector,
revoke its device with the UI or `magi-server revoke --client-id <id>`, then create
a new scoped grant. To move collection back to the center after revocation:

```sh
magi-server release-collector --connection-id conn_<id> --source-type git_activity
```

Photo binaries, device permission dialogs and automatic desktop collector
installation are not part of this source protocol. Their plugins continue to run
on the center until they adopt an appropriate collector/resource contract.

### System alerts across devices

Settings → Application → Desktop and Notifications separates this device's
notification preferences from the current center's multi-device policy. The
center-wide choice uses the shared settings selector, saves immediately, and
offers **One online device** (the default) or **All online devices**. The
explanation follows the selected mode. The first eligible device to
claim a message shows its system alert in the first mode; it is not an inference
about which device the user prefers or used most recently. Each device's existing
notification enable and preview settings still apply. The current chat session
remains excluded by the desktop's unread-message gate.

An authenticated, generation-bound gateway claim atomically coordinates devices
and is persisted before the native alert call. In all-device mode each device can
claim once. The claim history contains IDs only, is bounded to 10,000 entries and
expires after 24 hours. A full history declines new system alerts instead of
unbounding storage; the ordinary message and notification history remains intact.
This is best-effort system alert delivery, not an exactly-once OS guarantee: a
crash after claiming can prevent the popup, and replay after retention expires can
alert again. Failed/offline claims do not fall back to alerting every device.
Unread state and content remain available through the normal reconnect flow.
Fully quit applications require external OS push infrastructure and are not
woken by the center. Collector-only credentials cannot claim alerts or change
this policy.

Mounted desktop views subscribe to resource-specific change hints. A mutation on
another device refreshes only the matching domain; upload chunks and queued
transport admissions do not refresh unrelated settings or conversation views.
Focus, reconnect, and the 30-second fallback reconcile all mounted snapshots.

Saved remote connections expose Repair connection. Changing an address validates
that it is the same server and retains the existing profile, authorization, and
background queue. Supplying a new pairing code replaces device authorization;
retained records cannot be replayed as the new device identity, so the operator
must explicitly consent to discarding any unsent records. Repair and Forget show
the pending count across all retained epochs, and native commands recheck that
consent before deleting queued data. A network or identity-validation failure
leaves the saved connection unchanged. Forget never silently discards a backlog.

Large-file imports and backup restores retry bounded transient failures using the
same idempotent upload identity and chunk digest. Selecting the same unchanged
file again resumes its stored offset, including after a desktop restart. File
identity is scoped to the destination center/profile/data epoch and a bounded
full-file chunk manifest; file contents are not copied into browser storage.

## Text-to-speech service

`speech.tts` selects `local` (the service machine) or `remote`, independently of
ASR and chat model selection. New configurations default to `voxcpm2-8bit`, no
reference recording or description, and seed 42. Existing explicit selections
are preserved. Automatic reading remains off. Model selection groups **VoxCPM2**
and **MOSS TTS Nano (trial)** under Recommended; Qwen3 CustomVoice, MOSS TTS Local
Transformer 1.5, MeloTTS and Kokoro are under More models. Recommendation reflects
the user's listening preference and local measurements, not packaged acceptance
on every platform. The four MLX adapters require an Apple Silicon service host.
Other hosts can use the ONNX models or an explicitly configured speech service;
there is no silent fallback or automatic model download.

Provider `services.tts` owns enablement, protocol (`openai`, `minimax`, `dashscope`,
`openai_compatible`), endpoint, credentials and timeout (1–180 seconds).
Model/voice/expression settings belong to `speech.tts`. The model page links to
Service Connections for online or self-hosted speech. Self-hosted connections use
an explicit OpenAI-compatible `/audio/speech` complete-WAV contract, manual model
and voice IDs, and an optional key. The endpoint is reached from the **service
host**, including its loopback address. Private/loopback HTTP is permitted only
for this explicit protocol; public endpoints require HTTPS. These connections
bypass the general proxy and do not inherit OpenAI's official model catalog or
cloning capabilities. Native GPT-SoVITS/IndexTTS servers need an adapter exposing
that protocol; entering their unrelated API URL is insufficient.

### Local models and voice settings

The catalog describes a small set of concrete capabilities. The page only shows
controls supported by that model; it does not offer arbitrary JSON, pretend all
models have the same voice IDs, or apply a universal speed/temperature slider.
A named voice preset is a model-scoped recipe of voice, speed (when supported),
description, reference recording and seed. It is saved with the page's Save
operation, not a new resource framework or a transferable speaker identity.
Switching models resets incompatible current options and retains saved recipes.
Preview uses the current draft without saving it.

| Model / pinned conversion | Retained download | Voice controls |
| --- | ---: | --- |
| [VoxCPM2 8-bit](https://huggingface.co/mlx-community/VoxCPM2-8bit) | 3,225,463,846 bytes | Optional voice description and reference audio; seed; no numeric speed |
| [MOSS TTS Nano](https://huggingface.co/mlx-community/MOSS-TTS-Nano-100M) | 329,460,534 bytes including Nano codec | Reference audio required; seed; trial label because numeric pronunciation needs listening review |
| [Qwen3-TTS CustomVoice 8-bit](https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit) | 3,080,140,019 bytes including speech tokenizer | Nine built-in voices, expression instructions and seed; this CustomVoice adapter does not accept reference audio |
| [MOSS TTS Local Transformer 1.5 4-bit](https://huggingface.co/mlx-community/MOSS-TTS-Local-Transformer-v1.5-4bit) | 6,868,926,461 bytes including v2 bf16 codec | Optional reference audio and seed; no generic expression/speed controls |
| MeloTTS Chinese/English | 177,481,452 bytes | One voice, speed 0.5–2 |
| Kokoro multilingual | 401,238,752 bytes | Built-in Chinese/English voices, speed 0.5–2 |

All four new converted model cards and both companion codec cards declare
Apache-2.0 (checked 2026-10-29). The [Nano codec](https://huggingface.co/mlx-community/MOSS-Audio-Tokenizer-Nano)
and [v2 bf16 codec](https://huggingface.co/mlx-community/MOSS-Audio-Tokenizer-v2-bf16)
have separately pinned revisions, sizes and hashes. The manifests in
`backend/src/magi/speech/tts/*-manifest.json` are the retained-resource inventory:
model/tokenizer/codec files plus available README/license notices. Demo recordings,
remote Python code and redundant weight formats are excluded. Model-card licensing
is evidence of declared terms, not a complete training-data or binary redistribution
audit. New bundled runtime redistribution still requires release review.

“Use an existing model directory” validates the complete pinned package on the
service machine and reads it in place. It never copies, adopts or deletes those
files. A separate codec directory is optional for the two MOSS models; otherwise
it is expected under `codec/`. This is deliberately restricted to the listed
converted versions: arbitrary architectures, custom checkpoints and fine-tunes
must use a supported self-hosted server. Directory inspection and inference both
check content hashes; a filename or model name alone is insufficient.

Reference audio is uploaded through authenticated `POST /references`: PCM16 WAV,
3–20 seconds, at most 2 MiB, with at most 32 recordings. It stays in the service's
private `data/speech/voices` directory under a content hash; no server filepath or
public audio URL is accepted. Recordings and named recipes are configuration
assets, retained with settings when chat/memory data is cleared. Delete recordings
from their management entry after removing saved/current preset references and
ending active synthesis. Deleting a recipe does not silently delete a shared
recording. Reference audio is used only by the selected local model; this change
does not enroll or upload cloned voices to remote providers.

The UI follows the practical separation seen in [AllTalk's engine-specific
settings](https://github.com/erew123/alltalk_tts/wiki/AllTalk-V2-QuickStart-Guide)
and [TTS-WebUI's per-engine extensions](https://github.com/rsxdalv/TTS-WebUI), while
keeping only capabilities Magi actually supports. VoxCPM2's [official voice design
and cloning guide](https://openbmb.cn/docs/guides/voxcpm/voxcpm-2) distinguishes voice
description from reference conditioning. A fixed seed is reproducible sampling,
not a guarantee of identical speaker identity across different text.

For source installations, run the standard dependency installer, then restart
the service. It installs `backend[dev]` with the SDK into the repository's
root `.venv`; this is the same interpreter used by development launchers.
For a manually managed service, install `backend` with the SDK using
that service's own Python interpreter. ASR and Melo inference use the required
`sherpa-onnx==1.13.8` dependency. Kokoro uses the existing ONNX Runtime,
`kaldifst==1.8.1` and `espeakng-loader==0.2.4`; Markdown cleaning uses
`markdown-it-py==4.0.0`.
Apple Silicon additionally installs `mlx-audio==0.6.2`, its `mlx==0.32.4`
runtime, `transformers==5.21.0` and `soundfile==0.14.0`. Imports are lazy during
normal service startup, but packaging checks all four adapter APIs and includes
native MLX/SoundFile resources. Weights remain separate explicit downloads.
Embedding and reranking share the Python ONNX Runtime and tokenizer libraries;
ASR and Melo share sherpa-onnx and its companion native runtime. Both inference
stacks ship with every service bundle and are updated with the application.
They are not dynamically installed when a user enables a feature.
The sidecar builder checks native API imports before building and runs the
packaged worker's `--check-inference-runtime` after freezing, before staging it.
The latter also performs an English phoneme conversion, so importing a loader
without its shared library or language data is not accepted as a working runtime.
Missing or unloadable engines fail the build. These checks do not load models or
prove inference/playback quality; model weights remain an explicit user download.
Windows x64 wheels exist; a wheel listing is not packaged validation.

The Kokoro manifest pins `csukuangfj/kokoro-multi-lang-v1_0` revision
`f7b96bb6bef5c5da4d3aa4f4e0498fbbf62dc78b` and SHA-256/length for all 376 retained
files (401,238,752 bytes). Downloads are staged and verified before activation;
first model load verifies every file again. The Melo manifest pins
`csukuangfj/vits-melo-tts-zh_en` revision `a0d5c6a264c0ef92d70d8661d8cc502d79627cd6`:
8 files, 177,481,452 bytes (FP32 ONNX, tokens, lexicon, date/phone/number FSTs,
README and MIT LICENSE). These bytes were checked against upstream Git blobs/LFS
hashes on 2026-10-07. Unused CppJieba dictionaries, heteronym rules and the int8
alternative are excluded. The actual production downloader and inference were
tested using only this retained set. No executable model download or
remote model code is used. Model resources stay on the service host.

License evidence checked on 2026-10-02:

| Component | Source and declared license | Distribution boundary |
| --- | --- | --- |
| Kokoro ONNX, voices, tokens, lexicons and FST package | [Pinned maintainer package](https://huggingface.co/csukuangfj/kokoro-multi-lang-v1_0/tree/f7b96bb6bef5c5da4d3aa4f4e0498fbbf62dc78b), root LICENSE Apache-2.0 | No per-file source revision for generated lexicons/FSTs. Do not claim a fully audited redistributable bundle. |
| Melo ONNX, tokens, lexicon and FST package | [Pinned sherpa maintainer conversion](https://huggingface.co/csukuangfj/vits-melo-tts-zh_en/tree/a0d5c6a264c0ef92d70d8661d8cc502d79627cd6), root LICENSE MIT, copyright MyShell.ai | License and model provenance checked on 2026-10-07. Preserve the notice; model-card licensing does not establish every training-data right. |
| eSpeak NG data | [Upstream COPYING](https://github.com/espeak-ng/espeak-ng/blob/master/COPYING), GPL-3.0 | The package Apache license does not override companion resources. Preserve source/license obligations before redistribution. |
| CppJieba dictionary | [Upstream license](https://github.com/yanyiwu/cppjieba/blob/master/LICENSE), MIT | Retained from upstream; current sherpa no longer needs the old `dict_dir` argument. |
| sherpa-onnx / sherpa-onnx-core 1.13.8 | [Official runtime](https://github.com/k2-fsa/sherpa-onnx), Apache-2.0 project with third-party dependencies | Bundled runtime; transitive binary/data licensing requires review for a release bundle. |
| kaldifst 1.8.1 | [Official runtime](https://github.com/k2-fsa/kaldifst), Apache-2.0; wheel includes LICENSE | Added for Kokoro's existing pinned date/phone/number FSTs. Native macOS, Linux and Windows wheels are available; only macOS was executed for this change. |
| espeakng-loader 0.2.4 | [Loader license](https://github.com/thewh1teagle/espeakng-loader/blob/main/LICENSE), MIT; bundled eSpeak NG 1.52.0 binary/data are GPL-3.0-or-later | Checked 2026-10-12. The wheel's metadata omits a license field and does not include license text. Its upstream MIT license does not replace the eSpeak source/license obligations; this remains a release redistribution check. |

Historical Kokoro verification on Apple Silicon produced valid 24 kHz WAVs for
Chinese, English and mixed input: initial load
plus Chinese took 2.82 s, English 1.06 s and mixed text 2.98 s in one run. These
are examples, not p95 measurements or a listening assessment. No remote provider
was called without a configured credential. Those Kokoro timings are historical,
not acceptance results for every subsequent build.

Existing ONNX and remote adapters (verification dates retained below):

| Model / service | User controls | Validation and limits |
| --- | --- | --- |
| MeloTTS Chinese/English | One female voice, speed 0.5–2 | Actual download, 44.1 kHz WAV, model switching and muted Chromium playback passed on Apple Silicon. English is limited to the bundled lexicon; see [sherpa usage](https://k2-fsa.github.io/sherpa/onnx/tts/pretrained_models/vits.html). |
| Kokoro | Preset Chinese/English voices, speed 0.5–2 | Existing resources and 24 kHz inference rechecked. Remains available under More models. |
| MiniMax speech-2.8-hd / turbo | Presets or provider voice ID, speed 0.5–2, seven explicit emotions | Native `/v1/t2a_v2`, non-streaming hex WAV, bounded response. [Official API](https://platform.minimax.io/docs/api-reference/speech-t2a-http). Contract/error tests passed; no MiniMax credential available for a live call. |
| DashScope qwen3-tts-flash / instruct-flash | Preset or model-compatible voice ID; instructions only for instruct-flash | Native multimodal-generation API, complete OSS WAV. No numeric speed control. [Official API](https://help.aliyun.com/zh/model-studio/qwen-tts-api). Flash + Cherry passed a real call using an existing configured key; instruct-flash remains contract-tested. New Qwen-Audio/CosyVoice endpoints are not implicitly supported. |
| OpenAI / compatible | Official endpoint: documented models/voices, speed 0.25–4, instructions only for gpt-4o-mini-tts. Other endpoints: manual model/voice IDs, basic WAV protocol, speed 0.5–2 | [Official speech API](https://developers.openai.com/api/reference/resources/audio/subresources/speech/methods/create). A compatible endpoint does not inherit OpenAI's advertised voice catalog or cloning capabilities. |

Preset voices require no reference audio. A provider voice ID is scoped to its
connection and model; switching models resets incompatible voice/expression
values. Remote voice enrollment/upload is not implemented; local reference recordings are described above. IndexTTS
remains an advanced self-hosted candidate, absent from available choices until
its serving contract, resource/license chain and target hardware are accepted.
Do not ship its separate PyTorch stack as an untested default download.

Authenticated API prefix: `/api/speech/tts`. Settings GET/PUT uses a revision;
model GET/DELETE and download POST/cancel POST accept `model_id` and manage the
corresponding pinned package. Settings returns model choices with status, voices,
resource size, supported controls and private reference metadata; it never returns provider credentials.
POST `models/inspect` verifies an external directory. POST `references` uploads a
recording; DELETE `references/{reference_id}` rejects references still in use.
These routes are in the Python public-router allowlist and remain authenticated.
POST `syntheses` takes a UUID `request_id` and a source: either `{kind: "text",
text: "..."}` or `{kind: "message", session_id, message_id, revision}`. Message
revision is SHA-256 of exact displayed UTF-8 content. Only final assistant
messages and final rhythm segments are readable. Text previews may include
`preview_settings`; the server validates and freezes that draft without saving.
Message reads cannot override saved settings. Request identity includes the draft,
so reusing an ID with different preview settings returns conflict.

Creation freezes configuration and returns a receipt without generating or
playing audio. POST `syntheses/{job_id}/segments/{seq}` admits the next segment;
GET the job until `ready_segments > seq`, then GET that segment's complete WAV.
This pull protocol gives callers explicit prefetch/pause control. GET
`syntheses/by-request/{request_id}` reconciles uncertain requests. POST either
`syntheses/{job_id}/cancel` or `syntheses/by-request/{request_id}/cancel` cancels
work; the latter seals even a request that has not yet arrived. Generated clips
can be passed directly to `AudioDeliveryRouter` without invoking TTS again.
There is no desktop Channel, Home Assistant integration or public audio URL.

Text is limited to 4096 Unicode code points and segments to 200. Segment budgets
scale with speed: `min(200, 140 × speed)` for other adapters and
`min(200, 80 × speed)` for Melo and the four MLX adapters, with a 25-character minimum.
These conservative text budgets do not replace validation of the actual WAV. Code fences,
tables, HTML and naked URLs are omitted. Empty readable content fails explicitly.
Melo synthesizes each bounded segment in one inference call. Its sherpa frontend
treats commas as sentence boundaries, so `max_num_sentences=1` would independently
generate and concatenate clauses inside the same WAV, losing continuous prosody.
Melo therefore uses `max_num_sentences=0` inside the existing external text budget;
it does not synthesize an unbounded message. Each complete Melo clip gets one
uniform peak adjustment (target 0.95, amplification capped at 8x) and 12 ms fades
only at its outer edges. No per-clause leveling or inserted silence is applied.
Stopping playback remains immediate; service cancellation discards the current
segment after its in-flight native inference returns, without publishing it or
starting another segment. Remote output processing is unchanged.

MLX adapters also keep a bounded segment in one generation context and return
only complete WAVs. The MOSS Nano adapter disables its second clause splitter
within that external text budget. Multi-channel output is averaged to mono, never
flattened; only over-range clips are attenuated with a single gain. Token-limit,
non-finite, oversized or inconsistent-format output fails explicitly. There is
one cached local model and bounded MLX cache allocation. Native generation cannot
be interrupted mid-kernel: cancellation discards its result after the bounded
call returns and retains the inference lock until then. This is distinct from
immediate desktop playback stop and prevents overlapping models after cancel.

Real service-path validation on 2026-10-29 used an M3 Max with 64 GB memory and
Python 3.13.5, network-disabled model loading and the pinned external directories.
All four MLX adapters generated Chinese, English and mixed text (12 complete WAVs).
Cold Chinese generation took 6.17 s (VoxCPM2), 2.73 s (Nano), 6.26 s (Qwen) and
7.96 s (MOSS Local); warm short-text real-time factors were 0.66–0.68, 0.14,
0.26 and 0.32–0.34 respectively. These are individual short probes, not latency
percentiles or human pronunciation acceptance. The UI's earlier benchmark peak
memory hints include the model working set; the new probe's process RSS does not
measure all Metal allocations and must not replace them. Fresh PyInstaller bundles,
Windows/Linux hosts and LAN/TLS/provider authentication were not validated by
these source-runtime probes. A real MLX Audio 0.6.2 loopback server did accept
Magi's self-hosted request and returned a valid 48 kHz mono WAV (291,900 bytes).
That server was installed only for validation, with `webrtcvad-wheels==2.0.14`
because its optional `webrtcvad` source build failed on Python 3.13; it is not a
new Magi production dependency. No commercial provider credential was used.
VoxCPM2 also passed three additional reference-plus-description probes. Real
muted Chrome playback passed three sequential segments, bounded prefetch,
pause/resume and stop; local stop was observed in 36 ms and server cancellation
in 1.30 s in that run. Browser control evidence is not a listening assessment.

Kokoro also keeps commas and mixed-language runs in the same inference context.
Its sherpa-onnx 1.13.8 frontend independently generates Chinese runs and explicitly
ignores `max_num_sentences`, so changing that parameter cannot provide continuity.
The Kokoro-specific Python adapter therefore runs the **same verified ONNX model
and voice weights** directly with two CPU threads. It reuses the pinned Chinese
lexicon and FST normalizers, supplies Chinese lexical word boundaries with the
existing Jieba dependency, and converts English through eSpeak NG. Punctuation
is retained, spaces separate words and follow punctuation, and style selection
uses row `phoneme_count - 1`, matching the official Kokoro pipeline. The canonical
Chinese regression fixture was independently compared against Misaki 0.9.4;
Misaki is not a runtime dependency (its published package excludes Python 3.13).
This replaces Kokoro's adapter, without changing the shared sherpa dependency,
ASR, Melo, provider protocols or playback ownership.

External text budgets still apply. A second bound limits each Kokoro invocation
to 508 phonemes plus two padding tokens; overflow splits at punctuation, then
word boundaries, without dropping remaining tokens. Only outer quiet padding
is trimmed, retaining 80 ms on each side with 5 ms edge fades. Inner pauses and
speech amplitudes remain untouched; sherpa's blanket 0.2 silence compression is
not applied. Clips are never amplified or normalized per clause. A whole clip
is attenuated only if its peak exceeds PCM's range. Cancellation checks before
and after each native invocation discard the entire cancelled result; an
in-flight invocation cannot be interrupted. The complete-WAV, bounded-prefetch
and stale-session isolation contracts remain unchanged.
WAVs obey the SDK's 2 MiB/60-second limit. Audio expires after 10 minutes; access
then returns 410 without regeneration. Expired assets are removed on the next
service access/start, receipts remain a further 24 hours for deduplication, and
full content clear removes both immediately. Bounds: 128 receipts, four admitted
inference calls and 64 MiB WAVs. Restarted incomplete jobs report `unknown`;
callers must never automatically retry paid work.

Remote synthesis and model download use the configured Magi network proxy;
ambient proxy environment variables are not an additional configuration source.
Remote responses must end before a WAV is published. Streaming RIFF length
sentinels are finalized from the fully received bounded body, then the same SDK
validator checks the complete file. A real DashScope call exposed the paired
RIFF/data placeholders `0x7fffffbf` / `0x7fffff9b`: only that adapter finalizes this
known pair after the complete download, retaining the same byte/duration/alignment
checks. OSS reads accept only the explicit DashScope result hosts, upgrade HTTP
to HTTPS, never redirect and never forward the API key. Network ambiguity is
surfaced without retry.

### Desktop operation

1. In Settings → Model Settings → Model Selection → Speech Synthesis, select a model, download it if needed,
   adjust the available voice controls, and save. Missing inference dependencies indicate an
   incomplete installation; installing the model does not install Python packages.
2. For remote speech, enable TTS under Service Connections, choose the protocol
   and configure the key/endpoint/timeout. MiniMax and DashScope use their native
   default endpoints when the override is empty; they do not reuse a chat-only
   endpoint. Select a model from that saved connection in Speech Synthesis.
3. Preview uses the current draft and the same synthesis/player path as message
   reading, without saving. Save alone changes the persistent selection. The text
   starts in the UI language; a user-edited preview text survives model changes.
   Single-voice models display a description; unsupported controls are absent.
   Expression controls are collapsed. Active playback and unsettled failures stay
   beside Preview; benign completion/stopping leaves no permanent status label.
   Remote preview names its destination and possible cost. There is no silent
   local-to-remote fallback.
4. The speaker action on a completed assistant message reads that exact visible
   revision. The chat toolbar controls pause, resume and stop while speech is
   generating, playing or paused; it disappears after completion or a confirmed
   stop. Failures and pending or unconfirmed server cancellation remain visible.
   Automatic reading lives in **Voice & Devices → Speech playback**,
   defaults off, and applies only to new completed replies to this client's
   locally submitted turns in the active chat. This device preference saves and
   takes effect immediately, independently of the service's model-selection save.
   Changing it stops current chat speech and never backfills earlier replies.

Recording preempts reading, and recording completion does not resume it.
Automatic speech skips recording/manual playback and replaces previous automatic
speech. History recovery, duplicate notifications, reconnects and another
client's turns do not trigger reading. Changing conversation, disconnecting,
deleting/revising the source, or clearing content stops playback and cancels the
request. A failed or uncertain cancellation is shown separately from local stop.
Automatic playback may still require activation in a packaged WebView; a blocked
attempt shows a failure and never silently schedules later playback.

There are six adapted local models, so model installation/status/voices
are part of this TTS service rather than a generic model-resource center. A cached
model may be removed even while selected if it has no pending synthesis; the
selection then becomes explicitly unconfigured until downloaded again. This
allows repair without first configuring a remote provider. Active inference or
pending receipts for that model prevent removal. Only one local engine is kept
loaded; changing models releases the previous engine rather than caching both.

### Integration boundaries

ASR and TTS can share audio I/O and provider/config infrastructure without sharing
selection or generation state. When integrating independently developed changes,
review these shared files together and regenerate contracts from production:

| Boundary | Shared files |
| --- | --- |
| Dependencies and packaging | `backend/pyproject.toml`, `backend/src/magi/utils/sidecar_build.py`, `backend/.importlinter`, `.github/workflows/release.yml`, `frontend/package.json`, `frontend/package-lock.json` |
| Configuration and API exposure | `backend/src/magi/config/models.py`, `backend/src/magi/api/routers/config_schemas.py`, `config_response_builders.py`, `routers/__init__.py`, `backend/src/magi/api/routes.py`, `contracts/api/gateway_routes.json` |
| Contract export | `scripts/export-frontend-contracts.py`, `frontend/scripts/generate-api-contracts.mjs`, `contracts/api/frontend-config*.json`, `frontend/src/api/generated/config-*`, `frontend/src/api/modules/config.ts` |
| Settings and translations | `SettingsPreferencesSection.tsx`, `LLMProviderConfigurationSection.tsx`, `llm-form-state.ts`, both `frontend/src/i18n/locales/{en,zh-CN}/app.json` |
| Chat, focus and lifecycle | `frontend/src/pages/Chat.tsx`, `useChatComposerController.ts`, `useChatSendMessage.ts`, `useChatInlineSkillSend.ts`, `TranscriptHeaderActions.tsx`, `frontend/src/lib/audio/{player,focus}.ts`, `frontend/src/realtime/provider.tsx`, `backend/src/magi/api/routers/memory/overview_routes.py` |
| Visible message reads | `backend/src/magi/core/chat_read_models.py`, `backend/src/magi/chat/read_ports.py`, `backend/src/magi/chat/storage/relational_reader.py`, `backend/src/magi/chat/storage/relational_read/history_operations.py` |

New dependency pins are `markdown-it-py==4.0.0` and required
`sherpa-onnx==1.13.8` (its runtime package is `sherpa-onnx-core==1.13.8`). Review
also updates Axios to `^1.20.0` (locked at `1.20.0`) and indirect build dependencies
`brace-expansion` to `2.1.7` / `5.0.12` and `fast-uri` to `3.1.8` to pass the
existing dependency security gates. SDK remains `>=0.2.2,<0.3.0`; plugin contract fixtures
were refreshed to the inherited SDK version. TTS-specific contracts and UI live
in separate files. The top-level `SpeechSettings` owns independent `asr` and `tts`
selections. The October 7 model/settings changes add no inference dependency;
Melo uses the existing sherpa VITS API and remote adapters use existing HTTPX.
Additional shared edits are `SettingsContent.tsx`, `form-fields.tsx`,
`config-forms/fields.tsx` (optional group labels), and onboarding's TTS connection
cloning. ASR's selection, inference and routes are unchanged.

The October 12 Kokoro continuity change additionally touches shared dependency
and packaging files: `backend/pyproject.toml`,
`backend/src/magi/utils/inference_runtime.py`,
`backend/src/magi/utils/sidecar_build.py`, and their runtime tests. It pins
`kaldifst==1.8.1` and `espeakng-loader==0.2.4`; existing ONNX Runtime and Jieba
dependencies are reused. No public API, generated contract or frontend file
changes. Existing model downloads remain valid; source installations must
install the updated backend dependencies and restart the service.

The October 29 catalog/preset change additionally updates shared configuration
and generation boundaries: `config/models.py`, `config/tts.py`, `api/routes.py`,
`bootstrap/speech_runtime.py`, both frontend contract generators and config
contracts/types, `api/modules/config.ts`, `TTSProviderFields.tsx`, and both locale
files. Dependency/packaging files above add Apple Silicon-only
`mlx-audio==0.6.2` (which pins `mlx==0.32.4`), `transformers==5.21.0` and
`soundfile==0.14.0`. No frontend dependency, Rust/native route, audio focus,
ASR inference, plugin delivery interface or existing ONNX version changed.

Validation for the 2026-10-29 change: 223 related backend speech, delivery,
route and packaging tests passed; the final reference-store repair/atomic-write
regression run passed 19 focused tests. Twelve optional real Kokoro/Melo cases
were skipped because their resource-path opt-in was not supplied for this run.
Frontend `npm run check:full` passed (280 files, 2,557 tests, static checks,
contract regeneration, bilingual key checks and production build). The actual
settings component was inspected in Chinese and English; real reference upload,
preset save/reload and a 390 px layout passed against the isolated API. The
local/remote inference and playback evidence above is separate from these tests.

### Reproducing local validation

The continuity regression suites are `backend/tests/speech/test_tts_continuity.py`
and `backend/tests/speech/test_kokoro_continuity.py`.
Set `MAGI_TTS_TEST_MODELS` to an existing TTS models directory (the parent of
`vits-melo-tts-zh_en` and `kokoro-multi-lang-v1_0`) to also run real-model cases.
They verify a single native generation at speeds 0.5, 1 and 2, canonical Chinese
phonemes, mixed input, dates/phone numbers and complete 24/44.1 kHz WAVs. Without
that explicit resource path, real-model cases are skipped; boundary, gain,
padding, input validation and cancellation tests remain self-contained.

Run `python scripts/probe-kokoro-continuity.py TTS_MODELS_DIR OUTPUT_DIR` for actual
before/after WAVs and `comparison.json`. It compares the previous sherpa clause
configuration against the production adapter using identical model assets,
voices, texts and speed. It includes four Chinese voices, English, mixed text,
a long sentence and an optional Melo sample. Metrics describe duration, native
batches, peak, RMS, clipping and inference time, not subjective naturalness.
Listening on 2026-10-12 accepted the canonical sentence after correcting both
punctuation context and word spacing; earlier prototypes introduced pauses
inside a word or between words and were rejected. Acceptance of that sentence
does not establish every voice/text combination. No default voice was changed.

Timbre is a separate acceptance criterion from continuity. The upstream
[voice card](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md) grades
all v1.0 Mandarin voices D overall based on estimated training-data quality and
quantity; this is the author's assessment, not an independent listening score.
Changing punctuation handling does not replace those voice weights. Compare
alternative preset voices and Melo on the same text before changing defaults.

Validation for the 2026-10-12 continuity change: 188 backend speech and
packaging/runtime tests passed, including real Kokoro/Melo inference, the
510-token input limit and cancellation after an actual native invocation.
Frontend `npm run check:full` passed (266 files, 2,448 tests, static/contract/i18n
checks and production build). Seven real before/after pairs covered four Chinese
voices, English, mixed text and a long sentence; all produced complete 24 kHz
WAVs without clipped samples. The canonical Chinese sentence changed from three
native calls to one, mixed text from four to one and the long sentence from five
to one. A minimal PyInstaller executable on Apple Silicon loaded the new native
dependencies and synthesized mixed Chinese/English successfully. This does not
validate the complete Magi installer, packaged WebView playback, Windows/Linux
execution, or resolve the redistribution checks above.

Validation for the 2026-10-07 model/settings change: 188 backend speech,
configuration and packaging/runtime tests passed; frontend `npm run check:full`
passed (265 files, 2,440 tests plus static/contract/i18n checks and production
build). Existing build chunk-size and FastAPI test-client deprecation warnings
remain. Real Melo download and inference, Kokoro/Melo switching, and draft
preview through the real settings component passed. The component was checked
in Chinese and English and at 360 px width without horizontal overflow.
Muted Chromium verified three ordered segments, bounded prefetch, pause and
local stop/server cancellation; this is not an audible-speaker or packaged
WebView acceptance test. A real DashScope Flash/Cherry call returned a validated
24 kHz WAV after the adapter finalized the observed length placeholders. These
checks do not verify MiniMax credentials, DashScope Instruct output, fresh
OpenAI access, voice enrollment, IndexTTS, Windows packages or human voice quality.

With the backend dependencies installed, `python scripts/probe-tts.py MODEL_DIR
OUTPUT_DIR` verifies the pinned model resources and synthesizes 20 Chinese,
10 English and 10 mixed/numeric/date samples. Each output is a complete WAV;
`results.json` records text, timing, real-time factor, process peak RSS and a
pending human-listening review. Set `--model-id` when the directory basename is
not the catalog ID. `--codec-dir`, `--reference` and `--description` supply the
model-specific options. `--quick` runs one Chinese, English and mixed sample;
MOSS Nano always needs a reference recording. Process RSS is platform-specific
and does not include every Metal allocation. File
validity and generation latency do not establish pronunciation or naturalness.

For real browser playback, run the same command with `--serve`, then from
`frontend/` run `node scripts/probe-tts.mjs [PLAYWRIGHT_PACKAGE_PATH]
[BROWSER_CHANNEL]`. This isolated loopback probe uses the production filtered
router, local engine, controller and player; it checks sequential playback,
pause admission, bounded prefetch and separate local-stop/server-cancel outcomes.
The temporary API binds only to loopback and is not the production gateway
authentication boundary. Chromium output is muted, so this probe does not verify
audibility, speaker hardware, automatic activation in WKWebView/WebView2, or
packaged application behavior. Exit the temporary server after the probe.

## Personal tasks

Tasks → Personal tasks shows next actions, the review inbox, waiting items,
someday items, projects, and completed/cancelled work. Users can create and edit
an item, record progress, continue it in chat, or delete it. Detail shows Markdown
context, source links and paginated change history. Project actions remain
individual items; completing an Agent run never automatically completes a
personal project.

The next-action view includes active actions whose defer date has arrived and
whose parent project is active. Due dates do not implicitly create reminders.
Reminder input uses the device timezone; the stored timezone and offset remain
explicit. Only active or waiting items can retain reminders. Completing,
cancelling, deferring to someday, or deleting an item invalidates its reminders.
The notification center links a delivered reminder back to the current item.

The Agent captures explicit commitments from current user communication without
requiring a special phrase. It does not turn every immediate chat request into
a new to-do. Assistant suggestions, quotations, third-party plans and generic
history imports do not directly create active commitments. Explicit source
proposals enter the inbox for acceptance. Source refresh cannot overwrite user
edits or revive a deleted candidate. Users can start a review themselves; review
suggestions do not silently reorganize their commitments.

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
## Delivery destinations

The chat composer can override default destinations for one new ordinary message.
Choose default destinations, the current conversation only, or explicit additional
destinations. The choice participates in draft identity, stays unchanged on retry,
and resets after the submitted draft is cleared or the conversation changes.
An active task retains its original destinations; its control replies, recall
feedback, and first-context onboarding do not change that route.

Settings → Channels lists known recipient/thread bindings separately from installed
channel packages. Users can select additional messaging or audio destinations for completed
replies; the originating conversation still receives its reply. Connection and
thread identity remain part of every selection. Unavailable connections remain
visible, and removed destinations must be deselected before saving. Audio-only
devices render readable reply prose through the configured speech engine.

`GET /api/channels/endpoints` discovers destinations. The authenticated
`GET/PUT /api/channels/delivery-preferences` API owns destination selection and
rejects unknown targets. General configuration writes update owned
preference keys individually and cannot overwrite destination selection with an
older settings snapshot.

Channel settings show the 50 most recent external delivery records, including
queued, sent, unconfirmed, failed and expired states. Refresh reads the persistent
ledger; it does not resend messages. Unconfirmed sends may have reached the provider
and are not automatically replayed without provider idempotency. Hidden or cleared
conversations are excluded. Changing destination preferences affects future accepted
messages, not already queued deliveries.


### Queued speech destinations

An audio destination receives one complete PCM16 WAV, capped at 60 seconds and
2 MiB. Markdown prose is cleaned by the existing speech cleaner; code blocks,
tables, URLs and attachments stay in the conversation rather than being read.
Long or unreadable output fails explicitly without partial playback or truncation.
All segments must synthesize before the output channel receives the clip.

Text and speech destinations have independent durable attempts. Synthesis failure
is a definite failure; an uncertain device call is never replayed automatically.
The receipt retains the device's actual evidence: accepted, playing, or completed.
The delivery status panel shows that evidence; acceptance does not imply audible
completion. Refresh reads the last persisted receipt and does not replay or poll
the device. Speech shares the existing engine and clear boundary; cancellation
waits for native inference to drain and discards its late output.

### Server vector storage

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

### Explicit attention watches

Tasks → Watching (`/tasks/watches`) holds explicit “keep an eye on this” requests.
Users can create one in chat or the page, choose a condition and saved-source
scope, optionally set an expiry, and edit/pause/resume/stop/delete it. Personal
task detail can open a linked watch; closing or deleting that item stops the
watch. No assistant-inferred interest silently becomes a standing instruction.

The page explains the operating limits: only material captured after creation or
resume, no autonomous website search, at most one hourly inspection while the
service runs, two model evaluations per watch per rolling day, and 24 captured
records per evaluation. High-volume sources can accumulate a backlog. Delayed
device records older than the capture cursor are not checked retrospectively.
There are at most ten active watches. The existing memory-summarizer model handles condition
checks and a second review for positive results; usage is billed through the
existing provider and usage reporting.

A match appears with its evidence and a discussion action. An application-center
notification links to it, and the watch finishes until the user resumes it.
This explicit delegation is independent of persona background-reflection and
proactive-sharing switches. Disabling persona sharing does not cancel requested
watches or reminders. Results invalidated by source deletion/correction are
withdrawn; the page distinguishes failed evaluation, withdrawn results, empty
state and unavailable reads. Offline time does not promise real-time monitoring.
When discussing explicit watches, the assistant must query their current state
before claiming progress or a last check. No notification does not prove that
the watched event has not happened: source freshness, service availability and
check budgets limit coverage.

### Native shared-data view

The iOS sidebar exposes Data beside Memory. Data shows what the selected source
currently retains and recent device-observation receipts; Memory remains the
place for derived facts and their evidence. Apple Health details link to this
same view. Health type/date filters operate over service records, not only the
currently loaded page. Accepted delivery is shown separately from processing;
no delivery status claims that a memory has been generated. Local pending sends
remain visible with explicit retry, and cached reads remain useful offline.
