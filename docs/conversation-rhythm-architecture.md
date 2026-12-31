# Conversation Rhythm Architecture

## Purpose

Conversation rhythm lets one assistant turn appear as several natural chat
bubbles without making the user-visible contract depend on JSON or
provider-specific streaming tricks.

The goal is not to make replies longer. The goal is to preserve a single
canonical answer while giving the chat surface a more human-feeling cadence:
a short acknowledgement, a focused answer, and an optional next-step or
afterthought when the answer naturally supports that shape.

## Product Principles

- The core answer remains authoritative. Segmentation must not invent facts,
  alter the assistant's stance, or change the user's requested language.
- Multi-bubble output is a presentation choice for a single assistant turn, not
  multiple independent assistant turns.
- Natural reply rhythm is a visible Conversation setting. It is not a hidden
  experiment flag.
- The product exposes one rhythm switch. There are no dormant natural versus
  expressive modes; persona-aware variation belongs to the main reply prompt.
- Natural reply rhythm and token streaming are mutually exclusive. Enabling
  either setting disables the other, and backend execution enforces the same
  rule even if configuration is edited outside the Settings UI. Chat preparation
  resolves streaming eligibility once per turn. The model handler and preview
  publisher use the same snapshot, including on provider errors.
- Every visible segment must carry real information or conversational value.
  Empty filler, fake hesitation, and forced follow-up questions are product bugs.
- Simple factual requests should stay single-message by default.
- Structured technical answers should stay single-message by default when they
  contain numbered lists, command or config details, tables, stack traces, or
  dense implementation mechanics. In these cases the internal structure already
  provides reading rhythm, and splitting into separate chat bubbles can hurt
  scanning, copying, and later reference.
- Short or compact answers should not be split into many bubbles. More than
  three segments should be reserved for highly conversational, persona-appropriate
  turns with several distinct moves.
- Technical answers that are not structurally protected are governed by the main
  reply pacing prompt, not by an expanding backend keyword taxonomy. The model
  should keep them single-message unless a split preserves the technical body
  and clearly improves conversational flow.
- Non-initial rhythm segments should wait at least one second before appearing;
  sub-second delays read as UI animation rather than conversational cadence.
- The feature must degrade to the existing single-message flow when
  segmentation, validation, or persistence fails before channel delivery
  starts. If persistence left partial rhythm rows, that fallback is allowed
  only after every partial row is hidden successfully; cleanup failure stops
  presentation and lets the normal failure finalizer repair the turn instead
  of exposing both a partial rhythm and a duplicate final answer.
- Once channel delivery has started, the durable segmented transcript remains
  authoritative. Rewriting it as one final message at that point can duplicate
  a desktop bubble or resend content to an external channel whose delivery
  succeeded before reporting an error.
- Live segment notifications are an acceleration path, not the recovery source.
  Once the complete segmented transcript and terminal turn state are durable,
  the runtime attempts channel presentation. After that delivery loop ends,
  including when a target failure or unexpected delivery exception stops part
  of the fanout, the runtime emits a terminal control signal. The signal proves
  that the durable turn is complete, not that every channel presented every
  segment. If any live notification is missed, the desktop reloads matching
  session history before it unlocks the exact turn.

## Main Flow

```text
User message
-> intent and tool routing
-> direct LLM / tool loop / orchestration render
-> canonical assistant answer text with optional internal bubble markers
-> backend segmentation parser
-> validated response plan
-> persist the complete segmented transcript and terminal turn state
-> attempt channel presentation
-> emit terminal control signal
-> reconcile desktop history when needed
```

Segmentation is deliberately placed after the main execution handler. This keeps
direct chat, function calling, and orchestration rendering on the same contract:
handlers produce `ExecutionResult.response_text`; presentation logic decides
whether that text is surfaced as one message or several messages.

## Model Responsibilities

### Main Model

The main model answers the user's request normally. When conversation rhythm is
enabled, it may use the internal marker `‖` to indicate chat-bubble boundaries.
The marker is not user-facing content and must never be explained to the user.

Recommended behavior:

- use the [conversation language](product-configuration/personas.md) for chat, recall and clarifications, preserving the original question for retrieval
- put the core answer early
- use compact semantic paragraphs when the task is substantive
- keep lightweight casual chat short
- never output JSON, message labels, or bubble metadata
- use `‖` only when the current turn genuinely benefits from multiple bubbles

### Backend Segmentation Parser

The parser is deterministic. It does not answer the user again and it does not
rewrite the reply. It only inspects the finished answer for the internal `‖`
marker and turns valid parts into visible message records.

Preferred contract:

- input: the canonical answer text, possibly containing `‖`
- output: two to six visible segments, plus computed delays
- no rewritten user-visible text during parsing

The backend reconstructs visible content by splitting the original answer. If
the split is invalid, empty, exceeds six segments, or targets protected
structure, the system falls back to one assistant message.

