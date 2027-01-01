# L3 — Reflection and Summaries

[Memory System Design](../memory-system-design.md)

`L3` stores time-windowed or topic-compressed reflective memory.

Its purpose is to reduce cost for:

- Historical review
- Periodic summarization
- Pattern recognition
- Reflection-oriented prompt assembly

Typical outputs:

- Temporal summaries
- Topic summaries
- State-change summaries
- Trend-shift summaries
- Task reflections

`L3` should be more readable and searchable than raw `L1` event sequences, while always being traceable back to supporting evidence events.

`L3` vector index uses `summary` as the parent object and `chunk` as the retrieval unit.

Hybrid summary retrieval applies the requested period overlap in the BM25,
keyword and vector paths before limiting candidates. Both endpoints use the
inclusive hybrid `TimeRange` contract. Ranking spends one slot per distinct
eligible summary. Additional excerpts from those summaries can fill the
remaining chunk budget. The requested category remains a soft preference.

Hybrid service queries verify cited originals against the principal,
session, source, domain, correction state and receiving model before
spending each path's fusion budget. They scan ranked IDs in batches until
enough eligible summaries are found or the path is exhausted. Verification
is shared across paths within one request. Selected rows are rechecked
before reranking and again at the service's output boundary.

The summary list applies text, type, and category filters before pagination.
Its total counts the same filtered, active population as the returned page.

## Insight Generation Contract

Insight-style L3 records are produced from structured lower-layer outcomes, not from an open-ended LLM decision. The owning service first builds a typed candidate from L2 reconciliation, contradiction, trend, or task-outcome packets. A deterministic gate decides whether the candidate has user-facing value; only accepted candidates are persisted. `ReconciledTraitOutcome.fact_completeness` is required: reconciliation and correction replay attach the shared host-resolved fact description, and every insight consumer requires a complete description. Missing subject or object names cannot be replaced with trait codes or raw interest values.

The gate must be rule-based and inspect structured state such as:

- assertion lifecycle status (`tentative`, `corroborated`, `stable`, `contradicted`, `superseded`)
- normalized trait/value changes
- evidence event count and time span
- insight category policy, such as state change vs. trend shift

Task reflections require a user-goal outcome and its original, owner-matched
evidence. At least one cited record must be a retained user message,
interaction or external activity. Control and runtime events alone do not
qualify. Neither the wording of a title nor a tool name in the result decides
eligibility. Rejecting a reflection creates no L4 procedure.

State changes, trend shifts and contradictions use the accepted host fact descriptions directly. Their renderer joins complete descriptions in the active language and skips incomplete candidates. Trait labels, stored winning values and lifecycle states do not supply substitute wording.

Each recurring insight carries a stable `insight_key`. State-change and trend-shift keys are scoped to the entity and reviewable trait group, not to every currently observed value or every exact low-level trait in the packet, so an accumulating preference signal updates one reviewable card instead of creating a new row every time another value or adjacent preference facet appears. Writes are upserts by that key: repeated reconciliation of the same state updates evidence metadata or returns the existing record instead of creating another row. User-review fields such as `review_state` and `insight_metadata` belong to the L3 record so the frontend can present insights as reviewable cards rather than raw debug logs.

Insight-style L3 records also register the exact L2 assertions or relationships
they depend on. A correction immediately marks only those dependent insights
stale and removes them from list, search, and embedding rebuild inputs. The
correction worker rebuilds an insight from the new current claim when possible,
or retires it when no valid replacement exists. Temporal summaries, episodes,
experiences, and unrelated insights are not rewritten merely because one L2
interpretation changed.

Initial insight publication, correction rebuild, and retirement all validate
the complete dependency set and the memory-clear generation in the same write
transaction. A late job may publish only if the stale record it scanned is still
the same record version. Replacing or retiring an insight detaches its old search
and vector entries before the new state becomes visible; embedding computation
may run outside the mutation lock, but its result is written only after the
parent content and version are checked again. Pre-governance insights whose
evidence cannot be verified stay quarantined rather than being treated as
current merely because they predate the dependency ledger.

Trend-shift insights are reserved for durable long-span signals. Sparse or volatile outcomes should remain L2 evidence and should not become L3 trend cards until they have enough evidence, enough elapsed time, and a non-volatile stability kind.

