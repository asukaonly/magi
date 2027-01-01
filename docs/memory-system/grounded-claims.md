# Grounded claims and write policy

[Memory System Design](../memory-system-design.md)

For user-authored chat, durable self-descriptive profile facts such as identity,
birthday, preferred language, and addressing preferences should land in L2
semantic/state assertions, not in bootstrap-only state. Explicit identity facts
use `identity_profile` assertions such as `identity.real_name`,
`identity.birth_date`, `identity.birth_year`, and `identity.age.stated`.
Communication preferences use `communication_profile` assertions such as
`communication.address.preferred`, `communication.address.disallowed`, and
`communication.response_style.preferred`.
Phase 1 extraction may use profile-signal predicates such as `REAL_NAME`,
`BIRTH_DATE`, `BIRTH_YEAR`, `STATED_AGE`, `PREFERRED_FORM_OF_ADDRESS`,
`DISALLOWED_FORM_OF_ADDRESS`, and
`PREFERRED_COMMUNICATION_STYLE` to keep those facts explicit for deterministic
host routing and Assertion materialization, but
these predicates are not graph relations and must never be persisted as knowledge
graph edges.
A conversational profile update starts with an admitted L1 event and the
governed Claim pipeline. This includes ordinary tastes and routines. The
post-turn observer may prioritize processing but cannot write its own
Assertion, even with a verbatim quote.
Profile-signal claims must be grounded in current user-authored text before they
can produce profile assertions; assistant persona text, recalled history, and
one-off task phrasing are not sufficient evidence for durable identity or
communication-profile fields.

A direct instruction to withhold learning is a one-way restriction. Recognized
refusals stay readable as conversation history and do not delete existing facts.
The host records `learning_declined` independently of reply feedback and excludes
the turn from post-turn learning, background reflection, task defaults and L2
projection, including retries and follow-up confirmations. This restriction
cannot authorize any write. Its lexical coverage is limited and is not a
substitute for a configured privacy policy.

For native reply feedback, the chat receipt owns the selected scope. L1 retains
the effective scope and the target message and turn IDs without copying the
target reply. Incomplete receipts remain local. For a user-wide receipt,
the host preserves the selected ceiling even if the message refers to the
current reply. Only reviewed choices can change a profile. Without a receipt,
an ordinary message about a reply stays eligible for per-Claim review.
A reaction to one occurrence cannot establish a general preference. A separate
self-report in the same turn can still supply evidence. Explicit saves,
recall corrections and withdrawal controls keep their own routes.

- `turn` and `relationship` are conversation-only user requests in the
  interaction domain. They are ineligible for general cognition, even when a
  projection batch is replayed. A later short confirmation cannot bridge across
  the feedback and its assistant acknowledgement. The journal may read a
  complete relationship receipt only through the original chat, persona,
  correction, withdrawal and privacy checks. Turn feedback is excluded.
- `user` permits an isolated interpretation of the user's own words. A
  standing communication-style or address directive must still pass exact
  quote grounding and semantic review. A complaint, temporary request,
  suggestion or unrelated fact cannot become a profile choice through this
  channel. The original event remains conversation-only. The ordinary L2
  correction and source-withdrawal rules apply to an admitted choice.
- Ordinary user chat and isolated `user` feedback use the same evidence
  rule for standing choices. A reviewed, supported address or style
  directive bound to the exact cited span is an explicit fact about the
  user's choice even if extraction labeled it `stable_preference`.
  Proposals, missing references and recent or one-off requests do not
  receive that authority. The general router's fact kinds do not change.
- For a directly stated style, the extracted value must first occur in
  the authored text. The host submits the complete cited instruction for
  review, preserving conditions, exceptions and negations. Ordinary chat
  uses the referenced sentence. Isolated feedback is one evidence unit,
  including qualifications in later sentences. The reviewer must reject
  mixed or incomplete values. An instruction that cannot fit in the
  profile literal is withheld rather than clipped.
- No reply evaluation is a procedural skill recording. The post-turn
  observer must honor the same learning scope independently.

Phase 1 classifies the request in each complete current user message
independently of the proposed facts. Only a `save` action keyed by the
exact window label in `message_requests` can propose an explicit memory
receipt. Tasks, recall queries and statements do not. Only the host
maps that label to a native L1 chat ID with a standalone owner turn.
Verbatim notes have their own host receipt. An unresolved pointer is a
conversation-only request. A sentence, supplied ID, quote, context
message or partially rendered source cannot authorize the receipt. Neither
pasted material nor feedback can supply a request. Projection and storage
treat the resulting event IDs as opaque, including any `event:` or `#` prefix. A graph
claim must cite the exact admitted IDs. This signal alone
does not grant fact authority or authorize a profile write.
The existing bounded self-report review also identifies the speech act of a
supported proposition. A temporary instruction cannot support a durable
Claim. A standing or proposed form of address or style cannot establish an
unrelated behavior, and a prohibition cannot establish a preferred name.
Only direct, positive, asserted Claims with a current
authored chat quote can carry a directive into projection. A prohibition is a
positive disallowed-address Claim. A one-off or recent Claim cannot authorize
a standing instruction. A response to the first preferred-name question offers
a suggestion pending confirmation. These host-bound directives are absent from
the model-facing Claim schema. No additional model call is required.

