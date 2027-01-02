# AI Personality

[Product Configuration Guide](../product-configuration-guide.md)

Magi supports configurable assistant personality behavior.

## Brand artwork

The canonical Magi mark is `frontend/src/assets/magi-mark.svg`. Onboarding and
the repository README use this transparent, path-only vector source. It uses a
smooth, symmetric rounded silhouette while retaining the crescent-highlight eyes
and smile. The body and face use tangent-continuous curves through the cheeks
and chin; keep these clean curves instead of retracing irregular raster edges.
Keep the named body, face, eye, and smile paths editable for future persona artwork.

Native desktop bundles use the assets in `frontend/src-tauri/icons/`. After
editing the mark, run `node frontend/scripts/generate-macos-icons.mjs` from
the repository root with the frontend dependencies installed. Append `--check`
to verify the committed outputs without changing them. The script generates
two macOS assets from the same SVG.

- `icon.icns` keeps a light rounded background with transparent margins. The
  16 pt Finder list icon uses a slightly heavier outline and smile. Check the
  list and preview using an app bundle, since Finder scales the artwork.
- `tray-template-macos.png` is the 36 px template for the 18 pt menu bar item.
  The face interior must be transparent so the system tints only the outline,
  eyes and smile. Rebuild the desktop binary to pick up the embedded template.

Both languages use the same editable SVG avatars under
`backend/personalities/avatar/`. The four files in display order are
`sumen.svg`, `seven.svg`, `sichen.svg` and `echo.svg`. They share the canonical mark's exact head and
face outlines, with personality expressed through facial features and small
accessories. Keep the head-only proportions and black border consistent across
the series. Chat and sidebar persona images render without an added background
fill, so the transparent area outside the head shows the surrounding surface in
both themes. The Tux-themed hair clip credits the original penguin creator, Larry Ewing, in the
asset description and `ATTRIBUTION.txt` alongside the artwork.

Bundled avatar files are served by the existing public `/static/avatars` mount.
The two authored languages are synchronized together by preset key. Changing
a language does not install another identity. An edit to personality content makes the
selected configuration user-owned and future updates preserve it. Deleting
a builtin applies to both languages, including after a restart.

## Persona configuration

| Preset key | 中文 | English |
| --- | --- | --- |
| `xiaoman` | 小满 | May |
| `qihao` | 七号 | Seven |
| `sichen_studio` | 司辰 | Iris |
| `chichi` | 迟迟 | Cece |

The chat portrait rail uses the localized voice for cold-start lines and
observations. The presentation language participates in the portrait cache key
and publication check alongside audience, evidence, session and persona. A
language change does not rewrite profile evidence.

The picker preview, persona list, detail, greeting, opening fallback and proactive
task messages use the selected conversation language. With automatic mode the
center default provides an initial presentation. Device headers only affect
interface copy. A chat run captures its preference once for model guidance and
fixed replies such as a memory confirmation or a missing action receipt.
Automatic mode uses the message script for these fixed replies, falling back
to the center language for ambiguous input. It never changes the saved preference.
The editor pins the language it loaded. A name or card description applies to
that presentation. An avatar applies to both. These overrides survive a bundle
refresh while the original voice and translations keep receiving updates. The
name field offers a reset to the authored name. The editor flags other
mentions of the previous name so the user can review them. A pending draft
retains its original presentation and optimistic version across selection
changes. The opening introduction and the preset's leading self-reference
use the current name. A custom
persona can have the same paired opening and leading subject. Other mentions,
historical message text and evidence keep their original wording. Editing
personality content takes ownership of the selected version. Reordering keeps
both presentations. Display changes preserve ID, journal eligibility and first
contact progress.

The editor explains changes before saving. Changes to expression, scenario
behavior and relationship guidance keep the same identity and grounded
perspectives. A core edit keeps the relationship and shared events but starts
a new revision of the person's perspectives. Require explicit confirmation
for this change or for taking ownership of a translated preset. Reverting
the text later cannot resurrect earlier perspectives.

**Copy as new** starts an independent draft from the displayed version,
including unsaved fields and the avatar. It creates a new ID without
activating it or copying reference verification, trial messages, relationship
state, personal agreements, experiences, or thoughts. The original draft
remains available. Resolve a pending new draft before making another copy.
Owner knowledge stays subject to its own permissions. Boundaries that protect
the user across all personas also apply to the new person.

