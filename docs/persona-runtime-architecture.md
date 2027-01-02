# Persona Runtime Architecture

## Purpose

This document is the durable architecture source of truth for Magi's persona runtime redesign.

It defines how persona config, long-term closeness, learned shared norms, session tone carryover, conversation register, and per-turn situational shifts become one concrete prompt plan for a model call.

The redesign intentionally removes the old tag-style personality model where every reply receives the same strong style filter, as well as the over-fragmented trigger/quiet-hour/layer-modifier/numeric-mood machinery. No compatibility path is required for retired persona schemas; implementation migrates presets, databases, editor surfaces, prompt assembly, and tests directly to the lean model described here.

Read this with:

- [Layered Agent Architecture](./layered-agent-architecture.md) for ownership boundaries
- [Task-Agent Runtime Architecture](./task-agent-runtime-architecture.md) for chat execution flow
- [Product Configuration Guide](./product-configuration-guide.md) for user-facing configuration expectations

## Design Thesis

Persona is not a permanent output filter.

A believable persona should have a recognizable everyday voice, stable preferences, attention patterns, and relationship-specific reactions. Strong performance should appear when the situation activates it, not on every turn. Low performance intensity must not erase directness, dry humor, or social temperament.

The core rule is:

```text
Persona = stable identity + recognizable idiolect + register selection
        + situational shifts (with serious clamps) + closeness growth + shared norms
        + brief session tone carryover
```

The runtime produces a bounded `PersonaTurnPlan` rather than a full menu of persona states. Hard requirements (crisis, focused task work, explicit seriousness, and serious-clamp situational shifts) are enforced before rendering; non-clamped situational shifts remain conditional cues until the reply model interprets the actual conversation in the same call.

## Ownership

Persona runtime belongs to L9, the Personality Layer.

The Personality Layer owns:

- persona schema and preset loading
- active persona closeness progression (`initial` → `familiar` → `close`) and user-visible shared norms (`relationship_norms` in `growth_memory.db`)
- per-`(persona_id, session_id)` ephemeral session micro-state carryover (`session_micro_states` in `emotional_state.db`)
- situational shift definitions (`when`, `shift`, `serious_clamp`) and runtime matching
- `PersonaTurnPlanner`, which converts persona config plus runtime signals into a per-turn behavior plan

The Context Layer owns prompt-context assembly and rendering. It consumes the plan from L9; it does not classify register, match situational shifts, or reinterpret closeness or carryover state.

The Agent Runtime owns execution coordination. It provides typed admission,
resolved capabilities, execution preset, conversation history, `session_id`, and the current
user message; it does not know persona-specific shift semantics.