During parsing, the backend performs deterministic content-feature detection.
Code blocks, tables, command/config blocks, stack traces, and dense numbered or
bulleted lists bypass segmentation entirely. The backend does not try to
classify arbitrary prose as "technical" through keyword lists; semantic
technicality stays inside the main reply pacing prompt, where the model can
judge the whole user request and answer together.

Chat and compact panels pass the delivered text directly to the Markdown
renderer. A fenced example, including one labeled `md` or `markdown`, is
copyable source even when it contains headings, links, or lists.

When a split is rejected, the backend strips the internal marker before history,
memory, events, or external channels see the text. If the rejected split touched
protected line-oriented structure such as lists or code blocks, markers are
converted to line breaks so the original layout is preserved. Only marker
seams are trimmed. Spaces and tabs inside each part, including Markdown hard
breaks, are preserved.

Triggering is persona-aware inside the main-model prompt. Chatty or emotional
turns may naturally use more bubbles, while serious, task, analysis, and crisis
turns should usually stay as one message. The backend parser does not recompute
persona policy: it validates the model's semantic boundaries and computes delays
from segment length only. This keeps one owner for the language decision and
avoids treating conversational verbosity as typing speed.

## Prompt Interaction With Chat Scenario

The shared system instructions in the context assembler guide how much to say
in both preview and regular chat. They apply with either bubble setting and
across personas. The model uses the conversation to determine the scope of
the turn. There is no added classification call, length cap or truncation.

- In casual conversation, rely on shared context. A few words, a fragment
  or an emoji can convey a reaction without repeating the user's point,
  explaining common knowledge or forcing a joke, summary or follow-up.
  A plain emoji message is ordinary chat text. The controls below have
  separate delivery semantics.
- When someone is thinking aloud, the persona can take a position,
  express uncertainty or listen. Leave unstated facts and feelings open.
- Respect explicit requests for listening, advice or concrete work and take
  distress and safety needs seriously. Deliver requested drafts, explanations
  and technical work in full. Use authorized tools where available and require
  confirmation before reporting a successful action such as setting a reminder.

The renderer separately guides bubble placement. Splitting a message never
creates a requirement to add more content.

## Natural endings and reactions

The main chat model may end an already resolved exchange with exactly
`[[SILENT]]`, or acknowledge it with `[[REACT:emoji]]`, where `emoji` is one
Unicode emoji grapheme (including flags, skin tones and joined sequences).
These are whole-reply controls. Quoted examples and controls mixed with prose
remain ordinary text. Invalid standalone reactions fail validation rather than
silently dropping the turn. No keyword classifier or extra model call selects
these behaviors; questions, requests, deliverables and emotional disclosures
that need a response must still receive one.

Validated first-context answers and turns admitted for an explicit record
lookup or required personal fact check select the written-reply protocol.
The static prompt omits silence, reaction and sticker controls. Working
context retains the question and omits the sticker catalog. Simply making
a memory tool available or offering incidental context does not change the
reply protocol. This prompt preference adds no model call. Tool schemas,
permissions, ordinary chat controls and output parsing are unchanged.

Postprocessing resolves the selected user fact, owner, session and stored turn
before creating a sticker or building a response. An execution result cannot
redirect a reply to another turn. Fact-only handlers create no reply. All
presentations share one acceptance path. The client accepts only
`final_only`, `none` and `reaction_only` as surface modes. A UX plan can
decorate a turn but cannot generate assistant text. Streaming, received
interim messages and execution traces own progress. A non-message outcome
retires only that turn's transient placeholder. Plan cards, accepted replies
and other turns survive late events. Only a successful result may use
`none` or `reaction_only`. Partial, uncertain, blocked and failed outcomes
retain their visible receipt. Final and segmented delivery use the accepted
message rows. Completing a silent turn still closes its delivery and run.
Reactions update the original visible user message, session history version,
turn status and delivery state in a single transaction. A rejected update
leaves the turn open and publishes nothing. After acceptance the native
client receives one `turn_ux_plan` with `reaction_emoji` directly. Reload
reads the user message label. Silence and reactions create no assistant row,
no `agent_response` and no external text delivery intent. An ordinary emoji
message still uses the normal channel delivery path. History pagination,
status placement and message search share the display kinds defined in
`magi_chat_storage.relational_read.message_kinds`. Unknown kinds cannot take
a page slot or suppress a turn status.
Prepared attachments cannot be discarded by a silent or reaction-only control.
The streaming sink buffers a possible leading control until it can distinguish
it from prose; ordinary answers continue streaming normally. These choices are
available with either token streaming or natural reply rhythm.

The onboarding preview parses the buffered whole reply with the same expression
parser before segmenting it. The preview endpoint returns an empty `segments`
array for silence and adds `reaction_emoji` for a reaction on the incoming user
message. The client removes the typing placeholder in both cases, including
when a custom persona re-answers after an adjustment. Only visible dialogue
enters the next preview history. A plain emoji remains a text bubble. Invalid
expressions, unsupported sticker controls and empty provider output surface
as errors and stay out of history.

## Picture stickers