May is first and recommended by default. The knowledge-partner quick setup
selects Iris. Explicit choices take precedence. The older `sichen` preset
keeps its own identity. On upgrade, if two languages of one preset were
already installed, the active record, then an edited record, then the
unsuffixed record takes priority. The other remains an independent local
persona with its original history. No relationship is combined or discarded.

The durable architecture source of truth for persona runtime behavior is [Persona Runtime Architecture](../persona-runtime-architecture.md). Product configuration should treat persona as a structured behavior model rather than a single prompt-style filter.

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
- persona behavior is planned per turn by the Personality Layer before prompt rendering; final response prompts receive a byte-stable cached persona head (above `SYSTEM_PROMPT_CACHE_BOUNDARY`) plus the per-turn register, matched conditions and their guidance, serious clamps, relevant examples, closeness guidance, learned shared norms, and eligible session tone carryover in `working_context`
- onboarding persona preview reuses normal first-turn persona prompt assembly and reply rhythm for presets, generated and hand-written drafts; it omits tools and durable writes, while unavailable history, memory, relationship, and carryover inputs remain naturally empty
- ordinary low-performance persona expression should be valid most of the time; personality should usually appear through attention bias, judgment, and conversational stance rather than constant catchphrases
- a confirmed reference guides authoring only. The generated persona has its own stable registry ID, trial state and relationship history.
- public material is untrusted. Use the governed search and page-reading tools and show which claims came from those pages. Keep inferred traits and creative choices separate.
- final generation quality checks must run again after integration; known assistant-role framing or configuration-language leakage should receive one focused repair and must not be returned as a successful result if it remains
- analysis, worker, and tool-result rendering use task or analysis registers instead of inheriting casual-chat performance
- first-run persona setup should stay simpler than the full editor

### Writing or pasting a persona

Choose **Write or paste** during setup or in settings. Supply a name and up
to 12,000 characters of persona text. Plain text and Markdown both work.
Magi keeps the original text without parsing templates, generating a profile
or researching a reference. A trial sends the persona to the configured
chat model. Review pasted instructions before using them. They can influence
replies but cannot grant tool or memory permissions.

While authoring, switching methods preserves the separate drafts. Saving
keeps only the selected draft. Use a copy to keep both versions. Edit a
saved freeform persona directly and try it again. A display name change
does not rewrite names in the text.

### Assisted creation

First-run and settings creation share one description, source confirmation, language and generation workflow. A new persona in settings can also be authored field by field. Generating or clearing a pending description re-enables saving the form once its content is valid. A confirmed reference and the available source details remain inspectable on the generated draft. A disabled research preference hides the refresh action.

For registry writes, the optional `meta` object must use a text group and a signed
64-bit integer order. Invalid metadata is rejected before it can change the
persona list. The desktop client only sends sort positions it can represent
exactly.

A blank creation form has no placeholder name and sends no existing configuration.
A new draft tracks fields edited by the user, treating each list as one field.
Only these choices inform subsequent generation, and they take priority over
the returned values. The other fields remain open to regeneration. Clearing a
pending description preserves the last accepted config and its reference dossier.

### Creating from a reference

Start from a description or choose the reference manually in onboarding or
settings. The configured model receives the description. Web research is a
separate choice. Review the suggested person, character or account, including
the work, version, alternate spellings and public clues. Short handles can
describe several people or even a mood. Ambiguous matches require a choice.
Changing the subject clears the previous links and verification. If a match
changes during lookup, select a candidate or edit the clues before proceeding.

Choose who to create and review the traits you want to keep. The initial
description can prefill an editable phrase from your own words. This field
guides the draft and stays out of public lookup queries.

| Reference | Default | Other choices |
| --- | --- | --- |
| Fictional character | The character in everyday life, beginning a new relationship | A new person inspired by the character, or close adherence to the verified work |
| Public figure | An independent person inspired by selected traits | An independent identity with a closely researched public style |
| Private acquaintance | Only the characteristics you supply, with no web research | No additional direction |

An inspired person has a distinct name. Even one borrowed quality can inspire
original preferences and choices in other areas of life. Specify any aspects
you want left open in the description or additional constraints. Expression
defaults to balanced. Use more settings to adjust how visibly it comes
through. Avoid entering private information in public lookup fields.

