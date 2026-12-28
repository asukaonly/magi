# Onboarding Flow

[Product Configuration Guide](../product-configuration-guide.md)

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
- changing the welcome-screen language is device-local. Explicit draft saves set the center fallback, communication language and LLM configuration. Only the final handoff writes the completion flag. Agent, memory, network, personality, tool, timeline and unrelated preference settings must remain unchanged
- onboarding completion is server-owned state; ordinary settings saves must preserve it and cannot move a completed installation back into onboarding
- onboarding template and save responses carry a revision scoped to LLM
  configuration, center fallback language, communication language and completion state.
  A client that omits the communication preference preserves the current setting. Draft and
  completion writes require the original revision, returning 428 when missing
  and 409 after another device changes the same settings. Installing a plugin or
  selecting a persona does not invalidate this revision. Only a confirmed save
  receipt advances the editor baseline; conflicts and save timeouts preserve the
  draft and offer explicit reload without resubmitting it. All configuration
  save receipts are captured under the persistence lock before runtime refresh.

**First-turn configuration handoff**

1. `PUT /config/onboarding-draft` is the only setup operation that saves model
   settings. Its receipt confirms persistence. The lifecycle owner applies the
   configuration, including model pool activation, without scheduling a second
   asynchronous configuration reload. A slow startup can outlive the draft receipt.
2. Before starting the first real chat, persist any pending changes (including a
   last-minute language switch). `POST /config/onboarding-prepare` takes only the
   saved revision. It checks the draft before and after joining lifecycle startup
   and verifies that the intended model and network configuration are active.
   A failed activation can be retried before creating a session. The client
   also checks the active persona and service readiness. On the guided
   `POST /messages/send` it supplies the acknowledged `onboarding_precondition`
   (`revision`, `persona_id`). The server checks for a matching receipt first.
   For a new turn it validates the precondition before hooks and again at
   persistence. A stale draft or persona returns 409 before writing the turn.
   A lost response retains the original condition and turn key for retry.
   Neither the stored message nor its identity includes this condition.
   Regular chat and later optional questions do not send it.
3. After message acceptance, `POST /config/onboarding-complete` takes only the
   acknowledged revision. The same operation finishes a skip, import, source
   connection or console setup after its last draft save. It atomically changes
   only `preferences.onboarding_completed` and updates the raw preference cache
   and file signature. It never reloads the running configuration or waits for
   a reply or memory inference. An outstanding turn keeps its existing access
   checks. A real configuration reload, including removal and restoration of
   a grant, still invalidates its authorization.
4. A missing send acknowledgment retains the session and turn identities.
   A confirmed send followed by a lost completion response checks persisted
   status and can retry completion alone. The server continues to reject
   onboarding writes after completion.