The Assertion writer rechecks the admitted source ID, scope, horizon, current
version and correction policy in its existing transaction. A clear standing
address or style instruction can take effect immediately. Specific subsequent
changes and corrections supersede the prior value. A prohibition retires only
the matching active address. The forbidden-address list has one governed slot.
A second distinct prohibition stops the matching active name immediately, but
replacing an existing confirmed list requires a decision. Correcting the spelling
of a name alone does not declare a prohibition.
A request to remember a fact cannot choose how to address the user or
how to reply. These choices require an explicit set, change or correction.
An explicitly remembered, durable affinity can be affirmed without changing
the target of an existing confirmed preference.
Sensitive identity statements and proposals still require a decision, and a
conflict with an authoritative version is bound to that exact version. Repeated
evidence alone produces no new change. A chat directive has user-authored
provenance, so losing its final supporting source removes its authority. An
independent confirmation or settings edit retains its separate authority.
The content-free receipt references the admitted L1 event and Assertion and
commits with the version change. Neither a model response nor a receipt can
bypass receipt visibility and currentness checks.
Unconfirmed address, communication and private profile observations follow
evidence time even after an earlier same-time conflict archived a closed
candidate. Conflicting values at the same instant leave a gap until a later
unambiguous observation. Backfilled historical values retain their evidence
without generating a current suggestion.

When a chat choice is already in force, an unbounded imported observation
belongs to history only if every admitted supporting event has an exact time
or calendar anchor strictly before that choice. Rebuild the observation
intervals before the first authoritative version and close the last interval
at that boundary. If an earlier decision would be crossed, keep the grounded
Claim with a skipped Assertion receipt. Neither case opens a conflict or adds
support to the current choice. Withdrawing the chat source cannot promote a
previous period of the same value into its place. Simultaneous, newer, mixed
or uncertain evidence still follows normal conflict policy. Settings edits,
manual corrections and explicit calendar intervals keep their own rules.

Phase 1 `temporal_cue` records only explicit time wording in the supporting
quote; it does not decide retention by itself. The model owns this linguistic
judgment. A missing or invalid cue rejects that candidate; a valid typed cue is
not reinterpreted using temporal phrase lists. `raw_time_expression` must still
be copied from the evidence, and the host alone resolves calendar timestamps.
The grounded predicate, assertion family, source strength, and any explicit
one-off or recent wording determine the host-owned retention horizon. Therefore
an explicit profile instruction such as a preferred form of address can remain
durable until corrected even when its source sentence has no lexical time cue.
Same-session dialogue context is a bounded interpretation frame, not free-form
evidence. The frame contains at most the three closest messages that precede
the current event by session sequence; future messages are excluded. Direct
claims remain fully grounded in the current quote. A reply may use
`clarification` only when it cites the nearest user statement and intervening
assistant question, or `confirmation` only when the current user gives an
unambiguous confirmation of the immediately preceding assistant proposition.
The model must label weak acknowledgements as `uncertain`; the host does not
maintain a whitelist of confirmation words. It validates the bounded antecedent
identities and current user authorship. Older context cannot authorize a claim. Contextual
claims keep the current user quote as their evidence, carry antecedent event IDs
separately, and receive a lower confidence cap. Reply length cannot grant or
revoke that authority.

A Phase 1 Claim cites exactly one current, host-issued sentence reference
(or an entire scoped feedback instruction). The host carries the selected
event, immutable text and character offsets through review and verifies
them again before storage. A missing binding, ambiguous event ID, changed
source, owner, session or content invalidates that candidate. The writer
cannot substitute a similar quote, add every event with matching text, or
replace a missing antecedent with a different message.

Each extracted Claim keeps the subject of its selected evidence. Only
user-authored sources can support a user subject. A user subject must
refer to the event owner. A third-party subject cannot resolve to a user
through a surface name or catalog alias, even when the names coincide. An external transcript
can name third parties but never creates a speaker identity by formatting
alone. Recall can supply speaker metadata from a governed statement.
The model interprets speakers inside quoted prose. Structured observations
of user activity have their own source-owned path.

Post-turn observers may submit ordinary preference, routine and state
candidates from chat. Identity, private signals, address and style instructions
must go through the authored Claim path. The observer's turn ID and text match
alone cannot authorize those fields, even if the trait is mislabeled as another
family. Observers must not write portrait projections directly. The host validates that the
candidate is grounded in the user's own text, persists it as an L2 assertion
candidate, and lets normal assertion state, conflict handling, review, and
portrait projection decide how it appears to the user.

Post-turn observers may also submit explicit task-handling preferences when the
user states how future work should be handled. These preferences belong to L4
procedural memory, not persona behavior evolution or L2 profile facts, because
they describe reusable execution guidance rather than identity traits.

