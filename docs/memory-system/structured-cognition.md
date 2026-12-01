# L2 — Structured Cognition

[Memory System Design](../memory-system-design.md)

`L2` stores structured understanding derived from `L1` events. It is organized into three product subdomains:

- **Semantic memory** — Durable entities, relations, preferences, long-term structure
- **State memory** — Latest truth, current status, versioned facts with supersession
- **Episodic memory** — Bounded historical experiences derived from L1 events

Together, these subdomains let Magi answer "who am I / what am I doing / what happened" with evidence, and feed the timeline, profile, and proactive features from one consistent memory substrate.

L2 holds:

- Entity mentions and canonical entities
- Knowledge graph edges (with `fact_kind`, temporal validity, privacy scope)
- Entity facets (sidecar structured attributes)
- Grounded Claim ledger with normalized evidence links, host-owned temporal fields, and exhaustive semantic-route and projection outcomes
- Governed pending-memory reviews for Claim groups that are meaningful but cannot yet be materialized safely
- ToM trait assertions (versioned, with lifecycle states and supersession)
- ToM snapshots (periodically refreshed entity portraits)
- Episodes (bounded activity and theme segments formed from L1 events)
- Experiences (product-grade, evidence-backed narrative memories promoted from episodes and events)
- Durable projection job queue

Source-derived relation candidates reach the L2 knowledge graph through the awareness-owned knowledge graph write queue. That queue is the backpressure boundary for bursty source catch-up runs: it batches edge writes before calling the unified memory facade, while the memory layer remains the owner of graph schema, conflict resolution, evidence merging, and embedding status updates.

Optional entity-scoped semantic edges connect events that share an entity and
meet the embedding-similarity threshold. The per-event edge budget bounds
successful entity-pair writes across all selected siblings, not just the
number of sibling events. Higher-similarity siblings are considered first;
entity pairs within a sibling use stable identity order.

The public `L2CognitionStore` composes repositories for claims, entity facets,
episodes, experiences, assertions, relationships, snapshots, and edge embeddings.
They share a database path and lazy initialization. Reconciliation, snapshot
materialization, feedback, and source withdrawal declare their own dependencies.
The graph conflict repository owns the rule matrix, its lock, and rule updates.
Projection jobs pass their open transaction to the claim repository to record
terminal failures and to the entity-link outbox to publish completed links.
A rollback therefore covers both the queue transition and its dependent writes.

Entity-domain code lives under `memory/l2/entities/`. The catalog owns
canonical entities and aliases, maintenance handles offline cleanup, and
`facets.py` owns sidecar entity attributes.

`L2` is the "evidence-backed interpretation layer", not the raw truth layer.

Key properties:

- Derived from `L1`, not independently produced
- All artifacts carry evidence references
- Confidence-scored
- Supports conflict handling and subsequent correction
- Has exactly one extraction ingress: durable projection jobs written from `L1`
- Does not accept runtime-only events or maintain an in-memory event staging path
- Manual flushing claims pending durable projection rows; it never fabricates unleased extract jobs
- Routes every grounded Claim to explicit graph/assertion projection targets before downstream materialization

## L2 Product Subdomains

**State Memory** stores versioned latest-truth about entities. Assertions follow a lifecycle:

- Status values: `tentative` → `corroborated` → `stable`; can transition to `superseded`, `expired`, `archived`, or `user_rejected`
- Supersession: When a fact changes (e.g. "I moved from Hangzhou to Shanghai"), the old assertion is marked `superseded` with `superseded_by` / `superseded_at` linking to the new one. This is a normal lifecycle transition, not a contradiction.
- Decay policies: `session_decay`, `fast_decay`, `time_window`, `evidence_only`, `none`
- Memory subdomain tag: `memory_subdomain` distinguishes `'state'` (mood, stress, engagement) from `'semantic'` (preferences, long-term facts) within assertions
- Reconciliation: the cognition store's `reconcile_entity()` re-derives confidence and stability from evidence counts and time spans. This is the sole reconciliation path; LLM services do not infer lifecycle state or select winning trait values. Writes compare the source snapshot with current storage, including feedback and evidence membership; a stale computation neither overwrites a newer confirmation/evidence update nor publishes an outcome to downstream insights. A later pass recomputes from the new state.
- Snapshot evolution: `refresh_entity_snapshot()` rebuilds from reconciled assertions + graph edges, maintaining `core_traits_history`, `preferences_history`, `relationship_history`, `mood_trajectory`, and `emerging_signals`

