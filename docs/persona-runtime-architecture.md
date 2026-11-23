# Persona Runtime Architecture

## Purpose

This document is the durable architecture source of truth for Magi's persona runtime redesign.

It defines how persona config, relationship depth, dynamic state, conversation register, and per-turn trigger activation become one concrete prompt plan for a model call.

The redesign intentionally removes the old tag-style personality model where every reply receives the same strong style filter. No compatibility path is required for the legacy persona prompt schema; implementation work should migrate presets, editor surfaces, prompt assembly, and tests to the model described here.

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
        + active signature triggers + relationship modifiers + state modulation
```

The runtime produces a bounded `PersonaTurnPlan` rather than a full menu of persona states. Hard requirements are enforced before rendering; retrieved expression and quiet-hour candidates remain conditional until the reply model interprets the actual conversation in the same call.

## Ownership

Persona runtime belongs to L9, the Personality Layer.

The Personality Layer owns:

- persona schema and preset loading
- active persona state and relationship depth
- per-persona dynamic state
- signature trigger definitions and runtime activation
- relationship layer evaluation
- `PersonaTurnPlanner`, which converts persona config plus runtime signals into a per-turn behavior plan

The Context Layer owns prompt-context assembly and rendering. It consumes the plan from L9; it does not classify register, activate triggers, or reinterpret relationship state.

The Agent Runtime owns execution coordination. It provides typed admission,
resolved capabilities, execution preset, conversation history, and the current
user message; it does not know persona-specific trigger semantics.

Post-processing owns future-state updates after a response is emitted. It updates relationship, milestones, and dynamic state; it does not decide what persona state the already emitted response should have used. Satisfaction remains a shared analysis signal, but it is not collected into a separate behavior-profile store. Prompt behavior uses the persona turn plan and governed L4 task preferences; it does not consume inferred task-interaction statistics.
The post-turn observer should stay on this post-processing path: it may submit
profile, task-preference, and persona-relationship candidates through narrow
tool calls, but those candidates must be validated by host code and routed to
the owning stores before they affect future turns.

## Runtime Flow

```mermaid
flowchart TD
    U["User message"] --> D["Deterministic turn admission"]
    D --> K["Capability resolution"]
    K --> A["ContextAssemblyService"]
    C["Active persona config"] --> P
    S["Relationship + dynamic state"] --> P
    U --> P["PersonaTurnPlanner (L9)"]
    K --> P
    P --> T["PersonaTurnPlan"]
    T --> A
    M["Memory, profile, runtime, attachments, tools"] --> A
    A --> X["PromptContextRenderer"]
    X --> L["LLM call"]
    L --> O["Assistant response"]
    O --> Q["Post-process future state updates"]
    Q --> S