L2 keeps a semi-open graph predicate model so source-specific relationships can
be captured before the core ontology knows every useful verb. That openness is
bounded by a quality gate: custom predicates must describe stable, reusable
facts, while dialogue/query activity such as asking about, mentioning, looking
at, or wanting help with an object belongs in short-lived interaction context,
not the durable knowledge graph. Entity extraction follows the same boundary:
pronouns and vague placeholders such as “那个”, “他”, generic “app”, or generic
“PDF” may help resolve references, but should not become canonical L2 entities
unless they resolve to a concrete named entity or asset. A reference
belongs to the claim that uses it. The model supplies the claim's typed
subject and object and, when necessary, its bounded antecedent IDs.
Catalog admission checks the grounded referent kind and specificity.
Graph shape validation accepts only the predicate and object type. It never
interprets an endpoint label or internal ID as prose. A named work and an
unresolved pronoun can have identical spelling.

Preference evidence must support the user's own stance on the specific object.
The existing Phase 1 self-report review independently checks `LIKES`, `DISLIKES`
and `INTERESTED_IN` about the user. The review request lists only the actual
candidate indices under review, with a scope field on the preference rows.
It supplies no example verdict. A supported attitude requires a
`preference_scope` on that exact candidate. A bare `supported` verdict triggers
normal contract validation and retry. Third-party reports, guesses and unclear
attributions cannot establish the user's stance.

| Reviewed evidence | Maximum accepted proposal |
|---|---|
| `occasion` | Only an existing `one_off` claim already excluded from reusable assertions and durable graph edges |
| `recent` | A `recent` proposal or the same restricted event-only case |
| `general` | The original proposal, still subject to its own time cue, grounding and promotion rules |

A conflict removes only the overbroad candidate before persistence. The host
keeps the original event and independent claims, without manufacturing a
narrower claim or extending a time cue. Neither a diary interpretation nor
a shared exchange counts as another user's endorsement. Both models may
still misunderstand a statement. The review adds no new per-turn classifier
or persistent attribute. A batch containing only a self-reported interest
can now require the existing background review. Accepted claim identities,
personal correction keys and historical records remain unchanged.

A single-experience evaluation marked `one_off` by the extractor can remain
event/Claim evidence. Promotion keeps it out of the reusable profile and graph
routing independently excludes `one_off` `LIKES` and `DISLIKES` edges.
Self preferences and interests require independent semantic review against
the original statements. A comparison or trial for another person does
not by itself establish a preference. A separate stance within that same
statement can. The host checks authorship, the exact selected occurrence,
predicate, review verdict and applicable time horizon. The host cannot
rewrite a cue or infer a stance from the wording of the evidence. An
unsupported claim does not change the original event or existing profile.
Explicit recent preferences retain
a bounded horizon. User-correction authority remains independent of extraction.

Phase 1 must choose the most specific evidence-supported type from the canonical
entity registry. Named collectives belong to `group`, named creative works belong
to `media`, and abstract qualities or styles belong to `concept`. `other` is a
last-resort classification for a concrete entity that does not fit any available
type; unfamiliarity alone is not a reason to use it. The host still validates the
type against the registry, but it does not guess a replacement type from an entity
name when the evidence cannot support that semantic decision.

Reusable concept IDs use a stable fingerprint of the complete Unicode-normalized
name and entity type. Concrete entities use a source-owned key or an unresolved
mention's evidence scope, so matching display names do not establish identity.
Display slugs never determine identity. Replay keeps the same identity; changing
a catalog name requires explicit rename authority and must preserve that identity.
Ingestion cannot overwrite an existing identity with an unrelated name.

Extractor contract 15 binds entity proposals and Claims to the same source
index. An ordinary Claim endpoint requires a unique resolved mention with the
cited sentence, source surface and proposed type. A reviewed introduction can
establish both labels within that authored message. Contextual confirmation
and clarification may refer to an existing opaque ID without adding mention
evidence. An unresolved or ambiguous identity stays unresolved. Never split
an ID or use an unrelated catalog name to complete a model proposal.

Structured sources supply their own registered keys or unambiguous catalog
references. A structured hint cannot mint a graph endpoint from a display
slug. The event owner supplies the user endpoint.