Assertion family semantics are centralized in `backend/src/magi/memory/l2/assertion_family_policy.py`. The canonical families are `stress`, `mood`, `engagement`, `trigger`, `relationship_shift`, `group_atmosphere`, `public_sentiment`, `identity_profile`, `communication_profile`, `preference_profile`, `interest_profile`, `project_profile`, `goal_profile`, `routine_profile`, and `state_profile`. Families describe meaning, not retention: `preference_profile` is reserved for actual likes and dislikes, `interest_profile` describes grounded attention or interest without claiming affinity, `project_profile` describes active project work, `goal_profile` represents a concrete near-term intention and is always bounded recent context rather than durable identity or snapshot core-trait material, and `routine_profile` owns repeated behavior rhythms and habits. Each family policy defines its durable description, baseline lifecycle defaults, snapshot bucket, and value-localization expectation. Runtime confidence and TTL tuning lives under `agent.memory.l2.assertion`, and host materialization plus assertion reconciliation read those config-backed values rather than maintaining separate TTL or state-threshold constants. These policies drive host validation, materialization defaults, decay, and snapshot placement; they are not model prompt instructions.

Profile assertion confidence and profile assertion horizon are separate decisions. Validation state answers how well supported a judgement is; the host-owned promotion evaluator answers whether the same grounded material remains event-only, is useful as recent context, or is durable enough for long-term profile use. Event-only profile candidates are not persisted as assertions. Recent profile assertions use a bounded time window and may be renewed by new evidence. Durable assertions use evidence-governed lifetime and are not downgraded merely because no new event arrived. User confirmation changes confidence but does not by itself turn recent context into a durable trait.

Claim-backed promotion recomputes both occurrence statistics and policy metadata from the complete active Claim/evidence ledger for the routed slot and canonical value. Fact kind, predicate, temporal cue, evidence class, source strength, and durable permission do not come from the event currently being processed. Direct user self-report has authority over weaker replay evidence; without it, whitelisted sustained-engagement predicates outrank passive external exposure, and unknown or conflicting metadata falls back conservatively. Removing the stronger evidence may legitimately recompute a weaker horizon, but processing order and restart must not change the result for the same ledger.

Source-event forgetting captures the affected route/value identities before it
redacts Claim receipts, then recomputes materialized assertion and pending-review evidence,
validation state, confidence, retention horizon, expiry, and portrait/snapshot
invalidation from the surviving active ledger in the same immediate
transaction. Ordinary writes remain monotonic and cannot shorten a stronger
horizon; explicit forget governance may downgrade, archive, expire, or later
reactivate a `forget:event` assertion when a subsequent deletion changes the
remaining conservative policy. A preliminary source tombstone excludes any
Claim linked through supporting or antecedent evidence from occurrence statistics
and performs this reconciliation before readable Claim state is destroyed, so a
crash between admission and full cleanup cannot leave an authoritative stale
assertion.
Pending reviews participate in the same Claim-authority retirement before
readable Claim data is scrubbed: shared reviews retain only surviving support,
and the last removed support closes the review in the forget transaction.

Forgetting also deletes every affected materialized user snapshot and its
dependency rows inside the forget transaction, before the subject revision is
advanced. The privacy rebuild therefore starts without the previous snapshot as
an evolution baseline; if the rebuild fails, the deleted snapshot stays hidden.
When a snapshot remains materializable, ordinary situation changes and
corrections may retain the prior snapshot as an evolution baseline. Forgotten
material, however, may never survive as a historical location, transition, or
explanatory sentence in that history.

Claim-backed promotion statistics retain the evidence IDs whose wording selected
an aggregated recent policy, and those policy-defining events must have trusted
calendar provenance. A recent assertion's validation, decay, and TTL anchor is
the latest trusted time in the complete ledger, not whichever event happens to
trigger the current projection attempt. A delayed replay therefore cannot
shorten a recent assertion behind newer trusted evidence.