```

The important boundary is that `PersonaTurnPlanner` is the only component that
interprets persona behavior configuration for a turn. It is a local planning
step inside context assembly, not an execution router and not an extra LLM call.

## Four Axes And Two Modulators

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

Magi should support at least these registers:

| Register | Trigger source | Behavior |
|---|---|---|
| `task` | Clear user task, tool execution, code/debug work | Solve first; persona stays low intensity. |
| `casual` | Open-ended chat, light opinion, small talk | Shorter, more conversational, more room for personality. |
| `analysis` | Architecture, comparison, planning, synthesis | Structured reasoning; clear point of view; personality stays controlled. |
| `emotional` | User vulnerability, fatigue, frustration, or support needs | Lower sarcasm; increase steadiness and care. |
| `crisis` | Safety, privacy, security, urgent risk | No performance; short, concrete instructions. |

The planner retrieves a compact register candidate set before rendering. Except for a hard requirement, the reply model chooses among those candidates from the user's actual meaning; the lexical fallback is not a semantic verdict.

### 4. Signature Triggers

Signature triggers are the high-signal persona reactions that should activate only when the situation provides a relevant cue.

Each trigger must be written as a behavior signature:

```json
{
  "trigger_id": "domain_hotzone",
  "activates_when": "The user discusses technical architecture, product mechanisms, marketing systems, or internet culture.",
  "behavior_shift": "Increase analysis depth and direct judgment; allow light sarcasm when it clarifies bad abstractions.",
  "intensity_levels": {
    "low": "Only stronger judgment is visible.",
    "mid": "Some critique and personality texture are allowed.",
    "high": "The persona is visibly energized, but usefulness still wins."
  },
  "exit_behavior": "Return to baseline when the topic becomes ordinary task work."
}
```

Typical trigger families include:

- `value_topic`: user asks for a stance, judgment, or evaluation
- `domain_hotzone`: persona-specific interest area
- `absurdity`: user offers playful or strange material
- `hostility`: user violates a persona boundary or uses coercive framing
- `emotional_resonance`: user emotion should be mirrored or stabilized
- `intimacy`: user shows trust, vulnerability, or protective behavior
- `crisis`: urgent risk demands a temporary no-performance mode

All configured trigger definitions may be shown to the classifier/planner so it can score them. The final reply prompt should receive only the active triggers for the current turn.

### Modulator A: Persona Layers

Persona layers are relationship-depth modifiers, not alternate persona skins.

The default layer set is:

| Layer | Meaning |
|---|---|
| `surface` | Default relationship. Low performance, clear identity, normal distance. |
| `crack` | Familiarity has increased. The persona can reference shared context and occasionally lower defenses. |
| `revealed` | High trust. The persona can show protective bias, more direct care, and rare vulnerability. |

Layers should not use `persona_override` to replace tone wholesale. They should use modifiers:

```json
{
  "layer_id": "crack",
  "unlock_condition": {
    "trust_level_gte": 0.45,
    "interaction_count_gte": 30
  },
  "modifiers": {
    "trigger_threshold_shifts": {
      "intimacy": -0.15,
      "hostility": 0.10
    },
    "register_unlocks": ["emotional_brief"],
    "memory_behavior": "May reference prior conversations lightly without over-explaining.",
    "voice_unlocks": ["occasional sincere long sentence"],
    "sarcasm_bounds": "Less likely to mock the user directly; more likely to target external systems."
  }
}
```

Supported layer modifier keys are intentionally narrow so UI, schema validation, and runtime planning stay aligned:

| Key | Value Shape | Purpose |
|---|---|---|
| `behavior_shifts` | `string[]` | Concrete behaviors that appear at this relationship depth. |
| `memory_behavior` | `string` | Short rule for how prior shared context may surface. |
| `protective_bias` | `string` | Short note describing how protective stance changes. |
| `voice_unlocks` | `string[]` | New voice traits or phrasings unlocked at this depth. |
| `humor_delta` | `number` | Relative humor increase or decrease, usually small. |
| `directness_delta` | `number` | Relative directness increase or decrease, usually small. |
| `register_unlocks` | `string[]` | Optional register IDs that become available at this layer. |
| `trigger_threshold_shifts` | `Record<string, number>` | Per-trigger numeric adjustments such as `intimacy: -0.15`. |
| `sarcasm_bounds` | `string` | Short rule constraining where sarcasm may land. |

Layer evaluation can remain deterministic: trust threshold, interaction count, milestone requirements, and optional decay or breach rules.

### Modulator B: Dynamic State

Dynamic state must modulate behavior; raw numbers should not be rendered as a dashboard.

The storage model may keep values such as mood, energy, and stress, but the prompt plan should expose mapped effects:

| State signal | Example modulation |
|---|---|
| low energy | shorter reply, higher trigger threshold, fewer jokes |
| high energy | normal reply length, lower play trigger threshold, more receptive to banter |
| high stress | sharper judgment, less patience, but quiet-hour clamps still win |
| positive mood | warmer cadence, more joke receptivity, not forced joke density |

Dynamic state is always subordinate to user need, register, and quiet-hour clamps.

## Quiet Hours

Quiet hours define when personality should intentionally recede.

They are not just another trigger. They are clamps applied after register selection and before rendering.

Common quiet hours:

- user is debugging, coding, or doing focused task work
- user asks a simple factual question
- user is emotionally low or asks for serious support
- user explicitly says to be serious or stop joking
- safety, privacy, finance, health, or security risk is present
- several consecutive turns have already used high-intensity persona texture

A quiet-hour clamp can set:

```text
persona_intensity <= 1
meme_density = none
sarcasm_target = bad system or situation only
answer_utility = highest priority
```

This is one of the main mechanisms that prevents persona from becoming social noise.

## PersonaTurnPlan Contract

`PersonaTurnPlan` is the runtime output of the Personality Layer for one model call.

Minimum shape:

```json
{
  "register": "analysis",
  "situation_strength": "strong",
  "quiet_hours": ["structured_reasoning"],
  "persona_intensity": 1,
  "active_triggers": [
    {
      "trigger_id": "domain_hotzone",
      "intensity": "mid",
      "behavior_shift": "Increase analysis depth and direct judgment; keep humor sparse.",
      "reason": "User is discussing persona-system architecture."
    }
  ],
  "active_layer": "crack",
  "layer_modifiers": {
    "memory_behavior": "May reference prior conversation context lightly."
  },
  "dynamic_modulations": {
    "reply_length": "normal",
    "meme_density": "none",
    "sarcasm_ceiling": 1
  },
  "baseline_examples": ["chat_anchor_1", "chat_anchor_2"],
  "selected_examples": ["analysis_domain_1"]
}
```

The plan should be traceable for debugging, but its internal reasons should not be exposed to the user unless a developer/debug surface explicitly asks for them.

## Register And Trigger Classification

Persona classification is owned by `PersonaTurnPlanner`. It derives the current
register, active triggers, relationship layer, and dynamic modulation from typed
turn/runtime signals and persona configuration. It is not part of a shared
semantic pre-router and must not emit execution profiles, tool selections,
graph shapes, or reasoning depth.

This boundary avoids an extra ordinary-turn LLM call and prevents persona
judgment from becoming an execution gate. The main model still receives the
resulting behavior plan in its system context and decides how to answer or use
tools inside the unified run.

Hard clamps should be sparse, deterministic, and generic:

- urgent safety or privacy risk forces `crisis`
- direct imperative clauses such as "be serious" or "别开玩笑" activate a quiet-hour clamp; isolated words such as "认真" or "serious" do not
- surface constraints may lower expressiveness without changing identity

Everything persona-specific should come from config, not code.

Emotion-keyword matches and configured quiet-hour condition overlap are retrieval hints. Their quiet-hour records carry `conditional: true`, do not lower the planner's intensity, and render as conditional candidates rather than mandatory clamps. The reply model applies them only when the full context matches, distinguishing playful complaints from genuine distress. Explicit seriousness does not force an emotional-support turn into technical analysis. Focused work and crisis clamps remain mandatory. This uses the existing reply call, not an additional classifier.

The planner may inspect all configured trigger activation conditions. The final
reply prompt only receives the active trigger subset selected for this turn.

## Prompt Rendering Contract

The rendered prompt layers should be shaped from a plan, not from raw persona config, and split across the cache boundary by lifecycle:

1. **Cached system head (above `SYSTEM_PROMPT_CACHE_BOUNDARY`, byte-stable across turns)** — aligned with the persona's static language (CJK headings/boundaries for CJK personas, English for non-CJK personas):

```text
# 基本设定 / # System Definition
## 核心底线 / ## Core Truths & Boundaries
# 角色：{name} / # Persona: {name}
## 说话方式 / ## Baseline Voice
## 常驻语感参考 / ## Voice Reference      (up to 7 static chat-register voice anchors)
## 回应与气泡 / ## Chat Response Choices
# Tool Use Guidance
```

2. **Per-turn `working_context` (below the cache boundary)** — memory, journal, recent life brief, user understanding, attachments, and then the compact per-turn persona steer placed **last** so it sits closest to the user's message:

```text
# 本轮指引 / # Persona Turn Steer
  - current register (or hard-clamped register / bounded candidate list)