Knowledge graph endpoints must resolve through the entity catalog before they are
persisted. The LLM is not an authority for inventing `entity_id` values. Every
semantic route declares its projection targets explicitly: graph, assertion, or
both. A graph projection is eligible only after its endpoints resolve to catalog
IDs produced by Phase 1 entity resolution or source-owned structured hints that
have first been registered in the catalog. An assertion route may remain eligible
when its meaning is grounded but the graph endpoint is unresolved. In particular,
an explicit `one_off` `LIKES` or `DISLIKES` Claim remains event/Claim evidence and
does not create a reusable preference relationship. All other preference and
interest routes derive a stable semantic target from either the
catalog entity ID or the complete normalized evidence text; display truncation is
never used as identity. Graph storage and
internal retrieval continue to use stable catalog IDs, while product-facing
relationship read models must batch-hydrate endpoint names from the entity
catalog. A client may cache catalog entities for reuse, but it must not infer a
user-visible name from an ID prefix such as `concept:` or `other:`; an unresolved
opaque endpoint is presented as unknown instead.
Evidence-derived entity text and model-generated summaries have
different language contracts. The configured user language guides host-rendered
natural-language summaries, but it is interpretation context only in Phase 1 and
never authorizes translation of imported evidence. Phase 1 protocol keys and enum
values remain English, while entity surfaces, normalized names, evidence-derived
object references, evidence quotes, and raw time expressions retain the current
evidence language. Phase 1 protocol prose and JSON schemas are instructions, not
candidate evidence. Prompt guidance should express extraction rules structurally
instead of embedding reusable, user-like entity values, and the host must reject
any emitted entity or Claim value that is not grounded in eligible current
evidence.
Each proposed entity cites one current sentence with `evidence_ref`, using the
same host index as Claims. Its surface and any aliases must occur in that
sentence. The host accepts only a normalized name contained in the cited
surface after Unicode, case and spacing normalization. Otherwise the surface
itself is used. A label on a proposed or rejected entity cannot rewrite the
subject or object of a Claim. This also applies to concepts and activities.
Non-Latin entity names therefore keep their
original script in catalog names; ASCII slugs are storage identifiers only and
must not replace the source-language name in user-facing evidence.

Chat person nicknames use [reviewed introductions](quality.md) with two bound
sentence references. Generic entity normalization cannot introduce another
person name as a claim reference.
For other entity sources, Phase 1 alias signals are provenance-bearing names, not a place for speculative
translations. An alias may be persisted only when that exact alternate name also
occurs in eligible current evidence; existing catalog aliases may participate in
matching without being copied into new event provenance. A normalized alias that
equals the entity's normalized canonical name is not an alias and must not be
stored as a duplicate catalog row. Exact entity resolution searches canonical
names and aliases as separate first-class namespaces, so canonical lookup must
not depend on that duplicate row. Imported Markdown uses
the same host-owned authorship classifier as claim grounding, so text found only
inside blockquotes, code, or pasted dialogue cannot create an entity or alias.
Governance surfaces present aliases as entity metadata in record details, never
as the record summary or as source-evidence references.

The extraction runtime keeps Phase 1 admission, batch preparation, entity
resolution, evidence grounding, host semantic routing, and deterministic graph
and Assertion projection separate. `pipeline/projection_flow.py` owns the
projection orchestration; the existing stores retain lifecycle and transaction
ownership. There is no Phase 2 wording model call. Assertion summaries are
rendered from grounded facts at materialization, so wording cannot propose
records, families, routes, conflicts, lifecycle fields, or persistence actions.
Extraction profiles no longer expose `summary_instructions`; L3 narrative
generation and its source hooks retain their separate ownership.

Extraction output budgets are purpose limits, not model capacity metadata. L2
JSON extraction defaults to 32,768 tokens, capped by the selected model. L3
prose/repair uses 16,384 and structure uses 32,768. The provider bridge reserves reasoning allowance when the selected model
cannot turn thinking off, and rejects truncated responses before persistence.
Short classifiers otherwise keep their bounded budgets. General context
summaries use the shared 4,096–32,768 profile, still bounded by destination
capacity, writer capacity and cumulative-merge space. Raising a ceiling does
not require the model to consume it or relax source/contract validation.

Literal objects follow the same source-provenance boundary as entity names.
The complete literal value must occur in the current evidence quote or an
already validated immediate confirmation/clarification antecedent. A matching
quote alone cannot authorize an unrelated extracted name, goal, or preference.
Typed birth dates may use deterministic numeric date normalization, while
`object_surface` retains the exact original date span. Numeric ages and years
require a complete number boundary. This is source grounding, not proof of
semantic entailment; authorship and proposition checks still apply.

Claim extraction contract v7 separates the raw object reference from source
wording. `object_value` retains the emitted entity reference or literal value;
`object_surface` holds an exact grounded name, or is absent. Evidence locators
record host-verified `reference_surfaces` on the supporting or antecedent event
that supplied the name. Canonical catalog names are not substituted into these
immutable evidence fields. The predicate's semantic object role distinguishes
entity references from literal names, dates, communication values and complete
goal action text; entity type alone cannot make that distinction.

`claim_text.py` batch-loads active Claim entity references and their authoritative
catalog names into `ResolvedClaimText`. Materialization, durable Claim reload,
tentative portrait lines and bounded summary recovery use this same owner.
The renderer never concatenates raw entity references. A resolved identity with
no readable name remains incomplete; an unresolved object may use a source name
only with retained name provenance. Historical entity references remain identities
even after invalidation or catalog removal, and a changed subject reference cannot
borrow the former subject's name. Only the Claim's own user identity receives the
self label; other people and organizations keep their resolved names. Literal
values are never looked up as entities merely because they resemble an ID.
Name resolution changes wording only: polarity, evidence attribution, temporal
cue, raw time expression, confidence and promotion policy retain their owners.
Route contract v9 records host-verified source wording and actual reference
versions in new append-only route receipts. Its slot identity and promotion rules
are unchanged. A catalog rename updates display wording without changing a
same-version route receipt. Projection retries consume the latest valid entity
enrichment, including identities rekeyed by a merge, instead of attempting to
restore an invalidated version-one reference.