Family choice shapes downstream handling but does not by itself decide trust. Conflict decisions are primarily source-tier and active-key based: user-authored assertions remain authoritative over behavioral or plugin-derived inference unless the user explicitly corrects or rejects them. Family policy determines whether a value behaves like short-lived state, durable semantic profile, preference snapshot content, or core-trait context after it has passed source-tier and evidence gates.

Assertion API rows expose family metadata, including `trait_value_i18n`, for
structured editors and labels. Complete fact text comes from the shared host
display contract; the frontend must not reconstruct it from controlled or literal
values. Editor submissions preserve the canonical semantic value independently
of the text shown to the user.

The [experience repository](../../backend/src/magi/memory/l2/experiences/store.py) delegates draft and chapter changes to the [draft repository](../../backend/src/magi/memory/l2/experiences/experience_drafts.py) and seed evidence to the [seed repository](../../backend/src/magi/memory/l2/experiences/experience_seeds.py). All three share the same source-visibility checks.

**Episodic Memory** stores bounded historical activity, episode, and experience structure:

- Three tables: `episodes`, `episode_events`, `episodes_fts` (FTS5)
- Episode types: `activity`, `visit`, `session`, `conversation` (each with different time-gap thresholds)
- Streaming formation: `assign_events_to_episode()` hooks into L2 pipeline extract workers; uses time-gap detection and entity/topic overlap for theme continuity
- Status lifecycle: `candidate` → `active` (promotion), then terminal
  `merged` (explicit curation merge into a survivor episode) or `invalidated`
- Promotion reports newly-active episode IDs to callers; L2 formation stays
  L2-only, while runtime callers that hold L1/L2/L3 handles (periodic L2
  maintenance and manual reconsolidation) generate missing L3 episodic summaries
  for those episodes or for active backfill scope
- Product episode lists default to `status='active'`; episode detail reads join
  event memberships with live L2 assertions whose `evidence_events` intersect
  those events; confirmation uses the lightweight assertion feedback path,
  while rejection and editing use the governed correction surface
- Backend add/remove event curation operates on system-suggested nearby candidate
  events, not a global event search. Merge curation chooses a suggested active
  episode and folds it into the current survivor. Split curation uses a
  chronological breakpoint between member events, creates two active child
  episodes, invalidates the source episode, and regenerates child recaps.
- Explicit merges move event memberships to the survivor, mark the absorbed
  episode `merged`, and recompute the survivor `source_event_count` from
  `episode_events`
- User agency fields: `user_label`, `user_note`, `user_pinned`
- Full-text search via FTS5 over `summary`, `label`, `user_label`
- Episodes can overlap and nest via `parent_episode_id`
- Each episode carries `primary_entity_ids`, `primary_place_ids`, `primary_topic_keys`, `continuity_signals`, `dominant_mode`

Episodes are the L2 episodic substrate, not necessarily the final
user-facing memory object. They organize L1 evidence into bounded activity or
theme segments such as browsing bursts, search sessions, debugging windows, or
conversation spans. They may be useful evidence even when they are too shallow,
generic, or source-driven to feel like a meaningful life/work experience.
Default L2 retrieval must not surface episodes as top-level user results.
`experience_recall` returns promoted experiences, with source episodes attached
only as evidence on those experiences. `episode_recall` is reserved for explicit
activity-span recall, but episodes must not be surfaced or ranked as user-facing
hits; any episode use in that path should only narrow an evidence window before
returning L1 events or promoted experiences.

The frontend review routes use the Experience index, draft editor, and detail
surface. Source episodes remain readable through the episode detail API for
draft evidence expansion. Timeline pin/hide actions and operator reconsolidation
keep their episode APIs; no separate episode card, recap editor, or boundary
curation dialogs are mounted in the product UI.

**Experiences** are the product-grade episodic object surfaced in the review
page and timeline. An experience is promoted only when one or more substrate
episodes/events form a narratable memory with a clear theme, evidence boundary,
user involvement, and some change, outcome, decision, discovery, or unresolved
thread worth revisiting. L2 owns the experience identity, membership, lifecycle,
curation state, user-selected cover asset reference, and evidence backlinks. L3
owns the natural-language review and Magi interpretation attached to that
experience. Timeline and review surfaces consume experiences; they do not define
or persist them.

