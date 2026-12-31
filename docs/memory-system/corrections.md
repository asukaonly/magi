# Correction, review and user agency

[Memory System Design](../memory-system-design.md)

## User Agency and Privacy

For as-of relationship reads, [historical candidate queries](../../backend/src/magi/memory/l2/retrieval/relationship_history_sql.py) apply identity, direction and time filters before the relationship reader resolves evidence.

Retrieval treats the answer model and each auxiliary adapter as separate recipients.
Cloud-bound intent, query expansion, assertion selection, manifest ranking and grounding
apply egress policy before the provider call. When a ranker cannot see a candidate,
retrieval keeps its local ranking. The answer model still receives only the evidence
permitted for its own endpoint. Recent-activity summaries require readable original
evidence for the current user and recipient. Structured statistics filter source rows
before counting or rendering details. The retrieval trace and governed claim scopes
retain the canonical context IDs resolved for the request. Free text and source
metadata still pass through the normal cloud masking rules.

Retrieval, background L2 extraction and L3 summary generation share the same
recipient policy. The receiving adapter's configured endpoint determines whether
cloud rules apply. Loopback, private IP addresses, `.local` hosts and
`host.docker.internal` are treated as local. An unknown endpoint uses cloud rules.
The policy sees the configured endpoint only, including when it is a proxy.

For a cloud request, check each complete original before truncating or rendering
evidence. An explicit local-only flag excludes the whole record even when automatic
filtering is disabled. When enabled, configured domain and file path patterns
and recognizable credentials or identity/payment numbers also exclude the record.
The optional final text mask covers recognizable sensitive values in the remaining
model input. These checks run locally without sending text to a classifier. An
unmarked personal detail with no matching rule can reach a cloud model.

Background persona reflection and attention watches can feed multiple recipients.
Their shared evidence reader requires cloud-eligible originals, even during local
chat. It checks the current policy again when reading previously used evidence.
Both workflows recheck authorization before the second model review and before
publication. Dismissed reflection topics stay out of future prompts. These
restrictions do not remove the original local records or disable local search.

Chat citation snapshots are display data, not continuing authorization. History
reads verify cited originals under the current user. Conditional history
reads and the ambient activity cache use the shared durable visibility revision
alongside the clear generation and local projection versions. Reassigning a
correction to another event invalidates a cached page even when row counts
stay unchanged. The history API rechecks the revision after reading. A race
requires a fresh page. If the revision is unavailable, it returns transcript
text without reusing a cached page or exposing citations. Feedback reads also use
the current core model endpoint and check the full lineage in active storage
or governed archives. Missing, changed, or unreadable evidence is omitted.
When the allowed set shrinks the prior answer excerpt and aggregate coverage
are discarded. With no verifiable citations the recheck is unavailable.
Feedback runs do not replay the conversation, quoted replies or recent tool
state, and cannot substitute a new memory search for the original citations.
Source withdrawal also asks the selected chat storage owner to prune exact
event references in saved message and delivery payloads. Losing one source
removes that whole finding and its aggregate coverage. Unrelated citations
stay in place. Channel deliveries omit both internal preview fields. New
[vaults](../memory-data-portability.md) exclude cached previews altogether.
Independent chat message text remains part of the transcript until removed
through chat deletion.

Users can interact with L2 artifacts directly:

- **Pending-memory decision**: confirm, reject, or confirm with a literal-value/summary edit through the versioned review command; the host creates any resulting authoritative Assertion atomically.
- **Assertion confirmation**: `apply_user_feedback(assertion_id, "confirmed")` strengthens the current evidence-backed interpretation without creating a correction.
- **Assertion or relationship correction**: the unified correction service records `record_error`, `situation_changed`, or `scope_refinement` and applies the same governance rules regardless of whether the caller is About You, Manage Memory, or a future chat flow.
- **Correction history and revert**: the correction action and safe immutable versions remain queryable; forgotten content is redacted rather than exposed through history. Revert eligibility is computed by the backend, and only the latest applicable correction can be reverted. If a future-dated correction is made irrelevant by an explicit forget action, it remains visible as cancelled history and is never activated or offered for revert.
- **Assertion objects after correction**: catalog targets use canonical names.
  A text target requires a live routed Claim or the exact captured target of an
  active correction with the same subject, predecessor, slot, trait, value and
  target scope. Lists, counts, history, portrait and retrieval use this authority.
  A replacement never borrows its predecessor's natural-language summary.
  A new independent manual correction made after a source event was forgotten
  may establish the same value again. Only the new version is displayable under
  that authority. The old event, forgotten version and its notes remain hidden.
  Missing names stay unresolved and cannot supply a portrait prompt fact or
  a memory-query finding. The answer projection requires a governed target for
  a controlled preference. A catalog miss cannot fall back to an entity ID,
  its slug, an old display name or a literal from a different authority.