The grounded Claim is the durable handoff between extraction and downstream
projections. Phase 1 emits a `raw_time_expression` copied verbatim from the
current evidence quote and an optional closed `calendar_expression` judgment.
The judgment selects an absolute period, relative period, weekday, month window,
or observation anchor; it cannot supply epochs, a timezone, or source-time
provenance. Invalid judgments remain unresolved. The host classifies every
supporting event through a closed source-time policy before Claim persistence. `timestamp_quality` has exactly five meanings:
`exact`, `calendar_anchor`, `approximate_recorded`, `derived_order`, and `low`.
Only `exact` and `calendar_anchor` may prove currentness or anchor relative
expressions. File modification, sync, capture, and import timestamps are
`approximate_recorded`; file or message order without a timestamp is
`derived_order`. Neither can activate a current Goal, calculate recency, or
anchor decay. Unknown sources are `low` even if arbitrary plugin metadata claims
to be exact. Live chat/channel message timestamps, declared calendar sources,
manual-entry event times, and host-owned history-import provenance are the only
initial trusted policies. Claim evidence stores both the normalized quality and
the accepted `timestamp_anchor_source` for audit.

New L1 writes attach the validated IANA calendar timezone captured at ingestion
when the host can resolve one. History imports capture that timezone before
parsing source-local timestamps and persist it with the source record, so a
later worker or process-timezone change cannot reinterpret the imported wall
clock. Phase 1 renders each event time in its captured timezone with an explicit
UTC offset instead of formatting every event in UTC or in the worker's current
timezone. Calendar-sensitive Claim resolution requires that persisted timezone
and resolves relative expressions only against trusted supporting-event
timestamps. The host executes the finite calendar operations using civil date
math; no natural-language phrase table selects their meaning. Model judgments
can represent seasons and half-years as month windows only when the evidence
supplies their year reference. Ambiguous wording remains `unresolved_text`;
the host never chooses an unspecified year or the next occurrence. Month
windows may cross the civil year boundary. An explicit `at_observation` judgment
means the fact holds at a trusted source observation; it records that provenance
without inventing a real onset or turning “now” into a one-day validity window.
It cannot supply a future-intent target window. Missing timezone provenance,
conflicting resolved ranges, or a non-positive civil interval fail closed. A
supporting timestamp beyond the bounded future clock-skew window is invalid as a
relative-time anchor even when its quality is trusted; an absolute grounded
calendar expression does not depend on that event-time anchor. Equivalent IANA
aliases may converge only when they produce the same actual calendar range.
Non-intent Claims populate fact-validity fields, while `future_intent` Claims
populate a separate target window. Ambiguous or low-quality relative anchors
preserve the raw expression without inventing a numeric range.

The immutable Claim identity includes the grounded raw expression, typed calendar
operation, temporal kind, and resolution class, but excludes the host-derived epoch projection and
the complete audit payload. The first durable Claim projection remains
authoritative during replay, so changing the process timezone cannot mutate the
Claim or its downstream target. The persisted frame retains both the numeric
range and an auditable civil descriptor (`timezone_id`, precision, civil start,
exclusive civil end, operator, and anchor event IDs). Knowledge-graph
`valid_from` / `valid_to` use fact validity only; target windows are assertion
routing inputs and must never be written as graph fact validity. A `recent` Claim
without trustworthy time provenance is review-only, while `stable` or
`unspecified` Claims are not rejected merely because their evidence lacks an
exact timestamp.

A concrete `PLANS_TO` Claim with `fact_kind = future_intent` is routed to
`goal_profile` / `goal.intent`, never to the knowledge graph. Its object is the
complete grounded action text, not an entity endpoint. Nested people, projects,
places, and concepts may still be extracted as entities for other claims, but
the goal itself must not be converted into a synthetic `concept` or `other`
node merely to satisfy graph shape.

Only direct user evidence may become a current goal assertion. The host derives
its literal user-facing value from the complete Claim object text rather than
model synthesis or an internal entity ID. Goal slot identity is based on the
subject and normalized goal meaning; its target window is mutable state, not
identity. The assertion stores an opaque `semantic_lineage_key` for deterministic
renewal and a separate `target_window` envelope containing the resolved bounds,
raw expression, resolution, and calendar provenance. Rephrasing or rescheduling
the same goal can therefore update one lineage without creating a new identity
for every date expression. A trusted current goal is bounded recent context whose
expiry follows the resolved target end. Without resolved bounds, trusted
observations expire after 90 days. Digits in a title or an unresolved expression
cannot extend that window. Recent ambiguous schedules and low-confidence timing
require review. Expiry prevents a current assertion or a stale currentness
review without removing the historical Claim or its source.