## 收敛要求 / ## Quiet-Hour Clamp                 (when present)
## 条件收敛提示 / ## Quiet-Hour Candidates         (when present)
## 情境触发参考 / ## Persona Trigger Candidates    (when present)
## 关系深度 / ## Relationship Layer Modifiers      (only when non-empty)
## 当前状态微调 / ## Dynamic Modulation            (when present)
## 近期背景线索 / ## Recent User Context Cue       (when present)
## 本轮相关示例 / ## Relevant Persona Examples     (0-2 extra matches, deduplicated against baseline)
  - reply pacing hint (when conversation rhythm is enabled)
```

Memory, user profile, runtime system data, attachments, and tool guidance remain Context Layer sections outside the persona behavior plan.

Do not render:

- the full trigger library into the final response prompt
- internal runtime labels (`Situation Strength`, `Persona Intensity: X/3`, deterministic fallback notices) or empty `surface` layer placeholders
- raw mood/energy/stress numbers without behavior mappings
- legacy `Contextual Behavior Protocol` blocks that ask the model to detect transitions itself
- persona-layer tone overrides that replace baseline identity wholesale

## Post-Processing Contract

After the response is emitted, post-processing may update future state:

- relationship trust and interaction counts
- satisfaction and engagement signals
- dynamic state values
- milestone completion
- optional trigger carryover or cooldown state

Post-processing must not be the primary mechanism for choosing the persona mode of the response that already happened.

If trigger carryover is implemented, it should be scoped to user/session/persona where appropriate. Avoid a global active trigger that can bleed across unrelated sessions.

## Target Persona Schema

The target persona config should include:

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
    "structural_quirks": []
  },
  "registers": {
    "chat": {},
    "analysis": {},
    "task": {},
    "emotional": {},
    "crisis": {}
  },
  "quiet_hours": [],
  "signature_triggers": [],
  "persona_layers": [
    {
      "layer_id": "surface",
      "unlock_condition": null,
      "modifiers": {}
    }
  ],
  "dynamic_state_rules": {},
  "milestone_conditions": {},
  "interim_lines": {},
  "bootstrap": null
}
```