- **Episode annotation**: `update_episode()` supports `user_label`, `user_note`, `user_pinned` fields
- **Episode review curation**: active episodes can regenerate their L3 recap,
  add or remove suggested member events, merge with a suggested active episode,
  or split into two chronological child episodes by event breakpoint. User-facing
  episode review surfaces should default to curated chapter-like episodes and
  keep raw L1 event identifiers in evidence/debug paths rather than primary
  reading views.
- **Experience review curation** takes place in Timeline. The user can edit
  annotations, upload a cover, change members and phases, complete or reopen,
  hide or restore, and delete the grouping. Requesting a model review creates a
  private preview. Only explicit acceptance publishes an interpretation.
- **Forget entity**: `forget_entity(entity_id)` — cascade soft-delete across KG edges, assertions, facets, episodes, retained relationship history, and dependent projections
- **Forget time range**: `forget_time_range(start, end)` — invalidates overlapping episodes and removes only assertion/relationship evidence whose original occurrence falls in the range; a claim remains current when independent evidence remains
- **Forget episode**: `forget_episode(episode_id)` — invalidates the episode, optionally returns member event IDs

Forgetting a time range removes that occurrence; it does not declare that the
same fact can never become true again. A later explicit user correction may
establish a new validity segment without restoring evidence from the forgotten
period. Forgetting an entity remains a durable barrier against passive replay of
the forgotten claims, including replay under a different context scope. Events
already known to support that entity receive a full derivative barrier. Older
unfinished projection jobs receive a narrower entity-candidate barrier instead:
they may still produce unrelated memories, but assertions, relationships,
catalog entries, facets, and episode memberships for the forgotten entity are
rejected. This keeps a large projection backlog usable without allowing an old
in-flight task to recreate the deleted entity. Immediately before catalog
deletion, the final canonical name and alias set is copied atomically onto every
full and candidate event barrier, so a name added while selection is paging
cannot let an older job recreate the same entity under a different identifier.
Entity forgetting also waits for the current L2 projection batch to finish and
holds that boundary through selection and cleanup; queued unrelated jobs resume
afterward under the narrower candidate rules.

For normal observations, the [L2 store](../../backend/src/magi/memory/l2/store.py)
delegates single writes, batches and corroboration to the
[relationship writer](../../backend/src/magi/memory/l2/graph/writes.py).
The writer receives the conflict rules and evidence timestamp reader from the store.
It commits the relationship, evidence and version history together. A batch
uses one transaction. A failure while writing a later version rolls back the
earlier observations in that batch.

The [L2 source-forget operation](../../backend/src/magi/memory/l2/governance/source_event_forgetting.py)
owns the transaction across graph, assertion, entity, and experience updates.
Both paths use the [graph support rules](../../backend/src/magi/memory/l2/graph/support.py)
to distinguish the full evidence for a validity period from the IDs shown on
the relationship. The graph looks up deleted event IDs in the evidence ledger and includes links
from relationship snapshots and user corrections. For each affected relationship
period it counts distinct supporting event IDs before and after removal.
If confidence was `p` and `r` of `n` events remain, confidence becomes
`1 - (1 - p) ** (r / n)`. A relationship supported by 100 events therefore
uses 99/100 after one is removed, even when its displayed evidence list holds
only 50 IDs. Multiple IDs can come from one observation. The observation count
can decrease on withdrawal and is capped by the remaining support. Removing the
last support archives the relationship. A repeated deletion leaves its version
and confidence intact. [Graph retraction](../../backend/src/magi/memory/l2/graph/source_event_forgetting.py)
and [SQLite regressions](../../backend/tests/memory/l2/test_relationship_evidence_retraction.py).

The [assertion writer](../../backend/src/magi/memory/l2/assertions/write.py)
owns candidate writes, including preference assertions. The L2 store supplies
the L1 evidence clock and independent-source counter. For Claim projections,
the assertion, supporting evidence and Claim outcome commit together. When a
user confirms a pending review, the writer uses the review transaction's
connection so a failed receipt rolls back the assertion and review together.