Pending review is durable pre-materialization truth, not a tentative Assertion
status and not a model-authored decision. One active review is keyed by subject,
review kind, semantic slot, and value fingerprint; its exact decision identity
also includes the supporting Claim set, host proposal, route contract, evidence
rule, and memory clear generation. Creating or merging the review and appending
its Claim receipts is one fenced transaction, so a projection retry cannot leave
an orphan work item or complete the Claim without its review provenance. An
identical retry is a timestamp no-op.

Review resolution is an optimistically versioned command. The host reloads the
active Claim receipts and current policy versions while holding an immediate
write transaction. Rejecting closes only the review. Confirming, or confirming
with an edit to the literal value or user-facing summary, writes the authoritative
user-feedback Assertion, invalidates pending receipts, appends the resolution and
Assertion receipts, and records the audit identity atomically. Clients cannot
choose the actor or semantic routing fields. A stale version, cleared generation,
changed Claim set, or changed policy returns a conflict instead of applying an
old decision. Pending reviews never enter portrait or chat prompt facts; they are
exposed only as a governance task until resolved.

Semantic-route maintenance is host-owned. Maintenance callers provide only a
Claim identity and a bounded pass size; the host derives the current route
contract, resolution-aware attempt identity, and route decision from durable
Claim state. The highest non-invalidated contract version is the current route,
even if an older outcome has a later wall-clock timestamp after clock rollback.
Reprojection appends the current route and reconciles that Claim's assertion,
relationship, and pending-review receipts in one immediate transaction. Semantically unchanged
targets receive a current-contract receipt, while changed targets lose only the
retired Claim provenance. Reconciliation coalesces duplicate active receipts per
canonical target, preserves an already-current receipt, and maps an
`entity_merged` receipt to the rekeyed target identity before revalidation. A
target is archived only when no other active Claim still authorizes it and it
has no independent correction or non-Claim authority; otherwise its Claim-backed
evidence is recomputed from the remaining valid ledger support. A pending review
similarly updates its exact Claim/evidence set while shared support remains and
closes when its final authority disappears or the route no longer authorizes an
Assertion target. Outcome
invalidation and replacement receipts retain the audit trail, while archived
targets disappear immediately at governed assertion, relationship, and portrait
read boundaries. Portrait tentative-Claim deduplication is scoped to the route
slot and value recorded by an assertion's source attempt, never to the Claim ID
alone, so a later route/value can become visible without reviving the old value.
Only assertions already visible in portrait `world` or `recent` suppress the same
tentative Claim line. A current interest or preference Assertion in portrait
`review` keeps its grounded self-report Claim eligible for the explicitly
uncertain prompt path. Identity and communication Claims never use this path.
All current assertion values still participate in slot-conflict quarantine.
Portrait freshness recomputes the current eligible top-two tentative selection
with the same deterministic renderer used by the builder, even when the cached
portrait contains no tentative line. It compares both rendered lines and explicit
selected Claim/event provenance, so a same-text fallback cannot retain evidence
for an expired Claim. Validity-window transitions, conflict resolution, prompt
limits, and protected communication and Goal lines therefore cannot leave a stale hidden or newly
visible self-report indefinitely cached.
The persisted portrait also records exact highwaters for portrait-eligible
Assertions, portrait-eligible Claim and tombstone changes, governed review
mutations, and the profile projection it consumed. Source revision and memory
clear generation remain independent fences. Freshness reads must distinguish a
successful empty result from an unavailable or failed dependency: a failed read
is never converted to an empty collection or a fresh verdict. Pending reviews
invalidate the portrait read model for governance consistency, but their proposed
content is not injected as a current user fact.
Host conflict discovery is exhaustive over the current slot and does not depend
on model wording. The host alone defines the comparison set and
authorizes conflict side effects. `HAS_METRIC` remains explicitly unrouted with
`typed_metric_contract_required` until the host can derive metric name, value,
unit, and value identity without free-form model output.

## Statement ownership

The memory layer partitions statements at read time by owner, author, subject
and visibility. Evidence basis describes what the original proves. A
confidentiality hint can only narrow use. Message text cannot establish
identity, membership or consent. This view stores no second copy of a private
message and adds no support to a Claim, a semantic slot or a relationship.

A report from the owner about another person retains the owner as speaker.
A unique, active person binding can identify the subject of a single-original
report. Ambiguous bindings, corrections and missing context do not qualify.
A person assertion or relationship in chat also requires its governed reporter
evidence or an explicit authoritative correction. Withdrawing a source or
invalidating its entity link takes effect on the next governed read. Existing
self keys, correction precedence and temporal bounds remain authoritative.

The tool text delivered to the model keeps the same attributed speaker, basis
and scoped subject as the governed finding, including quoted neighbors.
Identical wording across speakers or originals stays separate. Budget limits
can omit a finding but cannot detach it from its attribution.

The isolated thread projection accepts only host-supplied, currently visible
messages. It filters by owner and exact audience before deduplication, time
checks, ordering or limits. Unknown applicability stays historical. A retracted
replacement cannot restore an older declaration while the withdrawal is
retained. It consults no private profile or cross-thread index. This contract is
tested with controlled snapshots. Live group admission remains disabled.

## Evidence Classification and Write Policy