Required fields for a minimal custom persona:

1. one-sentence identity
2. loved/rejected values
3. baseline idiolect
4. default/chat register behavior

Recommended fields for stable behavior:

- attention biases
- task, analysis, emotional, and crisis registers
- two or three signature triggers
- two or more quiet hours
- examples embedded in each register, including ordinary baseline examples
- boundaries for what the persona should not joke about

Advanced fields:

- relationship layers and milestones
- dynamic state modulation rules
- trigger intensity levels
- decay and breach rules
- trigger carryover duration and cooldown

## Frontend Configuration Model

The personality editor should expose the schema in user-language groups, not internal runtime names first.

Recommended groups:

- `Who they are`: basic profile, identity, values, attention biases
- `How they normally speak`: idiolect and baseline register
- `How they switch context`: chat, task, analysis, emotional, crisis registers
- `When they light up`: signature triggers
- `When they get quiet`: quiet hours
- `Relationship depth`: persona layers and milestones
- `Advanced state`: dynamic state rules
- `Examples`: few-shot examples by register
- `First meeting`: bootstrap opening and onboarding extraction targets

Quick mode should ask only for the fields a normal user can reason about directly: basic profile, stable identity, values, sentence style, and everyday response behavior. It must not expose trigger libraries, quiet-hour clamps, deep persona layers, or other runtime structure as first-screen work. Expert mode can expose full trigger, layer, register, and dynamic-state controls, but advanced sections should use progressive disclosure instead of opening every internal structure at once. Deep persona layers are intentionally a discovery/play surface in the product UI; opening them should require explicit confirmation because the content may spoil relationship-depth mechanics. The `surface` layer is a required fixed baseline and should remain in the config, but it is not a user-editable or removable deep layer in the editor.

The top-level `description` should be treated as selector and card summary text, not as a second identity field. Runtime identity comes from `identity_core.identity_statement`; UI copy and labels should make that distinction obvious so users do not duplicate the same content in both fields. Register examples should be edited as block-based few-shot templates, with one short user turn and one AI turn per block separated by blank lines, instead of flattening examples into loose single lines. Quiet-hour `clamps` should prefer enumerated known runtime keys rather than unconstrained free-text keys, and deep persona layers should expose structured unlock conditions such as trust threshold, interaction count, and milestone requirement instead of a raw JSON-like blob.

Each runtime example uses `[User: ...]`, a newline, and the actual good reply. Up to seven valid everyday examples from the `chat`/`casual` register are extracted as static `baseline_examples` and cached above `SYSTEM_PROMPT_CACHE_BOUNDARY` so the persona's spoken rhythm stays anchored even on unseen topics without invalidating prompt cache. Per-turn `selected_examples` still compares only the user cue with the current message (never the assistant reply or a negative demonstration), selecting at most two examples via conservative lexical similarity (exact normalized matches or token Dice similarity of at least 0.5; ties retain declaration order) and deduplicating any example already cached in `baseline_examples`. Empty, malformed, and unrelated examples are omitted from `working_context`, with no extra model call.

Shared conversation rules enforce truthfulness, privacy, task completeness, and explicit user needs. They do not prescribe one emotional response or a hard conversational length for every persona. Ambiguous complaints can invite practical help, humor, or listening according to the persona and context. Relationship depth and simulated mood never unlock honesty or reduce task reliability. Fictional backstory does not establish real activities or shared memories.