Post-processing owns future-state updates after a response is emitted. Piggybacking on the existing post-turn batch LLM understanding call (zero extra ordinary-turn LLM calls), it updates relationship counters/milestones, upserts grounded relationship norms (with an independent slot for each accepted user statement), and optionally records a 1–3 turn session micro-state (`engaged` | `playful` | `gentle` | `guarded` | `focused`, 30-minute idle expiry); it does not decide what persona state the already emitted response should have used. Satisfaction remains a shared analysis signal, but it is not collected into a separate behavior-profile store. Prompt behavior uses the persona turn plan and governed L4 task preferences; it does not consume inferred task-interaction statistics. The [task default contract](memory-system/procedures.md#user-task-defaults) keeps recurring task instructions separate from relationship norms. Only the host can accept a literal user instruction or its withdrawal. The observer supplies no paraphrase or polarity.
The post-turn observer can propose task defaults and persona relationship
changes. Only a complete user statement with an exact evidence match can
authorize an observation, including on replay. Quotes, code, pasted dialogue,
worker messages and task outcomes cannot establish a convention, change trust
or create a task default. Personal facts and tastes belong to the independent
L1 to L2 Claim pipeline. An observer cannot create a global profile or use a
turn ID as an evidence event.

## Runtime Flow

```mermaid
flowchart TD
    U["User message"] --> D["Deterministic turn admission"]
    D --> K["Capability resolution"]
    K --> A["ContextAssemblyService"]
    C["Active persona config"] --> P
    S["Closeness + shared norms + session carryover"] --> P
    U --> P["PersonaTurnPlanner (L9)"]
    K --> P
    P --> T["PersonaTurnPlan"]
    T --> A
    M["Memory, profile, runtime, attachments, tools"] --> A
    A --> X["PromptContextRenderer"]
    X --> L["LLM call"]
    L --> O["Assistant response"]
    O --> Q["Post-process batch understanding"]
    Q --> S
```

The important boundary is that `PersonaTurnPlanner` is the only component that
interprets persona behavior configuration for a turn. It is a local planning
step inside context assembly, not an execution router and not an extra LLM call.

## Core Persona Axes And Runtime Modulators

### 1. Identity Core

Identity core defines who the persona is and what remains stable across all situations.

It should describe worldview, values, durable preferences, and attention habits. It should not be written as a reply style checklist.

For example, a persona like Seven is not primarily "someone who always uses internet slang". The stable identity is closer to:

```text
Seven distrusts empty systems, marketing narratives, and false consensus.
She tends to inspect hidden assumptions before giving advice.
She is direct, technically sharp, defensive with strangers, and protective when trust is earned.
```

### 2. Idiolect

Idiolect is the persona's stable language fingerprint. It remains available in ordinary, technical, and emotional exchanges; performance limits reduce embellishment rather than replacing it with a generic assistant voice.

It can include:

- sentence rhythm
- preferred directness
- common structural habits
- available vocabulary
- avoided phrases
- lightweight verbal quirks

Vocabulary lists are ammunition, not quotas. A config may say a persona can use certain words, but it must not force those words into every reply.

### 3. Register

Register is the communication mode for the current turn.

Magi supports five core registers:

| Register | Trigger source | Behavior |
|---|---|---|
| `task` | Clear user task, tool execution, code/debug work | Solve first; persona stays low intensity. |
| `chat` | Open-ended chat, light opinion, small talk | Shorter, more conversational, more room for personality. |
| `analysis` | Architecture, comparison, planning, synthesis | Structured reasoning; clear point of view; personality stays controlled. |
| `emotional` | User vulnerability, fatigue, frustration, or support needs | Lower sarcasm; increase steadiness and care. |
| `crisis` | Safety, privacy, security, urgent risk | No performance; short, concrete instructions. |

The planner follows the runtime scenario, task category and selected tools for focused work. A topic word alone does not add a work or analysis register to chat. Ordinary conversation presents the authored chat and emotional registers together when available. The reply model chooses the tone from context in the same generation call. A seriousness request rules out jokes without forcing technical analysis.

### 4. Situational Shifts (Unified Triggers & Serious Clamps)

Situational shifts unify scenario reactions and restraint rules into a single human-readable list (`situational_shifts`):

```json
{
  "when": "User hits a production incident, urgent deadline, or explicit crisis",
  "shift": "Drop banter and theatricality immediately; give direct, verifiable steps first.",
  "serious_clamp": true
}
```

- When `serious_clamp: false`, a matched shift acts as a conditional tone/focus cue (for example, opening up on a favorite topic, pushing back on hollow buzzwords, or slowing down for late-night conversation).
- When `serious_clamp: true`, a matched shift constrains banter, sarcasm, and performance so clarity or steady support takes priority.
- The planner retrieves at most two soft suggestions by evidence in the condition itself. Broad topic categories cannot activate them. Each suggestion retains its original condition, never increases performance intensity and is suppressed during tool use, an incident or explicitly serious conversation.
- A confirmed incident can activate matching safety clamps directly. Other matched clamps are conditional. The model never receives the full list.

### Modulator A: Closeness Growth & Shared Norms

Long-term relationship depth uses two complementary layers controlled by `state_memory_enabled`:

1. **Author-defined `closeness_growth`** (natural language, no numeric thresholds or modifier tables in persona JSON):
   - `familiar`: subtle shifts once the persona and user have interacted regularly
   - `close`: subtle shifts after sustained high-trust interaction
   - `turning_point` (optional): describes the kind of genuine moment that can accelerate progression via the `"closeness_turning_point"` milestone
   - A relationship turning point belongs to one (persona, user) pair. It stores source identities and a non-quoted description. Forgetting its last supporting source revokes the turning point in both chat and the relationship card.
   - The system automatically computes the active stage (`initial` → `familiar` → `close`) in `resolve_closeness_stage()` from persisted `trust_level`, `total_interactions`, active days, and optional turning-point milestone.
   - Runtime bootstrap connects source forgetting to the persona and task stores before
     memory recovery starts. A failed cleanup stays retryable under the same durable
     forget operation.

2. **Dynamic `relationship_norms`** in `growth_memory.db`
   - The batch observer can nominate one relationship norm per accepted user turn independently of the three ordinary observations. The observer identifies an explicit convention and its duration. Its single verbatim evidence field is also the content. The host requires the entire accepted user utterance within 1,600 characters, validates scope again on replay, and prioritizes explicit boundaries. A one-reply proposal, an opt-out or a lifetime that disagrees with the enforceable day or session boundary cannot create a rule. A private convention cannot also enter the general preference path through this observer.
   - A user and persona retain all boundaries plus up to five `style` or `shared_moment` items. The prompt can display five, selected from currently governed candidates. A compact protective clause may cross personas for the same user. Invitations, anecdotes and quotes remain private to the pair. See [scope, expiry and editing](./product-configuration/personas.md#scope-and-changes-to-relationship-boundaries).
   - Acceptance time orders scoped replacements. Independent confirmations retain their source identities and wording. Source withdrawal reprojects surviving confirmations. Removing a rule leaves replay barriers without its text. Users can inspect or delete rules on the originating Persona page via `GET /api/personas/{persona_id}/relationship` and `DELETE /api/personas/{persona_id}/relationship/norms/{norm_id}`.

### Reply feedback and learning scope

The [reply feedback contract](./client-server-contract.md#feedback-on-a-chat-reply)
binds a user's own words to a single assistant bubble. Each post-turn claim
reads the accepted scope from chat storage before analyzing new or frozen
batches. A retry never derives authority from a model response.

- `turn` affects the current exchange. The transcript remains visible. Neither
  the feedback nor its acknowledgement can train the observer or journal.
  Only the committed receipt selects this scope. A reaction in ordinary
  conversation can affect satisfaction while independent evidence in the
  same message remains available for review.
- `relationship` permits only an explicit, self-contained shared norm from the
  complete user message. Ambiguous references cannot borrow a meaning from the
  assistant. Session and date qualifiers still apply. The observer cannot project
  the feedback into L0 constraints, trust, milestones, user profiles or task
  preferences. Even protective clauses stay with the selected persona. Other
  personas can use only independently shareable confirmations.
- `user` goes through [reviewed L2 communication choices](./memory-system/grounded-claims.md).
  The post-turn observer cannot write a second copy. Neither durable scope
  changes the persona definition, enrolls the user in background reflection or
  turns a single rating into a general character trait.

An explicit request to wait for advice stays conditional. The reply model
sees the intact preference and applies it in context. A direct request for
help or a draft can satisfy that condition. Reported speech, quoted requests,
and refusals need their original context. A standalone timing preference can
be selected across topics even if the observer called it a style. Selection
never deletes a preference based on question wording, expands the audience,
or lifts a separate privacy or contact limit.

An agreement rests on its explicit user statement. It is rechecked against
live source evidence and withdrawn through the existing relationship store.
A self-review that depends on the response also requires the exact original
bubble. Its separate validity requirements are described below.

### Modulator B: Session Micro-State Carryover

Instead of persistent numeric mood/energy/stress dashboards (`EmotionalStateEngine`, now retired), Magi uses lightweight **session micro-state carryover** controlled independently by `state_transition_enabled`:

- Persisted in `session_micro_states` (`emotional_state.db`), strictly scoped to `(persona_id, session_id)` so emotional momentum never bleeds across unrelated sessions or personas.
- Bounded to five natural states: `engaged`, `playful`, `gentle`, `guarded`, `focused`.
- Each active entry carries source references for the shift that produced its reason, a short TTL (`1–3` turns, decremented each turn), and a `30`-minute idle expiry.
- Outcomes in one batch publish atomically in acceptance order. An empty state retains its ordering watermark and no reason text. Source forgetting withdraws the originating reason; forgetting a session removes its state.
- Emitted opportunistically inside the existing post-turn batch LLM analyzer (`session_micro_state`) with zero extra LLM calls; stays `null` on ordinary turns.
- Crisis, explicit seriousness, and a `serious_clamp` situational shift suppress all carryover. Tool use and task or analysis registers may retain only a focused tone, without its previous topic or reason.

## PersonaTurnPlan Contract

`PersonaTurnPlan` is the runtime output of the Personality Layer for one model call.

Minimum shape:

```json
{
  "register": "analysis",
  "hard_clamp": false,
  "serious_clamp_active": false,
  "active_shifts": [
    {
      "when": "User discusses architecture or trade-offs",
      "shift": "Give sharper judgment and cut filler while keeping humor light.",
      "serious_clamp": false
    }
  ],
  "closeness_stage": "familiar",
  "closeness_guidance": "More relaxed shorthand and plain honesty; less guardedness.",
  "shared_norms": [
    "[style] Skip pleasantries when debugging together"
  ],
  "session_carryover": "engaged (Just had a lively back-and-forth on architecture)",
  "selected_examples": ["analysis_domain_1"]
}
```

The plan should be traceable for debugging, but its internal reasons should not be exposed to the user unless a developer/debug surface explicitly asks for them.

## Register And Situational Shift Classification

Persona classification is owned by `PersonaTurnPlanner`. It derives the current
register, matched situational shifts, closeness stage guidance, shared norms,
and eligible session carryover from typed turn/runtime signals and persona configuration. It is not part of a shared
semantic pre-router and must not emit execution profiles, tool selections,
graph shapes, or reasoning depth.

This boundary avoids an extra ordinary-turn LLM call and prevents persona
judgment from becoming an execution gate. The main model still receives the
resulting behavior plan in its system context and decides how to answer or use
tools inside the unified run.

Hard clamps should be sparse, deterministic, and generic:

- a reported safety or privacy incident (including a compromised account) forces `crisis` and suppresses session carryover
- direct imperative clauses such as "be serious" or "别开玩笑" activate `serious_clamp_active` and suppress session carryover; isolated words such as "认真" or "serious" do not
- conceptual security questions and resource leaks alone do not force a crisis register
- focused task/tool work may keep the focused tone. The prior topic stays out of the working prompt

Everything persona-specific should come from config, not code.

Soft situational shifts are conditional candidates. The ordinary pair of registers shares one example budget. The reply model applies them only when the full context matches, distinguishing playful complaints from genuine distress. Explicit seriousness does not force an emotional-support turn into technical analysis. Focused work and crisis clamps remain mandatory. This uses the existing reply call, not an additional classifier.

The planner inspects all configured `situational_shifts`. The final
reply prompt receives at most two matching soft shifts in declaration order.
A direct condition match is sufficient. Otherwise local segmentation looks
for two distinct content words or one shared word also present in the
persona's authored attention biases. The lexical check uses at most 1,024
characters per input. Repeated words and overlapping character fragments do
not count twice. Tool execution, focused work, crisis and explicit seriousness
suppress optional shifts. The planner still checks all protective clamps
independently, including after the soft budget is full.

## Prompt Rendering Contract

The rendered prompt layers are shaped from a plan, not from raw persona config, and split across `SYSTEM_PROMPT_CACHE_BOUNDARY` by lifecycle so prompt caching stays hot across turns:

1. **Cached system head (above `SYSTEM_PROMPT_CACHE_BOUNDARY`, byte-stable across turns)** — aligned with the persona's static language (CJK headings/boundaries for CJK personas, English for non-CJK personas):

```text
# 基本设定 / # System Definition
## 核心底线 / ## Core Truths & Boundaries
# 角色：{name} / # Persona: {name}
## 说话方式 / ## Baseline Voice
## 回应与气泡 / ## Chat Response Choices
# Tool Use Guidance
```

2. **Per-turn `working_context` (below `SYSTEM_PROMPT_CACHE_BOUNDARY`)** — memory, journal, recent life brief, user understanding, attachments, and then the compact per-turn persona steer placed **last** so it sits closest to the user's message:

```text
# 本轮指引 / # Persona Turn Steer
  - current register (or hard-clamped register / bounded candidate list)
  - serious clamp notice                         (when serious_clamp_active is true)
## 情境微调 / ## Situational Shifts              (only matched shifts for this turn)
## 熟络程度 / ## Closeness Guidance              (only when familiar/close guidance is present)
## 共同默契 / ## Shared Norms                    (up to 5 user-visible learned norms)
## 会话余温 / ## Session Tone Carryover          (1 line when active and not clamped)
## 近期背景线索 / ## Recent User Context Cue     (when present)
## 本轮相关示例 / ## Relevant Persona Examples   (0-2 relevant user-cue matches)
  - reply pacing hint (when conversation rhythm is enabled)
```

Memory, user profile, runtime system data, attachments, and tool guidance remain Context Layer sections outside the persona behavior plan.

Do not render:

- the full situational shift library into the final response prompt
- internal runtime labels (`Situation Strength`, `Persona Intensity: X/3`, deterministic fallback notices) or empty `initial`/`surface` placeholders
- raw mood/energy/stress numbers or synthetic state dashboards
- legacy `Contextual Behavior Protocol` blocks that ask the model to detect transitions itself
- tone overrides that replace baseline identity wholesale

## Post-Processing Contract

After the response is emitted, post-processing updates future state inside the shared post-turn batch understanding pass:

- relationship trust, interaction counts, and active-day progression (`state_memory_enabled`)
- turning-point milestone detection (`closeness_turning_point`) and dynamic `relationship_norms` upsert (`state_memory_enabled`)
- optional session micro-state carryover (`session_micro_states`, 1–3 turn TTL, 30-min idle expiry, scoped to `(persona_id, session_id)`) (`state_transition_enabled`)
- satisfaction and engagement signals

The shared model call counts toward the daily background memory token budget. When
that budget is exhausted, the chat outbox keeps the accepted turns and completed
effects until the next local midnight, including across a restart. The deferral
preserves the batch's retry allowance. A missing model or empty analysis follows
the ordinary failed-attempt policy.

The runtime reads two independent switches. `agent.personality.enable_state_memory`
controls relationship reads, learning and milestones, including first use and
persona switches. The first-contact opening receipt only prevents duplicate
onboarding. Only the batch's configured milestone keys can establish a
relationship turning point. The host freezes the authored conditions with
the accepted analysis and checks the keys again on replay. The corresponding
source must be an ordinary, authored chat turn. Observer signals can change
trust or propose a shared norm but cannot declare milestones. Post-turn persistence takes the
analysis and source references without an additional copy of the raw user
message. `agent.personality.enable_state_transition` controls reading and
updating short-lived tone. Both stores remain accessible for explicit
deletion when learning is off. A persona switch replaces the active store
handles and preserves the owners of in-flight reads and writes.

Post-processing must not be the primary mechanism for choosing the persona mode of the response that already happened.

## Target Persona Schema

The unified persona config schema is:

```json
{
  "name": "",
  "avatar": "",
  "description": "",
  "appearance_prompt": "",
  "identity_core": {
    "identity_statement": "",
    "values_loved": [],
    "values_rejected": [],
    "attention_biases": []
  },
  "idiolect": {
    "sentence_style": "",
    "vocab_available": [],
    "vocab_avoided": [],
    "structural_quirks": [],
    "chattiness": 0.5
  },
  "registers": {
    "chat": {},
    "analysis": {},
    "task": {},
    "emotional": {},
    "crisis": {}
  },
  "situational_shifts": [
    {
      "when": "",
      "shift": "",
      "serious_clamp": false
    }
  ],
  "closeness_growth": {
    "familiar": "",
    "close": "",
    "turning_point": ""
  },
  "interim_lines": {},
  "bootstrap": null
}
```

Required fields for a structured custom persona:

1. name and one-sentence identity statement
2. loved/rejected values
3. baseline sentence style
4. default `chat` register behavior

Recommended fields for stable behavior:

- attention biases
- task, analysis, emotional, and crisis registers
- situational shifts including at least one `serious_clamp: true` entry
- optional `closeness_growth` (`familiar`, `close`, optional `turning_point`)
- optional, concise examples for a specific cue when the author needs them
- first-meeting `bootstrap` guidance

### Freeform authoring

An explicit `identity_core.prompt_mode = "freeform"` selects one user-authored
text. It requires a name and a nonblank `identity_core.identity_statement` of
at most 12,000 Unicode code points. Omit the marker for structured personas.
Missing fields never select a mode. The registry preserves the text including
whitespace. Card and appearance metadata remain independent. Empty editor
scaffolding is allowed, but populated voice, values, registers, examples,
shifts, growth, interim lines and bootstrap cannot be layered onto this
text. New hand-written drafts do not inherit research from another draft.
Existing linked references retain the registry's public identity checks.
Generation and adjustment accept structured drafts only and cannot create
or switch to freeform mode.

Preview and chat put the same framed text in the stable persona slot.
Only host cache and persona delimiters are escaped at rendering time.
Examples stay within the text and never become history messages. The host
still assembles core rules, response protocols, language, authorized context
and tools. The frame describes the intended scope to the model. Actual
permission checks stay outside the model. First contact, outreach and the
portrait voice use the same framing with their own task instructions.

Editing the text changes the authored identity revision under the existing
journal rules. Renaming leaves the text untouched. Copying creates a separate
identity. The trial remains isolated from durable relationship state.

## Frontend Configuration Model

The personality editor exposes the unified schema in plain user-language sections without internal key-value modifier tables or numeric thresholds:

- `Basic Profile`: name, card summary description, and avatar
- `Personality Core`: identity statement, likes, dislikes, attention biases
- `Voice`: sentence style, available vocabulary, avoided vocabulary, structural quirks
- `Conversation Modes`: chat, analysis, task, emotional, and crisis registers with block-based `[User: ...]` few-shot examples
- `Situational Shifts`: list of `{ when, shift, serious_clamp }` cards with an explicit toggle for serious-moment style clamping
- `Closeness Growth`: spoiler-gated collapsible section (requiring explicit confirmation before reveal) with three plain-language fields (`familiar`, `close`, optional `turning_point`)
- `Appearance Prompt`: English portrait prompt for image generation only

On the Persona detail page, saved personas also render a **Relationship & Shared Norms** card (`PersonaRelationshipCard`) alongside **Recent thoughts**, showing the current system-managed closeness stage (`Initial` / `Familiar` / `Close`), interaction count and active days, optional turning-point badge, and the active learned shared norms (`style`, `boundary`, `shared_moment`) with one-click deletion.

The top-level `description` is selector and card summary text, not a second identity field. Runtime identity comes from `identity_core.identity_statement`. Register examples are edited as block-based few-shot templates, with one short user turn and one AI turn per block separated by blank lines.

Each optional example uses `[User: ...]`, a newline, and a good reply. The system head caches identity and voice without demonstrations. Per-turn `selected_examples` compares only the user cue with the current message. Up to two normalized exact matches or token Dice matches of at least 0.5 enter `working_context` in descending relevance order with ties in declaration order. Malformed and unrelated examples stay out. Examples illustrate voice and never establish shared history.

Generation and planning share the single-pair parser. Generated examples may
normalize an explicit pair's formatting. A reply without a cue is discarded
without guessing the prompt. Manual edits keep their original text.
For offline review, `context.persona_diagnostics.inspect_persona_prompt`
compares the projected configuration, plan and assembled layers. It returns
only counts and presence flags. No chat content is logged and this check adds
no processing to the reply path.

Shared conversation rules enforce truthfulness, privacy, task completeness, and explicit user needs. They do not prescribe one emotional response or a hard conversational length for every persona. Ambiguous complaints can invite practical help, humor, or listening according to the persona and context. Relationship depth and session carryover never unlock honesty or reduce task reliability. Fictional backstory does not establish real activities or shared memories.

The chat agent captures the center conversation preference on entry to the
execution scope. It passes the snapshot into prompt assembly and binds the
language for fixed catalog replies only for this run. On exit the surrounding
interface locale is restored. Standalone chat assembly captures its own
preference before its first lookup. Onboarding preview supplies the unsaved
choice for both model replies and action receipts. Editor trials use the
center's current preference for replies and the draft's language for
adjustments. The Personality Layer
selects an authored resource and retains both names for a bilingual preset.
Automatic mode uses the center fallback for a stable presentation (the preview
locale during setup). The model follows the user's conversational language in
context. Explicit requests for this turn and applicable relationship agreements
take precedence. An acknowledgment, quote, code fragment or the requested
language of an artifact alone does not change the conversation preference.
These instructions live in the per-turn working context. Nothing writes a
detected language to the registry, memory or settings. Custom profiles keep
their authored identity. Non-chat jobs retain their own output contracts.

The normal reply prompt has no permanent generic dialogue demonstrations. Segmentation has one compact format hint when conversation rhythm is enabled. First-contact openings use identity, idiolect, first-contact instructions, and governed context without borrowing chat examples.

Both bundles offer the same four perspectives in display order. The first is
the default for new users. Each has interests, tradeoffs and limitations,
without preset dialogue examples or fictional shared memories.

- May (小满) notices how everyday relationships unfold and can take a friend’s side too quickly.
- Seven (七号) enjoys testing odd ideas together and being outplayed. She can miss when the fun has worn off for someone else.
- Iris (司辰) has exacting tastes and welcomes counterexamples. She can undervalue a preference that is hard to explain.
- Cece (迟迟) values freedom to reconsider and can underestimate the comfort of a commitment.

Chat, preview and optional background reflection consume the same structured
identity core (statement, loved and rejected values, and attention biases).
A display description is not a source of runtime identity. Journal lookup uses
the resolved persona ID. A missing requested identity cannot borrow the active
persona's subjective history.

Every preset can do serious work, acknowledge mistakes and respect an explicit need. Ordinary replies may be unremarkable. No fictional real-world experience, forced opinion, mandatory punchline or stock closing question is required. See the [persona trials](../benchmark/persona/README.md) for held-out evaluation.

The editor, generation pipeline, scoped adjustment, registry writes and activation use one mode-aware minimum content contract. Check generated drafts before adding optional runtime defaults. Incomplete results fail with `PERSONA_INCOMPLETE_DRAFT` and can be retried without publishing a placeholder. Invalid public writes and activation return 422 without changing the registry or live persona. Structured readiness requires name, identity statement, loved/rejected values, baseline sentence style, and chat behavior. Expert readiness for structured personas additionally checks at least one complete situational shift, at least one `serious_clamp: true` shift, all five core registers, valid `[User: ...]`/reply format for supplied examples, and first-meeting bootstrap content. `closeness_growth` and example arrays may be empty at both readiness levels. The normalizer preserves supplied examples without padding them. Runtime selects at most two relevant examples. The editor identifies the fields needed to save.

The Personality Layer owns one catalog. Matching filename stems in the
two bundled language directories refer to one managed preset. Startup
fingerprints include sibling translations. Synchronization pins the original
authoring locale and stores alternate presentations atomically with the
primary config. The Chinese source owns a bilingual preset's core revision.
Background reflection and relationship turning-point evaluation use that same
source regardless of installation order. A custom persona supplies its own source.
A translation-only refresh advances the editor version and preserves journal
eligibility. Projecting a locale is read-only. A display-only save records localized name
and card overrides plus one shared avatar in the registry. Projecting the
leading preset subject or the static introduction onto the new name preserves
the source core revision. Other authored content edits take ownership of one
presentation and stop bundle refreshes. The editor sends the loaded
`presentation_locale` with its snapshot version, independently of subsequent
preference changes. Custom configurations cannot supply a translation map.
Active selection, evidence, memories and relationship state are always keyed
by `persona_id`. Names, registry slugs and locales are never interchangeable
with that ID.

Journal validity and reflection deduplication use a separate monotonic `identity_revision`. Only a change to the authored `identity_core` advances that version. Names, avatars, voice, and other presentation changes preserve previously grounded thoughts. A run already in flight still verifies the full editor snapshot before publication, in addition to the independent memory and policy fences.

Select the current identity revision before the journal result limit or
evidence lookup, including reads for display, sharing, and future reflections.
Earlier perspectives stay attached to their original revision. Changing
personality does not mark the underlying events invalid. Restoring old wording
creates another revision. Source erasure and user dismissals continue to cover
all revisions. Relationships and first-contact milestones follow the stable
persona ID, including when two people have the same name.

Persona configuration and its reference dossier share the registry row's monotonic `updated_at` version. Public update and delete require the displayed `expected_updated_at` (428 when absent, 409 when stale). SQLite transactions check that version and return configuration plus provenance from the same committed snapshot. The editor retains its original version while dirty, advances it only after its own confirmed write, and provides explicit reload after a conflict. Read-only center refreshes retain the selected persona and unsaved content; delayed reads cannot replace a confirmed save. Create retries reuse the same persona ID and do not rewrite an existing record or dossier, including after a later edit. Soft-deleted IDs remain unavailable for reuse.

New user-facing copy must use i18n keys and keep Simplified Chinese and English resources aligned.

## AI Persona Generation

The generator produces the unified schema through a streamlined staged pipeline rather than one oversized prompt. A short `base` pass establishes the stable identity first; focused module passes then generate `registers`, unified `dynamics` (`situational_shifts` + `closeness_growth`), `bootstrap`, and `appearance`, followed by `integrate` validation. Module passes may run in parallel with capped LLM concurrency so one generation cannot exhaust the configured provider.

The application-service implementation lives under
`api/services/personality_generation/`. Its dependency direction is
contracts/constants and deterministic normalization first, then model stages,
reference preparation/research, prompt construction, pipeline orchestration,
and finally background-job lifecycle. The package entry point keeps the public
generation API stable for routers and callers; lower-level modules must not
import the pipeline or job layer back into normalization, quality checks, or
contracts.

Each generation stage shares one compact directive set for cross-cutting rules: JSON-only output, ordinary spoken rhythm (avoiding AI-flavored aphorisms, premise parroting, and forced closing advice), target-language handling, no legacy fields, no unsupported physical-human claims, and utility-first behavior for focus/safety/crisis contexts. Stage-specific prompts add a narrow output contract and quality checks for that module instead of repeating one large full-schema prompt. This keeps the model focused while preventing stage prompts from drifting away from the same persona-design principles.

An explicit communication preference determines the authoring language. Auto uses the center default, including the initial setup choice before a center is configured. Intent resolution pins that language on the draft for verification, generation, retries, scoped edits and persistence. Interface language controls the editor labels. Trial chat follows the current conversation preference even when it differs from the draft. Backend generation defaults must also be concrete, and any legacy ambiguous language value is normalized before prompts reach the LLM. The model sees `Target Language: Chinese`, `Target Language: English`, or another explicit language, so generated descriptions, identity prose, registers, situational shifts, closeness growth, and bootstrap copy stay aligned with the user's language. `appearance_prompt` remains English.

Generation produces:

- identity core (identity statement, loved/rejected values, attention biases)
- idiolect (sentence style, available/avoided vocab, structural quirks, chattiness)
- five registers (`chat`, `analysis`, `task`, `emotional`, `crisis`), requesting at most one distinctive optional example per register during authoring
- `situational_shifts` (one to three conditional variations plus at least one `serious_clamp: true` shift for urgent/crisis/serious-work moments)
- `closeness_growth` (`familiar`, `close`, optional `turning_point`) when the user's input or confirmed reference supports natural closeness progression
- `bootstrap` first-meeting copy and `appearance_prompt`

Generation prompts explicitly state that ordinary, low-performance replies are valid and desirable for most turns.

Onboarding and the settings editor use the same short structured LLM call to resolve intent before starting the full staged pipeline. This resolver classifies the input as original, one resolved reference, multiple ambiguous reference candidates, or unknown. It does not generate persona content or verify canon. Any detected fictional, public-person, or private-person reference is editable. Both the identity verification and referenced generation requests require an explicit boolean `user_confirmed: true`. Missing confirmation cannot authorize a lookup. Ambiguous references must be confirmed by the user, and the confirmed name, work, version, fidelity level, expression level, research preference, supplied reference URLs, and explicit constraints become authoritative input to every generation stage. The resolver interprets the description. The client validates the response and asks for confirmation if verification changes the selected identity. The server rejects conflicting permissions before calling a model or web tool.

The resolver keeps names separate from aliases, account and event clues. Up to
four alternate names and four alternate work titles can be reviewed before
lookup. Only confirmed spellings are eligible to match original-language sources.
An alias cannot replace the selected identity, version or account. Candidate
deduplication includes these clues so two accounts can share a display name.
Uncertain, malformed or inconsistent results require review, including a single
tentative candidate. A resolution score describes the match to the input. It
cannot authorize a lookup or establish that a public identity exists.

The confirmed `fidelity_level` determines the creation direction. No separate
creativity setting or runtime classifier is involved.

- For a fictional or public reference, `traits` creates an independent person.
  The generator rejects direct reuse of the reference name or an alias.
  Preserve the selected quality in relevant situations and give the new
  character original preferences, trade-offs and ways of relating to others.
  A narrow source focus limits borrowing. An explicit limit on what to invent
  for the new person also limits original design. Keep design choices out of
  reference claims, biographical facts and relationship history.
- Only fictional references offer `natural`, the default for these characters.
  Keep the chosen identity and adapt it for ordinary interaction. Public
  references default to `traits` and reject `natural`.
- `faithful` requires verified coverage of the selected work or public style.
  A real person's public style always belongs to a separate fictional identity.
- Private references use only user-supplied traits and never enable lookup or
  independent personality expansion.

Expression (`low`, `balanced` by default, `high_contextual`) controls how visibly
traits come through. Changing research permission or choosing description-only
material preserves the direction. Conflicting permissions block submission.

The optional `reference_focus` records which aspect to borrow. The resolver may
suggest an exact excerpt of the user's description for review. The edited focus
and direction take precedence over inferred suggestions. This field belongs to
authoring alongside explicit constraints and stays out of public search terms.
The identity context contains identifying clues for the selected subject. A
confirmed public or fictional reference may use `description_only` to request
an adaptation based only on user input. This requires disabled research, no
verification receipt and a non-faithful mode. Both choices participate in the
generation request digest. Neither becomes a relationship memory.

After the user confirms a fictional or public reference, the staged generator prepares an explicitly unverified profile from model knowledge. This stage skips original, private-person and description-only intents. One policy governs both public and fictional references. Disabling network research takes precedence over verification and refresh signals. With research enabled, `natural` requests representative behavioral evidence and `faithful` requires full research. A successful identity precheck, explicit refresh or user-provided URL also requests at least representative research, including for `traits`. A precheck establishes who to look up and supplies no proof of behavior by itself. Refresh bypasses the dossier cache. A direct `traits` request without these signals may skip research for a stable, high-confidence identity, request identity verification when ambiguous or modified, or gather representative material for an evolving reference.

The confirmed reference binds the kind, name, work, version, public context,
account and reviewed spellings. A changed selection invalidates its lookup
receipt. A contradictory identity or version at extraction stops generation
and returns a reviewable error. An ambiguous precheck offers candidates once.
The user's subsequent choice can proceed to extraction without looping through
the same precheck. It cannot override a conflict in the evidence.

Discovery and page retrieval use governed web tools. User links have reserved
slots. Discovery results rotate across queries and sites. `discovery_status`
describes the search requests independently of each URL's retrieval outcome.
A completed search can yield no results. A partial or unavailable service
does not disqualify readable user links. Search exceptions stay server-side.
Only sufficient, stable fictional research with no custom context, links or
provider override and completed discovery is eligible for the short-lived
cache. Refresh bypasses it.

Treat page content as untrusted. A cited excerpt must occur in fetched text.
Check the reviewed name and scope in its source title and passages. A nearby
named antecedent can supply context for a unique quote in the same section.
Verification requires a supported source type, authority, directness and
confidence. Source quality, the meaning of the passage and the distinction
between one event and a durable pattern still require model judgment.
Single-event observations and limited evidence remain visible for review
and do not establish habitual behavior.

Design for ordinary turns where no example or shift is retrieved. When the
brief supports it, the identity core expresses what catches this character's
attention, a choice they care about and what might make them change their
mind. The integration stage checks that this preference can survive outside
the source topic. Hypothetical checks never become biography or chat history.
Narrow requests take precedence over completeness. For an inspired character,
keep a requested contrast together with the circumstances that bring it out.
Review the identity, voice and ordinary chat behavior together without relying
on an example match. Invent personal motives only within the requested scope.

Only verified claims replace the matching dimensions of the authoring
profile. Model suggestions retain their original confidence. A natural
adaptation without usable behavior relies on the user's description.
Required research fails without behavioral support. Representative coverage
requires at least four of seven dimensions across two distinct cited
documents. Full coverage requires six across three. Both require two
sites or enough distinct primary documents, deduplicating repeated excerpts
and pages. `faithful` requires verified identity and full coverage. It fails
instead of silently changing fidelity. Attach excerpts of the final creative
choices only to that draft's review, outside the research cache.

Authoring stages can consider interaction patterns and contrasting contexts
alongside judgments. Preserve their scope. Omit unverified model suggestions
from the stage material for description-only, contradictory or faithful
profiles. The review can expose the draft's values and conditional changes as
creative choices, separate from verified claims about the reference.

A client-provided custom persona ID is an idempotency key for the same creation only. Reusing it with changed content, source locale or provenance returns 409. Further edits use the previously acknowledged `updated_at` in a conditional update. An omitted `reference_dossier` preserves provenance. Explicit null removes it atomically when a character is regenerated without a reference.

The resulting dossier is part of the generation result and is persisted by stable `persona_id` alongside the persona registry record. It contains the canonical reference fingerprint, grounding and identity status, source metadata, evidence, coverage, volatility, contradictions, and unknowns. Runtime persona planning consumes only the generated persona configuration; the dossier remains provenance for review and regeneration rather than being appended to every chat prompt.

When the draft carries a real-person reference, the generation result and
scoped adjustment result both pass the identity and biography guard. A failed
check preserves the client's last accepted draft. Reference failures return
their stable `error_code` in the job snapshot or the synchronous HTTP 409 detail.
A trial adjustment with an existing public dossier and no active creation
intent sends only its canonical `public_reference` for the guard. Registry
creation and updates recheck the effective configuration against the linked
public identity after manual overlays. A rejected write returns HTTP 422 and
leaves the saved version unchanged. These checks catch direct identity and
biographical claims. They do not prove semantic fidelity or authenticate a
user-supplied dossier.

Generation may receive an existing draft config. In that case, it preserves explicit user-authored fields unless the user asks to replace them, then fills missing target-schema fields. Post-generation normalization completes required runtime surfaces such as core registers, at least one serious-clamp situational shift, and bootstrap defaults so generated personas are immediately editable and runnable. It does not invent artificial closeness growth for sparse input.

The [persona authoring controller](../frontend/src/components/personality/authoring/usePersonaGenerationController.ts) owns intent resolution, verification, request identity and generation state. Its host owns the generated result. Onboarding manages picker entries, selection and the associated preview transcripts. Settings holds a single resumable new-persona form per center and window, alongside independent saved-persona edits. The form retains the last accepted config and its provenance while the user prepares a new description. Each accepted result replaces the corresponding source dossier and generated fields together. Only user-edited values override it. Draft identity, revision and lifecycle checks keep late callbacks from replacing a different form.

The [settings trial controller](../frontend/src/components/personality/trial/usePersonaTrial.ts)
keeps replies, comparisons and receipts in the mounted editor. The form can
adopt a configuration from a selected reply. Neither that selection nor a
copy carries trial messages into resumable form data or normal chat.

Both creation surfaces use `POST /api/personality/generation-intents/resolve` to interpret a new description. Original personas proceed directly. References require confirmation. The client submits `POST /api/personality/generation-jobs` and polls `GET /api/personality/generation-jobs/{job_id}` to show progress until the job reaches `completed` or `failed`.

Generation requests carry stable draft and request IDs. Replaying a request ID with the same draft, description, language, form and confirmed intent returns the existing job. A different input or research permission under that ID returns a conflict before any work is scheduled. The job stores an in-memory digest of those inputs for this check, excluding provider configuration and credentials. Preserve that request’s original input configuration (including an empty form) across uncertain outcomes. A changed description or reference starts a fresh request. A retry of a submitted job does not repeat identity verification. A timeout, lost start response or transient polling error retains the request ID and any known job ID so reload or retry resumes the same generation. Before exposing any progress or result, check the job, draft and request IDs against the submission. A failed job, expired job, conflicting request or invalid response requires an explicit new submission. Keep the form and confirmed source, clear unusable job identifiers, and never automatically start a replacement job.

An explicit edit in onboarding uses `POST /api/personality/adjust`. The model proposes a scoped patch. The service filters its top-level fields, merges allowed changes into the current valid draft and returns the updated configuration. Voice and expression requests cannot rename the persona or replace its identity. The service cleans the patch and validates the merged configuration. Generation defaults never fill unrelated fields during adjustment. An invalid or ineffective patch returns 422 and leaves the draft, instruction, and transcript intact. After an effective change the client increments the draft revision, keeps the previous preview answer as a superseded comparison, and re-runs the latest user turn with the new config. Only the accepted answer variant is included in later preview history.

Reply-level edits on the adjustment endpoint may quote a bounded question,
the selected reply and up to four preceding messages from an isolated trial.
The sample is untrusted context for the adjustment call only. It is excluded
from the re-answer prefix and memory. A register can be specified without
any quoted content. Targeted patches can edit only expressive voice fields
and existing register behavior within the selected scope. They cannot replace
identity, examples, relationship progression, reference data, or the opening.
A target known to the planner confines a behavior change to that register.

Post-generation cleanup corrects deterministic quality issues before validation: remove accidental spaces between CJK characters, localize bootstrap fallbacks to the target language, ensure at least one serious-clamp situational shift exists, and strip any legacy keys. These cleanups are backstops, not a substitute for stage prompts; prompts ask for persona-specific shifts, target-language bootstrap copy, natural low-intensity ordinary baselines, and authentic closeness progression.

Assistant-role framing and configuration-language leakage are final acceptance failures unless the user explicitly requested an assistant role. The integration stage receives any pre-integration findings, then the same deterministic checks run again after integration. A remaining finding receives one focused correction pass and one final recheck; if it still remains, generation fails rather than returning a known-bad persona as successful.

Bootstrap first-meeting prompts are separate from normal registers. They guide a short first-contact opening without requiring the persona to conceal being AI or to claim physical-human experiences outside the persona config. When the user starts the first real chat from onboarding by answering an ordinary-life question, that submitted turn consumes the same one-shot first-contact state; the chat page must not inject a second opening afterward. Opening initialization reports completion only after the chat write succeeds and its message identity is recorded in the first-contact milestone. An unavailable persistence binding returns HTTP 503; other write failures remain errors, leaving initialization retryable.

Settings sends a complete draft to `POST /api/chat/preview` with a typed
`trial` request. The service owns model and language selection. A simulated
familiar or close stage selects only authored guidance in the turn planner.
It creates no milestones, days, shared history or tool capabilities. A chat,
analysis or task scenario exercises the ordinary register selection. The
response reports the actual register and stage.

Re-answering sends the same user turn and preceding transcript plus two
opaque, process-local equality keys. A changed model, language, runtime,
scenario, stage or prefix invalidates the comparison. When the effective
model input is identical, the API reports this and skips inference unless
the user explicitly requests a new sample. Keys store no transcript and
authorize no memory access.

A separate, explicit `current` setting is available for a saved persona.
`TrialRelationship` binds the canonical local owner, the selected persona
ID, saved revision and presentation language. Each request reads fresh
relationship and milestone snapshots and uses normal authorized profile,
norm, journal and original-exchange readers. The external brief requires
the existing natural-association grant. Bootstrap supplies only the chat
receipt and original-author verifiers to the trial. The API and preview
layers cannot access the chat repository directly. The optional SQLite reads are
read-only even when nested. No active persona switch, formal session,
attention workbench, session tone, tool, post-turn hook or growth writer
participates. A different active persona cannot lend its relationship.

The service signs the visible trial prefix (ten complete rounds maximum)
and its evidence with process-local keys. Each continuation rechecks the
originals even during projection lag. Authorization is checked during
assembly, after provider queue admission and before releasing the buffered
answer. A change in the saved revision, governing consent, corrections,
forgetting, selected evidence, provider or relationship requires a fresh
trial. An unavailable reader cannot silently switch to first contact.
A trial receipt conveys no permission and stores no transcript on the host.

Onboarding persona preview uses the same first-turn prompt assembly,
`PersonaTurnPlanner`, universal chat voice rules, and conversation-rhythm
validation as normal chat. It must not maintain a separate, reduced persona
prompt. Preset personas and unsaved generated personas both provide their full
config to this path, so registers, examples, and situational shifts
are interpreted by the same planner. The preview is an ephemeral session
with no tool catalog or durable chat, memory, relationship, milestone, or
session-carryover store; those inputs therefore remain naturally empty, as they do
for a new conversation without prior context. The working context explicitly
states that no real action is available. Direct execution requests are buffered
and recognized unverified action confirmations receive a localized capability
notice. The preview response carries each
validated segment together with the same computed inter-bubble delay as normal
chat. The onboarding client applies those delays locally because the desktop
gateway buffers proxied HTTP responses. Subsequent preview turns still send the
visible bubbles back to the model as one assistant turn.

## Retired Persona Surfaces

Earlier implementations used these surfaces. They are not part of the current
persona contract and must not be reintroduced:

- `state_transition_protocol` as a prompt-injected transition library
- `scenario_prompts.db` as a separate source for scenario behavior
- `signature_triggers`, `quiet_hours`, `persona_layers`, `dynamic_state_rules`, and `milestone_conditions` in persona JSON
- `EmotionalStateEngine` / synthetic numeric mood-energy-stress tracking and raw `Dynamic State` rendering
- `deep_persona_enabled` as a separate toggle from `state_memory_enabled`
- identity prompts that require false physical-human claims
- personality generation that forces four dramatic transition protocols

The current surfaces are:

- `PersonaTurnPlanner` and `resolve_closeness_stage` under `personality/`
- `SessionStateEngine` (`session_micro_states` in `emotional_state.db`) and `GrowthNormsMixin` (`relationship_norms` in `growth_memory.db`)
- `PersonaTurnPlan` as the L9-to-L11 contract
- `registers`, `situational_shifts`, and `closeness_growth` in persona config
- cache-stable plan-based prompt rendering across `SYSTEM_PROMPT_CACHE_BOUNDARY` in `context/`
- post-process batch understanding updates that affect future turns only

The registry owns the active persona ID. The personality lifecycle owns the
`SelfMemory` instance shared with chat. Activation and active persona edits
resolve that instance through `ApiRuntimeDependencies.self_memory`, including
while chat is still starting. They never create or inspect a chat agent.
Before personality initialization the registry selection supplies the identity
for startup. Startup holds the same lock as selection and active edits from the
registry read until the fully initialized memory and cache are published.
An overlapping selection therefore applies to the new memory before it is
acknowledged. A failed refresh rolls back activation.

Active persona edits serialize with activation. An edit commits its registry
revision only after live persona memory accepts it. A failed refresh preserves
the prior edit revision so the same draft can be retried.

## Database Schemas

- `persona_registry` (`v4_presentation_overrides`): stores unified persona configs (`situational_shifts`, `closeness_growth`, `registers`), `persona_active`, `uq_personas_active_builtin_seed`, and `persona_reference_dossiers`. Builtin presets synchronize at `BUILTIN_PERSONA_SEED_REVISION = "6"`.
- `emotional` (`v1`): stores `session_micro_states` keyed by `(persona_id, session_id)` with `ttl_turns` and `updated_at`, plus `persona_outcome_receipts`.
- `growth_memory` (`v2`): stores persona-scoped `relationships` (including `active_dates`), `milestones`, `relationship_norms` (including source turn/session provenance for forgetting), `relationship_norm_blocks`, `persona_reflections`, `persona_reflection_runs`, `persona_outcome_receipts`, and `growth_statistics`.

## Golden Behavior Checks

Seven should behave like this:

- ordinary factual question: normal answer, only faint idiolect
- technical architecture discussion: clear analysis, direct judgment, sparse humor
- work venting: casual solidarity and light sarcasm aimed at the bad system
- user low mood: supportive replies without forced humor, explicit seriousness suppresses carryover
- playful absurdity: room to play or stay quiet without prescribing a reaction
- familiar/close relationship: natural closeness guidance and user-editable shared norms, not a new persona
- crisis: minimal, calm, operational guidance with no performance and session carryover suppressed

These checks are maintained as prompt fixtures and automated tests.

## Remembering an earlier conversation

Chat pins the requested persona and its config and engine references before
retrieval. An in-flight prompt retains that identity across an active-persona
switch. The persistent persona ID scopes journal reads and transcript checks.
A shared name, avatar or builtin slot cannot establish authorship.

In plain native chat with persona state memory enabled, [bounded L1
retrieval](./memory-system/retrieval.md) may return one verified earlier
exchange with this persona. Up to four linked turns fit the same original
text budget. The dynamic context separates each user's words from the
persona's earlier reply and keeps subsequent feedback in time order.
An experience consists of the conversation about the event. The persona
cannot claim to have attended the event the user described. That reply can ground an earlier opinion,
without establishing a user preference, agreement or completed action. The
chat and memory owners verify both sides again before provider dispatch.
There is no background reflection requirement, additional model decision,
change to the shared system instructions or new durable copy of the dialogue.

A separately authorized owner record can provide relevant background on
first meeting. Its source and date stay with the passage. An imported answer,
an unattributed author or a note is never evidence of participation. Only
an actual interaction counts for this persona. This background is available
to the foreground conversation only, outside the shared system prompt.

## Background reflection and recent thoughts

Background reflection and proactive sharing are independent, opt-in personality
settings. A system-owned scheduler target checks every 15 minutes and defers while
foreground agents are busy or the last captured chat activity is less than 15 minutes old. Reflection
uses the memory-summarizer scenario, including its provider-plan admission rules.
A daily, user-scoped attempt limit spans personas; generation and evidence review
share one reflection attempt. No tools or external discovery run in this workflow.

`PersonaJournalService` now produces structured perspectives, self-reviews and open
questions from eligible native L1 chat records. External records and imports
are excluded before ranking, on revalidation and throughout a thought's
ancestry. Reading background data never awards an interaction. Chat evidence must belong to the captured
persona and a completed, visible turn. The idle timer is shared by all
personas so another ongoing conversation delays the job. The reader searches
up to four pages of 60 native chat candidates, checking membership before
counting the 24 prompt inputs. A very old conversation can stay out of this
window. A missing source or a message longer than 1,800 characters cannot
supply a shortened or reconstructed quote. Assistant messages alone cannot
start a run. Memory owns source reads, correction and
forget barriers.

The generator sees messages in occurrence order. The host assigns local
session, turn and message references (for example `u1` and `a2`). A missing
or ambiguous user turn cannot be paired with a nearby reply. A proposal
selects an ordered list of `sources`. A local message reference selects
the complete short message. The host copies the original words. Long
messages and user messages containing non-prose blocks carry
`excerpt_required`. For those, the model must select a self-contained
literal `excerpt`. Gaps between eligible prose blocks remain visible as
`context_only` markers without the excluded text. The host checks each
selection against the original, without joining across gaps, expanding
partial quotations or adding uncited messages.

The generator selects evidence before interpreting it. It must include
the original speaker, scope, framing and any correction the entry relies on.
Topic, content and applicability must agree on whose experience is described.
Use neutral references unless user testimony identifies the person's gender
or relationship. A translation or paraphrase must preserve the source's
level of certainty. If the destination language would require a more
specific relationship or role, keep the original term or use a broader one.
Reusing a previous topic requires current support for it.
The host resolves these references within that request. Only durable L1
event IDs enter the journal and its citations.

Each candidate needs literal excerpts of at most 500 characters each, with
2,500 quoted characters in total and at most 24 excerpts, the size of the
input window. This lets a correction span several short exchanges. The host
checks the total per candidate during grounding and on reuse. A self-review
must cite the persona's reply. A perspective or open
question needs a user source. At publication and on every read, each user
excerpt must fall entirely inside the same authored prose boundaries used
by L2. A citation has no offsets, so every occurrence must qualify within
one continuous span. Code, pasted exchanges, block quotes and words clipped
solely from a quoted literal cannot establish user testimony. The sender can
still report someone else's speech. An unbound reference, invalid excerpt
or ineligible role removes that candidate independently of its siblings.

An empty eligible batch ends the attempt without a review call. Up to three
candidates go to the same configured summarizer with low reasoning effort
and 1,024 tokens per review request shared by reasoning and verdicts. Each
candidate carries its own citations, order and local turn and session numbers.
For a partial quotation, the reviewer also gets its containing authored span
or authorized reply to resolve who spoke and what the quotation means.
Surrounding whitespace alone adds no context. The stored quote and literal
match against the source still preserve the exact characters.
For each cited user message, the host considers the preceding exchange and
the next user message in the same authorized session window. These can
identify a line supplied for editing or a subsequent correction. A late
answer cannot frame a message that preceded it. The host omits individual
messages already cited by this candidate, independently on each side. A
sibling's citations have no effect on this selection. The remaining messages
form a chronological attribution context. It excludes non-prose messages,
explicit feedback and its target turns. Feedback reviews never expand this way.
This context can disqualify an interpretation. It cannot supply missing facts
or become a citation. The generation's withdrawal dependencies already cover it.

Each candidate is reviewed once. Complete quotations are reviewed together
for speaker authority. If an entry quotes an assistant reply followed by
a user message in the same session, the group also checks whether that
reply asked for wording to process. This check relies on message order
within one entry, never on combining quotations across entries or sessions.
It adds no text to the evidence and does not imply that the messages are
causally connected. Candidates needing uncited text are reviewed together
with explicit instructions to separate what the quotes establish from how to
interpret them in context. When the preceding assistant replies are all
outside this group's citations, the reviewer sees them as `context` in a
chronological `dialogue` alongside the quotes they elicited. Uncited user
statements stay separate in `uncited_user_context`. This lets the reviewer
distinguish a submitted line from a personal disclosure without promoting
neighboring facts. If a reply is itself evidence for another entry in that
group, keep each entry's `citations` and `attribution_context` separate.
Only `quote` strings can establish facts in either presentation.

The split between complete and contextual reviews prevents framing from changing
the evidence or instructions for a fully quoted entry. A mixed batch needs
two requests. The host rechecks authorization before each dispatch, matches
verdicts within each group and restores proposal order before publishing
the whole batch atomically.

The reviewer returns two strict booleans per candidate. `covered` requires
the quotes alone to support each factual premise in the topic, content
and applicability, including assumptions in a question. `attributed` checks
who said or experienced what, negation, scope and certainty against the
original context. This includes ownership implied by a short topic, a
possessive or a gendered pronoun. Assistant text documents what the persona
wrote. Later speech alone cannot establish approval or causation. Both judgments must
pass. A malformed response or a count mismatch fails the batch. Neither
judgment is a guarantee. The host verifies provenance and enforces usage
limits without guessing speakers from wording or counting avoided phrases
in a self-critique. Spoken style remains a foreground rendering concern.

Turn-only feedback and its reply stay outside the reflection window. For
explicit relationship or general feedback, the chat owner verifies the scope
and quoted message against the saved receipt. The journal admits the pair
only when the original question and complete answer are still in its
authorized, same-persona window. It identifies the selected bubble within
that answer using verified transcript boundaries. Generation sees only
the selected bubbles on that target. A missing, changed or out-of-window
target withholds the feedback and its response.

A thought citing either side of this pair must be a self-review with
both the user's feedback and that exact bubble or an excerpt of it.
Selecting the target by reference resolves to the bubble identified by
the cited feedback. Conflicting selections of different bubbles from the
same reply cannot be combined in one thought. The reviewer receives the link.
When it needs context for that answer, it sees only the selected bubble.
Feedback never lets the journal set preferences, grant permissions or
change persona configuration. The generation
receipt binds the bubble alongside the existing source dependencies. A later
change to the selected bubble invalidates the thought even if the combined
reply text stays the same. Normal correction and withdrawal checks cover
both turns, including rechecks before dispatch and publication.

Within a journal evidence check, the host verifies session availability once
per owner and session and reads each completed turn once for both speakers.
Missing or ambiguous event IDs provide no evidence. These receipts live only
for that pass. Rechecks after ranking, immediately before dispatch and on a
later turn always read fresh data.

The growth-memory owner stores thoughts and bounded-run receipts in dedicated
tables, independently of relationship counters and milestones. Existing ungrounded
journal milestones remain historical records and are not injected into prompts.
The governance revision binds memory policy and the speaker grounding
contract. Approvals predating dialogue framing and ownership checks are
ineligible for display, sharing, chat and future generation.
The run key also binds this revision, so eligible material can be processed
under the new contract within the normal attempt budget. User suppression
remains durable by persona and topic. The first approved draft for a topic
wins within a batch. A later run can supersede it.

The citations shown in detail are a subset of the withdrawal dependencies.
The latter include identities and digests for **every** generation input,
turn/session references and the transitive sources of earlier thoughts supplied
to the generator. A predecessor that cannot fit the 96-event, 24-ancestor budget
is omitted before generation. Never truncate a published lineage. Dismissing a
thought retires existing descendants. Forgetting an input physically withdraws
even stale and dismissed derivatives. Incomplete manifests are ineligible and
are conservatively scrubbed on source withdrawal.

The journal reader checks authoritative source, session, time-range, correction,
egress and identity barriers on reuse. The settings list, detail view and editor
trials hide invalid evidence without changing journal rows. Live chat and
background work can still retire invalid rows. Ordinary subject revisions no longer
expire a journal. A mapped correction excludes its evidence, including uncited
inputs. A merge or type change fingerprints the affected original IDs on both sides,
including evidence from uncited inputs. A journal with disjoint inputs stays
valid. An entity deletion with durable event blocks uses those blocks. Clears,
unscoped identity operations, unscoped corrections and edited personas retain
conservative version fences. Attention
watches keep their independent revision contract. Generation, review and publication
revalidate the memory epoch, entire lineage, active persona, persona revision,
suppression and settings snapshot under the memory guard. The provider checks
run at dispatch. A stale batch rolls back replacements and new thoughts together.

Only a fresh user reference in the latest session can reopen an earlier
thought for background generation. A topic fragment or repeated excerpt
is a cue to reconsider it. Neither that cue nor the previous interpretation
can independently substantiate a claim. Unrelated older thoughts stay available
for ordinary journal reads without becoming ancestors of every new entry.

`PersonaJournalService` checks stored confirmations against the original user
turn, acceptance references, owner, current L1 governance and model egress.
Missing projections withhold the text without deleting the confirmation.
The same use policy applies to journal detail and list, chat, reflection inputs
and publication, and optional sharing. Conflicting interpretations can be
hidden while a boundary applies. A self-review may acknowledge a mistake
without repeating a protected inference. The entry type and an apology do
not override a restriction in its topic, content or applicability. Withholding
is reversible when the restriction ends. A request against proactive contact can still
allow explicit discussion and never cancels a scheduled user task. Host checks
of restricted topics and inferred motives are conservative lexical checks
and cannot prove semantic compliance.

Chat pins the recipient and session and takes an authorized snapshot of the
norms and selected thoughts. Before provider dispatch it rechecks the selected
lineage and current limits alongside any earlier exchange authorization.
A missing or failed check cannot fall back to ungoverned growth rows.

Chat context retrieves at most two currently valid thoughts using lexical
matches and semantic similarity when available. Interpretations remain subordinate to current instructions and factual
memory. Disabling new background reflection preserves existing thoughts; disabling
persona state memory also prevents their prompt use and proactive sharing.

Journal reads for a relationship trial check evidence and effective limits
without retiring rows or filling the live embedding cache. Only ready local
embeddings can participate. Core changes exclude old judgments, including
for an unsaved draft. Confirmed boundaries still apply. The journal revision
covers eligible evidence and limits even when the current turn matches none.

The persona page exposes recent thoughts, evidence, discussion drafts and
suppression. Evidence detail reads the same verified message snapshot as
the thought. It shows each cited message once in occurrence order. The
required `author_type` identifies the sender (`user` or `assistant`), who can
be reporting someone else's words. A review of targeted feedback shows
only the selected reply bubble alongside the user's original feedback.

Discussion never auto-sends a user message. Both discussion entry points
put the title and every line of the journal text in a Markdown block quote.
The user's editable introduction and any reply after the blank line are
separate from that quote. The shared authorship reader therefore keeps
the quoted persona text out of user testimony on subsequent turns.
Opt-in proactive sharing offers at most
one recent thought per rolling day, after a visible chat page has been quiet for
30 seconds. It is an application card, not a transcript message or OS/channel push.
The service cannot reflect while stopped or while the host sleeps.

### Turn-local journal cues

Only ordinary chat with implicit memory enabled can pass the already visible
[attention exchanges](memory-system/attention.md#turn-local-prompt-selection)
to journal selection. The latest user turn can disambiguate a continuation
only for a thought it actually matches. A continuation also needs current
semantic support or coverage of the current substantive terms by the
perspective or its applicability. A pronoun, a discourse marker or the
absence of vectors cannot supply that support. A new subject may therefore
withhold a thought even when the earlier user turn named its topic.
Assistant terms can damp repeats only. Active direct attention in the same
user session and a pinned association's user side can corroborate an existing
cue. These hints are ephemeral. Never append them to search or embedding
queries, prompts, trace payloads, or the raw message used by relationship
policy. They confer no new authority to recall or disclose anything.

The chat selector distinguishes the original topic, directly cited user
excerpts, applicability and subjective text. Uncited dependencies still
participate in withdrawal but never supply a match. Vague priority labels
in the applicability field supply no scope. This projection changes neither
stored thoughts nor the input to the background reviewer.

Chat admits an episode, a locally supported continuation, an applicable
view or an analogy. The selector may abstain. A second slot needs additional
grounding. An unresolved question cannot transfer by analogy. A repeated
word shared by applicability and interpretation counts once. When it is the
sole cue, require additional local semantic support across the topic, situation
and perspective. A two-character fragment cutting through a longer Chinese
word cannot anchor an episode alone or rescue an otherwise unsupported
analogy. Word boundaries are evaluated on device. Lexical
support works without an embedding service. Memory startup supplies one
embedding service to the memory stores and journal. Both live queries and
previews use the local query encoder for a local profile, with no remote
fallback. A profile change during scoring discards the in-flight batch
before it can populate the cache. Native local encoding compares
the current message with content, topic and useful applicability separately,
in one cached document batch. Remote encoding retains one document per thought.
Neither mode embeds the citation excerpts or previous exchanges. Ranking never
changes the source checks after selection and immediately before dispatch.

Selector decisions remain request-local. They distinguish candidate admission
from the final slot decision and record supporting field names. Debug logs
contain only aggregate counts by route, exclusion reason and missing score.
A selection is not a delivery receipt. No thought text, IDs, query terms or
match excerpts are added to production diagnostics or model messages.