L2 ingestion uses shared evidence classification before LLM extraction. The implementation lives in the shared `magi.memory.evidence` package and is consumed by L1 retrieval annotation, fact-like retrieval scoping, and L2 write governance.

Classifier and policy responsibilities:

- Active classifier outputs: `user_self_report`, `user_utterance`, `user_request`, `assistant_tool_grounded`, `assistant_freeform`, `assistant_runtime_derivation`, `system_runtime`, `external_observation` and audit-only `unknown` for unverified authors
- Runtime telemetry always classifies as `system_runtime`. Tool and skill executions carry the tool role and tool-result content. Action names cannot establish assistant speech. An explicit assistant derivation can be conversational evidence only outside telemetry.
- `assistant_quote` remains a reserved provenance class; ordinary assistant quote-like text classifies as `assistant_freeform` unless upstream marks it more specifically
- Each class maps to a `PolicyDecision` controlling `allow_graph_write`, `allow_assertion_write`, `evidence_weight`, etc.
- Event policy uses exact capability booleans rather than an assertion-family scope. L2 extraction admission is separate from projection authority: ordinary authored messages and explicitly user-scoped feedback may be interpreted. Withdrawal, recall feedback and local response controls remain excluded. An ordinary utterance grants neither graph writes nor automatic assertion authority. An independently grounded `asserted` Claim can carry `user_self_report` authority, recorded in its evidence ledger alongside the original event class. Assertion admission and graph source metadata use the Claim evidence rather than the last event in a batch. `external_observation` may extract entities and write Graph facts, while higher-level promotion remains owned by derived rules with their own thresholds.
- Whether a user-authored Claim describes the user or another subject is Claim-level route semantics, not a second event-level evidence class
- `public_topology` requires explicit or structured extraction sources. A grounded `stable_preference` also qualifies when its evidence is a user self-report; an LLM extraction method is not itself a reason to downgrade it. Passive source observations retain their lower-authority graph evidence and cannot claim direct self-report authority.
- A question or task request without an asserted self fact, assistant memory answers, and assistant freeform text must not become new user-profile facts. Mixed messages and requested communication preferences are interpreted at the Claim boundary; this does not promote the entire event to fact-authoritative L1 recall.
- Unknown evidence can be retained as raw L1 and episode/audit material, but must not be promoted into fact-like retrieval or L2 graph/assertion state without an explicit policy decision
- Existing L1 rows with missing, stale, or failed evidence annotations are repaired through `L1EventStore.backfill_evidence_annotations`, which reuses the same shared classifier and policy resolver

## L2 Write-Side Semantic Conventions

Source integrations enrich events before L2 processing:

- Source integrations pass `structured_entity_hints` via `MemoryEvent.metadata_json`
- Source integrations pass `fact_hints` as the preferred source-owned structured-fact path
- The host projects `relation_candidates` into structured evidence. Only L2 can publish those relationships after applying the source profile and evidence checks.

Core principle: whoever best understands the raw data produces the high-confidence structural facts. `L2` is responsible for unified integration, conflict handling, persistence, and residual LLM extraction.

Write pipeline:

```text
Plugin / Source / Host integration
  -> source-owned semantic enrichment
  -> MemoryEvent.metadata_json
  -> Ingestion gateway normalization + admission
  -> L2 pipeline merge / conflict handling / persistence
```

**Enrichment ownership** is split by who understands the data:

- **Source-owned enrichers** — For browser history, calendar, maps, photo library, git activity, etc.
- **Modality-owned enrichers** — For images, PDFs, links; extract EXIF, OCR, titles, canonical URLs
- **Residual LLM extraction** — For free-form chat text or low-structure sources; fills remaining semantics

**Fact kinds** distinguish object structure from user evidence:

- `public_topology` — Stable object structure (e.g. account belongs to platform, place located in city)
- `interaction_evidence` — User interactions (e.g. visited, viewed, followed, used)
- `stable_preference` — Explicitly expressed preferences or high-confidence configuration exports

"Like" should not be simplified to a single graph predicate at write time. For most passive sources, the more appropriate durable representation is to write interaction evidence first, then let the query side perform affinity aggregation.

Tags, categories, and weak co-occurrence are not fact evidence. They may help search, grouping, or source-local summaries, but they must not become L2 user preferences without an explicit fact source or a host-owned derived rule over accumulated graph evidence.

**Admission rules** — Runtime decides whether a source-owned fact enters the durable graph, based on `fact_kind`, `predicate`, and `origin_mode` (`source_explicit`, `source_structured`, `heuristic`, `llm_inferred`):

- `public_topology` — Only facts from `source_explicit` or high-confidence `source_structured` can directly form rule candidates
- `interaction_evidence` — Real events (`VISITED`, `VIEWED`, `USES`) can typically form rule candidates directly
- `stable_preference` — Passive sources cannot directly write; only explicit self-description, configuration exports, favorites/subscription lists qualify

A structured `LIKES`, `DISLIKES` or `INTERESTED_IN` edge requires an
explicit source signal (`origin_mode=source_explicit`, an explicit fact
or interaction, and distinct endpoints). A play or view may
contribute to a host-derived interest over time. The event display text
does not determine the authority of a source fact. Source facts retain their
own evidence and never become model-extracted Claims.

