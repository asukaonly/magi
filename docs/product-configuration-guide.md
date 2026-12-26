# Product Configuration Guide

## Purpose

This document describes the main product-facing configuration surfaces in Magi.

It is intended for:

- new contributors working on onboarding, settings, or configuration UX
- open source users who want to understand what the product can configure today
- maintainers who need one place to review the expected behavior of language, model, memory, and tool settings

## Dialogs, drawers and panels

Use a dialog for a single decision or a short blocking step. Use the shared
[Sheet](../frontend/src/components/ui/sheet.tsx) for contextual browsing,
detail and editing. Choose a width preset for the content. Keep the heading,
search and primary actions outside the scrolling body. Non-modal chat panels
remain in the layout so the conversation can still receive input.

Keep the sheet mounted through dismissal. Conditional editors use
`useSheetExit` to release their state after the exit completes. A direct
handoff to another modal removes the outgoing layer immediately and leaves
focus with the new one. Honor reduced motion and restore focus on ordinary
dismissal. Private data invalidation always takes priority over transitions.

Use [ConfirmDialog](../frontend/src/components/ui/confirm-dialog.tsx)
for destructive decisions. Editors supply their own dirty check, saving
state and editing identity to
[useDiscardGuard](../frontend/src/components/ui/discard-changes-dialog.tsx).
Only the confirmed action may run. Continuing to edit, switching objects
or resetting content invalidates the previous destination. While a blocking
write is pending, lock Escape and outside clicks along with the buttons.

Portal content stays under the document body to avoid clipping. The active
module supplies its theme through `OverlaySurfaceProvider`. A dialog or sheet
can override `surface` for the controls it contains. Use the shared popover,
menu and select components so nested panels inherit this surface, use the
common layer order and respect reduced motion. Reserve explicit overrides
for application-wide blocking states such as center maintenance.

Use `PopoverContent constrainHeight` for panels that need to scroll as a
whole within the available viewport. Keep a single scroll owner when a
picker already limits and scrolls its results independently.

Use the theme's `scrim` color for modal backdrops and `--shadow-color` for
custom shadows. Both dim content even when foreground text is light.
Use the paired `status-success`, `status-warning` and `status-error` utilities
for status surfaces and their text. Keep the state explicit in the label.

Use [ChoiceField](../frontend/src/components/ui/select.tsx) for fixed
options and [SelectField](../frontend/src/components/config-forms/fields.tsx)
when search or groups are required. Both share the trigger, menu and option
styles with the other Magi pickers. [DateTimeField](../frontend/src/components/ui/date-time-field.tsx)
accepts local dates, times or both. Keep calendar-only values independent
from timezone conversions. Let the owning form validate domain rules.

For an ordinary setting, use [FieldRow](../frontend/src/components/ui/field-row.tsx)
to bind its label, hint and error to the focusable control. Use the input and
textarea density presets (`compact`, `default` and `comfortable`). Keep secret
visibility local to each [SecretField](../frontend/src/components/ui/secret-field.tsx).
Use a switch for a binary setting, a checkbox for an independent selection
and a segmented control for one choice. Use tabs when switching content panels.
If selecting a tab changes configuration, let arrow keys move focus and
require activation to change the value.

Use the theme's text tokens at full opacity for readable hints and actions.
Use `--input` for essential control boundaries, `--border` for structural
separators and `--ring` for keyboard focus. Keep enabled, disabled and
selected states distinct in both themes. Check scrollable overlays at the
minimum desktop window size (1000 × 700) as well as 1280 × 860.

Use the shared button's `busy` state while its action runs. Give icon buttons
a localized name. Use `PanelStatus` for loading or empty content and
`InlineLoadError` for a retryable read failure. Retain confirmed content on
an ordinary failed refresh only while its ownership is still valid.

## Configuration Areas