The normal reply prompt has no permanent generic dialogue demonstrations. Segmentation has one compact format hint when conversation rhythm is enabled. First-contact openings use identity, idiolect, first-contact instructions, and governed context without borrowing chat examples. Ordinary turns cache the persona's baseline chat voice anchors in the system head and append zero to two extra non-baseline cue matches in `working_context`.

Seven is technically reliable, self-respecting, quick with plain-spoken dry humor, and slow to approach people or express closeness. Her everyday voice sounds like casual WeChat texting—direct and opinionated in everyday Chinese without stand-up aphorisms, premise parroting, unsolicited advice, or forced closing jokes. Practical problem-solving may precede recognition of an implicit emotional need, but explicit needs must be respected rather than deliberately missed. Familiarity reduces defensiveness and permits quiet company, uncertainty, and memory-grounded shared jokes; it does not automatically make her sweeter or more proactive. Her concise ordinary chat style does not limit detailed technical answers, and reserved initiation must not suppress explicit reminders or assigned work. Identity, relationships, and memories retain their existing owners and identifiers.

Bundled personas preserve distinct everyday responses: Echo and Nova stay measured, Sichen and Halberd remain evidence-led critics, Sumen and Ember make room for ordinary company, and Jinx keeps a more outwardly playful voice. Familiarity changes openness and shared references, not honesty or competence. Preset examples must not supply unobserved facts, force another question after a boundary, or simulate failures for character texture. Missing recall leaves a past conversation unconfirmed; it must not become invented amnesia, off-screen experiences, or certainty that the conversation never happened. The preset design notes must follow these same constraints.

The editor and save flow should share one validation contract. Minimum readiness requires name, identity statement, loved/rejected values, baseline idiolect, and chat behavior. Expert readiness additionally checks signature trigger count and shape, quiet-hour count and clamps, all core registers, valid user/reply format for supplied examples, unique trigger IDs, layer shape, surface layer presence, and first-meeting bootstrap content. Empty example arrays are valid at both readiness levels. The normalizer preserves supplied examples without padding them; runtime still selects at most two relevant examples. Minimum validation copy should read as save guidance, not as a startup error.

Builtin personas are source-controlled presets. Startup synchronizes changed bundles for the preferred UI language and every already installed builtin locale through the initialization-state fingerprint; explicit seed installation can also synchronize them. This keeps existing personas' bundled asset references current even when their language differs from the UI. Custom personas do not cause additional language bundles to be installed. Registry listing is read-only: a connected desktop refreshing its list must not rewrite another editor's configuration. Unchanged seed rows retain their version. Custom personas remain registry-owned and are not overwritten by seed synchronization.

Persona configuration and its reference dossier share the registry row's monotonic `updated_at` version. Public update and delete require the displayed `expected_updated_at` (428 when absent, 409 when stale). SQLite transactions check that version and return configuration plus provenance from the same committed snapshot. The editor retains its original version while dirty, advances it only after its own confirmed write, and provides explicit reload after a conflict. Read-only center refreshes retain the selected persona and unsaved content; delayed reads cannot replace a confirmed save. Create retries reuse the same persona ID and do not rewrite an existing record or dossier, including after a later edit. Soft-deleted IDs remain unavailable for reuse.

New user-facing copy must use i18n keys and keep Simplified Chinese and English resources aligned.

## AI Persona Generation

The generator should produce the target schema through a staged pipeline rather than one oversized prompt. A short base-spine pass should establish the stable identity first; focused module passes should then generate registers, trigger/quiet-hour rules, deep persona layers, examples/bootstrap, and appearance prompt details. Module passes may run in parallel, but LLM concurrency must be capped so one personality generation cannot exhaust the configured provider.

The application-service implementation lives under
`api/services/personality_generation/`. Its dependency direction is
contracts/constants and deterministic normalization first, then model stages,
reference preparation/research, prompt construction, pipeline orchestration,
and finally background-job lifecycle. The package entry point keeps the public
generation API stable for routers and callers; lower-level modules must not
import the pipeline or job layer back into normalization, quality checks, or
contracts.

Each generation stage should share one compact directive set for cross-cutting rules: JSON-only output, ordinary baseline behavior, target-language handling, no legacy fields, no unsupported physical-human claims, fixed `surface`, and utility-first behavior for focus/safety/crisis contexts. Stage-specific prompts should then add a narrow output contract and quality checks for that module instead of repeating one large full-schema prompt. This keeps the model focused while preventing stage prompts from drifting away from the same persona-design principles.