With lookup enabled, supply up to four public page URLs. The review separates
search availability from each link's read status. A blocked discovery service
can still leave useful supplied pages. When verification cannot establish a
match, add a better link, edit the selection, use only the description or
switch to an original creation. Choosing only the description keeps your
chosen direction and skips both web research and preparation of a profile
from model knowledge. Faithful
generation requires enough verified behavioral evidence and cannot use this
shortcut.

The reference panel on a draft and on a saved persona shows the initial
generation evidence, brief excerpts, limited or event-specific claims, unknowns,
conflicts, model suggestions and examples of the resulting adaptation.
The draft can show how a preference affects ordinary choices and when the
reaction might change. These are the new persona's traits. A successful
identity check alone says nothing about long-term behavior.
Changes made afterwards do not rewrite the initial evidence. Refresh requires
lookup permission. See [the runtime contract](../persona-runtime-architecture.md)
for research gates and persistence.

### Editing a custom personality

The custom personality editor exposes a streamlined, plain-language form:

- basic profile (name, card summary description, avatar)
- identity core (identity statement, likes, dislikes, attention biases) and baseline voice (`idiolect`)
- registers for `chat`, `analysis`, `task`, `emotional`, and `crisis` turns with optional block-based examples. Only relevant examples are selected per turn
- `situational_shifts` (`when`, `shift`, `serious_clamp` toggle) combining scenario shifts and serious-moment style restraint
- spoiler-gated `closeness_growth` (`familiar`, `close`, optional `turning_point`) without numeric thresholds or modifier tables
- appearance prompt (image-generation only)

### Trying an edit

Switch between **Edit** and **Try chatting** without publishing or activating
the draft. Enter a message or use a suggested starting point. Changing the
relationship stage or situation starts a separate trial. Simulated stages
exercise the authored behavior without fabricating shared experiences.

**First contact** is the default. An existing persona also offers **Current
relationship**. The read-only notice names the saved identity whose relevant
memories can reach the configured chat model. This mode shows the actual
stage after the first answer. Changing the core keeps agreements and shared
history while excluding earlier reflections. A new persona or an unsaved
copy has no access to the source relationship. No trial counts toward growth,
writes to memory, creates a chat session or runs tools.

Only the selected private branch can continue. A memory clear, permission
change, stale authorization or runtime switch invalidates it. A failed
authorization never silently retries with another mode. The form stays
separate. A current-relationship adjustment receives the draft, the active
register and the user's editing instruction. The trial transcript is
excluded from the adjustment call. The re-answer independently checks
access to the relationship again.

After editing, retry the last message. A saved version can also answer that
same message. Only the selected reply enters the next turn. Selecting a
different reply restores its draft too. Another sample with no edits shows
ordinary variation. An unchanged model input is reported explicitly. Undo
restores successive edits and the set of manually authored fields in a new
draft. The trial transcript, comparisons and undo history are in memory only,
separate from resumable form data. Closing the editor drops the transcript.
The selected provider receives the request and may charge for model usage.

**Fine-tune this reply** takes an editing instruction separately from the
conversation. It proposes a change in voice, behavior for the active
register, or both. The editor previews the same turn and shows the exact
field changes before adoption. A failed re-answer leaves both the draft and
the selected answer intact. Applying the proposal is one undoable local
edit. Saving remains explicit.

On the persona page, saved personas also expose **Relationship & Shared Norms** (`GET /api/personas/{persona_id}/relationship`, `DELETE /api/personas/{persona_id}/relationship/norms/{norm_id}`), displaying the system-managed closeness stage (`Initial` / `Familiar` / `Close`), interaction counts and active days, and learned shared norms that the user can remove individually. Each complete, unambiguous user statement nominated by the observer has a separate relationship slot, independent of the three ordinary observations per batch. Boundaries are retained independently of the five most recent `style` and `shared_moment` entries. The management view lists all retained boundaries. The chat display budget never deletes one.

### Feedback during a conversation

