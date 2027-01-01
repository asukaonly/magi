# Memory correctness and diagnostics

[Memory System Design](../memory-system-design.md)

## Memory Correctness and Consumption Contracts

Polarity is logical negation of the predicate, not sentiment: `DISLIKES` with
positive polarity means an explicit dislike; negative `LIKES` never becomes
`DISLIKES`, and negative `DISLIKES` never becomes `LIKES`. The host supports a
bounded preference exclusion: an active direct self-report negating `LIKES` or
`DISLIKES`, with a host-resolved entity or canonical text target, asserted mode,
trusted occurrence time, and a current global exclusion route, can end the same earlier current
preference. It sets the old Assertion and graph validity boundary and retains
history, Claim evidence, and per-target receipts; it creates no opposite fact.
An empty time expression or a validated `at_observation` judgment may use the
trusted source event time. A recent cue alone cannot turn an unresolved time
expression into a current withdrawal. One-off, conditional, third-party,
unresolved-time, and other negative
predicates remain deferred with `negative_claim_requires_scoped_exclusion`.

A positive and negative preference from the same source occurrence cannot silently
produce a current positive portrait. Unless their fact-validity intervals prove
that they describe separate periods, the positive route remains deferred with its
Claim and evidence intact. A positive preference with explicit but unresolved
time likewise remains deferred rather than becoming an unbounded current fact.

Materialization preserves Claim fact-validity bounds. Promotion and source-deletion
recomputation group by routed slot, value, and validity interval, so historical and
current support do not inflate one another. Bounded Assertions retain their
intervals as historical versions and may answer only within those intervals.
Repeatedly expressing the same value after a withdrawal creates a new period;
accumulated evidence age does not fill the withdrawn interval.
Claim-backed observation versions are reduced from trusted source occurrence
times, rather than arrival order. A single timeline reducer is reused by positive
projection, preference withdrawal, source forgetting, and route replay. Adjacent
observations of the same value share a period; contradictory values and
withdrawals divide periods. Each period owns its supporting evidence and valid
projection receipts. A later-arriving old observation cannot replace a newer
current fact or borrow the opposing value's evidence. Explicit calendar intervals
and user correction authority retain their separate ownership.

The content-free `l2_preference_exclusion_effects` table records only the prior
state and the version of the effect it owns. Projection and route replay
recompute effects using current entity resolution and route authority. Deleting
negative evidence can restore an earlier fact only while independent positive
support remains and current correction policy permits it. Later confirmations,
manual corrections, newer current facts, expired validity, and forget barriers
must not be reversed. Restoration is capped by every surviving successor version,
including historical successors. During route upgrades, unevaluated routes remain
unknown instead of releasing an existing withdrawal. Versioned receipts and
transactional evidence refresh preserve ownership of those effects.
Reconciliation cannot revive a closed Assertion, and
portrait fallback cannot reintroduce its old positive Claim or render a negative
Claim as a positive self-report. Initial projection and route replay persist the
same projection-target contract.

Assertion `natural_summary` is a host-rendered view of predicate, target, and
time qualifiers. There is no optional model wording to validate; substring overlap is not
semantic validation. Materialization renders at the write boundary, so portraits, prompts, full-text and vector indexes
cannot receive a generated summary that reverses or extends the Claim.

Temporal summaries persist the union of all generation dependencies in
`source_event_ids` and the evidence-link table: selected samples, events supplied
to a successful plugin feature builder, and the complete event lineage of prior
and child summaries. `insight_metadata.cited_event_ids` retains the smaller
citation sample; `dependency_summary_ids` records transitive summary inputs.
These host-owned fields cannot be overwritten by model output. Forgetting or
blocking any dependency invalidates the complete derived summary.

A rejected L3 summary remains review history but is excluded from retrieval,
prompt material, and future summary context. Summaries derived from a rejected
summary are excluded as well. Replaying the same category, insight, and complete
source set returns the prior rejected record rather than creating a new pending
item. New evidence can produce a new review candidate. Rejection does not delete
or suppress the underlying L1 facts.

Preference scope is checked against the supporting statement at normalization
and grounded-Claim admission. An evaluation of one meal or visit stays event-only;
a direct general preference can be durable without an "always" keyword; an
explicit recent preference retains a bounded lifetime. A transient desire is not
promoted into a durable preference even if extraction labels it `LIKES`.