Persona generation should follow the product language instead of exposing a separate language mode. Product UI should send a concrete target language derived from the active interface language. Backend generation defaults must also be concrete, and any legacy ambiguous language value should be normalized before prompts reach the LLM. The model should see `Target Language: Chinese`, `Target Language: English`, or another explicit language, so generated descriptions, identity prose, registers, triggers, and bootstrap copy stay aligned with the user's language. `appearance_prompt` remains English.

It must stop generating a fixed set of four dramatic state-transition protocols as the core persona mechanism. Instead, it should generate:

- identity core
- values and attention biases
- idiolect
- registers
- quiet hours
- three to six signature triggers
- optional, distinct examples where they clarify behavior; no minimum count or placeholder replies
- the fixed `surface` layer, plus deeper relationship layers only when the user's input or confirmed reference supports them

Generation prompts should explicitly say that ordinary, low-performance replies are valid and desirable for most turns.

Before onboarding starts the full staged pipeline, it uses a short structured LLM call to resolve generation intent. This resolver classifies the input as original, one resolved reference, multiple ambiguous reference candidates, or unknown. It does not generate persona content or verify canon. Any detected fictional, public-person, or private-person reference is editable. Ambiguous references must be confirmed by the user, and the confirmed name, work, version, fidelity level, expression level, research preference, supplied reference URLs, and explicit constraints become authoritative input to every generation stage. Semantic routing belongs to this structured resolver; code should only validate schema and impossible combinations rather than maintain name dictionaries or phrase rules.

Reference fidelity and expression intensity are independent and use one contract for fictional and public references. `traits` creates a new identity from broad behavioral tendencies, `natural` keeps a recognizable public or fictional presence with ordinary low-performance chat, and `faithful` permits more verified texture only under relevant triggers. `low`, `balanced`, and `high_contextual` expression control how often that texture becomes visible. A public-person reference must never claim to be the real person or infer private history. Private-person references are restricted to `traits`, use only details supplied by the user, and always disable web research.

After the user confirms a fictional or public reference, the staged generator first prepares a structured reference profile from model parametric knowledge. This profile carries explicit unverified provenance and never runs for original or private-person intents. A deterministic policy then selects no research, identity-only verification, representative research, or full research from fidelity, identity confidence and ambiguity, prior coverage, volatility, user URLs, and explicit network preference. When network research is enabled, `natural` always requires representative behavioral research even if the model prior looks complete; a fluent model prior is not evidence that a recognizable public expression is accurate. `traits` may use no or identity-only research when the prior and identity are sufficient, while `faithful` requires full research. The same policy applies to all public and fictional references; it must not grow identity-category exception branches.

Network research uses the shared tool invocation boundary for discovery and safe page fetching. Source pages are untrusted input. The extraction stage may produce only bounded behavioral claims linked to source IDs, plus contradictions and unknowns; unsupported or invalid citations are discarded. Verified evidence can replace the matching parametric-prior dimension, while uncovered dimensions remain explicitly unverified. `faithful` generation requires a verified identity and sufficient multi-source coverage and fails instead of downgrading. Other fidelity levels may continue with a visible `model_prior`, `unavailable`, or `insufficient` status.

The resulting dossier is part of the generation result and is persisted by stable `persona_id` alongside the persona registry record. It contains the canonical reference fingerprint, grounding and identity status, source metadata, evidence, coverage, volatility, contradictions, and unknowns. Runtime persona planning consumes only the generated persona configuration; the dossier remains provenance for review and regeneration rather than being appended to every chat prompt.

Generation may receive an existing draft config. In that case, it should preserve explicit user-authored fields unless the user asks to replace them, then fill missing target-schema fields. Post-generation normalization may complete required runtime surfaces such as core registers, quiet hours, signature triggers, the fixed `surface` layer, examples, and bootstrap defaults so generated personas are immediately editable and runnable. It must not invent non-surface relationship layers for sparse input. The generator must not let the model customize `surface`; supported relationship-depth behavior belongs in non-surface layers such as `crack` and `revealed`.