## Model privacy for background summaries

The [scheduled timeline diary](../timeline-domain-architecture.md) binds its
own model scenario to the same recipient policy. Eligibility is evaluated
before excerpt selection and again at dispatch and publication. Stored
episode labels and independent place hints never supply missing evidence.
Local-only records can participate in a local diary. A manual note excluded
by its author cannot participate in either a local or cloud diary.

Temporal, topic, episode and experience summaries resolve the receiving model before building model evidence. All steps of one generation, including review and repair, use the same adapter. A local endpoint can use local-only records. A cloud or unrecognized endpoint applies the [memory egress rules](corrections.md) to the full L1 rows, before excerpts, source folding, plugin aggregation or fallback text are built. When no eligible current evidence remains, generation skips the model request. L1 retains the source rows.

Cloud temporal counts describe the eligible records in the bounded sample. They cannot establish the total number of eligible records in the window. Historical summaries enter a cloud prompt only when their source lineage is complete and every underlying L1 event can still be loaded and is currently eligible. This applies to prior periods and child periods, including plugin-derived evidence. Older summaries without that lineage remain available locally. Episode and experience prompts derive descriptions and topics from eligible events because existing aggregate labels can describe multiple sources. A private episode or experience stays local even when it contains public events. During eager backfill, a privacy skip leaves the generation slot available to the next eligible group.

## Temporal Summary Generation

Each core period and plugin activity window has its own scheduler target key. Different windows may overlap, with concurrency bounded by the memory summary semaphore.

Temporal L3 summaries are generated by the host memory runtime, not by individual plugins. The runtime scheduler currently registers core interval targets for `hour`, `day`, `week`, and `month`. Source-specific activity schedules are registered from merged plugin summary profiles when their requested windows are in the scheduler interval catalog, and they may request a narrower `source_filter`; they still write normal L3 summary records through the same store. The temporal summary store and LLM service also understand `quarter` and `year` summary categories for explicit callers or future schedules that provide appropriate windows.

L3 summary generation and L3 retention maintenance are separate scheduler targets. `memory_l3_summary` creates or updates summaries; `memory_l3_maintenance` ages out old summaries according to the configured memory history behavior.

L3 does not expose a generic summary-interval setting. Core generation cadence belongs to the scheduler period catalog; `maintenance_interval_seconds` controls retention cleanup only. Settings API requests reject unknown L3 fields instead of silently accepting ineffective options.

There is no separate digest layer or digest-specific scheduler. A digest-style view is just a temporal L3 summary with a time window, evidence links, and normal L3 retrieval behavior.

L3 summary LLM calls use the optional `memory_summarizer` runtime scenario. This scenario is intentionally not a required normal-settings choice: when it is absent, the scenario pool falls back to `core`, so users are not forced to understand or configure a separate summary model. Operators may still define `memory_summarizer` explicitly in configuration when summary generation should use a different model profile.

The readable recap serves future personal recall: select concrete events,
meaningful changes, explicit decisions and distinctive experiences, then write
only as much as those facts warrant. Day/week/month policies provide reading
budgets, not mandatory headings or minimum bullet counts. Weekly recaps group
observations by topic and use current events to establish any claimed sequence
or change across sessions. A short period may
need only one sentence. The writer must distinguish browsing, requests, plans
and completed actions, and must not infer life priorities, mood, productivity
or unresolved tasks from missing records or activity counts. Retrieval metadata
is optional and must not dictate a report outline. Multi-topic recaps use one
subject per short paragraph (usually one to three sentences), separated by blank
lines; brief independent items may use bullets. Initial generation and evidence
repair share this layout rule, so correcting a claim must not collapse the body
into one block. The story detail body preserves visible paragraph spacing instead
of inheriting the compact card renderer's zero margins. Short single-topic recaps
do not need artificial paragraph breaks.

