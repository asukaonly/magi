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

For relationship recall, ready edge IDs are checked in bounded batches against
the same governed current or historical view as structured reads. Predicate,
effective time, context, and ownership checks precede the vector result limit.
The batch size limits a single governance read, not the lifetime of a matching
edge. The ranking pass keeps ascending distance across the eligible set. Final
hydration rechecks the selected edges against lifecycle and evidence changes.

Optional entity-scoped semantic edges connect events that share an entity and
meet the embedding-similarity threshold. They require the current memory
settings to explicitly enable the feature. Standalone stores without a
settings provider omit the builder. The pipeline owns reporting of builder
errors and propagates projection fencing. The per-event edge budget bounds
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

Assertion family semantics are centralized in `backend/src/magi/memory/l2/assertion_family_policy.py`. The canonical families are `stress`, `mood`, `engagement`, `trigger`, `relationship_shift`, `group_atmosphere`, `public_sentiment`, `identity_profile`, `communication_profile`, `preference_profile`, `interest_profile`, `project_profile`, `goal_profile`, `routine_profile`, and `state_profile`. Families describe meaning, not retention: `preference_profile` is reserved for actual likes and dislikes, `interest_profile` describes grounded attention or interest without claiming affinity, `project_profile` describes active project work, `goal_profile` represents a concrete near-term intention and is always bounded recent context rather than durable identity or snapshot core-trait material, and `routine_profile` owns repeated behavior rhythms and habits. Each family policy defines its durable description, baseline lifecycle defaults, snapshot bucket, and value-localization expectation. Runtime confidence and TTL tuning lives under `agent.memory.l2.assertion`, and host materialization plus assertion reconciliation read those config-backed values rather than maintaining separate TTL or state-threshold constants. Each validation decision reads the typed assertion settings once. The configuration loader supplies defaults for omitted fields. A configuration error must surface before the host substitutes a different confidence curve or retention policy. These policies drive host validation, materialization defaults, decay, and snapshot placement.

The typed `agent.memory.l2.limits` and `agent.memory.l2.confidence` settings own evidence windows, history limits and confidence caps. Each episode consolidation pass uses one `agent.memory.l2.episode` policy for promotion, standout selection and merging.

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

Profile settings use the same literal slot identity as chat projections.
Each edited field requires retained L1 audit evidence and passes correction,
scope, and forget checks before L2 confirms it in the write transaction.
Confirmation adds evidence to an equal value. Replacement closes the prior
version and retains its history. Both operations resolve pending shadows in
that global slot and leave scoped versions untouched. An explicit clear keeps
an empty confirmed version to stop delayed projections and tentative reports
from restoring an old value. This marker is excluded from fact reads. Clearing
a profile field changes the current preference and preserves source history.
Deleting the underlying material remains a separate forget operation.

Assertion API rows expose family metadata, including `trait_value_i18n`, for
structured editors and labels. Complete fact text comes from the shared host
display contract; the frontend must not reconstruct it from controlled or literal
values. Editor submissions preserve the canonical semantic value independently
of the text shown to the user.

**Episodic Memory** stores bounded historical activity, episode, and experience structure:

- Three tables: `episodes`, `episode_events`, `episodes_fts` (FTS5)
- Episode types: `activity`, `visit`, `session`, `conversation` (each with different time-gap thresholds)
- Streaming formation: `assign_events_to_episode()` hooks into L2 pipeline extract workers; splits multi-event batches along episode-type and time-gap boundaries before matching or creating candidate episodes, binds per-event entity/place/topic anchors from both materialized candidates and resolved Phase 1 entity mentions without smearing anchors across distant events in the same batch, and uses time-gap detection plus entity/topic overlap for theme continuity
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

### Confirmed experiences

An experience records the original events a user chose to keep together.
[Timeline](../timeline-domain-architecture.md#experience-organization) owns
selection, suggestions, continuation and review actions. The
[Memory write port](../../backend/src/magi/memory/l2/experiences/curation.py)
checks visibility, owner and revisions and persists the result in
`memory_shared`. Only direct original IDs are counted. Changing an Episode
never enlarges a saved experience. Phase membership is a disjoint subset of
those IDs. Unassigned originals and experiences with no phases are valid.

[Draft confirmation](../../backend/src/magi/memory/l2/experiences/curation_drafts.py)
uses a write transaction to check the selected set, the target state and
revision, add members, recompute the occurrence range, record the idempotent
result and remove the private draft. An existing target keeps its own title,
note, cover and phases. A repeated key with changed input conflicts. A retry
after deletion cannot recreate the object. A draft uses an integer millisecond
version with a minimum increment of one, safe across the gateway and webview.
After a concurrent draft edit the user may reapply pending title and note
fields to a freshly authorized revision. The editor never replays a previous
confirmation, destination, cover or selection as part of text recovery.
Deleting a continuation target detaches independent drafts in the same
transaction. Each becomes a new manual selection with a fresh revision.
Only the local owner can reopen it and explicitly confirm the new experience.
Source withdrawal still removes drafts that depend on the forgotten original.
Pinning changes the annotation digest without changing continuation eligibility.
An outdated target or changed offer never commits implicitly. The editor can
explicitly convert a draft to manual mode by resubmitting a selection from
its authorized originals, clearing the target and preserving independent edits.
This advances the draft revision and requires a separate confirmation.

Structure and user decisions carry distinct revisions. Annotations use a digest
of identity, visibility, label, note, cover and pin. A missing precondition
returns 428 and a stale one returns 409. Hiding and completion are independent.
Explicit exclusions require restoration before the record can rejoin. Removing
a member retracts the generated review. A hand-written phase keeps its
identity, title and remaining members. Empty phases disappear. Restoring a
member returns it to the same phase if it still exists. Forgetting removes
the link permanently. Independent handwritten fields remain until the last
legal original is lost.

`experience_recall` can cite a confirmed, active experience when its complete
evidence is authorized. Personal history and model access have different
permissions. See [retrieval](retrieval.md#experience-evidence-and-user-corrections)
and [governance](corrections.md#experience-and-correction-application-boundaries).
Episodes remain available for explicit activity-window lookup. Ordinary
consolidation only maintains episodes. It cannot create experiences.
The general L2 facade and its experience repository expose reads and source
governance. They expose no raw seed, draft, membership or annotation writers.
Tests construct exceptional source graphs under `backend/tests/_shared/`
without installing a second write path in the service.

**Semantic Memory** stores durable entities, relations, and preferences:

- Knowledge graph edges carry `fact_kind` (`explicit_fact`, `public_topology`, `interaction_evidence`, `stable_preference`) for admission policy enforcement
- Temporal validity: `valid_from` / `valid_to` on edges
- Privacy scope: `privacy_scope` on edges, facets, assertions, episodes, and experiences
- Synonym-aware edge dedup prevents predicate drift
- Confidence accumulation uses noisy-OR: `1 - (1-old)(1-new)`, capped at `agent.memory.l2.confidence.accumulation_cap` (default 0.99)