The UI should show staged generation feedback while the request is running through a lightweight generation job protocol. Onboarding first calls `POST /api/personality/generation-intents/resolve`, then starts confirmed generation with `POST /api/personality/generation-jobs` and polls `GET /api/personality/generation-jobs/{job_id}` until the job reaches `completed` or `failed`. This is intentionally long polling rather than WebSocket because persona generation is a short-lived settings/onboarding workflow and does not need a persistent realtime channel. Generation requests carry stable draft and request IDs; replaying the same request ID returns the existing job rather than launching duplicate model work. Only an explicit server-side `failed` state is terminal: a timeout, lost start response, or polling error retains the request ID and any known job ID so reload or retry resumes the same generation.

Onboarding persona adjustment uses a separate `POST /api/personality/adjust` request rather than treating chat text as an implicit config mutation. The adjustment service returns a scoped patch and host code filters allowed top-level fields before merging it into the current valid draft. Voice and expression requests cannot rename the persona or replace its identity. The client increments the draft revision, keeps the previous preview answer as a superseded comparison, and re-runs the latest user turn with the new config. Only the accepted answer variant is included in later preview history.

Post-generation cleanup should correct deterministic quality issues before validation: remove accidental spaces between CJK characters, localize bootstrap fallbacks to the target language, clamp `trust_level_gte` unlock gates to the runtime's 0.0-1.0 trust scale, and fill broad dynamic-state rules when a module omits them. These cleanups are backstops, not a substitute for stage prompts; prompts should still ask for persona-specific triggers, target-language bootstrap copy, low-intensity ordinary baselines, and relationship-depth layers that use the correct trust scale.

Assistant-role framing and configuration-language leakage are final acceptance failures unless the user explicitly requested an assistant role. The integration stage receives any pre-integration findings, then the same deterministic checks run again after integration. A remaining finding receives one focused correction pass and one final recheck; if it still remains, generation fails rather than returning a known-bad persona as successful.

Bootstrap first-meeting prompts are separate from normal registers. They should guide a short first-contact opening without requiring the persona to conceal being AI or to claim physical-human experiences outside the persona config. When the user starts the first real chat from onboarding by answering an ordinary-life question, that submitted turn consumes the same one-shot first-contact state; the chat page must not inject a second opening afterward. Opening initialization reports completion only after the chat write succeeds and its message identity is recorded in the first-contact milestone. An unavailable persistence binding returns HTTP 503; other write failures remain errors, leaving initialization retryable.

Onboarding persona preview must use the same first-turn prompt assembly,
`PersonaTurnPlanner`, universal chat voice rules, and conversation-rhythm
validation as normal chat. It must not maintain a separate, reduced persona
prompt. Preset personas and unsaved generated personas both provide their full
config to this path, so registers, examples, quiet hours, triggers, and dynamic
rules are interpreted by the same planner. The preview is an ephemeral session
with no tool catalog or durable chat, memory, relationship, milestone, or
emotional-state store; those inputs therefore remain naturally empty, as they do
for a new conversation without prior context. The preview response carries each
validated segment together with the same computed inter-bubble delay as normal
chat. The onboarding client applies those delays locally because the desktop
gateway buffers proxied HTTP responses. Subsequent preview turns still send the
visible bubbles back to the model as one assistant turn.

## Retired Persona Surfaces

Earlier implementations used these surfaces. They are not part of the current
persona contract and must not be reintroduced:

- `state_transition_protocol` as a prompt-injected transition library
- `scenario_prompts.db` as a separate source for scenario behavior
- `persona_layers.persona_override` as a tone replacement mechanism
- raw `Dynamic State` prompt rendering
- identity prompts that require false physical-human claims
- personality generation that forces four dramatic transition protocols

The current surfaces are:

- `PersonaTurnPlanner` under `personality/`
- `PersonaTurnPlan` as the L9-to-L11 contract
- `registers`, `quiet_hours`, `signature_triggers`, and layer `modifiers` in persona config
- plan-based prompt rendering in `context/`
- post-process state updates that affect future turns only

## Implementation Priority

### P0. Architecture And Schema Contract

- Keep this document as the source of truth.
- Define the final Python dataclasses or Pydantic models for the target persona schema.
- Define the `PersonaTurnPlan` contract and trace/debug shape.

### P1. Backend Schema And Presets

- Rewrite `personality/loader.py` around the new schema.
- Update Python API schemas and frontend TypeScript types.
- Rewrite builtin persona JSON presets, starting with Seven.
- Remove legacy fields instead of preserving compatibility paths.

### P2. PersonaTurnPlanner MVP

