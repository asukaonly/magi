# Retrieval and evidence consumption

[Memory System Design](../memory-system-design.md)

## Host-bound memory use

The host captures owner, verified sender, active persona, purpose, audience,
visibility scope and policy revision in a task-local use context. The model
and plugins cannot supply this object. A private read requires the same
verified owner and a private audience. A reference, a thread ID, a source
filter or a cached result grants no authentication. A nested operation cannot
promote an unverified sender to the owner. A denied query exits before planning,
including exact-ID and archive lookups. Original, adjacent and linked records
must stay inside the requested principal and the host's narrower restrictions.

Recent activity, prompt profiles and the portrait rail partition cached values
by owner and authority. Portrait single-flight jobs and stale reads also include
the conversation, persona and evidence revision. An unavailable revision gives
a cold result. A policy change during computation discards the obsolete result.
Authorization is checked again before model dispatch. These checks complement
source withdrawal, correction, archive and model egress checks. They cannot
retract a previous provider call or erase text already seen by a recipient.

### Auxiliary model selection

Activation validates the auxiliary scenario before projection workers start.
Each assisted query then resolves the live scenario pool used by foreground
reservations. Intent, expansion and evidence selection share the query's
adapter and privacy snapshot, including parallel work. Literal previews and
direct original reads bypass model selection.

After waiting for capacity, each dispatch rechecks the audience, adapter
identity, endpoint and privacy policy. A changed recipient or policy blocks
the prepared request, even when the replacement has the same URL. Optional
model stages retain their local fallbacks. A revoked lookup remains denied.
The next query can use the new selection without restarting the service.

### External records and chat