A mixed user message may admit its asserted clauses even when it ends in a
question. Claim grounding requires the quoted evidence to occur inside an
asserted clause, with question marks, hypothetical context, and quoted speech
preserved as boundaries. The graph preference guard inspects that grounded quote
instead of rejecting the entire source message because another clause asks a
question. The full original message remains unchanged in L1.

Frequency admission evaluates every eligible event once, inside the counter's
serialized transaction. Only admitted events enter the LLM window; a promoted
key never admits unrelated keys or forced structured-only events in its batch.
The durable batch descriptor and leases still cover the original batch. Direct
structured graph and facet writes retain each event's own evidence IDs.

L4 records each execution event once, independently of its owning turn. Its
complete source-event link is the durable replay guard even after trace pruning.
Statistics, breaker transitions, evidence links, and the execution trace commit
atomically; a trace write failure rolls the learning update back. Separate tool
executions in one turn remain distinct observations. Duration averages cover all
recorded attempts; P95 uses the nearest rank of the most recent retained trace
window (up to 50 executions per skill). The percentile is recomputed in the
same transaction after trace pruning, so an old outlier cannot remain the P95
forever. Both statistics use milliseconds and include successful and failed
executions.

L4 inactivity retirement keeps the skill identity available for a later,
independent execution: recording can find the inactive row and revive it without
violating name/category uniqueness. Replaying an already linked old event leaves
it inactive. This lookup still enforces source tombstones and projection blocks;
user-forgotten evidence cannot revive a retired skill.

An operation's name and category are its searchable identity. Only a current
eligible snapshot can publish vector chunks. The discovery advisory is limited
to measured reliability. Neither trace excerpts nor a model interpretation
of repeated attempts can install future instructions. See
[procedural memory](procedures.md) for explicit user defaults and withdrawal.

Pending review loading is independent per section. A failed request displays a
section-specific retry and cannot masquerade as an empty inbox or discard other
loaded sections. Failed single-item and edit actions preserve the item, current
selection, and unsaved edit, with a visible error. Batch actions retain failed
selections and report partial success.

### Pending review pagination

The pending inbox uses server-side review-state and conflict-kind filters before pagination. Every lane returns a complete visible total; page length is never presented as a total. The client loads 25 records per page, retains loaded pages on failure, and reloads the loaded window after successful review so remaining records fill the gap. Batch selection covers loaded plans only. Summary deduplication, expiration and readability checks run on the complete active projection before slicing. This favors correct visibility and totals; a persisted feed index can replace this read model if measured collection size/latency requires it, without changing the API contract.

### Entity identity and ambiguous names

An explicit resolved entity ID is not replaced merely because a catalog row shares its name. Source-owned `structured_entity_hints` may supply `source_entity_key`; the host namespaces it by source and entity type and preserves it across renamed labels and repeated events. Raw event item IDs are not treated as entity IDs. People, places, works, hardware and projects without an identity key receive replay-stable mention-scoped IDs. Concept types (topics, concepts, software/technology, food, language and skills) retain normalized concept lookup. Cross-event memoization and automatic alias matching are limited to those concept types. Versioned resolved context references remain the path for intentional reuse of concrete identities.

Name and alias indexes omit ambiguous labels instead of selecting the first row. Maintenance never chooses among ambiguous ghost targets by popularity, and does not merge mention/source-scoped identities by name. This intentionally prefers separate or unresolved concrete entities over false identity merges; new source integrations should provide stable object keys. No existing catalog data is rewritten by this change.

An affirmative chat introduction can establish a person’s name and nickname in
one source event. The model cites current sentence references for both labels.
The host checks distinct literal occurrences in the same original user-authored
chat message. At projection it rechecks the full source snapshot, including its
user, session, author, content source and feedback role. A separate identity review reads the
whole cited message only for these proposals. An unsupported or absent proposal,
an alternate spelling from the entity list, or a model ID cannot create a new
nickname link. Both mentions retain that event ID. A later introduction of a
different person can establish the same nickname on a second identity. Claims
from each introduction resolve their person references against that event.
A later bare nickname shared by those people remains unresolved until evidence
identifies its owner. The message alone cannot add a relationship to either person.