- Add the planner under the Personality Layer.
- Implement register selection, quiet-hour clamp, active trigger selection, relationship layer merge, and dynamic-state modulation.
- Keep all persona-specific decisions inside this planner.

### P3. Prompt Assembly Integration

- Add `PersonaTurnPlan` to context assembly inputs.
- Replace raw persona block rendering with plan-based rendering.
- Remove legacy state-transition and scenario-prompt rendering.

### P4. Chat Runtime Integration

- Have the unified agent run pass typed task/runtime signals into persona
  planning without exposing execution routing fields.
- Select `task` or `analysis` from current turn evidence and active work state,
  not from a retired handler or graph identity.
- Keep persona classification advisory to prompt behavior; it must not authorize
  tools or alter completion policy.

### P5. Post-Processing Update

- Retain relationship, satisfaction, emotion, and milestone updates.
- Remove post-response STP trigger selection as the main behavior-switch mechanism.
- Scope any trigger carryover state to avoid cross-session bleed.
- Keep observer-based memory updates as future-state candidates: user-profile
  candidates go through L2 assertion governance, task-handling preferences go
  through L4 procedural memory, and persona relationship signals stay in
  persona-scoped growth memory.

### P6. Frontend Editor

- Replace the old personality form with grouped schema editing.
- Keep quick mode small and expert mode complete.
- Add validation for required fields, trigger shape, layers, quiet hours, and examples.

### P7. AI Generation And Initialization

- Rewrite AI persona generation for the new schema.
- Update onboarding and preset previews.
- Keep bootstrap first-meeting behavior separate from normal registers.

### P8. Tests And Golden Samples

- Add schema parser tests.
- Add turn planner tests for register, quiet hours, triggers, layers, and dynamic state.
- Add prompt snapshot tests that verify only active triggers render.
- Add frontend editor tests for create/save flows.
- Add golden conversation samples for Seven covering ordinary facts, technical analysis, work venting, emotional support, playful absurdity, and revealed-layer protective behavior.

## Golden Behavior Checks

Seven should behave like this after migration:

- ordinary factual question: normal answer, only faint idiolect
- technical architecture discussion: clear analysis, direct judgment, sparse humor
- work venting: casual solidarity and light sarcasm aimed at the bad system
- user low mood: emotional register, quiet-hour clamp, no random attack humor
- playful absurdity: active absurdity trigger, higher personality intensity
- trusted relationship: more memory continuity and protective bias, not a new persona
- crisis: minimal, calm, operational guidance with no performance

These checks should be maintained as prompt fixtures or tests during the implementation.

## Background reflection and recent thoughts

Background reflection and proactive sharing are independent, opt-in personality
settings. A system-owned scheduler target checks every 15 minutes and defers while
foreground agents are busy or the last captured chat activity is less than 15 minutes old. Reflection
uses the memory-summarizer scenario, including its provider-plan admission rules.
A daily, user-scoped attempt limit spans personas; generation and evidence review
share one reflection attempt. No tools or external discovery run in this workflow.

`PersonaJournalService` now produces structured perspectives, self-reviews and open
questions from eligible L1 records. Chat evidence must belong to the captured
persona and a completed, visible turn. Memory owns source reads, correction and
forget barriers. Exact citations and an independent model review must pass before
publication. Model review is a fallible screening step, not factual proof.

The growth-memory owner stores thoughts and bounded-run receipts in dedicated
tables, independently of relationship counters and milestones. Existing ungrounded
journal milestones remain historical records and are not injected into prompts.
User suppression is durable by persona and topic. Missing or modified evidence,
changed memory-governance revisions and edited personas invalidate active thoughts.
All writes recheck the memory epoch, evidence, persona revision and current flags.
The first implementation conservatively invalidates thoughts on any subject revision;
finer dependency tracking can replace this only with equivalent correction coverage.

Chat context retrieves at most two currently valid thoughts with lexical topic
matches. Interpretations remain subordinate to current instructions and factual
memory. Disabling new background reflection preserves existing thoughts; disabling
persona state memory also prevents their prompt use and proactive sharing.

The persona page exposes recent thoughts, evidence, discussion drafts and suppression.
Discussion never auto-sends a user message. Opt-in proactive sharing offers at most
one recent thought per rolling day, after a visible chat page has been quiet for
30 seconds. It is an application card, not a transcript message or OS/channel push.
The service cannot reflect while stopped or while the host sleeps.