First use begins with a device-owned welcome screen. When no profile is active,
the user can [explore Cheng's sample](#offline-sample-service) or go straight
to setup. Neither opening the welcome screen nor choosing setup launches a
service. Setup asks “Where would you like Magi to run?” and offers two choices.

- **This computer** activates the local profile, then continues with model,
  persona, and first-context setup when that center is incomplete.
- **Connect to remote Magi** reveals the address and pairing form, or a
  saved center. After connection, a successfully loaded center onboarding status
  decides whether to open the app or continue configuration. An unavailable status
  is an error, never a reason to create fresh configuration.

On first connection, the selected location or pairing form stays mounted with
progress in its primary action while the service starts, the center status is
checked, and any required setup template loads. Navigation and resubmission are
disabled until the destination or a recoverable error is ready. Existing active
profiles reconnect without repeating the device welcome. Center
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

After choosing setup, onboarding uses one shared full-window frame. The
progress rail, content inset, heading typography, and footer action positions
stay consistent across device connection and center configuration. Compact
windows keep the language selector beside the horizontal progress rail. Step content
starts at the top rather than moving vertically with its length. A shared
maximum workspace width keeps headings and actions aligned on large screens.
The shared frame is the sole owner of step-content width: connection forms,
model fields, runtime-location choices, provider and persona pickers, persona
previews, all first-context routes, and completion panels fill that workspace.
Model setup uses a centered 56rem content column for its heading, provider
grid, and fields, with the same footer alignment as the other steps.
The app-connection route uses a compact frame column shared by its heading,
search, and list. Its footer retains the same workspace width and action positions
as every other step, independently of the content column. Its list scrolls across
the full main pane, placing the scrollbar at the pane edge while the heading,
search, and footer remain fixed. Nested form or panel containers must not impose a narrower maximum width that
leaves an empty strip beside the content. Explanatory paragraphs may keep a
readable line length within their full-width parent.
Long forms scroll without displacing the footer, and preview conversations keep
their own scrolling area. The first personal answer starts with a compact
input. Its chat storage and deletion notice stays next to the submit action
in the fixed footer and describes that action to assistive technology.
Completion uses the same footer for Enter Magi instead
of introducing an action inside a separate card. The welcome screen remains a
centered introduction before the guided steps begin.

It focuses on:

- device language selection through the welcome screen and guided setup
- first-run model setup shows the selected provider's core model, fast model and chat endpoint by default. The user can collapse these settings without changing the draft. A restored chat-specific endpoint takes precedence over the common address, matching connection verification
- first-run setup edits a single provider. Selecting another provider asks before discarding edits or replacing a recovered form. Reverting all editable fields to the selected template removes the prompt, including after navigating between steps. Reselecting the same provider keeps the draft. Switching only replaces the form. The center retains its last saved configuration until the new one is verified and saved. Never carry one provider's credentials over to another.
- the provider chooser cannot submit a hidden configuration. Next becomes available only when a valid provider editor is visible and the catalog has loaded. During a connection test, keep the active editor visible, lock provider changes, step navigation and sample visits, and ignore responses that no longer belong to this editor.
- custom providers keep the required endpoint, core model and API format visible. The fast model and provider name start expanded and can be collapsed. An empty fast model follows the entire core model ID until the user supplies a separate ID. Local or private OpenAI-compatible endpoints may be configured without authentication
- model setup must verify the selected chat model before advancing; a successful manual verification is reused while the provider, API key, endpoint, billing plan, API format, and primary model remain unchanged, and any change to those connection settings requires verification again
- AI persona selection or lightweight persona creation. Each preset keeps its
  description visible when hovered or focused, with separate trial and profile
  actions below it. Selecting a preset does not enter the trial.
- custom persona creation offers [Write or paste](personas.md#writing-or-pasting-a-persona) for direct use of a name and full persona text. Users can try the draft and return to edit the original without invoking intent resolution, generation or reference research.
- assisted creation starts from one sentence and uses a lightweight structured intent-resolution call before full generation; descriptions with no prototype continue automatically, while fictional/public/private references pause for the user to confirm or edit the detected name, work, version, and reference type
- ambiguous names must return multiple editable candidates instead of silently choosing one work or universe; the user's correction becomes authoritative generation input and must not be overwritten by a later model inference
- the shared [reference creator](personas.md#creating-from-a-reference) asks who to create. Fictional references default to the character in everyday life, with independent creation and verified source fidelity also available. Public figures offer an independent character by default or a verified public style. Private acquaintances use only supplied traits. The favorite aspect can be prefilled from the description and edited. Expression defaults to balanced under more settings.
- confirmed fictional and public references default to public-source verification. The user may disable network research except when requesting faithful presence, may supply up to four public reference URLs, and can review or correct the canonical name, work, and version when public evidence changes or leaves the identity ambiguous. Original and private-person personas never send reference material to web tools.
- the research switch is visible during reference review. Editing a name, work, version, description, or source link invalidates previous verification and request reuse without enabling a disabled search. Changing fidelity cannot choose among ambiguous identities. Faithful generation with research disabled must stop before verification or model work, with an explicit choice to change either setting.
- the research decision is based on requested fidelity, identity confidence, prior coverage, source volatility, explicit user preference, and supplied URLs. With research enabled, natural presence always performs representative behavioral research even when the model's existing profile looks complete; traits-only may skip behavioral research when confidence is sufficient, and faithful presence always requires full research. It must not branch on hand-maintained categories such as celebrity, streamer, actor, or animation character.
- trial chat must disclose whether the draft used verified public sources, only model prior knowledge, unavailable research, or insufficient evidence. Source titles and destinations remain inspectable, and refreshing research regenerates the same stable onboarding persona instead of creating a duplicate.
- the persona picker offers Auto, 中文 and English as an optional conversation preference. In Auto, the interface language selected for initial setup supplies the center fallback. Explicit choices update names, authored descriptions, starter questions, trial requests and new custom generation independently of interface controls. Switching keeps the selected preset, avatar, user-authored drafts and same-person trial transcript. An unfinished choice may resume only against its original center revision.
- restore only validated creation and custom-persona records, independently of the rest of setup. An in-flight job without confirmed reference choices returns to review without starting a request.
- intent resolution pins the displayed draft language. Reopening the reference, retrying and adjusting use the same language. Trial replies follow the current communication preference.
- a delayed preview response must not replace the current language. A failed load allows retry without changing the selected person. Save the draft before activation and do not reactivate the same person for a language-only change.
- persona selection defaults to the lightweight trial chat and offers an optional read-only detail view sourced from the same preset or generated persona config; switching views must preserve the trial transcript, and revealing closeness growth still requires explicit spoiler confirmation. After five user turns, trial chat shows non-blocking guidance toward the next step while keeping the composer available
- generated reference metadata remains visible and editable during trial chat; changing the reference regenerates the same onboarding draft and keeps its stable persona identity rather than creating a duplicate
- trial chat keeps persona adjustment separate from ordinary messages; applying an adjustment creates a new draft revision, preserves the previous answer for comparison, and re-answers the latest user turn without sending both answer variants back as conversation history
- the selected persona must be present in the registry and successfully activated before onboarding can leave the persona step; a failure keeps the user on that step with a retry path instead of silently selecting a default
- record the acknowledged edit version and local draft revision before activation. A later adjustment uses a conditional update on that same persona, including after restoring onboarding. Retrying activation checks the stored content. Never activate an older draft in place of a newer one or silently overwrite an edit from another device.
- onboarding-generated personas must keep one stable identity across timeouts and retries so repeated or late create requests resolve to the same persona instead of adding duplicates
- unfinished custom descriptions, confirmed references, generation job IDs, generated drafts, and the visible persona subview must survive onboarding navigation and refresh; retaining a custom draft must not replace the selected persona preview when the user navigates backward and forward, and generation start requests use a stable request ID so a network retry cannot launch duplicate jobs
- timeouts, lost start responses and transient polling failures keep the original submission and its known IDs. Retry resumes the same work without repeating verification.
- failed or expired jobs, request conflicts and invalid job responses clear the unusable identifiers. Keep the form and the confirmed source. A fresh submission requires an explicit user action.
- a dedicated first-context step that gives equal weight to answering one lightweight personal or ordinary-life question, importing past personal writing, or connecting optional user-approved activity sources
- a final completion handoff whose only job is to enter the main app; when the user answers a question, the answer starts the first real chat directly instead of showing a static success screen

Onboarding should not reuse the full Settings LLM editor as the default path. Expert fields such as service-specific endpoints, image generation services, per-scenario model routing, model metadata overrides, and detailed memory/tool settings should remain collapsed or move to Settings after onboarding.

The advanced core and auxiliary model fields use searchable catalogue selections for built-in providers, excluding hidden models. Custom providers keep editable model IDs.

The user-authored path should ask one concrete question at a time, allow the user to switch questions, and keep the answer optional. It starts with the lowest-effort personal anchor: the user's preferred form of address. Other questions are selected without repetition within each pass from interest and ordinary-life groups rather than presented as a questionnaire. If the user cycles through every available question, switching should start a new pass and must never become an inert action. One answer is enough to finish onboarding and enter the real chat. After Magi has responded, the chat may offer an optional "answer another" action: the next prompt should cover an interest before moving to an ordinary-life moment, and the product should make at most two such proactive follow-up offers. The user can stop at any point, and a dismissed follow-up must stay dismissed after refresh. The question pool should balance low-effort personal anchors, such as a preferred form of address or a current interest, with concrete ordinary-life moments. Questions must not assume that the user is employed, managing a project, or using Magi for work. A broad prompt such as "Who are you?" should not be the default because it asks the user to summarize themselves before the product has earned that effort. The submitted text must remain the user's exact visible chat message; the selected question is carried as hidden turn context so a short answer such as a nickname still makes sense without fabricating words in the transcript. The reply model must first decide whether the message actually answers the optional question. Relevant short answers may use the question for interpretation, while refusals, questions directed at Magi, topic changes, unrelated content, and meaningless input must ignore it and receive an ordinary in-persona response without pressure to return to onboarding. For a relevant answer, the reply should demonstrate attention through one grounded detail, preserve the active persona and relationship distance, avoid survey-like paraphrase or unsupported personality inference, and leave any additional onboarding prompt to the product UI. These personal anchors must not be written into onboarding-owned profile fields or parsed by a separate bootstrap path. Submission and optional follow-up answers use the normal chat persistence and memory pipeline, with one stable session and turn identity across retries. The server owns the canonical session identity. The client persists a separate session-creation idempotency key and reuses it until the server returns that canonical identity; retries of the same key must return the same active session without treating the key itself as a session ID. They must not run a second onboarding-only profile parser or claim that Magi has remembered something when the normal memory pipeline extracted no durable signal. A successful answer consumes the persona's first-contact state and opens that same chat, preventing a duplicate bootstrap greeting. Once submission begins, the question and visible answer stay locked until the outcome is known; after the server accepts it, they remain locked even if final onboarding completion fails, and retry performs only the completion handoff. Empty answers stay on the step, while runtime, network, or completion failures preserve the draft and allow a safe retry without duplicating the message.

Users can import personal writing or supported chat archives during onboarding.
Before file selection, identify the local or remote center that receives a preview copy.
Leaving an unconfirmed preview for another setup choice requires an explicit decision
to keep it under Memory → Sources or delete it. A cancellation or failed discard
leaves the editor in place. A preview-only discard cannot delete a batch another
device has confirmed. See [History imports](history-imports.md) for accepted formats,
participant selection, job recovery and deletion.

Plugin and source activation should stay progressive. The first-run flow may explain that data sources improve context and surface direct connection cards as an equal first-context option, but it should not require plugin choices before the user enters the main app. Before showing the first-context step, onboarding should persist the selected LLM configuration and allow the backend runtime to start so source sync jobs and the optional first-chat answer are actually consumed instead of only queued. These first-context cards should prioritize historical sources that can immediately backfill useful context; purely forward-looking incremental sources, such as continuous screen capture, belong in later suggestions or Settings. History-heavy sources should use a lightweight first-context sample by default and leave full backfill controls to Settings or later background work. The first-context connect flow should finish once the synced L1 sample count is available, because the first conversation only needs raw samples; L2/L3 organization and full historical backfill must not block onboarding. The connect flow should explain the lightweight first-chat sample and leave full-history guidance there rather than repeating it above the source list. Memory → Sources must show the shared install/connect recommendations directly only when the source ledger is empty. Once sources exist, it should replace inline recommendations with an Add source entry that opens the source catalog. Selecting a manual entry opens its own connection form using the installed manifest fields. Registry installation requires review before configuration. The catalog also links to the full marketplace. That source-originated marketplace opens on the source category and treats package installation as an intermediate step: after the user explicitly selects one or more entries, each entry continues through configuration and enablement, with initial sync for active pull-capable sources. Completing one entry returns to that source's detail view, while completing multiple entries returns to the source list. Opening the marketplace directly from Settings remains a package-management flow. After onboarding, each pull-capable source should expose a backfill action in both Memory → Sources and Settings → Timeline/Plugins; those actions should offer bounded ranges first, include an explicit custom date range when the source can honor date-bounded backfill, run in the background, and be idempotent for the same source/range so repeated clicks do not duplicate imports. Lightweight first-context import settings should be declared by the plugin activation metadata rather than hardcoded by plugin id in the host UI. The generated first conversation should sample recent L1 evidence by the event's own timestamp, not by when it was imported, so old photos or old browser items do not become first-contact context merely because they were just backfilled. Installable source suggestions should start loading before the first-context step so the page can show connection cards immediately. First-context recommendations must only render sources confirmed available on the service device and must never manufacture fallback cards. Present up to three distinct categories in a restrained, narrower list: app icon, name, one line of plugin-declared first-conversation rationale, and a neutral outlined connection action. Do not label the first result Recommended. A View all apps action opens a searchable source-only catalogue within the same step, without category merging or a three-item cap. Keep the shared onboarding footer aligned with the other steps, independently of the narrower content column. Onboarding only displays available and connected sources, retaining connections completed during the current session. Sources unavailable on the service device and sources requiring setup in Settings are omitted. Required file selection, accounts, and authorization remain part of the normal connect flow for available entries. Recommendations use the first-context surface rationale when provided; the full catalogue uses the manifest description to explain the available records. The initial time range and fields belong in the connection dialog. Source availability uses the service platform, including in remote mode, never the browser platform. The catalogue inherits official-registry probe rules and falls back to installed sources when the registry is unavailable. For first-context siblings, retain the connected representative once chosen; otherwise prioritize the surface order before connector installation state and estimated setup time. Plugin metadata prioritizes browsing, coding conversations, then calendar, with Codex ahead of the other coding-conversation source when both are available. Lower-priority notes, repository activity, and photos remain discoverable in View all apps and may fill unused recommendation slots. Other empty-state surfaces continue to prefer installed siblings. Availability checks do not imply measured usage frequency or nonempty recent records. Keep completed sources in place with a Connected status instead of removing them or adding a separate success banner. Use one short introduction; omit repeated optionality, availability, locality badges, and setup-time estimates from the list. Permission and external-access disclosures remain in the shared install/connect flow before authorization. The first-context connection dialog shows the plugin-declared initial read scope, required paths/accounts, and an explicit automatic-sync choice. Interval controls are available under Sync settings; optional first-import defaults stay hidden. Initial reading requires the Connect confirmation even when no fields are needed. User-selected sync mode and interval take precedence over first-context metadata defaults. The footer offers Skip for now until context is connected or imported, then Continue. While availability is loading the UI should show progress; on failure it should offer retry or skip, and a successful empty result should say honestly that no suitable source is available. A selected source finishing its connect flow should keep the user on the first-context step so they can add more sources; skipping the step or explicitly finishing it should mark the first-context prompt complete so the main app does not ask the same question again.

If the remote marketplace and its local cache are both unavailable, the first-context step must distinguish that degraded state from a genuine empty result. It should say that the plugin marketplace cannot be reached, keep any locally installed source cards visible, offer retry, and make clear that onboarding can continue.

The pre-context persistence described above must use the scoped onboarding save rather than replace the full configuration document.

Completion and the first chat use the same recent-record preview. Save the
selected connection IDs with the center's setup progress and clear them with
onboarding content. Read up to three sources concurrently in pages of three.
For a selected connection, check at most three pages for matching records.
Without an ID, never show records belonging to another connection. Bind history
to the confirmed import job ID and read its visible originals only. A missing
job or unknown source never triggers a global read. Deduplicate by event ID
and show at most three recent originals. Connection results may span sync jobs.
Distinguish cumulative import counts from the current sample. Confirm before
forgetting a record, refresh the scoped preview and hide empty chat prompts.
Keep partial results available and always allow entry to chat.

For a registered first-context question, request a brief written reply in
the same chat turn. Use the user's own wording for a nickname and keep
example names out of the guidance. This does not confirm a profile write.
For the registered Chinese nickname prompt, address the user in the second
person. Do not echo the first-person request as the companion's own name.
Use the memory receipt to distinguish a manual entry, a proposed name and
a confirmed name. A greeting alone cannot change the displayed status.
Ordinary chat retains its usual response options.

After the first completed guided reply, offer a secondary connection action
when the center reports no enabled sources. Open the shared source catalog
only on request and use the first-context sync scope. The full Sources page
remains available for manual configuration and history imports. Bind the
preview to the first chat session and retire it on dismissal, memory clearing
or the second user turn. A manual import started through this path can return
to that session using only its session and job identifiers. Recheck the job's
visible records on return. Do not carry record text in the handoff.

Offer evidence, an editable question draft and a recall action only for
visible records. Recall passes an event ID in navigation state, checks that
the original is still visible and selects an editable excerpt, preferring body
text over a Markdown heading. The user decides when to search or send. For a
conversation-only original, including questions and replies requires explicit
opt-in for that search. Keep the original accessible during search and label
only a direct event ID match in the returned order. An unsuccessful, interrupted
or partial search cannot establish that the record is missing. In ordinary results a single original, its
singleton evidence bundle and its timeline excerpt count once. Preserve
multi-record summaries and the developer's raw layer view.

The optional follow-up and question switch share a compact composer row. A
change of question or dismissal must preserve the draft and never send it.

After the latest completed reply, the chat shows at most one compact memory
notice beneath that reply. It is independent of memory citations and the
remaining question count. Starting another turn, switching conversations or
clearing memory retires outstanding reads. A persisted user message and a
matching turn ID are required. Incomplete, stale or unsuccessful replies
never get a notice. Deleting either message suppresses actions immediately.
If the deletion fails, a fresh read must establish that the change is still
available. Memory and profile invalidations retire old controls before the
refresh finishes.

Ordinary chat and the first preferred-name answer use the same server receipt
at `GET /memory/l2/chat-changes`, scoped to the session and the persisted user
message. While the projection is pending, up to six checks run quietly.
Empty results stay silent. A failed projection offers a recheck without
claiming that a memory was saved. A proposal takes priority when several
changes share one answer. Users can expand the rest. Only the receipt's
display text may describe a change. The client never infers it from a reply,
a profile difference or a model call.

Each decision uses the receipt's offered action and revision. A stale decision
reloads the current state without resubmitting. Closing a notice persists the
dismissal for that change and leaves a reviewable proposal in Pending. Rejecting
it requires a separate action. Only a verified applied receipt acknowledges a
save. Evidence and correction controls open the source or assertion. For a
preferred name the user can confirm or edit the suggestion, or type the name
when offered manual entry. After a save, Edit opens the address field on
About You. Clearing that field removes the active preference and keeps the chat.

Other first-context answers can show one complete, directly supported item
from the latest answer's own chat event and the current portrait. A recent
report carries a separate label. Empty results never link to an empty portrait.
The follow-up action appends a question to the composer and preserves any draft.

After the user enters the main application for the first time, there is no blocking post-onboarding modal; initial persona bootstrap waits only for session history resolution, and users who skipped first-context setup can add sources anytime from Memory → Sources. Missing vector-model guidance remains a non-blocking warning in first-run model setup and the first-context step.

The onboarding template mirrors the center's embedding mode and L1 eligibility
switches for display. Selecting a provider can preselect a remote embedding
model while semantic search stays off. Model setup and the activity route
explain keyword search, the remote recipient and the path to enable it.
Onboarding saves leave these switches unchanged. An explicit local download
is a separate action and only shows activation after the center confirms a
local identity. The action remains available from Memory → Overview. Finishing
a download may activate a local model only while the mode is still off and
the L1 switches permit it. An intervening model choice takes precedence.

Overview distinguishes a selected model, an enabled mode, a disabled L1
layer and an empty index. The remote shortcut opens the embedding tab in
Settings without changing the mode. The user chooses the mode and saves
through the usual preflight. For earlier records, use vector maintenance in
Data & Backup. [Recipient privacy](../memory-system/vector-indexes.md#recipient-privacy)
applies to both new records and rebuilds.

Users can send a message while the persona generates its opening. Before
publishing, the chat service checks under the session mutation lock that the
session still belongs to the user, is available and has its original empty
history. If a user message or a history clear has already taken precedence,
discard the late opening without recording a bootstrap milestone or emitting
an assistant message. The user's own turn retains its associated memory receipt.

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

The [provider selection hook](../../frontend/src/components/onboarding/useOnboardingProviderSelection.ts) resolves the catalog and builds the scenario assignments for the selected plan. Onboarding and Settings use the same [plan endpoint rules](../../frontend/src/components/config-forms/llm-provider-plans.ts) to choose the default address and recognize a saved region.

## Offline sample service

The optional [Cheng edition](../../demo-content/cheng/README.md) is available
from the device welcome and during unfinished setup. Recovery and completed
installations do not expose a sample route. Disable entry during pending
connection, verification or save operations. On the welcome screen replace
the two actions with one loading status until the sample has opened. Offer
cancel after three seconds. Show retry and navigation only after a failure,
and release the native visit before leaving or retrying. A visit launched during setup
keeps the form mounted and hidden. On exit, stop the sample before restoring
the same step, draft and focus. A new visit starts with a fresh workspace.
Before leaving the welcome sample for setup, explain the model requirement
and that the visit will be discarded. The sample
uses the device language for controls and identifies the fictional story as
Chinese. It has no model, permission request, free-form chat or media playback.

From Welcome or on a first visit during setup, open with a skippable, roughly one-minute story of Cheng's
first 90 days. Use the sample's own dated conversations, photos, traces
and portrait. Keep the sample marker, exit and setup available. No navigation
rail is needed until the present day. Never stage real permission prompts,
media playback, model calls or visit writes. Keep the track title out of
the opening, including accessible labels. The later train-window photo
illustrates the missed shot and is not evidence for the song.
Show the September walk and its bookshop conversation together. On
November 7, show the two actual tent searches from the evening without
inferring who wanted the tent, a purchase, a trip or a preference. Read
them from the originals even if the pending question has been resolved.
The browser sketch is decorative. Keep all three dated bookshop photos
and the original dialogue about the empty chair together in December.

Readers can pause or resume by clicking the scene or pressing Space in
the player. Arrow keys turn pages. Keep native Space activation on focused
buttons. Return keyboard control to the player after cancelling setup.
Revisiting a scene starts a fresh frame. Reduced motion starts on manual
pages with a static current-page marker. Suspend the clock while hidden,
awaiting records or confirming setup. A failed read can be retried or skipped.
Revisiting the sample from a setup draft after an earlier successful visit
goes straight to today. Capture this choice before marking the visit as seen.
Replay in the workspace is read-only. Closing it by any route returns to
the same page, search draft, answers and decisions. Only a confirmed
start over clears the visit and plays the story from the beginning.

On day 90 use the regular sidebar, title bar, message styling and citation disclosure.
The six recent chats select sample stories within a visit. They do not
create product sessions. Place Experiences under Timeline and record search
under Memory. Keep a sample marker visible even with the sidebar collapsed.
Label the reader's earlier messages as “You” while preserving the original
names and wording in the records. The edition manifest owns
both localized names and one shared builtin companion key. The client
bundles Seven's avatar for offline use. Changing the interface language
updates labels and keeps the same artwork. Keep the original
messages and the story in Chinese. Sample visits never read or activate
an installed persona, and the assistant's earlier replies are context only.

The train question is a preset draft. Wait for an explicit send, including
after a skip or a return from another page. Skipping the story goes straight
to the complete draft. The other five conversations open with their first
permitted question automatically once per visit or reset.
A chapter accepted before entering a chat can change
its opening. Never make a decision automatically. If a command is in flight,
start only the visible chat when the worker returns its latest revision.
An interrupted or uncertain command is never resubmitted automatically.
Keep the unhurried train draft. In other chats show the preset question
in the composer and send it within a second. For both the opening and follow-ups, pause briefly and
reveal the returned text in phrases with breaks at punctuation and paragraphs.
Keep partial text out of the transcript. Refreshing the same reply or its
completion handler must not restart playback. Show citations and choices when
the answer finishes. Skipping, switching chats or reducing motion bypasses
playback without replaying the command or blocking navigation.
Offer later prompts in a choice area in place of the live composer.
Do not present free text, voice or attachments.
Asking about later plays adds a turn to the conversation.
Keep navigation actions separate from replies. Start with citations collapsed.
Their expanded view offers the day, a filtered song search and a source explanation.

Use optional in-page hints on a visit that begins with the story. Start beside the
actual citation control. Follow the November 24 records and evening note
to Friday's conversation, the three bookshop photographs, the change in
afternoon drinks and the pending camping question. Readers can correct
Seven and ask again, leave the question unanswered, or go elsewhere.
Show the app access boundary in Sources. Offer the same start or resume
setup action as the title bar, including the same confirmation and cleanup.
Readers can instead return to the open train chat with its citations intact.
If they never sent the train question, return to their recent conversation
or the unsent draft. Hints run no commands of their own.
Ordinary follow-ups keep the way to the train day, bookshop experience
or sources available near the conversation controls. Retire a chat hint
only when its destination has rendered, even if reached by another route.
The reader can hide hints at any point and restore them from More.
Keep this preference in the current visit only. Do not cover the page
with a tour or require completion before setup or free exploration.

The song is first located using four ordinary traces (a route lookup,
station photos on either side of the track update, and the update itself).
The source sheet explains these records, distinguishes photo metadata from
image access and shows the seven source counts from the edition. Selected
photos have bundled illustrations keyed by original ID. Reuse the same
asset in a record and any chapter that cites it. A cover must be a photo
from the experience's own chapters. Label generated previews and keep
missing locations unknown. The artwork and its accessible descriptions
stay in the sample UI, outside search, inference and evidence. Viewing
them requires no access to the device's photos or the real service.
Sample and personal experiences share the reading layout, disclosure
placement, photo sizing and preview shell. Desktop list covers measure up
to 104 × 78 px. A wide detail cover sits above the title and dates and
stays within 132–196 px in height. Use the 176 × 132 px side layout for
unsuitable crops and omit missing covers entirely. Derive sample chapter
date ranges from their original records. Chapter photos
fit 240 × 180 px individually or 208 × 156 px each in a pair. The sample
provides its own original-record navigation, independent of personal
photo preferences, gateway tickets and the real timeline.
The reader can distinguish the four citations, the selected chapters and the full day.
The November 24 timeline links to the evening note without requiring the
reader to scroll through the day. Its chapter records and the song's citations
have distinct headings. The timeline reveals the contemporary exchange before the visit
moves to a Friday evening 25 days later. Choosing quiet ends suggestions
until the reader explicitly revisits Friday and asks to continue. All six conversations
are accessible independently. The bookshop thread can be opened at Seven's
first use of the nickname. Only Cheng's original messages support the answer.
Dismissing a suggested music experience leaves its three track records
available. Appending to the photo map prioritizes its newly available question.

Memory uses the regular six consumer tabs, page surface, portrait cards
and evidence controls. Keep live routes, stores and mutations out of the
sample. Overview links to the portrait, stories and read-only source counts.
Selecting a source stays on Sources and opens a read-only record browser.
Filters use the edition calendar. Entering Search memories from a source keeps
the date range until the reader explicitly expands it. Source and search pages
cache immutable originals by filters and page size in the private visit cache.
New conversation turns leave the loaded pages and keyboard position intact.
Reset and exit discard the cache. A gallery includes only records with matching
artwork, and the list retains all matching metadata. Open the original thread or
timeline day from the record. Search memories is a separate explicit action.
No sample action installs or connects a source. Returning from the source list restores the overview
when the reader opened it there.
An empty chat search also offers the original conversation list. The portrait
separates current statements from their collapsible histories. Each statement
and each historical entry opens only its own evidence. The pending badge
counts actionable proposals and excludes open-ended conversation topics.

Only options returned by the service can change the sample.
The pending tab shows actionable questions and the outcome of
the camping decision. Clarifying that the research was for someone else
unlocks a scripted follow-up using the same eight accessible originals.
The clarification leaves Cheng's own travel intentions unknown. Focus moves
to the full follow-up question, which a single activation submits. Dismissing
the suggestion never implies that clarification. The weekend question remains open for discussion
without creating a preference. Display localized feedback for a confirmed
decision, separately from the characters' own words.
The current transcript and decisions come from the service.
On a lost write response the reader fetches state without replaying the write.

The desktop owns the visit through `start_demo_visit` and `stop_demo_visit`.
Both take only a per-visit UUID from the main window. The React subtree owns
its own transport, query cache and navigation in memory. Only immutable
originals and old conversations can be reused across revision changes.
Mutable views are keyed by revision. Back navigation preserves the memory
tab, reading position and the selected item where available. After a manual
question or decision, ask for confirmation before returning to the welcome
screen or unfinished setup. Browsing automatic openings alone requires no confirmation.
A confirmed reset replaces the workspace and discards its history and cached results. Returning
to welcome or starting setup waits for shutdown, including during startup.
Reload and app exit also release the native owner. Sample data, credentials
and decisions never enter a connection profile or an onboarding draft.
Setup from the welcome sample goes to the regular location selection. The user still
chooses their own model, persona and optional first context.
The persona picker labels the builtin Seven preset by seed slug, even if the
user skipped the sample. This label preserves May (小满) as the default and
leaves any existing selection unchanged. After a successful visit, the
card offers to keep chatting with that companion. Selecting it still
requires an explicit click and the usual persona confirmation. Introduce
the three optional starting points as the reader's own first day.
Only an in-memory yes/no flag crosses the initial device handoff. Scope
subsequent visits to the current setup page. A cancelled or failed launch
does not count as a visit. Never write the flag to a profile or draft.

### Ownership and lifetime

- A local owner launches `magi-server demo --worker <absolute executable>`.
  In development the executable is the installed backend Python interpreter
  and `--script <absolute path to backend/run_server.py>` selects the source
  launcher. The owner chooses these trusted application paths. Requests cannot
  provide an executable, content path, home, provider, database or server URL.
- Generate a fresh random session token for every visit (32 random bytes encoded
  as base64url). Send one JSON line with the field `session_token` on stdin and
  keep the pipe open. Do not use a deployment token. Wait for the single stdout
  announcement with `baseUrl` and `serverPid` after seeding and authenticated
  worker attachment. The URL is loopback-only and already ends in `/api`.
  Send the credential in `x-magi-session-token` and append `/demo` plus a path
  below. Keep client state, request caches and credentials scoped to this
  process and discard them on exit. Never retry against a configured center.
- The supervisor creates a new private temporary directory and a separate IPC
  secret. It clears inherited worker environment variables and directs home,
  data, IPC and caches into the temporary tree. The worker checks the launch
  envelope before opening stores. Only the dedicated in-memory app is mounted.
  No collectors, plugins, machine accounts, live chat, external retrieval,
  pairing, scheduled tasks or inference are started.
- Closing stdin ends the visit. Wait for process exit before reporting cleanup.
  Normal shutdown, startup cancellation and worker failure remove the directory.
  A system crash or forcible termination of the supervisor can leave a private
  temporary directory. New visits never adopt an old directory.

### Reading and editing

All endpoints require the visit token. POST bodies are JSON objects up to 64 KiB.
Every successful response carries a revision. Always use the last observed
revision for changes. A stale revision, expired search continuation or
unavailable dialogue branch returns 409. Reload state before choosing again.
An interrupted multi-step write retires the generation. On 503, close the
visit and start a new one.

| Method and path | Contract |
| --- | --- |
| GET `/state` | Frozen calendar, source counts, six story paths, available prompts, decision options, choices and scripted transcript. The transcript keeps the latest visit to each question. |
| GET `/timeline/{day}` | ISO date with optional `scale=day\|week\|month`. Returns records for the selected day and a live viewport plus curated recaps for the requested period. Calendar days use the edition's travel clock. Weeks and months use the home calendar, clipped to the edition. |
| GET `/threads/{thread}` | Historical turns with the assistant's cited originals. |
| GET `/memories` | Authored items, entities and recaps. Pending items are questions. Only decisions listed under `state.actions` are interactive. |
| GET `/experiences` | Saved chapters read from the temporary store, plus undecided suggestions. |
| POST `/search` | Optional `query` (up to 128 characters), `source`, inclusive `start` and `end` dates, `limit` (1–100) and opaque `cursor`. Reuse the same filters for subsequent pages. |
| POST `/evidence` | `ids` selects 1–100 authorized originals. A missing reference rejects the entire selection. |
| POST `/ask` | `revision` and available prompt `id`. Returns the scripted turn and its checked originals. No free-form message field. |
| POST `/decide` | `revision`, `id` and `action` from the corresponding option's `to`. Decisions are exclusive until reset. |
| POST `/reset` | `revision` only. Rebuilds from the packaged edition with fresh databases, decisions, transcript and continuations. |

The 1,140 original records are materialized in SQLite for governed local
keyword search and timeline projections. Sixty assistant replies remain
conversation context. Photo briefs, editorial notes and example answers
never become evidence. Saved experiences and accepted suggestions go through
timeline curation. Accepting `pin` appends just two commits. Accepting `tower`
groups three music records. Dismissing `camp` removes the candidate without
recording the opposite preference or deleting any browsing. Only the
clarification choice supplies the scripted explanation.

Label scripted replies and authored memories and recaps as examples. They
do not measure extraction, generation, semantic recall or live L3 readiness.
A pending generated summary does not imply background work in the sample.
Use original IDs to resolve evidence and source fields for display.