Ordinary chat can look up an explicitly mentioned name in the person catalog.
Each candidate needs a readable introduction from the current user containing
both names in their own prose. The prompt receives the name and a short excerpt.
Source deletion, active corrections and model privacy rules apply before the
excerpt enters the prompt. A unique match lets a new conversation identify the
person by name. Shared nicknames prompt a clarification using distinctions the
user supplied, such as coworker and neighbor. If the user has already specified a role or name,
the conversation can continue with that person.

A required identity check considers every visible introduction for each
referenced name before fitting anything to a prompt. The prompt admits
whole groups up to eight candidates. An omitted or oversized group can still
require clarification. More than 400 source rows, an incomplete archive,
an unavailable correction check, or a failed catalog read returns an
incomplete decision. Such a decision cannot establish a match, absence or
permission to continue with an external lookup. Only the intersection with
the original search may be shown to resolve ambiguity.

### Profile-worthiness of observed objects

Graph-to-profile derivation counts active independent L1 records. Source-declared navigation, search, feed, UI, task-instruction and excluded records cannot establish a profile. A role such as topic, creator or work on the exact structured object can distinguish it from the surrounding feed. Match by the source-bound identity used at ingestion. Neither permission nor exclusion transfers to a namesake. A conflicting non-profile role wins. Titles, imperatives and short names carry no implicit role. Apply artifact and identifier checks to the actual proposed value regardless of its internal key. The behavior edges and original records remain independent of profile eligibility.

### Independent evidence and confidence

Phase 1 confidence describes the extractor's confidence in that individual
interpretation. It is never capped according to the number of unrelated events
in its batch. Contextual grounding retains its separate confidence ceiling;
evidence support, source authority, and retention remain host-owned decisions
over the active Claim/evidence ledger. Materialized self-report provenance comes
from that ledger's evidence class rather than the processing event's ToM depth.

Behavior occurrence counts and independent support counts have separate meanings. Repeated event delivery remains idempotent; separate visits/plays remain separate observations and retain every L1 link for review and forgetting. Profile promotion and assertion confidence use source evidence groups instead: canonical resource URLs (tracking parameters removed), source content/track keys, or normalized content fingerprints. Reimports of the same authored content share a group across import batches. Distinct live chat messages retain message identity.

The unified store injects an active L1 evidence reader into assertion write and reconciliation. Claim evidence locators persist the host-owned `independent_evidence_key`, and routed Claim statistics count those groups. Graph-derived confidence uses the shared support curve capped by the observed edge confidence; it no longer multiplies edge confidence by repetition. These scores are ranking/governance heuristics, not calibrated probabilities of personal preference. Standalone L2 callers without an L1 resolver own the uniqueness of their supplied evidence IDs. No stored events or assertions are repaired in bulk.

### Readable profile expressions and provenance

Behavior-derived assertions use controlled localized wording (“activity suggests …”) instead of predicate identifiers or claims of an explicit preference. Portrait items carry an evidence-basis enum (`user_confirmed`, `direct_report`, `inferred`, `unknown`), source-event references, source-record count and an optional structured behavior expression. The frontend renders that expression in the active locale, labels provenance alongside the item, and does not equate a stable validation rank with user confirmation. Source-record counts describe traceable records, not independent corroboration or accuracy percentages.

### Episode processing status and bounded requests

History-import completion requests one coalesced L2 consolidation run after a
30-second settling window. Manual requests use the same durable request schedule
and target lock as periodic consolidation. Requests preserve the configured
per-run model budget and episode promotion gates. Timeline owns discovery and
requires user confirmation before saving an experience. Neither scheduled
consolidation nor manual catch-up selects experience members, creates an
experience or writes a review.

`GET /memory/l2/consolidation` exposes waiting, queued, running, disabled,
unavailable, insufficient-evidence, ready, and failed states. The response uses
persisted scheduler results plus the current projection backlog. Partial failures
retain generated output and diagnostic counts. A returned unsuccessful scheduler
result records a failed execution and preserves its statistics and error detail;
it does not advance the last-success timestamp, accepted cursor, or watermark.
Reaching the summary budget defers further eligible episodes to a later run.

### Memory quality diagnostics

`GET /memory/quality?user_id=...` separates three populations:

- `runtime`: attempts since the pipeline's `started_at`, including evaluated,
  write-eligible and model-admitted events; grounded/rejected candidate Claims;
  materialization decisions; degraded stages; extraction failures and elapsed
  extraction time. Retries can increase these counters. They reset on restart and
  must not be interpreted as unique records or a model accuracy score.
- `stored`: active source-record count and durable projection backlog across the
  store. This is the received-data inventory, including data not eligible for L2.
- `user`: active grounded Claims and the latest non-invalidated route per Claim,
  grouped by disposition and reason. Replay history is excluded. Current portrait
  builders supply visible item/assertion and review-item counts for that user.

Episode consolidation counts and summary backfill statistics remain in the persistent
scheduler result exposed by `/memory/l2/consolidation`. L3/L4 inventories remain
in the existing statistics response. Confidence remains a support heuristic,
not an empirically calibrated probability.

The overview's headline now counts original L1 records. Extracted statements,
including pending statements, and summaries remain separate. The API calls the
cross-layer storage inventory `stored_records`; it is not a count of unique
memories, understanding, or personal facts. Today deltas use the same units.

### Processing failures in the overview

The overview shows processing status beneath the memory inventory, in a compact
row. Healthy idle queues render nothing; normal pending work stays neutral. Failure
rows disclose their impact and cause on demand, keeping extraction and conversation
processing separate. Retrying reports accepted work and remaining failures, never
claims completion, and preserves the existing bounded queue recovery behavior.

`GET /memory/l2/failures` reads persisted terminal projection failures without
loading source records. It aggregates by source and recognized cause, reports a
complete total and at most 12 groups, and accounts for omitted groups separately.
Each group carries its latest diagnostic and failure time; the public response
redacts credentials and caps diagnostic text. Only pipeline-owned diagnostic formats
receive a specific cause; unrecognized failures remain unknown with inspectable
technical detail. Forgotten or blocked records are excluded from both failure counts
and diagnostic groups. Opening or refreshing diagnostics never replays work.
Model configuration failures link to model settings. Detail reads have independent
loading/retry state and discard responses after the disclosure is closed.

The persistent **Processing records** entry opens a paginated list with **Needs
attention** and **Ignored** views. Source/cause filters precede pagination and
counts. List previews are bounded; reading a complete original requires an
explicit event ID and uses L1's user-visible read boundary. Removed or hidden
originals remain unavailable. Content rejection describes the failed request,
not a finding that every member of an extraction batch violated a rule. The
service does not identify a specific offending sentence; the UI must not invent
one or highlight a guessed passage.

Missing-source failures are excluded from manual retry selection before applying
its limit. Content-filter and content-inspection failures offer **Retry
individually**, and page/global recovery also isolates each such record. Users can
ignore a suspect record and retry the remaining failed records without submitting
the ignored record again. Other failures retain bounded recovery, including
configuration failures after repair. User ignore changes a
terminal projection job from `failed` to `ignored`, preserving its original,
last diagnostic and attempt history. It neither deletes data nor claims successful
extraction. Ignored jobs do not contribute to failure counts or automatic work,
and duplicate ingestion/replay cannot silently reactivate them. Undo returns the
job to `failed` without queuing it; the **Needs attention** view then offers retry.
Both actions require the exact reviewed
`updated_at` value and refuse active, stale or governed records. Batch actions
cover only the displayed page. No schema migration is needed: the queue's existing
unconstrained status column owns this additional terminal state.

### Personal read boundaries

An explicit refusal can precede or follow a question. It disables implicit
recall and memory tool access on admission. A follow-up received at the
next run-control boundary invalidates the first-read decision for the old
question. An explicit lookup interrupted by a new input stops instead of
searching the stale query. If the follow-up refuses lookup, further memory
calls are suppressed. A pending result from an earlier read cancels that
run before the next generation. This does not undo completed reads or
retract messages already sent to a model. Exercise refusal before the
first batch and between the read and generation in
`tests/agent/test_memory_reply_guard.py`.

### Factual answer support

For retained fact lookups, relevance, subject binding and support for a requested
detail are distinct. The assessor examines each visible statement independently.
An explicit subject and the requested field must agree on the same record. A
related topic or an unconfirmed plan cannot establish an occurrence. A named
subject anchored on one original cannot supply the missing subject of a different
original on the same page.