`FOLLOWS` requires stronger signals than single content page visits; account pages, profile pages, follow lists, or explicit subscription lists are acceptable.

**Plugin and ingestion responsibilities**:

- Source integrations produce: entity hints, fact hints, optional tags/batch hints
- Ingestion gateway handles: schema validation, canonical/local ref normalization, writing hints into `MemoryEvent.metadata_json`, generating rule-backed graph candidates per admission policy
- `L2Pipeline` composes projection queues, workers, extraction and storage. The
  extractor takes the context reader, entity resolver, structured hint readers,
  claim writer and materializer as explicit dependencies. Workers and the
  lifecycle controller share the state's generation barrier, queues and counters.
  The materializer routes grounded claims, projects graph edges and writes
  governed assertions. Entity-link draining remains available to source forgetting.

**Graph-derived assertions** convert accumulated graph evidence into inferred profile assertions only through host-owned rules. Built-in interest aggregation and plugin-contributed `derived_assertion_specs` both compile into validated `GraphDerivedAssertionRule` instances. Plugins declare the semantic family, a domain signal preset (`passive_exposure`, `sustained_engagement`, `deliberate_choice`, or `structured_source`), recent observation/day thresholds, and whether durable promotion is meaningful. The host reads the original L1 occurrence timestamps for the predicate-bound evidence IDs, calculates exact evidence count, distinct days, span, and recency without an LLM, and then owns the final recent-versus-durable decision. Plugin thresholds may be stricter than the host safety floors but cannot weaken them. Passive exposure can produce only an expiring recent assertion; durable promotion requires an explicitly permitted non-passive preset and higher host floors. All writes use the normal assertion lifecycle and preserve source-tier conflict protection so user-authored assertions are never overwritten by behavioral inference.

Rules may constrain allowed graph object types so broad passive objects such as individual web pages, generic software names, or implementation artifacts do not become user-profile traits unless the source explicitly marks them as suitable profile evidence. Host-owned quality gates also reject low-level object labels such as raw URLs, domains, file paths, coordinates, and hash-like identifiers before they can become profile assertions; those details may remain graph evidence but should not appear as portrait traits. The host fallback interest rule emits `interest_profile` recent context only after repeated activity on multiple original occurrence days. Source-specific rules are appropriate for repeated behavioral domains such as repository work, GitHub project activity, terminal tool usage, foreground app usage, music listening, game play, and browser content interests; single observations from those sources remain graph evidence.

Plugins may strengthen extraction and presentation quality by declaring structured hints, graph relation candidates, extraction profiles, source-specific Phase 1 instructions and typed `DerivedAssertionRuleSpec` rules. The host routes every grounded Claim and exclusively chooses Assertion family, trait, slot, target, value, promotion horizon, lifecycle, and governance action. Host-rendered summaries never create, suppress, merge, or change an Assertion. Plugins do not own the final assertion ontology or bypass source-tier governance.

**Ontology** uses one closed canonical entity registry for both extraction and
structured hints. The Phase 1 prompt defines every registered type and the host
validates profile-specific allowlists without collapsing types into a smaller
second ontology. Existing catalog IDs retain their stored type.

- Choose the most specific evidence-supported registered type.
- `concept` represents an abstract idea, quality, style, or preference.
- `other` represents a concrete reusable entity that fits no more specific type;
  unfamiliarity is not sufficient reason to use it.
- New catalog names must identify reusable referents. Phase 1 declares
  `referent_kind=entity` for these, `proposition` for a whole statement or plan,
  and `unknown` for unresolved references. Only concrete `entity` candidates
  proceed. The model decides whether the referent is reusable. The host validates exact
  source surfaces, registered types, nonempty single-line names of at most 200
  characters, and catalog identity. It does not use action-verb patterns, name
  length heuristics, or platform-name lists to decide what the name means.
  Acronyms, numeric titles, short names, and titles phrased as sentences remain
  eligible. Alias signals require source evidence and cannot take a different
  existing catalog entity's canonical name or unambiguous alias.
- Internal topology identities such as `presence` are normally supplied by
  source-owned structured hints rather than invented as free-form graph facts.
- Internal topology predicates: `PRESENCE_OF`, `ON_PLATFORM`, `LOCATED_IN`
- Behavioral/preference predicates: `FOLLOWS`, `VISITED`, `VIEWED`, `USES`, `LIKES`, `DISLIKES`, `INTERESTED_IN`

Key constraints:

- Platforms use `software`, not a separate `platform` type
- Creator identity uses `person` / `group` / `organization`
- Venues and cities use `place`
- `category` is not a registered general graph entity type; handle it as a query/topology facet first
- Extraction profiles distinguish model-extraction allowlists from structured-hint allowlists
- `HAS_CATEGORY` does not enter the main graph; classification values are carried in facets/structured hints

**Graph storage** persists `fact_kind` on knowledge graph edges; rule-backed and LLM candidates are unified to the same schema before insertion.