[Memory settings](../product-configuration/memory-settings.md#external-records-in-conversation)
controls a host-side use policy. Explicit lookup authority comes from the root
owner message, scoped to the authorized tool call. Only the host can bind it.
A model query, provider name, event ID or plugin callback cannot grant access.
Plugin callbacks inherit the initiating tool's context in the host process.
Outside an authenticated turn the memory tool ports refuse queries.

An owner instruction to use only native conversation records narrows either
policy for the turn. It applies to association, the profile, and each lookup.
Nested calls and cache entries preserve this ceiling. An inferred account or
provider cannot displace a native chat match or trigger discovery. A query
outside the permitted scope is rejected before source access.

A private API message can carry a typed `record_selection` for one turn.
It selects native chat and/or named saved sources on exact connection revisions,
optionally within a half-open Unix-seconds interval. The host resolves those
identities before search and revalidates them at release. A missing binding
contributes no results. A changed binding invalidates a pending release.
The original must satisfy owner, source, interval and privacy checks before
ranking, including direct reads, archive expansion, counted evidence and
continuations. A model can narrow the interval, never widen it. A selected
read does not query a live source. A refusal to search or a narrower
chat-only instruction still applies. This bounds new recall, not the user's
current message, attachments or already visible conversation.

The selection travels in the authenticated command and retry identity,
never in arbitrary caller metadata. Composite instructions continue after
the first read. Their reply stays in the current chat without inheriting
additional destinations. Selections cannot be merged into another running
turn, used as feedback, or applied to skill and onboarding submissions.
A run with a turn-specific scope cannot consume the next ordinary message
as a continuation. Its trigger carries only an isolation flag. A direct
refusal or cancellation can still interrupt the active read. Admission and
in-flight control share the same refusal policy. The user can withdraw an
ongoing search without restating its source. A refusal naming private records
overrides a selection before connection resolution. After a read, withdrawal
cancels the pending result before the next generation. It cannot retract a
request a provider has already received.

The personal retrieval result and diagnostic trace distinguish the permitted
universe and effective read policy from completed checks and the number of
retained and live findings on this page. Source reports identify actual
connection and contribution checks, including coverage reused from sync.
The model receives `search_scope` with source coverage, policy and completed
checks. This describes where retrieval looked. Only delivered findings can
establish a match for this consumer. Permission for an action is evaluated
at its own dispatch boundary. A timeout or denial is not an empty search. Only records delivered within the model's evidence window are
available as references. Page counts never imply completeness.

Under `query_only`, asking about a personal detail does not grant
permission to use external sources. Only the
owner's explicit record search or structured selection can open the lookup
scope. Automatic searches restrict the source and original before
ranking. They skip live source discovery, coverage and provider fallback.
Imported messages remain external even with a chat surface. A scoped profile
is rebuilt from direct settings and current assertions whose entire evidence
passes the original, correction and model-egress checks. The sidebar can
use directly relevant authorized assertions without consulting a mixed
summary index. A recent external activity brief requires `chat_association`.
Memory checks current originals against seals, withdrawn source and revision
identities, pending forget ranges and active corrections in one read transaction.
A daily summary requires all of its cited originals. Cache entries are scoped to
the owner, audience, retained source selection and model privacy policy. Durable
visibility changes and local projection changes trigger a fresh check before
dispatch. If verification fails, a new prompt omits the activity and an
already assembled prompt cannot be dispatched.

The 72-hour activity brief exposes readable highlights and counts. The host
retains the original IDs, daily summary lineage and context cue dependencies
for dispatch checks. It omits the separately selected owner original by source
and event identity before grouping. Text inside a title cannot suppress another
record. Complete lines including the heading and separators must fit the brief
budget. The single associated owner record and explicit lookup findings keep
their independently authorized read references.
The background persona journal accepts only proven native interactions in
both modes. The source policy never grants participation in an interaction.

### Original speech in model-facing lookups

The chat host supplies a receipt reader for the active persona. It checks the
original completed turn, session availability, sender, recipient, message
identity, full visible text and replacements. Automatic chat searches reject
unverified native dialogue. An owner can ask to look up an older conversation.
A verified record of another persona carries the archive_only attribution.
A missing or hidden original cannot fall back to that label. With relationship
memory disabled, a lookup conveys no claim of shared history.

The query planner can request the original exchange or the current persona's
own reply. It cites the unquoted request and, for a reply, copies the topic
from the question. Literal containment checks bind this decision to the query.
They cannot establish who said anything. The caller's explicit mode and
bounds remain authoritative. The presence of recent messages is not a
conversation anchor. Retrieval does not copy the parent's conversation.
Without a topic, a specific event reference or a time range, a reply request
returns a clarification before searching.

A dialogue search is restricted to retained native chat originals within
the authorized selection. It cannot trigger provider follow-up. For an
exact read, `read_reply=true` with `read_event_id` requests the response
to a specific user message. A reply lookup can attach up to four ranked
pairs. One bounded read selects unique same-turn pairs. Both halves must
survive recipient, persona, source, time, correction, privacy and subsequent
scope checks. A neighboring answer cannot substitute for the original.
Screening a reply question never grants access to new sources. The compact
model result packs each verified user and assistant pair as a single unit.
The model sees both speakers. Only delivered replies supply clickable references
and feedback targets. A user anchor, a neighbor or a clipped answer cannot
substitute for the assistant's original.
Reply questions continue to the model. The highest-ranked user finding
must have one verified reply before the host can attest to a match. A missing,
conflicting or unverified pairing cannot fall back to quoting the user or
selecting a lower-ranked turn.

## L2 Query-Side: Unified Query Mode Pipeline

L2 retrieval uses a unified `query_mode` system (replacing the legacy `recall_intent` + `query_mode` dual system).

**Ten unified modes** are registered in the mode registry:

| Mode | Primary Layer | Evidence Shape | Reducer |
|------|--------------|---------------|---------|
| `event_stream` | L1 | passthrough | passthrough |
| `exact_fact` | L2 | fact_card | span_select |
| `current_state` | L2 | state_card | latest_version |
| `episode_recall` | L2 + L1 | episode_bundle | narrative |
| `experience_recall` | L2 + L1 | episode_bundle | narrative |
| `cross_session` | L2 + L1 | grouped_list | enumerate |
| `temporal_compare` | L2 + L1 | comparison_frame | anchor_compare |
| `summary` | L3 | passthrough | passthrough |
| `activity_summary` | L3 | activity_digest | time_window_aggregate |
| `strategy` | L4 | passthrough | passthrough |

Each mode defines a `QueryModePlan` with:

- Layer weights for mode-adaptive RRF
- Primary and secondary layer preferences
- Evidence assembler type and reducer type

The evidence assembler and reducer fields are the mode contract, not a guarantee that every named reducer has a dedicated implementation today. If a named assembler or reducer is not registered, the hybrid retrieval service still returns normal layer payloads and answer-facing findings for that mode. In the current implementation, `activity_summary` is exposed through the mode registry and `memory_query` tool; its `activity_digest` / `time_window_aggregate` entries describe the intended reduced evidence shape while the answer-facing path prioritizes L3 summary findings and falls back to L1 activity evidence.

**Fallback / auto routing**: Tool callers should pass an explicit `query_mode` when the answer shape is clear. Product-facing search surfaces and uncertain tool callers may omit `query_mode` to request auto routing. The existing query-only intent request returns a validated mode and requested recall shape. The host maps that mode to registered plans and preserves explicit caller constraints. If the model is absent, fails, or returns an unknown mode, routing defaults to `exact_fact`; query words alone do not select a fallback mode. Unknown evidence focus adds no class restriction: the query family alone does not establish whether the user wants declared or observed evidence. Governance and evidence-basis labels still apply. Requested exhaustive coverage never implies that the source actually supports a total. The workbench trace exposes the requested mode, resolved mode, executed layers, and per-layer result counts.

A caller-supplied time window bounds the records available for retrieval.
Even a short query in that window can request a count, a list or a total.
The query-only call can combine classification and expansion. The host
does not bypass it on the strength of words in the query. Literal previews
and the offline fallback remain available. They return search evidence
without inferring an operation, query-derived date range or total.

**Query time**: The same query-only intent call returns either unknown, an explicit
no-time judgment, a grounded calendar operation with a declared boundary, or a
bounded rolling-window operation. The host verifies the exact query span and
executes it against the request's frozen time and IANA timezone. It does not
re-parse query prose through date keyword tables. Explicit caller time constraints
take precedence; malformed caller constraints cannot trigger a prose fallback.
Unknown meaning remains unresolved rather than inventing a date. Calendar
exclusive endpoints are translated explicitly to the inclusive retrieval API.
An automatic interactive original-record search supplies the host-owned
`browse_originals` purpose. The planner interprets the question and any
requested details. Automatic and interactive searches share one check for
rolling filters. The model must cite a duration in the unquoted request.
The host checks complete numeric boundaries and sums the cited English or
Chinese duration parts in seconds, including compound numbers and fractional
quantities. The total must equal the declared window. An unverifiable duration
leaves retrieval unbounded and cannot support an exhaustive filtered count.
A topic or generic recency word alone cannot hide records. This check only vetoes
a proposed filter. It never creates one or changes caller-selected dates.

A date can qualify when a user intended to do something. The query-only
judgment can mark that role as `recall_shape.time_basis=planned_for`.
The host requires a single resolved civil day, a retained personal fact lookup
and no caller-supplied time restriction. Normal event searches, vector scopes
and source reads retain their original date bounds. In addition, the host
checks at most 100 active user chat statements containing the target year
in the preceding 90 days. Only explicit full dates (numeric year-first,
Chinese year/month/day or English full month/day/year) are candidates.
This bounded read does not resolve relative references in older statements.
It honors owner, session, source, domain, fact eligibility, correction and
privacy rules. A connected-source restriction disables it.

Up to 16 matching statements of at most 1,000 characters enter the existing
semantic grounding pass before fusion. The reviewer sees the target day and
the separate recording times and must exclude cancellations, negations,
tentative suggestions and unrelated mentions. Invalid or unavailable review
withholds these extra candidates. Findings retain their original timestamp
and carry `evidence_semantics=stated_plan`. The statement establishes what
the user mentioned. It does not prove a booking, reminder, completion,
current validity or exhaustive coverage. No task or calendar item is created.

A request for the last recorded observation of a specific subject and property
uses the `latest_observation` recall shape. The grounding pass compares
governed L1 originals. The model identifies each comparable series and
copies its readings. The host verifies the returned indexes, literal
spans and occurrence times and orders each single resolved series. Candidates
are shown in event order without clock labels. The host applies date filters
and checks trusted timestamps independently of the model's grouping.
A relevance vote, a date alone or a number in the right place cannot
establish a reading. The answer is scoped to the retrieved records.
A domain suggested for follow-up does not reclassify a standalone
retained measurement as a connected source.
Explicit source restrictions and requested source fields still apply.
This operation does not require a date window or establish present live state.

On a single named subject's fact lookup, an L1 original can anchor the subject
through its name in the original or an event link to the uniquely resolved
catalog entity. The value itself cannot supply the name. A verified alias
does not need to repeat the catalog name. The answer projection checks
only the records released on the current page. A latest value also requires subject evidence on the newest
returned reading itself. When the required subject evidence is missing, it
returns the originals as context with partial answerability and an explicit
uncertainty summary. An unregistered alias or a pending entity projection can
leave the subject unresolved. Evidence that names the subject still needs to
address the property the user asked about.
Historical reads by event ID retain their own scope and correction labels.

Both host-initiated and model-initiated reads use the same page packer. Its
exact selection and excerpt budget determine which complete original versions
receive private release keys. The keys cover identity, content, source, speaker,
time and correction state. They carry no grant. Merged, clipped or unshown
records cannot establish an action parameter. Each model step can rely only on
evidence that preceded it, including when calls in one batch run in sequence.

For a single factual search with an identifiable subject or detail, evaluate
eligible L1 evidence after dialogue exclusion, correction checks and provider
privacy filtering. When expansion is enabled and no direct support is found,
run at most one extra round. Reuse the intent variants if available. Otherwise
only the policy-checked query and type of missing evidence may go to the
expander. Do not forward candidate text. Use the configured limit (two by
default, hard cap five) and one deadline for generation, search and review.
Preserve time, identity, context, source, domain and event constraints, and
review new results under the same policy. A timeout leaves primary results
intact. Merge repeated
event IDs before selection without replacing original evidence or authority.

### Original records in answers

L1 classification and stored retrieval scope bound the use of each original.
The same policy matrix governs fact and dialogue roles. Failed, unrecognized
and missing classifications cannot grant factual authority. Repair stale
annotations at the event store. Projection cannot infer authority from
punctuation, wording, authorship or the source name.

The query plan owns historical presentation for event, episode and
experience recall. Evaluate dialogue requests across the complete instruction,
excluding quoted data, book titles and rejected clauses. A length cutoff must
not turn a quoted question into an instruction or drop a trailing request.
Explicit dialogue retrieval can show conversational records with historical
attribution. It cannot promote an assistant's reply
or a question to a fact or expose runtime audit records. A governed original
with no independent factual scope stays historical. Check conversational
echoes only on dialogue, so a search matching an external title exactly
still retrieves the original.

An event's external read handle is its stable event ID. Internal table keys
cannot be read handles. Only one retained original per released event ID can
supply attachments and plugin inputs. Filter these again at the page boundary.

### Names in recall

Findings and entity references share the same display rules for local and
plugin records. A current catalog name takes precedence over a readable
label on the visible record. Without either, a typed identifier can supply
a readable slug or the existing unnamed label. The identifier itself remains
a lookup key. A missing catalog grants no additional source access. Omit an
unresolved reference or finding when no display label is available.

Rank and summarize relationships from their predicate and resolved endpoints.
Only a readable slug may receive type-specific wording. Keep literal and
catalog labels intact, including spaces and punctuation. Use second-person
summaries only for the requesting user's own relationships. Never combine
different subjects because their display names match.

A display label cannot establish the target of an assertion. An entity-bound
assertion requires the target name from the current authorized catalog. A
cached label, typed slug or unnamed placeholder cannot establish that fact.
Literal targets keep their own meaning.

### Verified action inputs

The model selects the relevant record and its intended use. The host
checks provenance, freshness and the actual arguments. It does not infer
a property or a verification condition from the phrasing of a command.

The model-facing `input_source` is separate from tool arguments. For
verbatim reuse, supply the `memory_ref` of a released original. A reference
identifies an original, never permission to use it. The memory owner
requires a complete current L1 owner statement, one directly supported
value marked usable in a complete review of the current task, and the
exact value and released version. An answer can be supported without
supporting reuse. In particular, a record of a withdrawn code can still
answer what the code used to be. The host never parses a declaration
from prose. An absent, incomplete, clipped or conflicting review supplies
no citation. A historical result alone cannot authorize reuse. A current
review of that same unchanged original may establish the value. Reviews
in one instruction revision must agree on the original and literal.

A failed or empty lookup discloses nothing. Excerpts and structured
results can disclose data without proving an exact value. After disclosure
a current user literal (`owner`) or new workspace writing (`composed`)
must be distinguished from a record citation. A verbatim excerpt of a
released original cannot be relabeled as new composition. This check
does not detect paraphrases. The workspace permission policy still
applies to newly authored documents. Supported writes require a fresh single-use decision.
A revision requires fresh evidence for stored input. Reads and ordinary
discussion remain available. The
[execution boundary](../task-agent-runtime-architecture.md) owns capability
eligibility and dispatch.

The mode registry owns the exact tokens for both internal search and the
public search and preview routes. Omit `query_mode` for automatic routing.
An unknown or obsolete mode is invalid and cannot trigger a broader search.
Tools can advertise a subset of these modes. Only the evaluation endpoint
also accepts `auto` for implicit routing and `l1_only` for isolated L1 reads.
A trace distinguishes the original requested mode from the effective mode
after resolving a conversational reference.

**Semantic frame**: The `L2SemanticFrame` expresses structured query slots:

- `query_family` — affinity, relationship, profile, activity, lookup
- `subject_scope` — self, explicit, multi, none
- `relation_shape` — single_fact, shared_fact, between_people, comparison, two_hop, unknown
- `relation_direction` — outgoing, incoming, both, unknown; unknown permits both directions
- `subject_mentions` / `object_mentions` — literal names for the two roles
- `answer_kind` — creator, place, topic, person, software, media, unknown
- `constraints` — controlled constraints on a target or an interaction
- `assertion_query` — registered fact slots and their requested value scope

The semantic frame is the only source of query roles. Self binds the authenticated
owner and has no named subjects. An explicit subject requires one unique catalog
identity. Multi-subject requests require at least two distinct identities.
The host verifies every name against the original question and binds each
through a unique catalog alias or canonical name. The catalog supplies the
entity type. A rewritten phrase, ID, substring, vector match or answer type
cannot supply a role. Only `object_mentions` authorize exact object identities.
Relationship evidence must be verifiable through the caller's L1 event scope.

Without a semantic frame, personal lookup is limited to a complete original
value or target name on the current owner's governed assertions. It does not
bind a subject, read a graph or profile, match summaries, or use a rewritten
phrase. This lookup is unavailable on an unresolved role. The original events
remain independently searchable under their source permissions.

An explicit affinity semantic-frame answer kind constrains relationship object types;
multiple admitted types are alternatives (for example, creator results may be
presences or people). A predicate alone does not establish an answer kind. For a target-scoped platform or location, the planner supplies a literal name.
The host checks this name against the original question and resolves one catalog
identity of the required type (software or place). A supplied internal ID has no
authority. Missing, changed or ambiguous names stop the fact channels with
`unresolved_target`. After merging the channels the host checks graph containment
for every candidate. An interaction location never restricts the target's location. Platform checks may follow a person's `PRESENCE_OF`
links to verify an `ON_PLATFORM` relation. Unproven targets are excluded.

The classifier interprets the operation, domain, freshness, time and query
terms together. The existing expansion slots can search two subjects independently.
The host retries uncovered quoted literals with the original source, context
and time constraints. Connectives, month names and mention order confer no
comparison or date authority. Respect quoted titles and rejected requests. The semantic
frame alone supplies entity roles and relation direction. A proposed
search phrase may be a paraphrase. It cannot change the caller's mode,
source, identity or calendar constraints. Structured counts and layer
queries share the same resolved interval. A query-only interpretation is
fallible. A result without a verified observation is not evidence of which
value was latest.

The semantic retrieval classifier sends its fixed schema and predicate catalog as
a cacheable system prefix. OpenAI requests share a stable classifier routing
key and Anthropic requests mark the system content as ephemeral. Each user's
query and source filters remain in a separate message.

**Query execution pipeline** conceptually follows this shape:

```text
Natural language
  -> SemanticFrame (extract stable semantic slots)
  -> ResolvedFrame (resolve constraints to executable form)
  -> CandidateSet + EvidenceSet (topology/facet → candidates, then evidence)
  -> RankedAnswer (aggregate and rank by query semantics)
```

**Candidates first, then evidence aggregation**: For `affinity` queries, platform/place/category constraints find candidate objects first, then user-candidate edges are used to compute affinity. Object eligibility and affinity strength are determined by separate mechanisms.

Assertion recall pages all eligible semantic slots through the existing governed
read boundary before relevance ranking. Each page includes every version needed
to choose the governed winner of its slots; a global recent-row cap cannot hide
older relevant facts. Ranking retains only the requested global top results.
Memory use is bounded by each slot page and retained results, with the history of
an individual slot still potentially large. This is a scan, not a semantic index.

Confidence is not query relevance. The configured local ONNX cross-encoder ranks
complete facts; its current 0.5 acceptance floor is explicitly uncalibrated. When
disabled, unavailable, or failed, lexical ranking requires overlap with the
answer-bearing target or scalar value, rather than subject names or relation
words. Zero relevance abstains. This conservative fallback can miss semantic
paraphrases and category membership. Trace records pages, candidate count,
selected count, degradation, and relevance-gate calibration. No additional
external model call is introduced.

Targets are hydrated only after an Assertion passes governance, using catalog
identity or active Claim evidence, current routes, valid target receipts, and
compatible intervals. Raw Claims cannot propose an extra answer. A user
correction captures a trusted literal target inside the correction transaction;
its replacement may reuse that target only through the active owning correction
and unchanged structured identity. This authority is independent of the original
source, and reverting the correction removes that replacement authority.

A single `grounding_filter` diagnostic reports the joint listwise review of events and relationships, with per-type counts for successful verdicts. Quote-only support review uses `fact_verification`. Neither diagnostic can authorize new evidence.

The post-retrieval grounding filter must not infer hard person-ownership constraints from capitalization or other surface word shapes. Verified upstream entity and evidence scopes remain authoritative; dialogue speakers are supplied to the semantic filter as evidence. A filter response is applicable only when every `keep` member is an integer inside the candidate window. Malformed responses preserve the original candidates and record degradation; only a valid empty selection means that no candidate is relevant. Duplicate indices never duplicate evidence.

Exact non-vector identities may become hard constraints only in the roles
explicitly declared by the semantic frame. Similar names, vector candidates, and
catalog matches outside those roles cannot substitute for a named person or
object. Every declared subject in a multi-subject query must resolve uniquely;
partial resolution cannot silently become a single-person query. An unresolved
required subject or object stops the fact channels and records
`fact_abstention_reason`, while independent event/episode retrieval may continue.
Direction and collective meaning come from typed fields, without query-word
exceptions or first-candidate identity guesses.

Outgoing and incoming lookups interpret the named subject as the starting
endpoint. The opposite endpoint is the requested target. Both directions
are eligible only when the plan permits both. Exact pairs cover every
resolved subject and object. Scoped vector search checks identities and
evidence classes before applying its neighbor limit. Graph, vector and
topology candidates share the endpoint checks before fusion. A second hop
requires a surviving first hop to the same intermediate identity.

**Affinity is read-time aggregation, not a single predicate**. For different answer kinds, strong evidence differs:

- Creator: `FOLLOWS`, explicit `LIKES`, `INTERESTED_IN`, repeated consumption
- Place: explicit `LIKES`, repeated `VISITED`
- Software: `USES`, explicit `LIKES` / `DISLIKES`
- Topic: `INTERESTED_IN`, explicit `LIKES`, repeated consumption

For a single-hop request, explicit graph filters take precedence. If the
model selected registered assertion slots that all have graph predicates, L2
uses those predicates before considering embeddings or an affinity family.
A final answer slot cannot select the first hop of a multi-hop traversal.
Related predicates may expand recall. They do not earn a direct match for a
different slot. The same registry defines the available affinity predicates
and object types for each answer kind.

Projection uses the fused L2 scores for both relationships and assertions,
including a score of zero. Without a fused score, confidence supplies the
ordering. A diagnostic trace, words in the question and the kinds of objects
that happened to be retrieved have no authority to change that ranking.
The summary follows the leading finding and can group adjacent results for
the same owner and predicate. Topic names retain their original meaning.

**Constraint scopes**:

- `target` — Modifies the answer object itself (e.g. "UP hosts on Bilibili", "cafes in Hangzhou")
- `interaction` — Modifies the interaction context (e.g. "places I frequent when in Hangzhou", "who I watch when using Bilibili")

The controlled facets are `platform`, `located_in` and `category`. Category
text provides context for relevance review. It cannot establish a graph endpoint.

**Execution**. `L2Handler` resolves the typed semantic frame and entity roles
into one `L2GroundingPlan`. Location constraints keep their supplied scope.
A phrase about an activity or mood cannot introduce a location. The knowledge
retriever combines graph traversal and vector candidates. Relationship and
assertion reads pass through `GovernedL2RecallView` with the same temporal
bounds. The view owns the lifecycle and history selection for every hop.
Retrievers rank admitted evidence without constructing additional SQL time
filters. The handler fuses the resulting candidates and projects the trace
from that plan. The predicate trace identifies explicit inputs, a registered slot,
an embedding match or a supplied predicate family. An unresolved request has no
predicate source. Ranking and graph hop limits belong to the execution plan.

**`presence` in queries**: Creator affinity candidates are based on `presence`; `presence -> ON_PLATFORM -> software`, `presence -> PRESENCE_OF -> person/group/organization`. Default answers aggregate by identity; only explicit account/channel queries output by `presence`.

**L1 and L2 collaboration**:

- `L2` handles stable structural constraints and long-term affinity
- `L1` handles strong time windows, single experiences, sequence, and count-based evidence
- Hybrid queries combine L2 candidates with L1 time-sliced evidence
- For `exact_fact` recall, answer-facing results should retain direct `L1` evidence for non-enumeration fact questions when available; time-anchored queries should preserve the strongest `L1` evidence first. `L2` may summarize or disambiguate, but should not replace the underlying fact text outright

**Governed answer reads**: every answer-facing assertion or relationship read
uses the same correction-aware view before ranking. This includes structured
graph lookup, topology traversal, vector-candidate hydration, graph spreading,
fallback plans, and query expansion. Administrative memory pages may still use
raw lifecycle reads because users need to inspect and correct inactive records;
those raw reads must not be reused for chat answers.

The governed view applies lifecycle, validity interval, and matching correction
scope together. A query without a time constraint reads current state. `as_of`
reads one historical point, while bounded or open time windows return only the
claim versions that win during some part of that window. A more specific scope
masks a broader claim only while that scoped version is valid. Relationship
history is reconstructed only from complete immutable snapshots written by
governed writes and corrections; relationship versions that cannot prove their
full evidence, scope, and validity state are not exposed as historical facts.

A later trusted observation may start a new graph period after an ordinary edge
was closed or deprecated. The immutable old period keeps its evidence and closure;
the mutable head starts with the new period's evidence. Opposing ordinary facts
close at source occurrence time, not arrival time. Evidence refreshes within one
period do not detach its closure from earlier snapshots. User correction and
forget authority continue to govern admission before this transition.
Retention archival without a fact-validity closure changes availability only;
admitted new evidence may warm that same period through the existing merge path.
It does not turn an explicitly closed or forgotten fact into an unbroken period.
Graph history currently has bounded late-evidence support: evidence that belongs
to an available closed period may corroborate that history. A late input requiring
reordering immutable graph periods records `historical_graph_projection_deferred`
and leaves the current edge unchanged. Its Claim and evidence remain available,
but no automatic graph-history reconstruction job is promised. The Claim-backed
Assertion timeline has a separate event-time reducer for unordered observations.

**Observability**: Execution traces include the generated `SemanticFrame`, `ResolvedFrame`, selected strategy key, active providers/collectors, matched constraints, and top-contributing evidence items.

### Portrait availability states

Chat portrait loading, background computation, request failure and confirmed empty
memory are separate states. A failed refresh keeps any prior snapshot visible with
an error and an immediate retry action. Snapshots are owned by the session, user
and persona tuple; switching that tuple hides the old portrait before the next
request completes. Missing prompt fields never authorize a claim that memory does
not exist; chat queries each unsupported requested personal detail before answering.

## Retrieval and Prompt Integration

The memory layer handles recall, retrieval, ranking, and cross-layer evidence organization. The context layer handles prompt shaping and final injection strategy.

This is a deliberate boundary:

- Memory decides "what was found"
- Context decides "which results should actually enter the prompt"

Not all retrievable memories should be implicitly injected into ordinary conversation.

### Unified Retrieval Pipeline

The `HybridRetrievalService` orchestrates cross-layer retrieval with mode-aware behavior:

- Each registered `QueryModePlan` owns layer weights and positive finding-kind bonuses. All populated layers compete for the available slots. Missing kinds receive no bonus. An unknown caller mode has no default quota. The host validates its final intent decision and carries its selected mode explicitly. Multiple modes share a layer sequence, so the sequence cannot identify a mode. Retrieval pages carry their executed mode through evidence checks, scoped copies, ranking and answer projection. Requests keep the original hint. Diagnostics report `requested_query_mode` and `resolved_query_mode` and cannot reroute a page.
- Each fact-like mode defines which L1 evidence scopes are authoritative for that mode; BM25, vector, and keyword retrieval must apply those scopes before topK whenever scoped indexes are available
- Fact-authoritative L1 candidates are also checked against active correction evidence before fusion. Missing correction governance, lookup failure, and missing event identity fail closed. Historical event, episode, and experience modes retain the record with explicit historical semantics instead of silently presenting it as current.
- L1 searches and original-record reads consult the persisted correction ledger even when L2 cognition is disabled. After a restart, an unrelated original remains available and a corrected original can still be read as a labeled historical record.
- A `settings_profile` patch records a user edit for audit. L1 stores the patch with `source_backlink_only` scope and keeps the owner's evidence link inspectable. Recall checks the source even on previously indexed records, excluding raw patches from facts, historical searches, original reads, and summary evidence. An unchanged current L2 assertion can still verify its backlink under the same principal, privacy, and correction checks. Editing or clearing the field invalidates its previous assertion without erasing ordinary conversation history.
- Answer-facing L2 candidates always cross the governed current/history/scope view before ranking. Vector and graph expansion may propose candidates, but neither may publish raw lifecycle rows. Edge-vector candidates sort by ascending distance; zero is a valid exact match and must rank ahead of positive distances.
- Mode-adaptive RRF adjusts per-layer weights based on the query mode
- Evidence assemblers shape raw retrieval results into per-mode evidence formats (fact cards, state cards, episode bundles, comparison frames, grouped lists)
- Reducers produce final answering material (span selection, latest version, narrative, anchor comparison, enumeration)
- Cloud redaction preserves canonical assertion and experience IDs only in their
  owning fields when the governed retrieval result already authorized them.
  Text, nested metadata and new IDs from structured recall still pass through
  the normal privacy filter.
- Assertion findings preserve the complete fact across projection and prompt compaction: subject, predicate, scalar or polarity value, target, validity interval, context scope, and source references. A value such as `like` is not a complete preference without its object. Distinct targets or validity intervals must not collapse into one finding.
- `memory_query` does not inherit the current chat session unless the caller explicitly provides `session_id`
- Unconstrained `L2` lookups must not degrade into a global "recent relationships" / "recent assertions" scan
- LLM-facing memory tool payloads keep human-readable findings and actionable `memory_ref` read handles; internal scoring and unrelated opaque ids stay in debug/observability channels
- the answer-facing `recall` contract may additionally expose compact `entity_refs` and `asset_refs` for reply-turn continuity and source-owned follow-up resolution, but raw local paths remain outside prompt context
- plugins may optionally enrich these refs through a recall-artifact projection hook keyed by `source_type`; memory still owns the final query contract and chat still owns attachment import/display
- For fact-like recall modes, answer-facing projection treats chat-derived assistant freeform replies and chat-derived user question prompts as non-authoritative artifacts. This projection hygiene is a last-mile defense; the primary defense is authoritative evidence scoping before retrieval ranking. These artifacts may remain in `L1` for audit or conversation replay, but they must not become factual `recall.findings` unless the caller explicitly asks for chat-source evidence or uses a conversation-recall mode.
- Conversation recall (`episode_recall`, `experience_recall`, `event_stream`) preserves governed user questions/requests and assistant replies as historical records. Findings retain the speaker and evidence class, and summaries and tool context keep speaker attribution; identical text in separate conversation turns must not collapse into one statement. An assistant proposal can explain a later user acceptance, but is not itself a user decision or a new profile fact. Continuing a plan uses the latest explicit user changes and completed steps. This reuses L1 and `memory_query`; it does not add a separate cross-session state store or relax L2 write policy.
- Generic topK recall is representative evidence, not an exhaustive count surface. Queries that ask for counts, totals, or full enumeration need an explicit coverage contract. When a source-backed structured recall provider can answer exhaustively, it must set `coverage.can_claim_total=true`; otherwise downstream prompts and UI must treat returned findings as samples, avoid total-count claims, and keep qualitative summaries bounded to patterns directly supported by the returned findings instead of inferring broader habits, preferences, diversity, or frequency.
- Structured source-facet recall applies the same correction evidence blocklist before computing totals or claiming coverage. The answer path has no live L1 co-occurrence fallback that can synthesize ungoverned relationship claims.

**Structured observation filters.** The lookup interpreter names the source
field and copies its complete value from the current question. The host can
count a single photo location, browser domain, music track, artist or album
within resolved time and source bounds. No result, ranking, retrieval term
or frequently occurring label supplies a missing filter. A missing or
unresolved time verdict cannot turn a constrained search into an all-time
total. Unsupported or ambiguous filters leave ordinary evidence available.
The index supplies candidates. Original source declarations must match the
selected field and value, preserving punctuation and separating albums,
artists and tracks even when their names coincide. Only source-declared
location and track aliases participate. The result states its exact scope.
Missing, conflicting, negative or fractional counts cannot establish totals.
The coverage count and chat badge count source records. A correction uses
the available evidence snapshot, without the badge count. The observation
quantity is separate: each item has a value in the declared unit and only
the scoped summary carries the total in that unit. The answer receives this
total only if both retrieval and delivery permit it. An absent value is not
zero. Session counts or counts of records grouped by date never substitute
for the number of photos, visits or plays.

**Structured observation windows.** The optional `event_search_v1` port
pages active matches by facet name, normalized value, source and event ID
under one event watermark. SQLite reads at most 256 index positions plus a
lookahead, then hydrates at most 8 MiB of original content and metadata in
the same read transaction. A larger original makes coverage partial.
The host checks the retained account, model egress and correction policy
before admitting each distinct original. Multiple aliases can contribute
only once. The shared active and archived result buffer holds at most 5,000
authorized observations and 8 MiB of serialized events, independent of the
display limit. A final correction check precedes the total.

Base providers have no stable continuation across equal timestamps. One
request for 256 plus one lookahead record can establish exhaustion only
if the provider returns at most 256. A longer prefix marks coverage partial
even if authorization removes all its entries. Remaining buffer space is
available to archived observations in either case. A date or as-of bound
uses the same archive policy as dated recall, so unrelated archive headers
cannot exhaust the undated scan's row or file allowance. Read-byte and
time budgets still apply. An incomplete scan can supply examples but cannot
support totals or an assertion of absence. Source coverage checks remain
independent of local aggregate completeness.

**Layer dispatch.** The plan executor owns the mapping from a layer to its
condition type and handler. A mismatched plan is an execution error even if the
store is unavailable. A well-formed plan without an installed handler returns
the layer's empty result. L2 returns a knowledge payload, never an L1 event
list. Query expansion receives only the scoped L1 handler
and the requesting user and session. It cannot request a derived layer.

**L1 candidate scope.** The hybrid handler builds the same event filters for
initial candidate selection and final hydration. The vector branch selects
published children for the current profile, covering all eligible dates, and
checks any host-only retained-source predicate before scoring. The budget
counts distinct originals. An event with many chunks contributes its closest
chunk. The SQL event owner can project chunk IDs directly. Other structured
providers use paged reads and visible-chunk verification through the event
port. SQLite applies event filters inside each BM25 phase, before deciding
whether a relaxed match is needed. History BM25 uses the same owner, source
connection, watermark and half-open time constraints as the original reader.
Providers offering `event_search_v1` name the current matching stage and
the next permitted stage in `EventLexicalPage`. Host-only device and source
checks run on bounded pages, outside the plugin. The host advances to the
next stage only after exhausting a stage without a single authorized match.
Strict queries never enter an OR fallback. An authorized match ends stage
selection even when it cannot fill the requested result count.

The base event port has no FTS offset or stage control. Its scoped fallback
requests at most a 4,096-hit prefix at a time and observes the fallback
deadline. An exhausted prefix or an entirely filtered stage with no way to
inspect later stages reports an incomplete lexical read. Hybrid retrieval
can retain verified hits and records `l1_lexical_coverage.status=partial`
in its request trace. Active-only owner discovery reports partial coverage.
Neither result establishes absence or an exhaustive count.
TimeRange endpoints are inclusive. Calendar
operations already translate exclusive civil endpoints at query resolution.
See [scoped nearest neighbors](vector-indexes.md#scoped-nearest-neighbors)
for the independent vector engine contract. Candidate eligibility alone
cannot establish relevance or answerability.

Layer contributions:

Candidate over-fetch and reranker work limits are independent of the requested
answer limit. Projection uses the requested limit as the total finding budget;
mode layer quotas are weights, not hard ceilings. Empty layers release their
slots, and unused fusion token allocations can fund evidence in another layer.
Within L1, token-budget selection and answer projection keep reranked hits
ahead of candidates that only carry their original reciprocal-rank score.
Session coverage can still reserve space for an event from another session.
Archive and context supplements retain their own score-based positions.
The tool-message character budget remains the final delivery cap. Projection
trace records candidate/selected counts; the prompt reports delivery omissions.

- `L1` — Primary event fact recall
- `L2` — Structured evidence (graph edges, assertions, episodes, entity facets)
- `L3` — Compressed summary context
- `L4` — Execution experience and reusable strategies

### Governed record detail reads

Assertion and relationship list routes accept exact `assertion_id` and `triple_id`
filters for evidence and correction detail reads. The ID condition applies to both
items and totals alongside existing visibility, search, type and status filters.
`include_inactive` exposes retained history without bypassing forget governance.
Evidence references and `updated_at` remain the stored record's values for
subsequent version-checked operations.

### Complete knowledge browsing

Knowledge browsing applies query, entity type and fact-status filters in storage
before pagination and uses identical predicates for items and totals. Assertions,
relationships and entities load independent pages of 50 with explicit pending,
failure and retry states. Entity catalog entries have no assertion lifecycle status;
their pane applies query and type only. Historical inactive rows remain visible on
demand, while forget-governed records remain excluded. Relation names are hydrated
per page, and catalog aliases are read only for the selected entity page.

### Semantic assertion lookup

The existing intent decision selects an optional `assertion_query` from registered
canonical assertion predicates. An `any` value scope requests a known slot without
requiring the question to contain its unknown answer, including translated profile
questions; it does not prove that the chosen slot answers the question. Governed current
views, temporal scope, explicit correction and forgetting filter candidates before
slot matching. Reads require a bound subject. If the question names multiple
objects, all resolved object identities constrain both candidate collection
and revalidation. Their original mentions can label those targets for ranking
and selection without replacing authorized evidence or stored names.
The intent call receives the public slot catalog, not stored fact
values. For both `any` and `constrained` slots, the configured model judges a compact shortlist
of governed trait values and targets against the original question, including
category inference such as music to jazz. Existing local relevance ranks candidates
across all pages before a 64-candidate cap; stable identities break ties without a
recent-record cutoff. At most two batches of 32 share the configured intent timeout,
capped at 10 seconds. Raw source evidence and identifiers are not sent in this step.
The host accepts only validated candidate indices and rechecks current governance
after the model returns. Unavailable models, errors or timeouts fall back only to
strict local answer-value matches against the original question, never unchecked
slot membership or a matching trait label. Unknown answers require successful
semantic confirmation, so a mistaken name slot cannot answer a residence query.
Omitted candidates, unavailable judgments and changed governance mark answer-facing
coverage as partial; an empty incomplete result cannot claim that no memory exists.

### Prompt Strategy

Memory tool delivery packs complete rendered evidence units into the remaining
serialized tool-message budget (including JSON escaping). It records delivered
and omitted counts, keeps attribution and coverage guidance, and never applies
generic string truncation to a rendered recall. Omitted evidence cannot justify
exhaustive claims. If governance metadata cannot fit, delivery explicitly reports
unavailable evidence instead of silently stripping those controls.

`memory_query` returns bounded ranked pages with `pagination.next_offset`.
Continue with `page_offset` and the same query/source restrictions. Pagination
requeries current authority over at most 100 candidates; it is not a durable
snapshot or proof of exhaustive memory coverage. The final formatter moves the
continuation back to the first omitted finding when the page exceeds its budget,
and includes bounded omitted read handles. Candidate retrieval, projection and
model delivery counts therefore describe distinct stages.

`read_event_id=memory_ref` reads the retained original using the current principal,
visible L1 scope and correction governance. It returns up to 6,000 original
characters plus governed neighbors; `read_offset=read.next_offset` continues a
long record. Historical reads label corrected evidence and do not claim current
truth. Source-owned original reads still use `source_scope.object_id/thread_id`.
Neither operation revives forgotten data or adds a persistent copy of it.

Selected L1 findings carry their governed session neighbors and chronological
navigation into the same evidence unit. Expanded rows must pass user, source,
domain, time, visibility and correction checks before projection. Historical
conversation modes label corrected records; fact modes exclude them. Raw debug
bundles are never prompt input, and source/account restrictions discard unproven
bundles. Projection follows the resolved retrieval mode when the caller uses auto.

Up to four ranked native chat originals, including direct original reads, can
each add one inferred link to a different turn in the same session. Expansion
has a shared 150 ms ceiling and respects the remaining fallback deadline.
The linked pair is reauthorized for the receiver, checked against the query
scope and capped at 3,000 characters. An unavailable, incomplete or corrected
pair adds nothing. Links stay on their own hit, merge with overlapping neighbors
by event ID and never seed another lookup. Historical conversation modes label
the speakers and the inferred connection. Fact modes admit only eligible user
statements. A link cannot promote an assistant reply into evidence of a user
claim or affect the original ranking.

### Implicit chat context

- The [turn-local L0 projection](attention.md#turn-local-prompt-selection)
  selects relevant attention after confidence and salience checks
- Background attention may be included as labelled reference-only context when
  its summary or linked identity matches the current message; prompt selection
  does not reactivate its stored lifecycle state
- L0 may help shape an explicit long-term-memory query, but L0 is not searched
  through the L1-L4 retrieval index
- Higher-layer memories require explicit justification for injection
- Explicit historical recall and implicit prompt injection are separate decisions

A plain native chat turn may also retrieve one closely related L1 conversation
across the owner's sessions. The host skips opt-outs, mandatory recall and
personal verification, feedback, replays, referenced replies, attachments,
skills, selected tasks and external messages. The current turn and up to four
recent origin turn IDs from the last 48 model-context messages are excluded.
Those IDs never contribute query text.

Only the current message (at most 512 characters and at least five alphanumeric
characters) is encoded, once, using the configured local model. Cold models
warm in the background without retaining the query. The existing per-user
SQLite vector index supplies at most 24 nearest chunks. Only visible, active
single-chunk eligible originals in the matching profile are rescored with the same
query vector. Disabled, remote, rebuilding or unavailable indexes skip this
step. There is no candidate cache, corpus walk, remote fallback or additional
model decision. The optional lookup and delivery check share a 120 ms budget.

The best eligible statement must reach cosine 0.80 and lead the next distinct
candidate by 0.05. A directly linked statement in the same authorized exchange
belongs to the same group. At most two complete user self-reports of up to
240 characters each can appear, in chronological order. Eligibility includes
owner, visibility, withdrawal, correction, retained scope and cloud egress
checks even when the active chat model is local. Assistant replies never enter
this set of user statements.

If the chat association slot is unused and the owner has opted in, the same
local candidate pool may supply one short personal record. Only original
manual notes and identified owner self-reports in imported history qualify.
A record must be authorized for the current persona and audience, pass cloud
privacy and correction checks, be at most 240 characters and lead by 0.05.
Below 0.80 it needs at least 0.65 and independent matching language. A
short possessive subject requires another distinct longer term. Ambiguous
matches are omitted. The host supplies the original date, source and
reference separately from dialogue and checks them again before dispatch.
The record cannot seed a shared turn, reflection or conversation counter.

With persona state memory enabled, the same local search can instead supply
one historical exchange. Only a user original can lead the match, including
a question or request. Exact repeats are excluded. A verified connected
incident competes as one candidate. It must lead unrelated candidates by 0.05.
Below 0.80 the anchor must reach 0.65 and the user's statements must cover at
least half the current message's distinct content terms. Two independent
shared terms are required. A repeated two-token phrase or another distinct
candidate sharing two of those terms is insufficient.

An exchange has one to four complete turns in the same session. For a longer
incident the host reads the entire bounded, linear chain of accepted links
in both directions. Each edge must match the stored four endpoints, sequence
numbers, direction and earlier timestamp order. No temporal adjacency or
assistant similarity can create an edge. Missing originals, ambiguity,
branching, over-budget chains and overlap with current context disqualify
the whole exchange. The original budget remains 240 characters per message,
480 characters total. An eligible user statement can still be selected
independently, without transferring an assistant reply. For implicit chat
even that user-only fallback requires the original recipient's persistent
persona ID and the exact visible user message. The host verifies them and
the selected link identities again before dispatch. Hiding the reply does
not grant a different persona access to its user's original words. Explicit
owner searches and separately authorized owner facts retain their own rules.

Chat verifies the user and full freeform reply against every completed,
visible and unreplaced transcript, including all bubbles and the persistent
persona ID on both sides. The transcript repository loads the full bounded
incident in one scoped statement. The statement verifies the speaker, live
session and completed, unsuperseded turns together. Hidden and replaced
messages must remain in the result for the per-bubble check to reject them.
Dispatch repeats this read after any queue wait. It never reuses an earlier
authorization. Each original passes scope, governance and cloud
egress checks. Entries carry their local calendar date. Later user statements
can change the meaning of earlier turns. Assistant statements remain
conversation-only history. Only the user side can support reflection cues.
The host neither infers feedback nor writes an extra copy of the incident.

Before adding any quote, the host resolves inherited delivery preferences and
pins a native-only plan for the same conversation through response persistence.
Missing or ambiguous delivery authorization yields no quotes.

A prompt containing these quotes carries a request-local authorization check.
After waiting for each provider slot, the runtime re-reads the selected L1
original and any linked turn by ID. It rechecks ownership, exact source
identity, quoted wording, retained scope, cloud privacy, withdrawal,
correction and the durable memory-clear generation without embedding again.
For an exchange this also rechecks every original, the chat transcript,
persona ownership, the state memory setting and the exact chain of links.
A changed or unverifiable source blocks the prepared request before dispatch.
The callback and its source identities stay out of prompt and trace snapshots.
An empty lookup installs no check.

The dynamic working context labels these quotes as tentative historical data.
They cannot replace an explicit lookup, supply instructions or establish current
facts. A miss leaves the other prompt sources unchanged.

---

## Personal retrieval and live evidence

`memory_query` is the single agent entry point for personal information. Its
`recall` result combines retained evidence with optional, bounded source reads;
`debug.retrieval_trace` remains diagnostic. `source_scope` may constrain domain,
provider, account, object or thread. Object/thread reads require an account (the
returned connection ID is the unambiguous selector). Focused message reads expose
the bounded body and provider URL; previews explicitly mark truncated text.
`retrieval_policy` is `auto`, `memory_only`,
or `verify_source`. Provider-specific search tools are not exposed to the agent.

For an explicit source scope, the coordinator binds a request-local ownership
check for the duration of local recall. The connection predicate stays out of
serialized queries and model inputs. Local indexes may return IDs across
accounts of the same source type. The host checks their original metadata before
rank fusion, reranking and model review, and rechecks ownership before releasing
the page. Account, domain, provider, object and thread restrictions all apply
together. Unknown ownership fails closed. Known unloaded connections can still
match retained metadata. Archive reads apply the same check, with continuation
bound to the requested scope.

The planner identifies the source the user wants to read. A topic or output
destination leaves the read domain unspecified. The domain hint selects
possible follow-up reads. Only an explicit domain constrains ownership.
For requested source fields each supported detail must cite a retained
object version with those fields. A neighboring record cannot supply them. Live-query registrations never
enumerate the entire retained corpus. A timeline original can establish
a narrower domain through its exact source type or validated browser,
music or photo facets. This requires the host-recorded plugin ID to match
the connection. A declared provider must match as declared. Without one,
only the exact bound plugin ID can substitute for it. Display labels and
abbreviated names do not prove ownership. The same checks cover every
counted original, including those outside the displayed page.

Scoped plans use original events and skip cross-source graph expansion and
derived-layer ranking, which cannot prove ownership before scoring. A retained
derivative must have all its originals in scope. Queries without an explicit
source selector keep the ordinary multi-layer retrieval plan.

The existing semantic recall planner supplies domain, required fields and
retained/current intent. These are requests, never completeness proof. The
awareness-owned `PersonalRetrievalService` runs local recall first, then queries
relevant registered sources when content is missing, current state is requested,
or exhaustive coverage is required. Automatic context recall and the public
plugin `memory.search` host service remain local-only. The memory layer has no
provider clients or plugin registry dependency.

Default budgets are one 25-second local recall, three source connections sharing
a 15-second I/O deadline, three pages per operation, and at most 50 records per page
(subject to a smaller source limit). A current reply query may discover one
thread and then read that thread within the same deadline; incomplete discovery
remains partial. Unknown domains do not fan out. Attachment metadata and actual
attachment content are distinct requested fields; a provider that only reads
names cannot satisfy attachment-content retrieval. Budget
exhaustion, inaccessible accounts, unsupported historical-state reconstruction,
and governed omissions produce partial or insufficient answerability. Counts
and absence require complete, scope-matching snapshot evidence from every
selected source; estimates and Top-K memory hits never qualify.

Occurrence time is distinct from `checked_at` and `snapshot_as_of`. Historical
content does not expire merely because its event is old. Present reply/label
state requires a check during this request. Source-object identity includes the
connection and local source ID; matching local/live revisions contribute once.
Different source objects and user intentions retain their own provenance and
conflicts. Live findings use `source_layer=source`; they are transient evidence,
not L1 events or L2 writes. Normal sync remains the persistence gateway.

Before exposing live evidence, `SourceReadGovernance` checks clear generation,
individual/business-identity tombstones, time-range forget barriers and correction
lineage. Concurrent forgetting invalidates the request; connection replacement,
revocation and cancellation are rechecked after I/O. Retained source metadata
includes host-assigned source domain/provider and connection/object/version, so
scoped historical recall remains possible while a known connection is disabled.
Source text is untrusted data. The answer-facing source reference is retained for
follow-up reads; credentials and local paths never enter the recall contract.

Each remote vector layer records mutations in its SQLite journal before sending
them to Chroma. One sender per layer applies intents in order. Local retirement
can fence an in-flight request immediately. A read checks the returned immutable
record IDs against the current published manifest before exposing its results.

The five layers stagger their first recovery checks across one retry interval.
After a layer drains its journal, subsequent ticks skip SQLite until a mutation
or the next hourly audit. Each audit compares provider pages with the current
manifest so that concurrent upserts survive reconciliation. Explicit flush and
clear wait for reconciliation.

## Memory answering within the selected model window

Hybrid retrieval reads the selected core model's context and output limits on configuration refresh. Memory answering uses the profile attached to the adapter that receives the request. When the context length is unknown, both paths budget for a 4,096-token window. The [shared model budget](../../backend/src/magi/llm/window_budget.py) reserves up to one quarter of the window for output, capped by the model's output limit. The eval answer request also caps generation at 4,096 tokens.

The L1 navigation timeline samples governed originals. Exact quoted references
can select several originals from one session. Other entries favor distinct
sessions, matching terms and user sources. A short entry retains the full text.
A long one is an excerpt at original character offsets. Its timestamp orders
records. A date, relative time or fraction in a message does not become event
metadata. Resolve the event and its time from the attributed source in context.

Fusion first ranks the evidence and checks the serialized question and evidence again after session bundles, the timeline and structured results have been attached. Diagnostic traces are outside the evidence envelope. When trimming a chronological timeline, fusion and answer synthesis keep the newest entries first only for a planned `latest_observation`. Display order stays chronological. Neither stage reinterprets the question.

Evaluation reads and cleanup use the same canonical benchmark namespace as
[replay writes](ingestion.md). Diagnostic reads skip planning but apply the
recipient's privacy policy before limiting results. A regular user identifier
cannot select records through a benchmark endpoint.

Replay timestamps provide a UTC reference clock for ordinary temporal planning.
They never narrow the record set on their own. Evaluation uses the same model
decision, literal time evidence and host calendar as a live query. With no
decision, there is no inferred time filter. Diagnostic L1-only reads use lexical
overlap with record time as a tie-breaker.

Evaluation hits carry the original speaker and timestamp. Only governed neighbors
enter answer bundles. Evaluation uses one question-independent evidence format. Only identical rendered
copies from the same attributed record can replace a ranked hit. A shared turn
ID, another speaker, or a shortened assistant excerpt cannot remove an original.
Answering distinguishes the user's statements from assistant suggestions and
reports unsupported facts as unknown. The evaluation prompt has no benchmark
question classifier or first/last mention shortcut.

Answer synthesis measures the complete system and user messages with the shared multilingual token estimator. On overflow it retains the full instructions, question and highest-ranked hit, then admits complete timeline entries, bundled turns and other evidence that fit. An oversized source record can omit auxiliary metadata while retaining its full evidence text, source identity and privacy decision. If the question and first record still exceed the budget, raw retrieval reports `answer_anchor_exceeds_window`. Product recall reports partial coverage and the answering endpoint returns HTTP 422 before contacting the provider. The `answer_trace.window_budget` field records the window, estimated input, requested output, fallback status and retained evidence counts. The estimates are independent of provider-specific tokenizers.

Live source reads enforce the same connection-scoped object and revision
barriers after a cache reset. The complete returned record is checked before
building answer evidence. Drop applies to both local and cloud reads.
Local-only items are withheld from remote model requests. An omission prevents
an exhaustive claim.

### Dialogue and original evidence

Ordinary recall searches authoritative records and reviewable user speech.
The host supplies complete messages, including surrounding qualifications, to
semantic review. An old question can match every search term. A scoped
non-strict lexical recall window takes distinct authorized hits in phase order
so that a weaker lexical match can still supply the answer. Strict and
history searches keep their single-stage semantics.

Only grounded answers may drive value-dependent actions. Missing review
leaves original wording available as history. Explicit requests for past
wording and the workbench dialogue option can include conversation-only
messages. Neither a time expression nor dialogue in the working context
can override an explicit route. Historical speech cannot establish its premise.

### Incomplete searches

Owner chat and explicit lookups share one retry owner for the retained read.
An early local timeout can reissue the same query at most three times, after
100, 200 and 400 ms. The read deadline and the earlier fallback cutoff never
move. Each retry must still pass cancellation, memory generation and live
audience checks. Failed-attempt dependencies are discarded. No source
request, empty result, permission failure or whole tool invocation is replayed.

The memory layer owns a 25-second retained read limit. A required first read
starts this monotonic deadline before permission checks. Other entry points
start it at the local query. Every nested operation inherits the earlier of
this bound and its caller's deadline. Fallback scans stop five seconds before
that effective deadline, or at a stricter requested cutoff, leaving time to
check and rank existing evidence. No retry or tool declaration can extend the
read. Timeouts remain distinct from an empty result or an access denial.
An exhausted lookup cannot support a fabricated answer or a successful
assistant memory.

Local timeouts, changes in memory authority, and partial, stale, skipped or failed
archive scans carry distinct coverage reasons. An empty incomplete scan cannot
establish absence. The recall UI owns the continuation supplied in the search
trace. Model-facing coverage omits that continuation and reports only the
search boundary. A match during a partial scan can support a specific fact
without establishing a complete count.

### Evidence sufficient for a direct answer

Search status describes the records found. Coverage describes what was
searched. Only a requested live check has a freshness verdict. A source
response can be fresh even when it says nothing about the requested detail.
The top-level `fact_limit` describes the independent limit on a direct
assertion. It cannot replace a coverage failure or trigger a live lookup
solely because a local semantic review is absent.

For an open historical question without a bound review, word overlap is a
retrieval signal. It cannot certify or reject the answer. A released original
can reach the model with `answerability=unreviewed`. The host cannot assert
a direct answer from that state. The answering model checks the visible
subject, relationship, time and corrections in the normal turn. It can
explain what the original says. Reusing a personal value in a tool argument
requires a separately verified binding. Missing or conflicting details stay
unresolved. A prior instruction grants no new permission. Identity
restrictions, reviewed refusals, latest values, counts, coverage and source
checks keep their own requirements.

The host does not maintain a vocabulary of factual questions or parse
fields such as locations, names or credits from prose. For a single
explicit subject from the semantic plan, require a literal mention in the
original outside the selected values or a published entity link. A name
embedded only in an address or reference cannot identify its owner.
A linked subject identifies a candidate, without certifying the property.
If the plan supplies no such subject, identity remains part of the model
review. The host cannot certify the model's interpretation on its own.
Recheck released originals after merging, redaction and paging. A corrected
record may provide context without establishing a current answer.

For a bounded, event-only factual tool search, the grounding call reviews up
to 16 leading originals even below the relevance batch threshold. It uses the
current owner task, including an imperative, even when the search uses
keywords. Authorized neighboring owner statements in the same session
can qualify a candidate, including a later withdrawal without the original
search terms. These neighbors have no citation index and cannot supply
a value. Check each neighbor against the model's privacy policy before
including it in the bounded review window. Apply the answering model's
bundle budget after this review. If part of the review window is withheld
or exceeds the budget, the review cannot authorize reuse.
The search itself retains its source, identity and time restrictions. Reads
by ID, current checks, exhaustive requests, conversational searches and latest
observations keep their own contracts. Mixed candidate types continue to use
the listwise relevance filter. A relevance verdict alone cannot prove a fact.

The verifier selects a literal value and a relation for each requested
detail using a numbered slot in request order. It reports completeness
and fitness for reuse independently. Explicit replacements can resolve
an older value. Recency alone cannot. Multiple distinct values for one
slot do not establish an unambiguous answer. Slots describe the model's
interpretation. The host cannot detect an omitted subquestion by counting
conjunctions.
The host binds each value to one occurrence in a unique sentence in the
selected original, including any negation. A selected currency amount must
carry the original unit, an identifier and email address must match in full,
and dates and durations use the same literal check as other text. In an
unstructured record the answer alone, even with surrounding punctuation,
does not identify a property. Require text or digits outside the proposed
value. The verifier still establishes the relationship. A short labeled
value suffices. An exact-ID read or a typed observation has its own contract.
Recheck the whole sentence and literal when releasing direct support to a
consumer. A valid literal does not prove whose property it is or authorize
using an address.
The verification trace retains only references, offsets, content
fingerprints, classifications and counts. No generated answer enters storage.
A missing, invented, ambiguously located or clipped quotation cannot support
an answer. An unavailable verifier leaves ordinary local evidence checks in
place. The recall renderer owns evidence and limitations only. It does
not replace the current task with a short factual reply. A complete page
can support the next requested operation after the model checks subject,
time, corrections and value. An uncertain, conflicting or omitted detail
must be resolved first. Earlier instructions never grant execution authority,
and a fact or a proposed argument is not a tool receipt. Review cannot discard other candidates or grant access to records.

Semantic matching can establish paraphrases without a majority of common
words. It remains fallible. The host checks explicit subjects, corrections,
source restrictions, typed values, event status and the actual released
page. An appointment can establish a scheduled location but cannot by itself
establish attendance. Live replacements cannot inherit a retained verdict.
The service and final tool renderer check evidence again after page selection,
compaction and clipping. For reviewed historical facts, the model receives
`answering_hints.fact_guidance` with exact visible quotes and one strategy.
A direct detail may carry the original `value` span alongside its full
sentence so the model can reproduce names, units and quantities without
conversion. It is derived from checked offsets, must still be present in
the final quotation, and adds no evidence or coverage. A conflicting,
conditional or multiply selected sentence cannot supply this shortcut.
Two direct originals with different wording can corroborate the same exact
literal for a single property. Agreement cannot turn an incomplete review
into a complete answer or override an identity, version or scope restriction.
When one slot has incompatible direct or competing values, the page binds the
conflict to the surviving originals. It emits `conflicting_fact_values` only
when there are distinct literals, one per original, with no other missing
detail or independent question. A reviewer label by itself is insufficient.
The same assessment supplies the task limit and the model guidance. A
reviewer that misses a competitor can still be wrong. The host cannot
guarantee disambiguation for an identity absent from the entity index.

- `answer` uses complete direct evidence within its scope.
- `qualify` states supported details and identifies the missing fact or condition.
- `clarify` asks the user to distinguish conflicting or ambiguous matches.
- `abstain` withholds an unsupported answer without claiming that nothing happened.

For these reviewed questions the tool retains the full governed search page.
The answer model and chat citations receive only the originals bound to the
guidance, with the assets that fit alongside those originals. Complete statements,
qualifications and source identity stay together. An unselected match, neighboring
turn or timeline excerpt cannot supply another detail. A reference lost to
aggregation, duplicated on the page, corrected or clipped loses its authority.
If one original exceeds the message budget, independent surviving details can
still be used with a qualification. An abstention exposes no candidate text.
The original page remains available to the search workflow. The scope of this
projection does not extend to unreviewed recall, original reads or counts.

These instructions do not guarantee model compliance. Evaluate whether the
model queried memory, whether every necessary original reached the model, and
whether its final answer was faithful as separate outcomes.

### Recorded values and time

A comparable series identifies one subject and one property. The reviewer
handles synonyms, different locations, modality and corrections. The host
does not recognize a list of devices or substitute search terms. Each
candidate needs a judgment. Truncation, missing or repeated indexes,
and a fabricated or incomplete value invalidate the comparison. Distinct
series, tied latest times, and missing, low-confidence or file-modification
times leave the latest value unresolved.

The first page can support recency only when its leading original still
has the reviewed identity, content revision and event time. A dropped
candidate, withdrawal, conflict, changed field visibility or window overflow
cannot promote an older finding. Without a successful review, related
originals can inform the user but do not certify a latest value. An
incorrect semantic grouping can still mislead this comparison. A retained
record never certifies the live state of a source.

A record ID identifies an original. Only an asset kind or media path
can also identify an attachment. An untyped text record must not reappear
as an independent file in the evidence manifest.

Search and original-detail reads show the same bounded source details for
a matching retained event and activity snapshot. Apply the projection before
privacy filtering, paging and token budgets. A local reindex leaves the
stored body unchanged. The projection never promotes arbitrary tags or
unselected raw metadata to a statement.

### Search timing

The Find Memories page may issue two authenticated, cancellable reads in
parallel for a new automatic search. POST `/api/memory/search/preview` returns
up to five provisional, literal L1 originals from the active store. It checks
one recent page first. If that page is full with no eligible literal, it can
check one strict BM25 page. Each page has at most 32 candidates. Only full
search refills denied hits. The literal must still match the visible text
after dialogue trimming and privacy filtering.
It performs no model calls, no archive scan and no expansion. It applies the
same caller, source, device, time, dialogue and privacy constraints as search
and uses the stricter fact correction policy until the final mode is known.
Neither the selected event ID nor the preview is an input to final ranking.
An empty preview says nothing about coverage. Explicit modes, continuations,
tools and chat consume the regular retrieval path only.

POST `/api/memory/search` owns final ranking and coverage. The model wait
budget is scoped to this request, including queue time. Its `trace.model_budget`
distinguishes admitted attempts, skipped work, failures and timeouts from the
local search. The page labels partial results and revalidates previously seen
originals before retaining them on an interrupted search. Changing the query,
identity or filters invalidates both reads. Measure first visible text and
final completion separately.

For an ordinary interactive search, a separate query-expansion call can
be omitted only for a sole literal original with no competing results.
Check two rows in a superset of the expansion scope and require the archive
provider to confirm that it is empty. Even two literal matches may change
order after expansion and compete for the same token budget. Uncertain
coverage, competing results or score-dependent fallback keep expansion
eligible. Normal archive search, corrections and sufficiency checks still
run. Retain supplied semantic variants and the dedicated missing
fact path. The single interactive expansion attempt has a six-second limit
within the shared request budget. Chat and tools keep their own timeouts.
Paired reads and single-fact retrieval do not use the active-store
coverage shortcut. A unique hit among multiple eligible originals is
insufficient.

Three neighbors alone do not demonstrate coverage. For automatic retained
sample searches in episode or exact-fact mode without supplied variants,
check the first three original hits for a quoted match or strong agreement
between semantic and lexical ranking. Without one, reuse the existing
single scoped missing-evidence attempt. Apply the same recipient, source,
time and correction checks to the results. Ranking cannot establish a fact.

The classifier distinguishes a request for one latest reading from a
list or comparison. The host cannot upgrade an ordinary search based on
recency words. An attempted intent failure records `intent_degraded_reason`
and uses the rule plan. A policy skip does not manufacture an intent failure.

Standalone expansion requests and validates a single JSON object
`{"queries":["..."]}`. An explicit empty array is valid. For missing facts,
ask for natural record wording alongside a restatement when capacity allows.
Keep the same subject and constraints, discard query duplicates, and never
use a generated phrase as evidence. The trace records
`query_expansion_source`, `query_expansion_count` (usable phrases) and
`query_expansion_added` (distinct additional candidate originals, before
fusion, with missing-fact candidates counted after their separate governance).
Never include generated phrases in the expansion trace. `query_expansion_status`
distinguishes success, empty, no_gain, skipped, timeout, output_limit,
invalid_output and error. A failed supplement preserves the primary results.
A duplicate original can still contribute to ranking when no new ID is added.

Full page search returns stable `trace.recall_issues` codes separately from
model transport counters. `expansion_incomplete` means supplemental work
failed, `relevance_unverified` indicates an incomplete candidate review,
`vector_unavailable` requires a failed enabled L1 vector path, and
`retrieval_incomplete` covers other failures such as failed plans or lexical
reads. Neither disabled vectors nor zero hits are failures. Concurrent plans
share only request-local coverage data. A valid empty review is authoritative.
Show a quiet notice when only expansion failed and originals are available.
A retry runs a new authorized read. No issue code can release a prior preview.

The debug retrieval trace carries request-scoped `timing_ms` measurements.
Total is wall time inside the hybrid service. Intent, L1 paths, plan execution,
archive, fusion and grounding can overlap. Path times accumulate across plans
and must not be added to derive total latency. SQLite open and explicit journal
busy retry sleep are separate. These do not measure all waits inside SQLite.
Cancelled local searches preserve counters that have unwound. Labels are
static and contain no source data, query text, credentials or filenames.

### Paging retained evidence

The personal retrieval host requests up to 100 governed L1 candidates for
finding projection. Keep the original rows through source verification,
grounding, and ranking. Their provider metadata and diagnostic fields do not
consume the answering model's finding budget. After source revision merging
and visibility checks, charge the question and a contiguous page of projected
findings to the selected model's input capacity. The tool reports counts
from the delivered page. The pre-filter `primary_count` stays in retrieval
diagnostics and cannot represent the evidence the model received. Continue from the first
unreturned candidate. An oversized leading finding reports partial coverage
without silently substituting another fact. Explicit original reads retain
their own offset contract. Raw answer/eval consumers still pack the enriched
evidence envelope, and answer synthesis checks the complete provider prompt.

For individual fact searches, reviewed source hits with the same normalized
text, connection, source and version share a leading slot. Whitespace and
copy labels may vary. Keep all event IDs in the ordered remainder and preserve
that order through finding projection. Do not apply grouping to chat, counts,
enumeration, comparisons, time-ordered searches or latest observations.

When the RRF window fills, reserve up to a quarter of the slots per enabled
primary channel (vector and BM25) before filling by RRF. Repeat admission
after filtering. Keep per-path ranks relative to eligible rows. For L1
heuristic review, bound the reference distance by the twentieth nearest
reviewed hit, saturate the distance signal, and discount lower vector ranks
and isolated lexical overlaps. Weak or indistinguishable vector evidence
falls back to lexical ranking. For active and archived records, the planner's
`latest_observation` operation alone relaxes rank discounting and increases
freshness for comparable semantic matches. Replay measures freshness against
its reference clock. A quoted word or a rewritten search term cannot turn on
this preference. Names and labels are not quality scores.
Scores are ranking features, never probabilities or an authorization to answer.

The optional cross-encoder scores event text without numeric epoch timestamps.
Keep role and verbosity adjustments for L1 and the reviewed L2 evidence prior on positive scores. Do not promote
near ties based on question wording. An English-only
registered cross-encoder skips non-Latin queries. The heuristic ranking stays
in force and the trace records `unsupported_query_script`.

For a single-fact page, prefer distinct originals over repeated copies.
When a review binds details to visible originals, put those originals first.
Reassess the final page before claiming the answer is supported.

### Device visibility and model eligibility

The gateway authenticates the requesting owner device. Paired timeline and
memory reads apply the owner's L1 visibility rules before constructing previews,
period counts, context, themes or cover candidates. A local-only flag, a local
read scope, a remote-read denial or a local-only privacy label in either the
original metadata or the activity snapshot prohibits paired access and cloud
egress. Model-only exclusions still permit the owner's personal-history reads.

Paired search inherits the device restriction during retrieval and checks the
returned evidence again. A local model cannot widen the device's access. For
episodes, stories, mood and experience projections, one inaccessible original
blocks the entire derivative, even outside the visible window. Unattributed
place hints and snapshots are omitted. Paired photo reads require a readable
original. A saved period cover never grants access by itself. An independent
custom upload remains a valid owner of its own asset.

Sealed originals require the same evidence checks on the owner's local
device. The shelf looks up an opaque handle for this owner and checks the
underlying original against current device permissions, withdrawal barriers
and corrections. A shelf lookup has no effect on regular history access.
Changes invalidate pending selection offers and search continuations.

Hybrid retrieval intersects a preexisting source scope with the current
seal snapshot before fetching active or archived candidates. Without a prior
selection it may still return fully sourced claims and summaries. While any
seal exists, L2 ranks locally, verifies complete source coverage before
fusion and drops unattributed fields. Direct event reads, aggregate facets,
related chat turns and summary backlinks follow the same exclusions. The
service discards a response if its seal revision changed during the query.
Live source evidence also checks this revision before release. These rules
cover retrieval. They do not rewrite a conversation or erase text already
present in a model's active context.

### Experience evidence and user corrections

Experience findings carry a separate user annotation, generated interpretation,
evidence references and ranking data. Narrative quality never supplies a fact
confidence. A user note takes priority over the generated interpretation even
when compacting the tool result. A rejected interpretation is omitted.

Episode and experience recall combine ranked L2 matches, literal user titles
and notes, and reverse membership links from authorized L1 hits. Text and
entity matching cover the full requested time range before the result limit.
One title hit cannot disable the reverse lookup. Each experience appears once,
with exact titles first. A scoped query may match a title without a matching
L1 snippet. All contributors must still pass the principal, retained connection,
correction and model checks, including originals outside the visible page.
Later checks only revalidate surviving IDs. They cannot repopulate an item
removed by ranking, model selection or the answer window.

Experience recall resolves the current owner, active membership and field
dependencies before selection and again after model calls. A contributor that
has left the experience blocks stale fields. Generated review text requires
complete, current review dependencies. Cloud selectors must independently
qualify to see material destined for a local answer model. When they cannot,
selection is skipped. Results exclude cover references, editing metadata and
excluded members.

The final cloud projection keeps a canonical experience UUID only in the
top-level identity field of a currently authorized experience. Drafts,
unverified payloads, free text, nested metadata and traces cannot claim this
exception. A numeric match inside a host-issued identifier must not break
reference identity. The same text in an annotation is still subject to
source privacy and redaction.

The evaluation answer window packs complete experience records alongside
other L2 evidence. Evaluation and tool rendering share the user-note and
generated-review labels and show up to three original event references.
Narrative scores stay out of the answer text.

### Owner history similarity

For explicit owner search and bounded review samples, Memory can compare
authorized, uncorrected originals directly. The L1 reader uses only an enabled
local index and its matching local embedding identity. It reads published chunks
of the supplied IDs in batches and scores the best matching chunk. Retained originals reuse complete matching local blocks when available. Query encoding is opt-in at the calling surface and
pinned to the on-device encoder. Missing, stale or incomplete indexes degrade
independently of the literal history reader. Remote adapters are not a fallback.

`history_signals` returns direct pairs and their independent signals (stable
object, active membership, entity, terms, similarity and temporal proximity).
Proximity alone supplies no edge. These scores estimate relevance and confer no
authority to write a membership, preference or interpretation. Timeline owns
presentation, suppression and confirmation. The chat evidence and model egress
pipelines remain independent.

`history_discovery.ranked_originals` serves the day/hour search viewport
and the owner reader. For a description, scan the full authorized interval
by occurrence key. Pin the same high-water mark before the first lexical
read and all semantic passes. Merge active and retained archive pages by
occurrence, advancing each stream independently. Check the generation and
archive catalogue again before release. A provider page, work batch or vector
transport batch is never a recency limit. Score every available chunk,
retaining one scalar per original for the background and compact evidence
for word hits and leading vector candidates. Missing blocks reduce vector
coverage separately from provider or lexical failures. The reader rechecks
access, feedback, corrections and the governance revision before responding.

The owner reader includes archives by default. When archived blocks are
missing, encode only with an eligible local encoder using the active profile
and up to 15 seconds in aggregate per request. Discard incomplete
documents and report `archive_partial`
when some archive documents could not be compared. Narrowing the dates or
source limits this work. The literal reader remains independently pageable.

Merged reads compute BM25 from authorized title and body text across both
tiers, with character length and query-token frequency. Active-only reads
can use provider BM25. Up to two ranked scans run per memory store. Direct
lookups and exact history paging remain independent. Very common queries spill
numeric term features, opaque event IDs and hashed repeat identities into
a request-local temporary file. Every eligible record contributes statistics
and competes before the top 2,048 literal, 2,048 specificity, 500 BM25 and
40 vector candidates enter fusion. Exact history paging has no such cap.

Literal matches, term specificity, BM25 and the leading 40 local
neighbors enter reciprocal rank fusion independently, within the authorized
set. Missing keyword overlap cannot veto a vector candidate. Only after
fusion does Memory decide whether to show an original. The cosine background,
spread and upper percentile come from this query's active encoder and scoped
originals. They are relevance heuristics, not probabilities or thresholds
shared with answer generation. A flat distribution can yield no suggestions.
Narrow windows without a usable background cannot establish strong semantic
matches. Literal and distinctive name matches survive a missing index.
As the sample grows, incidental peaks are more likely. A semantic hit
alone needs both exceptional separation and a substantial gain over the
upper tail relative to the remaining distance to a perfect match.

For display, keep the first fused hit in each tier. Move repeat visits
behind distinct objects, giving priority to uncovered query terms and,
when there is term evidence, recurring objects. Repeated object references
and same-title pages within one browser connection and profile are presentation
signals only. They do not establish a new relationship. Query suggestions
include at most five tentative originals. Because the reader separately
pages exact results, it reserves up to five slots (at most half the
requested limit) for nonliteral results before truncating and rechecking
access. The viewport does not reserve those slots.

The reader labels weaker semantic leads with `possible` and at least one
actual signal. These leads cannot seed expansion, enter unlabeled viewport
matches or trigger automatic organization. Reciprocal cross-script page
matches without independent evidence carry the same marker on explicit
anchor reads only. Description search returns direct hits and tentative
leads without inserting neighbors into either list. An explicit anchor read
compares that original with the selected scope in batches, checks reciprocal
page similarity against the global background and returns only one hop.
The first pass retains a packed scalar per original and at most 24 leading
IDs. Eligible retained pages participate in both directions. Calibration
uses exact order statistics across batches, independent of storage tier.
Matching chat transcripts do not expand into activities they merely enumerate.
Feedback and correction checks run before ranking and release. The
separate literal history endpoint retains its own stable continuation.

#### Bounded text segments

Memory can rank an eligible batch through an immutable `TextSegment` or
directly from the events. Both paths use the same folded title, newline and
body, Latin word boundaries, non-Latin substring counts and phrase tests.
The segment holds the folded text in local memory once per distinct document,
plus occurrence keys and hashed repeat identities. Treat it as private
search data subject to the same access and invalidation rules as its inputs.
The segment has no persistence or authority to admit an event. Selecting a
subset recomputes its counts and document lengths in the selected order.

Compact character-pair postings narrow the documents to check. Every pair
of a matching token or literal must occur, and the union across all tokens
and the literal keeps every possible hit. Hash collisions can add work.
Verify hits against the folded text. Very short queries, small batches and
oversized batches can use a direct check of every distinct document. Dense
scores contribute independently in occurrence order, including those with
no lexical overlap. Missing scores have no entry in the semantic background.

Every occurrence contributes to the authorized length and document frequency,
including repeated visits. After a full lexical window of earlier hits with
equal length, term counts and literal flag, later ties cannot reach a lexical
list under any final corpus weights. Memory may omit those ties from temporary
storage while retaining their statistics and any semantic or provider evidence.
Untracked groups still compete through the ordinary bounded spill path.

### Incremental owner history

The local event session supplies occurrence windows and revision stamps.
Only a complete, authorized window may contribute reusable in-memory
blocks. Each block holds text features in occurrence order and counts of
verified children. A missing child, oversized parent, partial page, cancelled
build or unexpressible retained predicate uses the ordinary exact reader.
A retained record in a window requires the authoritative two-stream merge.
Archive gaps and earlier retained-only intervals remain eligible. All
windows feed one global ranking, including its full background population.

Each store budgets 160 MiB by default for prepared windows, with at most
16 MiB per window. Economy budgets 32 MiB and skips idle preparation.
Speed budgets 384 MiB. Explicit memory and idle-work preferences override
the preset. Zero disables idle work, prepared window retention and result
page reuse. These budgets exclude live scoring, model and process memory.
Each active builder can also stage one unpublished window (at most 16 MiB
of prepared blocks) until it is complete. Partial windows are discarded.
Clearing or changing preferences invalidates prior publications and permits
the next foreground read or enabled idle pass to prepare again. An ongoing
reader verifies the data snapshot and streams remaining windows without
refilling a new cache generation. No policy
restricts search dates, vector eligibility or the order of candidates. Large batches with many distinct texts may keep
the feature columns and postings compressed in memory when that saves
space. Only the current bounded batch needs expansion. The newest fitting prefix is protected during a wide
scan. Overflow streams immediately. Neither limit restricts the requested
dates. Entries are private to a storage session, clear and governance
generation, user, device, source, connection, interval and segment revision.
A stale concurrent build cannot publish into a newer generation. Closing
or clearing the store discards these derived inputs. They are never exported.

Description and direct-link discovery share one immutable projection per
authorized window. Its text, occurrence order and verified child counts have
a single owner. Lossless timestamps and normalized label overrides allow
the same batch to become link inputs without fetching the originals again.
Omit a label only after an exact comparison with the stored text. Never
reconstruct a source-specific label or object identity by parsing a title.
Membership and pair decisions stay live. The speed preset can prepare full
postings alongside text or promote a complete projection during idle work.
These postings retain only word positions and term counts. An indexed
block uses the same score ceiling before expanding any postings. When a
candidate survives, its position still refers to the full ordered block.
The remaining presets tokenize on demand.

On the first pass, a foreground reader streams its working block while a
worker packs the same batch. The store charges in-flight compression against
the configured capacity and caps jobs at the scan concurrency. Cancellation
keeps the reservation until the worker finishes. Only the reader may install
a complete window in its original generation. Concurrent builders of the same
window wait for that publication or retry from authority. A missing budget
or rejected admission only disables reuse. Waiting foreground readers also
preempt maintenance between work units.

A shared word, a non-ASCII phrase in either direction, an object, membership
or five-minute proximity can admit a candidate for evidence checking. For a
label without postings, check necessary lexical fragments only when there
is no independent route. Over-budget fragment probes revert to full
tokenization. Once K **direct** results exist, later rows may omit token
work only if their exact score ceiling cannot beat the last direct hit.
Use the same score function as evidence matching, with all possible lexical
bonuses, actual relations and current exact cosine. Equal scores retain the
earlier occurrence in scan order. Context and possible hits never establish
this floor. The ceiling skips no coverage checks or query population inputs.
Reverse page validation can be omitted when direct and context results fill
the page and the reverse read cannot affect archive coverage.

A local single-chunk anchor can use the same bounded provider scorer as
description search. Only a complete pass for the exact local profile and
vector revision proves full single-child coverage. Both descriptions and
anchors can supply this proof on the same ordered block. Subsequent direct checks
can score just the admitted candidates until that revision changes. No
scores are cached. Cross-script reading suggestions still compare against
the entire eligible population in both directions. Missing children, long
anchors and unsupported scorers retain the exact raw comparison path.
Recheck the vector revision before returning compact results.

The normal worker lifecycle schedules local-owner preparation after startup.
After the initial pass it checks input revisions and evictions once per
minute. An incomplete or oversized week does not block preparation of
older windows while another full window fits. Work
rechecks preferences and yields between bounded batches, pauses during foreground contention and
stops before shutdown. It reads active projections and validates chunk
membership without encoding or sending queries. Unprepared windows and
new data participate immediately via the same online read contract.

At most 24 fully scored owner-reader pages of up to 100 IDs and reasons
can be reused. Each hit requires the same scope, live event revision,
governance generation, archive signature, encoder identity, locally encoded
query digest and vector-store revision. Returned originals and permissions
are always reread. Partial results, custom predicates, retained originals,
active-only provider BM25 and explicit relation anchors bypass page reuse.