Direct evidence may support an answer. Contextual evidence lacks the requested
detail. A semantic candidate that supplies a plausible detail without establishing
the subject is conditional. It remains visible with partial answerability and
the coverage reason `conditional_fact_support`. Missing and conflicting evidence
cannot justify certainty. A retained semantic hit that survives grounding may
support a corresponding event or spatial relation when its released text also
establishes that relation. Rank alone never establishes a fact.

Projection may promote direct field matches but cannot reshuffle semantic leads
on weak term overlap alone. The final source-aware page repeats the support
check after visibility, merging and packing. Internal rank signals are looked up
by original identity and stay outside the findings. Structured counts, latest
observations and explicit original reads retain their own coverage rules.
The deterministic field checks are conservative and do not prove semantic
entailment across arbitrary paraphrases.

The model receives factual reply guidance only for the records actually present
in the tool observation. The renderer checks each reference and verbatim quote
again after aggregation, text clipping and JSON budgeting. Missing, ambiguous,
later-corrected or excerpted originals cannot authorize a direct answer. If only
part of a multi-part answer survives, the model must qualify the supported part.
An unresolved choice calls for one distinguishing question. With no reliable
evidence, the reply should state what remains unknown without claiming absence.
Internal labels and IDs stay out of conversational text. A replayed observation
that no longer fits is replaced by an incomplete-delivery notice. These checks
bound the evidence and instructions supplied to a model. They do not measure
whether a particular model follows them.

### Chinese journey regression and live evaluation

`backend/tests/memory/journeys/test_chinese_memory_journey.py` runs a fresh-store
journey from raw `UserMessage` ingestion through L1, the durable L2 workers,
grounded Claims, the public correction and portrait routes, the production
`UserProfileService`/prompt assembler, and `MemoryQueryTool` with its host query
port. It imports an authored Markdown document through `HistoryImportService`,
rejects a proposed L3 summary, forgets source events, closes/reopens the stores,
and redelivers the original events. Checks cover Chinese names, mixed questions,
negation, one-meal evaluations, durable/recent preferences, hypothetical text,
correction visibility, summary rejection, and forbidden-source replay.

The durable preference horizon is taken from its own explicitly timed clause.
For example, “我一直很喜欢 DIIV，最近又把《Oshin》听了几遍” preserves the durable
preference; the nearby listening episode does not shorten its lifetime.

Default execution uses a scripted provider transport with deliberately unsafe
candidate Claims. Storage, governance, public routing, retrieval, and prompt
consumption are real. Its generated replies assert transport/context wiring;
passing this suite is **not** a model-quality percentage or a complete desktop
`ChatTaskAgent`/delivery evaluation. The existing runtime tests cover those
runtime wiring boundaries separately. Retrieval `found` means candidate evidence
exists; it does not establish that an arbitrary requested claim is true.

Run from `backend` with the project environment and an isolated test HOME:

```sh
PYTHONPATH=src:../sdk/src python -m pytest tests/memory/journeys \
  tests/memory/history_imports/test_history_import_l2_quality.py -q
```

For a live extraction/answer run, explicitly supply `MAGI_EVAL_API_KEY`,
`MAGI_EVAL_MODEL`, and optionally `MAGI_EVAL_BASE_URL` in the environment, then:

```sh
MAGI_LIVE_MEMORY_EVAL=1 PYTHONPATH=src:../sdk/src python -m pytest \
  tests/memory/journeys/test_chinese_memory_journey.py \
  -k live -q --junitxml=/tmp/magi-live-memory-journey.xml
```

The scripted fixture allows 20 seconds per projection stage. A live provider can
make several sequential requests per batch, so the opt-in test allows 120 seconds
per provider request and 10 minutes for each projection stage. Both variants
report terminal projection failures as soon as the queue exposes them.

The live variant uses default retrieval intent, expansion, and grounding settings
with the configured provider; it does not force `episode_recall` or a session
restriction, and it does not require an exact model confidence value. The scripted
variant remains a wiring regression with controlled retrieval. Both variants
still use accelerated ingestion and disabled vectors, and neither runs the full
`ChatTaskAgent` desktop journey.

Without explicit provider configuration the live case is skipped, not counted
as passed. The fixture is synthetic; tests never consume the user's actual
conversation database. Live results should be reported with model, test revision,
case failures, and the boundary above. This small regression baseline is not a
replacement for a representative model-quality benchmark.