Experience membership must remain evidence anchored. The durable model should
allow membership rows to reference source episodes first and direct L1 events
when finer curation is needed. The source episode remains a supporting segment;
it does not become a new fact source. Any user/profile claim inferred from an
experience must enter the normal assertion pipeline with source policy,
confidence, and evidence links instead of being treated as true because an
experience summary said it.

Experience promotion is a second-stage process over active episodes:

- Build candidates from a single strong episode, adjacent same-theme episodes,
  or repeated cross-day themes.
- Score candidates for narrative quality: theme coherence, user involvement,
  boundary clarity, outcome or turning point, long-term relevance, and duplicate
  overlap with existing experiences.
- The V1 promotion gate applies deterministic quality checks before persistence:
  source/tool-only clusters, technical artifacts, weak boundaries, and candidates
  without user-action signals are rejected at seed level with a recorded reason,
  while user-accepted manual seeds remain promotable.
- Promote only candidates that can be expressed as a concrete natural-language
  memory, not merely as a source/app cluster.
- Generate the L3 experience review after promotion so the prose is attached to
  a stable L2 object with traceable evidence.
- Experience reviews use an experience-specific review prompt rather than the
  shorter episode recap prompt. The review stores a longer narrative plus
  generated intent/outcome metadata; non-fallback reviews refresh generated L2
  title/body fields so review pages and recall use the same prose, while
  user-owned labels and notes stay independent.
- Trigger promotion from both the manual `l2/episodes/reconsolidate` catch-up
  endpoint and the periodic L2 consolidation job, so the review page can refresh
  from the same evidence pipeline instead of relying on frontend-only filters.

User-guided creation follows the same evidence boundary without exposing the
episode substrate as a flat picker. The user starts with a natural-language
description and optional time range. The first retrieval pass uses that request
unchanged against L1, resolves matching events to active episode evidence, and
lets a validated selector include, exclude, or leave candidate evidence as
possibly related. The result is saved as a resumable draft, not an active
experience. The default draft surface is selection-first: it previews the
proposed title and recap, lets the user include or exclude evidence-backed
memory segments, and reveals their event evidence on demand. Editing generated
prose and time bounds is a secondary action rather than the primary review
surface. Draft changes are autosaved. Only explicit user confirmation creates
the active L2 experience and its durable chapter structure; generated text
cannot introduce evidence identifiers that were not retrieved from L1/L2. A
user-selected draft cover is stored in the same local media asset system as an
active experience cover and is carried into the created experience, including
retry reconciliation after a partially completed create operation. Draft and
active review surfaces share the same cover-hero presentation while keeping
their editing actions and lifecycle behavior separate.

Draft text edits, cover uploads, and final creation require the displayed
`expected_updated_at` version. Edits return their committed snapshot; missing
versions return 428 and stale versions return 409. The client serializes text
and cover writes, advances its baseline only from its own receipts, and pauses
autosave on conflict while preserving the draft. Explicit reload discards the
local edits. Read-only center refreshes update pristine drafts; event-count
hydration is a response projection and does not rewrite draft storage. Creation
commits the approved draft, experience, memberships, chapters, distinct counts,
and completion receipt in one SQLite transaction. Failure rolls all of them
back; concurrent or delayed retries return the deterministic existing experience
without changing later annotations or recreating a forgotten experience.
Active experience annotation and cover writes use `annotation_revision`, a
snapshot of the user label, note, cover, pin, identity and status. Generated recap
and count updates do not invalidate a user's edit. SQLite checks the original
revision and returns the saved annotation snapshot in one transaction; missing
versions return 428 and concurrent changes return 409. Editors capture this
version when opened, preserve rejected drafts, and require explicit discard and
reload after a conflict. Background reads started before a successful edit
cannot replace its receipt. Hide and regenerate remain explicit domain commands;
regeneration changes generated fields without replacing user overrides.

**Semantic Memory** stores durable entities, relations, and preferences:

- Knowledge graph edges carry `fact_kind` (`explicit_fact`, `public_topology`, `interaction_evidence`, `stable_preference`) for admission policy enforcement
- Temporal validity: `valid_from` / `valid_to` on edges
- Privacy scope: `privacy_scope` on edges, facets, assertions, episodes, and experiences
- Synonym-aware edge dedup prevents predicate drift
- Confidence accumulation uses noisy-OR: `1 - (1-old)(1-new)`, capped at `agent.memory.l2.confidence.accumulation_cap` (default 0.99)