For user preferences, the source-forget operation starts with the deleted event IDs.
It locates the assertion rows that admitted those events, their user corrections,
and any grounded Claims that depended on them. Each affected preference is
reevaluated using its surviving independent sources. Multiple imports of the
same content contribute one group as long as any copy survives. A preference
with 100 independent sources therefore retains 99 after one is removed, even
when its evidence preview shows only 50 IDs. Directly written preferences use
the active L1 evidence keys. Claim-backed preferences use the supporting
evidence of active Claims for the same value and validity period. Periodic
reconciliation reads the same support after restart.

When the last source is deleted, an inferred preference is archived. A
preference the user explicitly confirmed remains confirmed, with the deleted
evidence removed. If the deleted event was itself the source of a user
correction, the existing correction-withdrawal rules apply. Replaying a
completed deletion preserves both the preference state and its update time.
See the [retraction implementation](../../backend/src/magi/memory/l2/assertions/source_event_forgetting.py)
and [SQLite regressions](../../backend/tests/memory/l2/test_preference_source_retraction.py).

[Entity evidence reconciliation](../../backend/src/magi/memory/l2/entities/source_event_forgetting.py)
uses that same connection to remove unsupported mentions, names, aliases, and
facets. If a canonical name loses its source, the entity keeps an independently
assigned name or uses surviving evidence. Vector cleanup and view refresh
follow the commit. Forgetting and relationship corrections mark retired graph
edges as pending until the vector index confirms deletion, so maintenance can
resume after an interruption. Forgetting removes existing entity and relationship
vectors even with L2 embedding turned off. Relationship cleanup shares the
embedding publisher's lock and checks the current edge state before deletion.

[Experience evidence retraction](../../backend/src/magi/memory/l2/experiences/source_event_forgetting.py)
uses the same transaction. It resolves event-to-episode links before removing
dependent drafts, detaches the forgotten members from chapters and seeds, and
retires outdated recaps. A curated selection of direct originals survives
an episode-only change. Removing an original recomputes the count and range
and retires fields derived from the removed evidence. The last lost original
invalidates the experience and its independent annotations. A stale receipt
cannot replay the withdrawn selection.

Forget governance is stored independently from the mutable assertion or
relationship row. Claim barriers, forgotten evidence identities, and correction
lineage barriers therefore survive archival, maintenance purges, source replay,
and correction reverts. The claim-to-evidence ledger is unbounded and separate
from the small evidence list kept on the visible L2 row. When L1 is available,
each evidence item uses its canonical L1 occurrence time, even when one L2 write
contains evidence from several moments. Historical relationship reads apply the
same barriers and remove forgotten evidence before returning a version.

If a forget action removes a future replacement before it takes effect, the
scheduled correction is cancelled atomically: its rules are disabled, the
original current value is restored when that value was not itself forgotten,
and the scheduler will not activate the cancelled transition later. After any
forget operation, affected snapshots, profile and portrait projections, and L3
insights are hidden and rebuilt from the remaining sources under the new subject
revision. A failed rebuild never exposes the stale projection.

Database upgrades conservatively recover legacy forget markers and historical
relationship evidence. Old archived assertion rows that match the former forget
shape are protected from replay rather than risk reviving content the user had
already removed.

The product exposes this agency through three complementary surfaces. The
**Pending** workspace and memory Overview consume one discriminated pending-memory
read model that combines pre-materialization reviews, tentative or contradicted
Assertions, and reviewable memory stories. They share the same visual decision
lane while dispatching each item to its owning governed command. A
pre-materialization review offers confirm, reject, and edit-then-confirm. Its edit
form shows the complete fact as read-only context and edits a separate literal or
controlled semantic value. It submits only that value, never an unchanged summary
that may describe the previous meaning. Controlled values use localized choices;
the request retains the corresponding canonical value.
**About You**
keeps its grouped summaries read-only and lets the user open the exact source
behind a long-term understanding or a review item. Assertion-backed items use the
governed correction flow, while profile-backed items open Personal Profile because
that is their authoritative source. Confirmation remains a quick action; rejection
and editing open the same governed correction flow. **Manage Memory** provides the
complete assertion and relationship flow, including the
three user meanings (the record was wrong, the situation changed, or the claim
only applies in a specific context), an impact explanation before saving,
immutable history, and revert for the latest active correction. Superseded and
user-rejected records remain discoverable there so their history and valid revert
actions are not lost. The **Knowledge** workspace follows the same boundary:
confirmation remains lightweight, while rejection and editing open the shared
governed correction flow instead of writing assertion rows directly. Snapshots,
portrait summaries, and L3 summaries remain read-only projections; users correct
their supporting assertions or relationships instead of editing derived output.
Raw L1 events are historical evidence and are deleted or forgotten through their
own explicit controls, never "corrected" as if the captured event had not happened.