| When you need to… | Start here |
| --- | --- |
| Set up Magi for the first time | [Onboarding](product-configuration/onboarding.md#onboarding-flow) and [language](#language-and-localization) |
| Import personal writing or chat archives, or recover an import | [History imports](./product-configuration/history-imports.md) |
| Change model, persona or chat behavior | [LLM configuration](product-configuration/language-models.md#llm-configuration), [personality](product-configuration/personas.md#ai-personality) and [conversation settings](product-configuration/chat-and-agents.md#conversation-settings) |
| Install a local embedding or reranking model | [Model downloads](#model-downloads) |
| Inspect a memory, correct it or forget its source | [Memory settings](product-configuration/memory-settings.md#memory-system) and [what happens to the underlying evidence](memory-system/source-deletion.md#canonical-source-deletion) |
| Download readable records or restore a backup | [Memory data management](product-configuration/memory-settings.md#memory-data-management), [exported records](./memory-data-portability.md#readable-export-visibility) and [restore recovery](./memory-data-portability.md#recover-and-rebuild) |
| Enable a tool, install a plugin or connect a data source | [Tools and plugins](product-configuration/tools-and-plugins.md#tool-and-plugin-management) and [timeline sources](product-configuration/timeline.md#timeline-source-management) |
| Locate a setting or change device behavior | [Settings page](product-configuration/desktop-settings.md#settings-page) and [preferences](product-configuration/desktop-settings.md#preferences) |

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
- `preferences.communication_language` is a center preference shared across devices. It accepts `auto` (default), `zh` and `en`. It is independent of the desktop interface and the center's fallback `preferences.language`. It does not select a different persona or change the language of stored messages.
- the application re-renders in the chosen language
- onboarding and settings must remain language-aware

Implementation notes:

- new user-facing UI copy should continue to use i18n keys rather than hardcoded text
- `zh-CN` and `en` resources should stay aligned
- language changes should keep local state, persisted preference, and document language in sync

## Model downloads

Speech recognition, speech synthesis, embeddings and reranking share the same
download engine. Settings shows progress and lets users cancel or resume a
transfer. See [Model download behavior and tests](./product-configuration/model-downloads.md)
for retry, cancellation, integrity checks and installation.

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

## Configuration chapters

### [Console Setup](product-configuration/console-setup.md)

Configure the center, provider and persona from a terminal.


### [Onboarding Flow](product-configuration/onboarding.md)

Configure the first-run experience, first context and transition to chat.


### [Chat and code agent settings](product-configuration/chat-and-agents.md)

Restore chat history, configure conversations and inspect agent activity.

- <a name="chat-history-and-connection-recovery"></a>[Chat history and connection recovery](product-configuration/chat-and-agents.md#chat-history-and-connection-recovery)
- <a name="conversation-settings"></a>[Conversation Settings](product-configuration/chat-and-agents.md#conversation-settings)
- <a name="chat-progress-and-activity-details"></a>[Chat progress and activity details](product-configuration/chat-and-agents.md#chat-progress-and-activity-details)
- <a name="code-agent-settings"></a>[Code Agent Settings](product-configuration/chat-and-agents.md#code-agent-settings)

### [Desktop settings and lifecycle](product-configuration/desktop-settings.md)

Locate device preferences, startup diagnostics, cleanup and window behavior.

- <a name="settings-page"></a>[Settings Page](product-configuration/desktop-settings.md#settings-page)
- <a name="preferences"></a>[Preferences](product-configuration/desktop-settings.md#preferences)
- <a name="desktop-startup-diagnostics"></a>[Desktop Startup Diagnostics](product-configuration/desktop-settings.md#desktop-startup-diagnostics)
- <a name="clear-device-connections-and-cache"></a>[Clear device connections and cache](product-configuration/desktop-settings.md#clear-device-connections-and-cache)
- <a name="desktop-uninstall"></a>[Desktop uninstall](product-configuration/desktop-settings.md#desktop-uninstall)
- <a name="desktop-window-presence"></a>[Desktop Window Presence](product-configuration/desktop-settings.md#desktop-window-presence)
- <a name="close-to-tray-or-menu-bar-preference"></a>[Close-To-Tray Or Menu-Bar Preference](product-configuration/desktop-settings.md#close-to-tray-or-menu-bar-preference)
- <a name="platform-specific-presence-surface"></a>[Platform-Specific Presence Surface](product-configuration/desktop-settings.md#platform-specific-presence-surface)
- <a name="exit-confirmation"></a>[Exit Confirmation](product-configuration/desktop-settings.md#exit-confirmation)
- <a name="runtime-ownership-rule"></a>[Runtime Ownership Rule](product-configuration/desktop-settings.md#runtime-ownership-rule)

### [Center connections and devices](product-configuration/centers-and-devices.md)

Connect a center, select files, configure access and check service readiness.

- <a name="center-connections"></a>[Center connections](product-configuration/centers-and-devices.md#center-connections)
- <a name="device-preferences-and-center-settings"></a>[Device preferences and center settings](product-configuration/centers-and-devices.md#device-preferences-and-center-settings)
- <a name="center-filesystem-selection"></a>[Center filesystem selection](product-configuration/centers-and-devices.md#center-filesystem-selection)
- <a name="connected-center-access"></a>[Connected center access](product-configuration/centers-and-devices.md#connected-center-access)
- <a name="service-readiness-during-configuration"></a>[Service readiness during configuration](product-configuration/centers-and-devices.md#service-readiness-during-configuration)
- <a name="native-shared-data-view"></a>[Native shared-data view](product-configuration/centers-and-devices.md#native-shared-data-view)

### [LLM Configuration](product-configuration/language-models.md)

Choose providers, models, endpoints and model-specific options.


### [Speech input](product-configuration/speech-input.md)

Configure recognition and local speech resources.


### [Text-to-speech service](product-configuration/speech-output.md)

Configure voices and local models, integrate playback and reproduce service validation.

- <a name="local-models-and-voice-settings"></a>[Local models and voice settings](product-configuration/speech-output.md#local-models-and-voice-settings)
- <a name="desktop-operation"></a>[Desktop operation](product-configuration/speech-output.md#desktop-operation)
- <a name="integration-boundaries"></a>[Integration boundaries](product-configuration/speech-output.md#integration-boundaries)
- <a name="reproducing-local-validation"></a>[Reproducing local validation](product-configuration/speech-output.md#reproducing-local-validation)

### [AI Personality](product-configuration/personas.md)

Configure persona generation, artwork, runtime state and thinking settings.

- <a name="brand-artwork"></a>[Brand artwork](product-configuration/personas.md#brand-artwork)
- <a name="persona-configuration"></a>[Persona configuration](product-configuration/personas.md#persona-configuration)
- <a name="persona-runtime-settings--thinking"></a>[Persona runtime settings & thinking](product-configuration/personas.md#persona-runtime-settings--thinking)

### [Memory configuration and data management](product-configuration/memory-settings.md)

Configure memory layers, operator access, data management and vector storage.

- <a name="memory-system"></a>[Memory System](product-configuration/memory-settings.md#memory-system)
- <a name="memory-data-management"></a>[Memory data management](product-configuration/memory-settings.md#memory-data-management)
- <a name="memory-layer-behavior"></a>[Memory layer behavior](product-configuration/memory-settings.md#memory-layer-behavior)
- <a name="operator-memory-access"></a>[Operator Memory Access](product-configuration/memory-settings.md#operator-memory-access)
- <a name="server-vector-storage"></a>[Server vector storage](product-configuration/memory-settings.md#server-vector-storage)

### [Tool And Plugin Management](product-configuration/tools-and-plugins.md)

Install plugins and configure tool access and execution.


### [Timeline sources and review](product-configuration/timeline.md)

Connect timeline sources, review activity and configure explicit attention watches.

- <a name="timeline-source-management"></a>[Timeline Source Management](product-configuration/timeline.md#timeline-source-management)
- <a name="timeline-review-surface"></a>[Timeline Review Surface](product-configuration/timeline.md#timeline-review-surface)
- <a name="explicit-attention-watches"></a>[Explicit attention watches](product-configuration/timeline.md#explicit-attention-watches)

### [Background sync diagnostics](product-configuration/background-sync.md)

Inspect sync progress, configure device collectors and trace alerts across devices.

- <a name="running-a-device-collector"></a>[Running a device collector](product-configuration/background-sync.md#running-a-device-collector)
- <a name="system-alerts-across-devices"></a>[System alerts across devices](product-configuration/background-sync.md#system-alerts-across-devices)

### [Personal tasks and delivery](product-configuration/tasks-and-delivery.md)

Configure tasks, message destinations and queued speech delivery.

- <a name="personal-tasks"></a>[Personal tasks](product-configuration/tasks-and-delivery.md#personal-tasks)
- <a name="delivery-destinations"></a>[Delivery destinations](product-configuration/tasks-and-delivery.md#delivery-destinations)
- <a name="queued-speech-destinations"></a>[Queued speech destinations](product-configuration/tasks-and-delivery.md#queued-speech-destinations)

### Existing import and download guides

- [History imports](product-configuration/history-imports.md)
- [Model downloads](product-configuration/model-downloads.md)