The main chat model receives the current user's saved sticker names and IDs in
working context. It can reply with exactly `[[STICKER:sticker_id]]` to send one
picture without text. Selection uses the main model and these descriptions;
there is no random supplement, extra vision selector or automatic collection.
Names are data, not prompt instructions. Questions and substantive responses
still take priority over a decorative sticker.

Users manage the library through the `chat_stickers` builtin tool: upload an image
using the existing composer, ask to save it with a descriptive name, then ask to
list or remove saved stickers as needed. Saving only accepts an attachment owned
by the current user in the active session. If the current request excludes
history, only an image uploaded in this turn may be saved. A missing principal
cannot access the sticker library. The existing composer vision
requirement still applies to uploads; choosing a previously saved sticker does
not require a vision-capable model. PNG, JPEG, WebP and GIF are supported, with
up to 64 images per user and 5 MiB per image. GIF bytes and animation are preserved.

Postprocessing validates the exact library ID and imports a copy into the current
turn's managed attachments. It persists and delivers one `assistant_final` with
empty text, a normal image attachment, and `sticker` metadata containing the ID
and name. No control text becomes visible or gets stored as spoken prose. The
normal authenticated attachment, ownership, history and delivery paths serve the
image. Missing IDs or unreadable images fail visibly through normal turn error
handling; they do not silently drop the reply. Sticker controls cannot discard
other prepared attachments or be combined with text/bubble markers.

Library files live under `data/resources/chat/stickers/<user-hash>/`, with an atomic
`index.json` and content-addressed images. Writes use the chat asset mutation
boundary. Source-chat deletion and orphan-session sweeps retain saved stickers;
removing a sticker retains copies already sent in messages. Global chat/content
clear removes both the library and ordinary message assets.

## Persistence Contract

`chat_turns` remains the owner of turn-level execution state and UX plan.

`chat_messages` may contain multiple visible assistant rows for the same
`turn_id` when rhythm segmentation is active. These rows use a rhythm-specific
message kind and carry a small payload with:

- segment index and count
- segment intent
- planned delay
- source segment IDs

The canonical full answer still feeds memory updates, runtime trace, and
assistant projection. The chat commit derives it from the ordered persisted
segments: the first segment ID is the stable source identity, and the non-empty
segment texts joined with newlines are the projection content. It must not be
reconstructed from notification events on the frontend.

All visible rhythm bubbles for one completed reply share that single canonical
memory source. Deleting any one bubble therefore removes the memory and derived
evidence for the whole reply, while the chat surface hides only the bubble the
user selected. Source resolution follows the persisted segment order and does
not depend on the first bubble remaining visible, so retries keep targeting the
same canonical reply.

Turn-scoped supporting metadata should appear only once across visible rhythm
segments. Recalled-memory references belong on the terminal segment so they act
as a footer for the whole assistant turn instead of repeating inside every
bubble. Code-delegation references follow the same rule: only the terminal
segment owns them, so reload and deletion see one durable owner rather than
duplicating the same code-task card under every bubble. The compact disclosure
sits directly below the terminal bubble rather than inside it, so short
conversational bubbles keep their natural height.

## Notification Failure Policy

The same delivery service resolves recipients before acceptance, publishes
native notifications and reads per-target outbound status afterwards.
A pinned recall plan remains authoritative. Streamed replies skip the
redundant native final notification. The persisted content is identical to
the content used for delivery.

For a multi-segment response the native channel stops after its first failure
or an unknown delivery error. The outbox already owns each external intent.
Each endpoint requires confirmation of the preceding segments in this turn.
A failed or unknown delivery cannot authorize an out-of-context tail. Other
endpoints proceed independently. Missing receipts cannot justify a second
`assistant_final` or hiding accepted messages. Clients can recover missed
native notifications from the transcript.

## Streaming Policy

Initial implementation should not stream segmented text.

When conversation rhythm is active:

- the main visible token stream is disabled for that turn, even if the streaming
  preference is otherwise enabled
- the frontend receives complete segment messages through normal chat message
  notifications

Future segment-level streaming may be added only after stream events carry a
stable segment identifier. Streaming by `turn_id` alone merges all chunks into a
single bubble and breaks the rhythm contract.

## MVP Scope

The first implementation supports:

- a visible Conversation-settings switch for enabling natural reply rhythm
- mutually exclusive rhythm and streaming preferences
- main-model prompt guidance for inline bubble markers
- deterministic marker parsing with strict validation and single-message fallback
- up to six visible assistant segments per turn
- complete-message notifications for each segment
- display-history support for rhythm segment messages

The MVP intentionally does not include:

- proactive conversation seeds
- detached presentation scheduling that survives restarts
- segment-level token streaming
- UI controls for rhythm intensity
- long-running cancellation of already persisted segments

## Follow-Up Architecture

Later phases should split execution completion from presentation completion:

- execution run: LLM/tool work is done and trace/memory can finalize
- presentation run: delayed visible segments may still be pending

A durable presentation scheduler can then cancel unsent segments when the user
speaks again, recover cleanly after restart, and expose user-facing controls for
concise, natural, or expressive rhythm.