Durable correction is separate from chat answer rechecking. The public correction
surface is `POST /api/memory/l2/corrections`, with history at
`GET /api/memory/l2/corrections` and revert at
`POST /api/memory/l2/corrections/{correction_id}/revert`. Lightweight assertion
confirmation remains available through
`PATCH /api/memory/l2/assertions/{assertion_id}/feedback`, and that endpoint only
accepts `confirmed`. Rejection and editing of assertions or relationships always
use the governed correction surface; there are no separate public assertion-edit
or relationship-reject shortcuts. The desktop gateway does not implement these
mutations; it forwards them to the Python runtime so desktop and browser callers
share the same governance rules.

Each correction persists the previous claim, the user's reason, any replacement,
its time or scope, and an executable rule that guards future writes. An incorrect
claim is blocked from becoming current again when old events are replayed or a
source is resynchronized. A changed situation closes the previous time range;
a scoped refinement is only current when the query scope matches. Replacement
claims do not inherit evidence that supported the rejected value. Time-bounded
rules are evaluated against when the candidate evidence was observed, so evidence
from before a scheduled change cannot be governed as though the change had already
happened.

Corrections form a lineage over the current claim rather than independent undo
buttons. In an `A -> B -> C` sequence, the correction that produced `C` is the
only immediately revertible action; reverting it returns to the state owned by
the preceding step without overwriting evidence or changes created afterward.
The older correction becomes eligible only when no newer active correction still
depends on it. The API owns `can_revert`; clients must not infer eligibility from
timestamps, visible status, or the presence of a replacement.

The request identity used for retries is stored separately from mutable claim
identities in the same transaction as the correction. Entity repair and identity
merges never rewrite it. A retry therefore remains the same operation after a
claim moves, while reuse of that request identity with different content is
rejected. Corrections created before this immutable identity existed are not
assigned a guessed identity during migration; an unverifiable legacy retry fails
closed instead of being mistaken for a different operation.

Apply, retry, and revert responses all expose the claim that is current at the
response read snapshot. They never return an archived replacement merely because
that row was created by the requested correction, and a retry follows later
corrections or identity merges to the actual current descendant. For a scheduled
change, the current claim remains the committed claim until activation; callers
that need to address the future segment use the correction's explicit replacement
target instead of treating it as current.

Correction scopes use stable local context identities rather than free-text
labels. The stored contract is an `all_of` list of typed context IDs; an empty
retrieval context matches global claims only. The ordinary product currently
exposes only projects that are bound to real chat workspaces. Activity, place,
person, and legacy time identities remain internal until each has an equally
trustworthy user-selectable registry. Retrieval resolves the current context once
at the shared entry point without an LLM or network request. A durably bound
workspace is authoritative for the project dimension; a project name mentioned
in ordinary message text cannot switch recall away from that workspace. Text
aliases are considered only when no trusted workspace is available.

Workspace identities are claimed only after chat persistence commits a real
workspace association. Listing or reading workspaces never creates local state,
and an unclaimed or unreadable workspace remains global rather than receiving an
invented project scope. Copies, path reuse, and ordinary session path changes get
new identities even when the old path has disappeared; the runtime does not infer
that a move occurred from filesystem state alone. A future move operation may
preserve identity only when the user expresses that intent explicitly.

Corrections that change or remove content inherit the exact scope of the source
claim. Only `scope_refinement` may choose a different scope, and it preserves the
claim itself rather than combining a content edit with a scope change. The service rejects
unchanged replacements, unchanged refinements, unknown replacement fields, and
caller-supplied governance identities. Relationships with identical subject,
predicate, and object values may coexist in different project scopes; conflict
resolution, replay protection, correction history, and revert eligibility are
evaluated independently in each scope.