Temporal LLM generation places the current window's evidence and citation IDs
first so drafting, review and repair can reuse the same prompt prefix. Drafting
and repair append previous and child summaries in a separate background section.
Historical transitive event and summary IDs stay in the host dependency ledger
for invalidation and forgetting.
The first call produces the user-facing draft. The second checks its factual
claims with previous/child summaries excluded, so old interpretations cannot
corroborate the draft. It selects an exact `essence_prose` excerpt and topic labels;
the compact review does not require timelines, entity lists or trend metadata.
Review requests reserve up to 32,768 output tokens. Prose and repair requests
use up to 16,384 tokens. Model capability and context can reduce these budgets. Unsupported claims must
resolve to an exact draft span (omitted inline Markdown markers may be restored)
and reference
only supplied event IDs. When a review flags an overclaim, the repair prompt
asks for edits confined to the quoted passages. The runtime allows one repair
and one fresh review, for at most four calls. A still-flagged repair,
an unavailable second review, or a malformed claim review produces an internal
rule fallback rather than publishing the suspect draft. This model review is
a bounded quality check, not proof that every claim is true.

A valid review is required before a temporal draft can be published. Missing,
unparseable or unavailable review responses are not an implicit pass. After
a successful review, failed optional metadata extraction still preserves prose.
Temporal and thematic generation share one boundary for retrieval metadata.
Each draft owns the displayed prose. Returning different prose in the second
response invalidates the accompanying metadata. Topic summaries can retain
their prose without optional metadata. Temporal summaries still require the
evidence review. Only a UI-specific quality gate may admit a rule-backed
summary to the Summary page.

For episodic fallback, the eligible source count includes folded observations.
When no verbatim excerpt remains, a browsing or app activity count can still
describe the segment without copying folded page titles into the fallback.

Thematic topic summaries generate prose before optional structure. Episodic summaries request prose and metadata together in one JSON response. A valid body survives absent optional fields with the evidence-based fallback label. Temporal summaries additionally require the evidence review described
above. L3 insight renderers apply a display-quality gate: incomplete host fact
descriptions and text that still looks like a raw machine signal are skipped.
The renderer never fabricates a replacement from a trait family or enum value.

[Curated experience reviews](../../backend/src/magi/memory/l3/curated_reviews.py)
require a local owner request, enabled organization and explicit model opt-in.
The service uses the configured auxiliary adapter with the global background
budget and a 30-second deadline. One scheduler tick claims at most one review.
The input is at most 100 authorized originals, each reduced to a short source
excerpt, occurrence time and a temporary reference. Independent notes, titles
and chapter text stay out of that prompt. A disallowed original or unresolved
correction blocks the request. Invalid output references fail the preview.
A review is stored separately from the user's own writing and published to the
experience only after acceptance. Structure edits, rejection and withdrawal
invalidate the preview even if a response arrives late. Restored backups discard
queued tasks. Failed requests require an explicit retry.

Generation starts from `L1` facts that are eligible for cognition and excludes runtime telemetry and disposable events. The store does not load every matching event into the prompt. Instead, [evidence_selector.py](../../backend/src/magi/memory/l3/evidence_selector.py) performs source-aware compaction:

1. Query lightweight per-source counts for the requested time window.
2. Allocate a bounded raw-evidence quota across sources using a per-source floor plus square-root weighted remainder.
3. Fetch a larger per-source feature pool for plugin-local aggregation.
4. Select representative raw events using a mix of recency, importance, and time spread.
5. Attach coverage metadata to the evidence pack so the model knows what was selected and what was omitted.

The default policy is `source_aware_compaction_v1`:

- raw events selected for the LLM evidence pack: up to `120`
- feature events exposed to each source plugin: up to `240` per source
- quota strategy: `per_source_floor_plus_sqrt_weighted_remainder`
- representative strategy: `recent_plus_importance_plus_time_spread`

The temporal evidence pack records:

- `window_event_count` — total eligible L1 events in the window
- `source_event_count` — selected raw events in the prompt evidence pack
- `omitted_event_count` — eligible events not represented as raw prompt events
- `source_distribution` — per-source total, selected, feature-pool, omission, and importance stats
- `selection_policy` — policy version and quota parameters
- `previous_period_summaries` — compact same-category summaries ending before this window, used only for comparison
- `child_period_summaries` — compact lower-granularity summaries inside this window, such as week summaries inside a month

Each selected event also carries its source, authorship, source-object identity
and observed activity facets. Transcript sources retain cleaned user turns in
canonical L1 narration; a compact timeline preview is never a substitute for
that evidence. User requests and quoted material must not be promoted into
completed work or personal beliefs. A session timestamp does not date every
turn in a cumulative transcript, and repeated revisions are not independent
observations. Existing first-line-only records need explicit source replay;
changing the generator does not repair historical evidence or overwrite old
summaries automatically.