[Feedback on one reply](chat-and-agents.md#feedback-on-one-reply) guides the
next response to the selected bubble. **Just this time** takes precedence
even when the text mentions future conversations. A one-off correction also
stays local when a broader option is selected.

**With this persona** and **All personas** submit a possible agreement or
communication preference for review. The reply should apply the correction
in the moment without promising future behavior. A conversational
acknowledgement does not confirm that anything was saved.

### Scope and changes to relationship boundaries

- The observer works on accepted user messages. Only a complete, directly grounded statement within the observer's 1,600-character window can establish a norm. Laughter, a worker update, a quoted demand or the assistant's own words cannot grant permission.
- Playful invitations, habits and shared stories belong to one user and one persona. A short, explicit prohibition for all personas or a standalone protection against mockery or disclosure can also constrain the same user's other personas. Those recipients receive only the protective clause. Inspect and remove it on the originating persona.
- “Today” and “tonight” run through the current local calendar day, including unsolicited contact in a new session. “This chat” and vague recent limits apply only within the source session for at most seven calendar days. A single-reply request stays local. If the observer proposes a day or session limit that the host cannot verify, the rule is skipped. Temporary changes leave the longer rule intact.
- A new explicit permission or prohibition changes the same action under the same conditions. A more specific exception keeps its own wording and leaves the broader rule in place. A user can also withdraw an exact statement with `撤销约定：<原话>` or `Revoke: <original statement>`. Where wording cannot identify the intended rule unambiguously, use the delete control.
- Removing a norm prevents previously accepted turns from recreating it. A later independent statement can establish a fresh rule. Removing the original conversation or forgetting a source also withdraws its confirmations, and only surviving independent evidence can preserve a norm. Deleting a norm alone leaves the original chat intact.

## Persona runtime settings & thinking

Personality settings organize runtime switches into two clear groups:

1. **Thinking and interaction** — **Reflect in the background** and **Share thoughts proactively**, both off by default. Enabling reflection explains that already memory-eligible conversations and sources are sent to the configured background model and consume usage. The advanced limit is 1–12 reflection attempts per day, default 2; source management and model usage link to their existing surfaces. Changing notification permission does not enable either feature.
2. **Relationship growth & session tone** — two independent switches piggybacking on the existing post-turn batch understanding pass (no extra ordinary-turn model call):
   - **Relationship memory & closeness** (`state_memory_enabled`): tracks interaction counts, active days, closeness progression (`initial` → `familiar` → `close`), and learned shared norms.
   - **Session tone carryover** (`state_transition_enabled`): briefly carries over a shifted intra-session conversational tone (`engaged`, `playful`, `gentle`, `guarded`, `focused`) for 1–3 turns (30-minute idle expiry, automatically suppressed in serious or crisis turns). Can be enabled or disabled independently of `state_memory_enabled`.

The corresponding runtime settings are `agent.personality.enable_state_memory`
and `agent.personality.enable_state_transition`. Turning either off stops using
and updating the corresponding state. Use the deletion controls to remove
existing records, including while learning is off.

Recent thoughts opens Thinking settings through the settings dialog navigation;
the model-usage shortcut selects the statistics section in the same dialog.
Section changes preserve unsaved configuration and leave the underlying page
unchanged. Settings has no standalone `/settings` route.

The persona page shows **Recent thoughts** with perspective, reflection and open
question labels. Users can inspect evidence, stop using an interpretation, or carry
it into a chat draft after selecting that persona. Evidence distinguishes
your messages from persona replies in chronological order. The persona can
select whole short messages, including the question and your correction.
Longer or mixed messages require exact passages. Pasted conversation blocks
and code are excluded from the text offered as your own words. Feedback on one
reply bubble shows just that bubble. Discussion drafts quote the thought
separately from your own text and remain editable. Recent thoughts require
review of the evidence and who said or experienced what, including in the
title. An adjacent question or correction can change how a quote is read.
For example, an answer to a request for a line to edit may describe the
speaker in that line. It does not establish the same fact about you.
Thoughts approved before these checks stay hidden. Original conversations and
dismissed topics are preserved. A successful run can produce no eligible thoughts. A failed run
is distinguished from no material. No unread badges are generated
for internal thoughts. Application-only sharing observes its own daily limit and
never changes explicitly requested reminder behavior.
While chat stays visible and idle, an empty sharing check is retried every 30
seconds so newly available thoughts or newly enabled sharing do not require a
page reload. These reads do not invoke a model. Returning from a hidden page
starts a new 30-second idle period; unrelated notification changes do not remove
a displayed thought. Memory, persona, configuration and maintenance changes
still withdraw the displayed interpretation conservatively.