Relationship corrections use the graph's conflict rules within that exact
scope. Every relationship suppressed by a correction is recorded with the
state it had immediately before suppression. Revert restores only effects that
are still owned by that correction, so new evidence written while the
correction is active is preserved. A future-dated correction leaves current
relationships untouched until its effective time, applies all conflict effects
atomically when it activates, and retains evidence that was waiting before the
transition. Periodic recovery applies any activation missed while the runtime
was offline. Existing databases reconstruct missing conflict ownership in
historical order so a chain of corrections can still be reverted one step at a
time. Because legacy L3 dependency records may be incomplete, that one-time
reconciliation invalidates every registered L3 insight for an affected subject
and queues a rebuild; normal runtime corrections remain scoped to exact
dependencies. User-authoritative relationships and future-dated segments are
exempt from automatic stale-record cleanup.

When relationship identities or conflict rules change, stored relationships,
corrections, versions, and recorded correction effects are updated together.
Changing a conflict rule also converges existing relationships immediately. If
that convergence would leave more than one distinct active user-authoritative
relationship in the same conflict set, the rule update is rejected as a whole.

Legacy free-text scopes are migrated to isolated identities, and malformed
legacy scopes must never be widened to global memory. When relationship identity
changes during migration or entity maintenance, every correction, version,
dependency, and derived reference must move with it. If legacy aliases collapse
multiple current claims into one scope, the migration chooses one current winner,
retires incompatible rules, and invalidates derived views for rebuilding rather
than publishing stale references.

Entity catalog merges and ghost-identity repair follow the same governance rule
for both assertions and relationships. Rekeying moves immutable versions,
correction targets and replacements, conflict effects, forget rules, complete
evidence ledgers, and derivation dependencies with the surviving identity; it
does not merely rewrite the current graph row. Forgotten evidence is filtered
before colliding records are combined. Existing snapshots for both identities
are removed inside the rekey transaction and the survivor is rebuilt afterward,
so a failed refresh leaves no stale pre-merge portrait visible.

Identity maintenance keeps relationship and assertion rewrites as separate
connection-scoped operations. The relationship coordinator owns graph identity,
relationship versions, conflict effects, and relationship-shaped derived
references. The assertion coordinator owns assertion slots, assertion
collisions, assertion correction payloads, and snapshot invalidation. They share
only the established correction-governance primitives; neither is a generic
claim-rewrite framework. The caller must already hold the write transaction,
and the coordinators never commit or roll back it themselves. This makes an
entity merge, ghost repair, or predicate consolidation one atomic unit:
failure restores the complete pre-rekey state, while repeating a completed
rewrite converges on the same surviving identity without duplicating evidence.

One exception keeps a rejected duplicate from contaminating an independent
survivor. If a correction removed a claim without a replacement and identity
repair later proves that rejected branch identical to a separately supported
current claim, the old correction is resolved as no longer distinguishable and
its active rules are disabled. Evidence from the rejected branch remains on its
old claim identity; it is not moved into the survivor's evidence ledger or
reintroduced by later deletion recovery. Public history presents this outcome
as resolved by the merge rather than as an ordinary user revert.

If independently corrected identities collapse into the same assertion or
relationship slot, their pre-merge undo lineages are no longer assumed to be
interchangeable. Only an explicit forward handoff such as `A -> B -> C` joins
two corrections into one undo lineage. Multiple disconnected lineages in the
same scope are kept visible but marked non-revertible; databases upgrading with
an existing collision receive the same durable protection. The user can still
correct the surviving current claim. This block survives restarts and identity
maintenance retries, so an old revert cannot silently overwrite the winner
chosen by the merge.

The same protection applies when a correction replacement converges on an
independently supported current claim in the original slot and scope: the
correction remains effective, but its old revert is durably blocked because
restoring the former value would displace independent evidence. A
`scope_refinement` whose original and replacement scopes remain distinct is not
blocked by this rule and can still be reverted safely.

When the same relationship becomes true again after an intervening state, it
reuses the relationship identity but starts a new, non-overlapping validity
segment. Immutable snapshots retain every segment, and later evidence can update
only the segment whose validity interval covers when that evidence was observed.
Reverting a correction restores evidence from the matching segment without
mixing evidence from a later recurrence.