Raw event text has a per-event ceiling of 6,000 characters and a combined
60,000-character budget. When necessary, bounded head/tail excerpts preserve
both opening context and recent corrections, with an omission marker and a
`content_truncated` flag. These are input limits, not a claim of full coverage.
The deterministic hints include descriptive terms and source frequencies only;
first/last keyword differences and repeated constraint words are not emitted
as candidate focus shifts or personal constraints.

This metadata is part of the prompt contract. The temporal summarizer must treat selected raw events as representative evidence, not as an exhaustive list of everything that happened in the window.

Previous and child period summaries are fallible navigation context, not new evidence or a mandatory narrative skeleton. They can locate a relevant subject, but their claims must be checked against current source evidence. Repeated summary interpretations do not corroborate a claim. By default, `hour` and `day` summaries receive one previous same-period summary; `week` and `month` summaries receive up to three previous same-period summaries; `quarter` and `year` summaries receive up to two previous same-period summaries. Child context uses the next lower timeline scale: day summaries may include hour summaries, week summaries may include day summaries, month summaries may include week summaries, quarter summaries may include month summaries, and year summaries may include quarter summaries.

Temporal summary generation must honor the user's configured language preference even when running from scheduler contexts that do not carry an HTTP language header. The temporal summarizer passes the target language in both system and user prompts and rejects model outputs whose narrative fields clearly violate the target language. Retrieval topic labels may preserve original product or project names; an English proper name must not discard an otherwise valid Chinese card preview.

Temporal LLM calls use period-specific generation profiles by default:

- `hour` windows get up to `180` seconds per call, request reasoning off, and recall a specific activity or question.
- `day` windows get up to `300` seconds per call, request reasoning off, and select a few concrete details that distinguish the day.
- `week` windows get up to `600` seconds per call, use the bridge reasoning default, and connect supported developments in the same subject across the week.
- `month`, `quarter`, and `year` windows get up to `600` seconds per call, use the bridge reasoning default, and select meaningful changes, decisions and experiences rather than concatenating shorter reports or imposing a growth narrative.

The optional `temporal_llm_timeout_seconds` setting overrides per-call timeouts
for temporal and topic summaries. An unset value uses the period profile or
the topic default of 180 seconds. Every explicit value, including 3.0,
is a timeout in seconds.

Rule fallback is a user-facing lower bound, not a debug dump. It should describe the dominant sources or themes first, then add compact source-specific signals such as focus domains or repeated sites when available. Raw event counts, internal event type names, and compression counters belong in summary metadata rather than in the summary body unless they materially change interpretation.

Temporal summaries preserve the specific names and details needed to recognize
an experience later, while omitting routine noise and repeated observations.
The optional temporal `essence_prose` must be an exact excerpt of accepted prose.
A model-written paraphrase is discarded without losing the reviewed body or
topics; the story projection then derives its preview from the body. This avoids
silently upgrading observation verbs in a second piece of prose. The store and
retrieval contract can still carry `change_and_pattern` from other summary
producers; the temporal review no longer asks the model to fill its categories.
L3 FTS and vector text include readable content and available structured anchors
without requiring all retrieval detail to appear in the visible recap.

## Plugin Temporal Features

Plugins may provide compact source-local features for temporal summaries through `build_temporal_summary_features`. The host passes the plugin a bounded event pool and a `TemporalSummaryFeatureBudget` that reports total, available, selected, and omitted counts for that source.

Plugin outputs should be structured evidence, not final cross-source summaries. Good outputs include:

- top domains, apps, artists, calendars, repositories, tags, or places
- coverage counts and coverage ratio
- time buckets or source-native session counts
- representative event ids
- short source-local `summary_lines` grounded in the provided event pool

The host attaches returned features to `TemporalEvidencePack.plugin_summary_features` and still performs the final L3 generation centrally. This keeps source-specific aggregation close to the source while preserving one cross-source summary model, one L3 persistence contract, and one retrieval surface.

Important boundary: if a source's events are stored in L1 with `cognition_eligible=false`, they will not participate in generic L3 temporal generation unless the selection policy or the source's memory policy is explicitly changed. A plugin hook alone does not override event admission policy.