A correction by itself preserves raw L1 evidence for audit and narrative
history, but that evidence does not bypass the correction. Explicit source
deletion follows the stronger cross-layer deletion rules above. For
fact-authoritative modes, an L1 event that
supports an active assertion or relationship correction is removed before
answer fusion and before structured totals are calculated. If the correction
index cannot be read, fact recall fails closed instead of returning possibly
rejected evidence. `event_stream`, episode, and experience modes may retain the
event as a historical record and mark it as later corrected; prompt rendering
must not restate it as current truth. This policy is intentionally event-level
until span-level evidence atoms have a measured need and a verifiable parent
contract.

Correction-sensitive derived views use a monotonically increasing subject
revision. Snapshots, profile projections, portrait projections, and dependent L3
insights are hidden as soon as their source revision is stale, then rebuilt by
durable retryable jobs. A view fenced by a known revision or clear-generation
change remains hidden, while an unrelated transient dependency failure may retain
the last successfully fenced Profile or Portrait as explicitly stale instead of
overwriting it with an empty result. A future-dated situation change stores its time
range immediately but advances the subject revision only when that time arrives.
The pending transition is durable and idempotent; the scheduler keeps the earliest
activation time while the periodic sweep recovers missed wakeups. The sweep
holds the shared memory operation guard from its first deadline read through
retry registration, so clear and vault operations can wait for both. Page-originated
corrections also create a durable, generic L1 audit marker with
`cognition_eligible=false`; a chat-originated correction points to its existing
L1 source event instead. The audit marker records only the correction identity
and action type. It does not copy the previous value, replacement, or free-text
reason, and its `audit_only` retrieval scope keeps it out of ordinary L1 lists,
timeline context, stories, and recall. Sensitive details are available only from
the governed correction-history API. If a related source or claim is forgotten,
that API removes affected versions, redacts affected values and reasons, and
returns `can_revert=false`. Source-event deletion also forgets any audit marker
that was derived from the deleted source evidence; a generic marker for the
forget action itself may remain because it contains no forgotten content.

Privacy scope (`privacy_scope`) is a day-1 architecture concern carried on every durable L2 object (assertions, edges, facets, episodes, experiences).

The default memory UI starts from a product overview rather than a raw layer
workbench. That overview aggregates L1 source coverage, L2 reviewable
assertions, L3 reviewable insights, storage usage, and recent memory formation.
Its compact summary shows current memory totals plus live same-day formation
deltas from L1 event creation, L2 assertion inference, and L3 summary creation;
storage remains a current usage value until a durable daily snapshot exists.
A dedicated Sources page expands the overview's source coverage with a
first-source onboarding state, then a user-facing ledger with per-source status,
recent intake, and full-page source detail views for recent raw items and source
actions. Raw L1 events, L2 graph
inspection, and L4 skill memory remain available from Manage as
operator/developer surfaces, not as the default mental model for ordinary
memory review.
The memory story feed is a backend-assembled read model over L3 insight and
temporal summary records. The API owns story grouping, summary-page visibility,
featured ordering hints, display timestamps, preview text, detail lead text, and
summary statistics. The feed preserves the original fact and its language,
including negation and time. L3 owns recurring insight identity through its
unique insight key. Rows with machine signals or raw trait identifiers in
user-facing fields are excluded before counts and pagination. The API never
reconstructs prose or merges rows from outcome values. Frontend story surfaces may translate labels and choose
visual treatment, but they should not reclassify raw `summary_category` values
or recompute story-feed statistics from the raw records. Story previews must
remain concise even for legacy summaries without `essence_prose`; full summary
content belongs to the detail reading surface rather than the feed card.
The About You page presents the user-facing self portrait as an ordered
world model: first a grouped view of identity, long-running projects,
preferences, and working style; then reviewable items that need
user judgment; then recent state observations. Personal-profile fields are
strong inputs to this portrait, not a second visible portrait surface. It should
translate L2 assertion metadata into readable groups and review actions instead
of exposing raw assertion/family/status names as primary UI copy.
During cold start, the page must not render the four empty portrait groups or a
zero-count world shell. It should explain what will form here and provide direct
paths to conversation and source connection. Once understanding exists, only
groups with user-facing content are shown; spacing and typography establish the
hierarchy without a synthetic root card or nested world-map containers.
`GET /api/memory/portrait/self` returns this as a backend-assembled `self_view`
with `world`, `review`, and `recent` sections. The legacy flat `observations`
list is diagnostic support for the endpoint; page classification belongs in the
backend read model. The frontend may translate section, temporary-signal, and
source labels, but it should not infer grouping from keywords, source names, or
raw text.
When a materialized `user_portrait_projection` exists, the endpoint may return
that page model directly only when it is fresh; otherwise it must rebuild it
from current profile and assertion inputs. If no materialized row exists, it
assembles the same shape from the current profile projection and assertion set.
The fallback path must use the same
portrait qualification policy as the materialized projection so weak passive
assertions do not leak into the page before the cache is refreshed.
The chat portrait rail is a separate surface: it may retrieve memory snippets
and render them in the active persona's voice for the current conversation, but
that presentation is not the product-facing self portrait and must not own
memory-layer projection rules.

### Current relationship withdrawal

Route contract v12 extends the reversible exclusion path to catalog-declared
current-state relationships: LIVES_IN, WORKS_AT, MEMBER_OF, OWNS, WORKS_WITH,
USES, FOLLOWS and PROFICIENT_IN. Only asserted direct self-reports with a
resolved compatible target, explicit-fact semantics and trusted unbounded
occurrence time close an earlier current edge for the same predicate and target.
Closure retains evidence and immutable history without inventing an opposite fact.
Reaffirmation starts a new period without erasing the gap. Replay, source forgetting
and explicit correction reuse the fenced exclusion ledger and correction authority.
Historical activity, topology, third-party, conditional and unresolved denials remain
deferred. Contradictory positive and negative statements at the same occurrence
cannot authorize a positive edge. Older denials cannot override newer affirmation;
arbitrary out-of-order graph history reconstruction is outside this path.

If entity resolution replaces an extractor-proposed reference, a Claim may bind
its host-grounded source surface to the independently resolved mention from the
same supporting or antecedent evidence. Binding requires a unique resolved
identity and matching entity type; unresolved or ambiguous mentions stay deferred.
The immutable extracted reference remains unchanged. This does not infer identity
from ID spelling or use a catalog name alone to authorize a withdrawal.
Extraction interprets the temporal scope of the proposition, not the number of
state transitions: a current relationship ending once is not a single-occasion
claim. Explicit present-time wording uses the typed observation anchor. The host
still rejects `one_off`, bounded past/future windows and unsupported time meaning;
it does not override model time fields using phrase matching.

## Experience and correction application boundaries

[Timeline commands](../../backend/src/magi/timeline/experiences/application.py)
resolve selected evidence through the authenticated personal history reader.
Memory rechecks versions, current source barriers and each operation in the
write transaction. HTTP validates incoming commands and handles multipart
uploads. Cover requests compare the revision before writing and again before
linking the asset. Hiding excludes an experience from normal reads. Deleting
the grouping leaves the originals under their original retention policy.
Source withdrawal still runs through the governed deletion workflow.

Shared episode presentation and evidence hydration live under
`memory/l2/episodes/`. Correction-history persistence, forget-barrier checks and
privacy filtering live in `memory/l2/corrections/history.py`; the API cannot
reconstruct forgotten fields or bypass that application boundary. These readers
and mutation workflows do not import FastAPI, API modules, or a runtime locator.

Historical archive lookup uses `MemoryArchiveSearch` over an
`ArchiveSearchRepository`. The memory owner, rather than the HTTP route, fences
reads with the operation guard and checks the governance epoch before and after
storage access. A concurrent forgetting or full-clear operation invalidates the
response. Archive implementations must apply current authoritative disclosure
rules to retained records; inaccessible governance fails closed. The API knows
neither the archive directory nor the active database location.

Vector consumers use the engine-independent `VectorIndex` contract. Search hits
and rebuild identity errors belong to that contract, not to sqlite-vec. Source
snapshot/publication coordination is exposed by `source_write_guard()`; callers
must not inspect an adapter's private coordinator or manufacture fallback locks.
Orphan reconciliation requests bounded candidate-ID batches from the source
owner through `EntityVisibility`, under the caller's mutation guard. The index
never executes source SQL. The SQLite source adapter performs its query against
the structured store, which may be a different database from the vector index.
Invalid visibility replies fail closed before vector deletion. Search results
remain subject to authoritative source hydration and governance filtering.

`UnifiedMemoryStore` accepts one `VectorIndexFactory` and passes it to all five
logical indexes (`l1`, `l2_entities`, `l2_edges`, `l3`, `l4`). Layer services request
logical indexes rather than specifying vector table names. The default SQLite
factory preserves the local layout; an injected factory may use separate vector
databases. Full clear delegates to the configured factory even when all memory
layers are disabled, then closes and compacts the affected SQLite index files.
Residual vector hits never authorize disclosure without a live source record.


Remote vector storage is composed by `embedding/factory.py`; the default stays
SQLite. `RemoteVectorIndex` implements the same mutation, search, source-visibility,
and online-rebuild contract through a provider-neutral remote client. Chroma uses
explicit vectors with no provider-side embedding function, partitions L1 queries,
and converts squared L2 distance into the L2 distance used by existing thresholds.

The structured source remains authoritative. A durable projection journal tracks
the current immutable record ID for each entity/model and replayable operations.
Only a confirmed current revision is searchable; a timed-out older upsert cannot
overwrite its replacement. Normal writes supersede concurrent rebuild work, failed
rebuilds retain older model identities, and clear advances the generation before
network cleanup. Every center has its own persisted random collection namespace.
The center owns one factory and one index per layer; this is not a distributed
writer protocol.

Recovery starts after pending forgetting operations have been recovered. It
replays pending operations and reconciles remote records against the current
manifest, including disabled layers. Content-free retired collection identities
remain for cleaning up remote requests that finish late. Full clear fences all
layers locally before attempting remote cleanup, and reports failure if the remote
service cannot confirm cleanup. The remote provider controls physical deletion and
backup retention; a local SQLite compaction cannot prove remote media erasure.

### Discovery visibility revision

Shared memory revision `v73_search_visibility` advances a content-free
counter in the same transaction as changes to withdrawal, correction,
feedback and experience membership. Discovery pins this value before it
reads the corpus and checks it again before releasing results. Removing
one restriction and adding another with the same count invalidates the
read. In the same read transaction, Memory determines independently whether
source lineage, time ranges, active corrections or preview omissions require
batch checks. The experience owner applies the same predicates to this initial
probe and to each selected batch. Calendar-only feedback, rejected pairs and
active, included members do not suppress explicit discovery. Their calendar,
association and offer rules still apply at the respective surfaces. Unknown
correction evidence remains ineligible. Owner, device, source, watermark,
final original and feedback checks still apply, including on cache hits.

Shared memory revision `v74_history_relations` adds an independent counter
for episode membership, activation and confirmed experience dependencies.
These affect direct association evidence, while ordinary description
search continues to use the visibility counter alone.

### Chat change receipts

Shared memory revision `v75_chat_changes` retains only event and assertion
references, action, timestamps and a stable receipt ID. The assertion writer
records a change inside the write transaction. Explicit requests to remember
an original event can also produce a receipt without a profile assertion.
Projection retries preserve dismissals. A completed projection is required
before a receipt can be shown. A source tombstone removes its receipts and
clearing L2 clears all receipts. They are never a source of facts for recall.

`GET /api/memory/l2/chat-changes` takes an exact session and user message
ID. It joins the visible chat message, governed L1 original and completed L2
work. Status is pending, failed, empty or ready. Standalone save commands
already have a host receipt. Other original-only receipts require factual
recall eligibility. A protected proposal links to review without exposing
the value. Only the guided preferred-name question can offer manual entry
when there is no matching change or previous name.

`POST /api/memory/l2/chat-changes/{change_id}/resolve` rechecks the source,
the decision offered, and the expected version. Confirmation and rejection
use assertion feedback or the existing two-sided conflict service. An edited
name follows the same audited command as profile settings. Stale decisions
return 409. Closing a receipt hides only the hint on that turn.

When several proposals compete for the same confirmed field, the review
notification and the write transaction both prefer the latest supporting
evidence. Import time breaks ties only. Importing an older chat after a newer
document must not displace the newer decision.

A spoken response can resolve one still-pending preferred address. It must
immediately follow that user's proposal and the assistant reply in the same
session, within 15 minutes, as a single projected message. The existing
extractor identifies acceptance, retraction or no decision. An explicit
instruction to use that form of address may refer back to the proposal.
Liking a name or allowing one-time use does not confirm a preference.
The host checks
the complete current quote, exact earlier user-supplied name, live source,
unchanged proposal and projection lease before taking action. A retraction
archives only that tentative suggestion. Generic acknowledgements, a closed
hint, an intervening turn, an existing conflict and protected identity fields
cannot be resolved this way. The explicit buttons remain available for review.
