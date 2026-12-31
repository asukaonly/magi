# Timeline Domain Architecture

## Album periods and originals

The album accepts exactly one natural month or a rolling window ending on
today's local date. The latter starts 29 local midnights earlier. The
exclusive end is tomorrow's midnight in the requested IANA zone, even over
a daylight saving change. Original reads stop at the earlier of that end
and the current instant. A stale local day requires a fresh read. Import
batches and comparisons with prior calendar months stay month-scoped.

The calendar opens on today. The recent-days link or switching from the
current day to album scale opens the rolling range. Choosing a named month
opens that calendar month. Date highlights, day and week drill-down, return
navigation and scoped lookup use the same interval. The recent range
refreshes on local midnight or wake. No model request is replayed.

The period reader under memory reads each selected source independently
through PersonalHistory, including retained archives, with an optional
connection filter and a bounded page budget. The consumer receives authorized
originals before any calendar preview quotas or highlight selection. A
remaining cursor or incomplete provider scan marks coverage partial. The
caller owns the governance fence across sources and rechecks it before
publishing.

## Monthly album selection

Passive groups ignore merged browser bursts, subframes, reloads and redirect
chains as evidence of a return. The exact page key takes precedence over a
shared canonical path when available. A confirmed single-day sequence on one
album and disc cannot by itself qualify as an artist discovery. Unnamed
updates do not provide music labels. Git operations cannot enter the generic
activity selector or be sent to its model.

### Deliberate reading of originals

An explicit review selects source families for reading and a separate
subset for the named model. The passive web switch never grants titles.
The review projects up to 48 pages of 100 authorized rows per source,
independently. It reports readable and model-eligible counts per family,
unnamed music gaps, and truncation, without counts of sealed or hidden
originals. Local-only reads cannot be promoted to any model, including a
local one. Photos stay in the existing device-authorized reader. Git is
read-only in this flow and supports only verified operations and filtered
subjects in the selected connection.

Only owner-attributed prose and questions qualify. Repeated lookups stay
separate in this explicit scope. An imported parent key is bound to the
owner, source, file and conversation. It does not grant the parent text.
Only current manual-entry projections qualify, and their model setting
is checked against both the original and the live entry.

The browser grant covers checked page headings. No path, query, profile,
URL, account ID, or body is projected. A typed route or search label is
used only when the heading itself contains the corresponding words. Old
merged visits can supply one heading without a page key or visit count.
The projection and reader mark it as grouped, even in a saved edition.
The picker cannot use these as verified repeated visits. Music rows retain
the available artist, album, origin and ordering evidence. A playlist or
radio update is weak context. A missing name contributes only a coverage
gap. Active reads recheck the whole input set, including revision changes
that leave the displayed heading unchanged.

The authenticated `POST /timeline/album/review` accepts a local read, resume,
an explicit model preview, or a selection confirmed against that preview.
Only the last action can send material. The preview binds a five-minute
single-use token to the recipient, privacy settings, client, period, read
and share grants, and the complete input. It reports the actual recipient,
locality, counts and estimated tokens. Partial shared sources, blocked
payloads and inputs over the size or estimated context limit cannot produce
an offer. Narrow the request explicitly. Never drop the tail or switch
providers. The ordinary album remains usable without a model.

One chronological JSON list carries temporary row numbers, local times,
typed text, music details and temporary same-object numbers. Only repeated
verified keys get a number. The auxiliary model returns zero to ten groups
of one to five unique row numbers. The host resolves every member in date
order, rejects fabricated or duplicated references and never renders
generated prose. An independent music passage needs track or artist IDs
from the same source connection on different local dates, separated by
at least five minutes. Names alone cannot join artists. The local reader
checks tracks first and groups unused titles by artist. Neither radio nor
playlist updates qualify as returns. No playback or visit is asserted. The JSON transport
can retry a rate limit and make one format repair with static feedback.
Every dispatch and the final response revalidate the full material, even
unselected originals. No memory clear barrier is held over the network.
The model call times out after 90 seconds. The authenticated
`POST /timeline/album/review/cancel` consumes a pending handle or cancels
the ongoing selection. It cannot recall a request already received by the
provider. The application does not cache request bodies.

The reader opens a quick view without a model. Review originals opens a
separate source picker within the same period. Read here is distinct from
Share with model. Choosing the latter also checks the former. Removing a
read permission clears its model permission and invalidates the offer.
Changing sources, closing the picker or letting an offer expire also
requests cancellation of its unused handle from the same service. The
server independently enforces expiry and single use if disconnected.
Rule-based reading remains available with zero model grants. Model results
show shared records only. The reader can expand a group to inspect every
member, open its day or original, add a linked note, seal it, or reduce
its appearance. Starting an experience sends only those original references
to the existing draft editor. The owner must still confirm the experience.
The global dates-only control unmounts the reader and dialogs. Closing,
changing scope or masking the reading aborts pending work and drops late
responses. No private grant or excerpt is written to browser storage.

A complete nonempty reading issues an opaque receipt for up to one hour.
The `resume` intent requires that receipt, the same owner and device,
period, source grants, visibility revision and exact input fingerprint.
The service rereads originals and resolves the original order locally.
It never dispatches a model or extends the expiry. A changed input or
missing handle requires a new reading. Saved versions use `open` instead.
Inside the mounted timeline, a day or week breadcrumb may reference
this receipt in memory. Neither the handle nor source permissions travel
in navigation state. Masking, unmounting or invalidation drops the link.

### Saving a closed month

The owner can save one arrangement per authenticated device, month and
time zone. Only a receipt issued for an already closed natural month can
be consumed for one save. It holds ordinals and a fingerprint in memory.
An independent `POST /timeline/album/edition`
checks status, saves or removes an arrangement. Replacement and removal
require the current version. A save reconstructs the approved inputs and
checks their revision again inside the write transaction. A rolling range
or an open month cannot be saved.

The shared memory database stores internal L1 event references, family
names, group ordinals and digests. It stores no copied excerpts, captions,
prompts or endpoint details for this feature. A local reading depends on
its readable originals. A model result depends on all shared inputs,
including unselected ones. Sealing, withdrawing or suppressing an input
withdraws the corresponding arrangement. Undo cannot restore the old
arrangement. Reopening with `intent=open` requires the original scope and
version. It rechecks each dependency under current permissions and
resolves the original groups without a model. Later arrivals cannot shift
their ordinals. Missing or changed evidence blocks the whole edition.
Removing an edition leaves owner notes, source data and experiences intact.

### Passive and compact album selection

The calendar's bounded overview is an activity sample, never a complete set of
owner expressions. The album reads notes, opted-in owner turns and attributed
imports separately through PersonalHistory. Confirmed experience members and
explicitly kept originals have independent lookup paths. All paths converge on
the current governed original, calendar omissions and an event-ID union before
ranking. A source cursor left over after the per-source page budget means partial
coverage. Sample counts, candidate coverage and selection are separate measures.
The model shortlist has its own cap and eligibility checks including the current
manual-entry projection. An owner-readable note can remain outside the model.

Passive reading has its own disclosure rules. A browser title alone, including
an unlabeled title or a member of a saved experience, cannot become an album
excerpt or a selector input. Calendar previews and summary lineage also check
private flags, sensitive browser labels and configured source restrictions.
These checks do not remove originals from intentional history lookups.
Unmarked short history queries are excluded from automatic chat selection.

The album's observation reducer consumes only governed, model-eligible
originals with typed source facts. It partitions by source, connection and
browser profile before deriving any signal. It keeps the complete member
identities and revision in memory, including records outside the two dates
chosen for display. Repeated track IDs, directed exploration of several
tracks and explicitly declared genres can supply a musical thread. A radio
queue alone, aliases, the apparent duration of a cache update and a liked
flag alone do not establish a deliberate listen. Count records rather than
claiming playback, preference or attention.

Radio and playlist tracks cannot supply an endpoint or satisfy the cross-day test.
A displayed selection allows at most two music groups and two web
groups, even when one family could fill all four positions. The model
shortlist is broader. Project links may carry a checked page category
such as source code, issues or releases. A single documentation page
requires records on at least three days. Page identity stays local.

Browser reduction recognizes repeated project activity on GitHub, GitLab
and Gitee and a bounded set of documentation sites. Only a checked project
slug, a fixed documentation label and version-shaped release tags can
surface. It never quotes a page title, owner, URL or query. Visits are
evidence of a page being recorded, not authorship or publication.

Known music sources and opted-in browser sources are discovered from source
counts, with additional source aliases recognized from typed originals. Each
activity source has an independent cursor budget of 48 pages of 100 records
and the read admits up to 12 such sources. Truncation marks the result
partial. Calendar quotas and title deduplication never define these counts.
A grouped clip exposes two governed originals, their local timestamps, the
checked labels and summary counts. The other members count in coverage and
in the approval binding, but their identities stay on the service. This
contract is separate from import-only reading. Single music records do not
fall back to the generic activity path.

A separate `compare_history` grant can adjust group priority. Read at most
three preceding local calendar months through the same bounded observation
path. Exclude radio from both numerator and denominator. Compare the share
of eligible observation days containing the subject in the same source,
connection and browser profile. Require at least seven days spanning two
weeks in the selected month and in each of at least two previous months.
Never compare truncated source windows. At least two current days, twice
the prior pooled share and a gain of ten percentage points qualify as
`higher`. A subject present on at least four days across two previous
months can otherwise be `familiar`. These are ranking heuristics, never a
claim of novelty or intent. Hash all comparison inputs into the approval
binding. Neither past originals nor their identifiers enter the response
or the model payload.

### Evidence selection and ordering

A model offer reports both the number of subjects and the number of
selection rounds. Before making that offer the service limits the
eligible set to 80 subjects and 7,200 UTF-8 bytes of complete serialized
cards. It allocates room to both owner expressions and activities.
Comparison uses that exact set for both selectors. Activity cards include
at most three verified pairs of local month/day/time, checked label and page category.
Only an approved frequency band can describe earlier months. A temporary
reference selects one focus. The client renders the resulting evidence
with localized templates. No generated narrative, raw URL, profile,
internal event ID, comparison input or revision is returned by the model.

More than four candidates, a choice between grouped and other records,
or multiple focuses for a group trigger a second order with rebound
references. Reverse the order including alternative pairs, moving the
center of an odd list. Revalidate the recipient, sources and one-use
approval before each dispatch and recheck before publication. An empty
vote can finish early. Enumerate the exact temporary IDs in the instructions.
Invalid references can trigger a single format correction per round through
the same recipient and governance checks. Give only a static error message,
never echo a bad answer. A persistent violation rejects the request.
Keep only subjects chosen in both orders. Identical slot choices with
different subjects cause abstention. A tied pair choice keeps the more
specific of the voted pairs in the original evidence order. Re-anchor its
day and timestamp and then sort for reading. Never backfill an abstention.

### Sealed originals

The shared memory database owns reversible `timeline_seals` handles.
Only source identities are retained. A chat turn is scoped by owner,
session and turn, and an editable manual note is bound by entry identity.
The shelf resolves a handle to the current authorized original, including
the archive when necessary. Only an explicit open can reveal its text.
Search and period sampling apply seals before aggregation. While seals
exist, local aggregate reads use the same full-lineage checks as paired
reads. A change increments both search visibility and a separate seal
revision so a seal followed by a release still invalidates prior reads.
Deleting a source withdraws access to it. A full clear removes the handles.
For chat, `timeline_seal_members` records event IDs from the exact owner,
session and turn, including retained archives and late projections. A
withdrawal removes that ID in the same transaction and moves the handle
to another member, or removes it when the last member is gone. Device
checks apply again when opening or releasing a surviving member.
The L1 write guard serializes selection with ingestion. Startup reconciles
membership before resuming interrupted forget operations.
Sealing does not create a tombstone, invalidate a source or modify retention.

## Purpose

This document describes how the timeline domain (L13) reads retained memory to build time-based views for the frontend.

Read together with [Layered Agent Architecture](./layered-agent-architecture.md), [Unified Plugin Architecture](./plugin-extension-architecture.md), and [Memory System Design](./memory-system-design.md).

## Scope

The timeline domain is a downstream consumer of source ingestion. It does not own ingestion, scheduling, or durable memory retention. Those responsibilities belong to `awareness/` (L10), `scheduler/` (L1), and `memory/` (L7) respectively.

Timeline owns:

- experience discovery, reversible suggestions, selection and confirmation workflows
- presentation of retained events and the internal `TimelineEvent` model
- scale-aware viewport assembly (hour, day, week, month)
- transient event clustering and episode-backed cluster fallback
- state band derivation (valence, stress, engagement) from L2/L3 data
- insight extraction (relation candidates → L2 knowledge graph)
- context bundle assembly for UI detail panels
- natural language query interpretation for timeline filtering
- retention metadata tagging

Timeline does not own:

- source scheduling or execution (L1/L10)
- durable memory storage or recall (L7)
- chat transcript truth (L14 `chat/`)

## Data Flow

```
Source plugin
  → SourceIngestionGateway (L10)
  → memory-owned L1 commit
  → SourceEventEmitted publication with the committed event ID
```

For a retained source item, the L1 commit supplies the event used by the
timeline. Publication failure leaves that commit intact. The viewport reads
visible events or their aggregates for the requested period when opened.

The frontend reads the timeline through viewport and context-bundle APIs:

```
GET /timeline/viewport
  → TimelineViewportBuilder
      ├─ TimelineQueryInterpreter (natural language → constraints)
      ├─ TimelineClusterBuilder (gap + thematic grouping)
      └─ TimelineStateBandBuilder (mood/stress/engagement from L2+L3)
  → viewport response

GET /timeline/context/{anchor_id}
  → TimelineContextBundleBuilder
  → cross-layer detail payload (L1 events, L2 evidence, L3 reflections, L4 procedures, chat excerpts)

POST /timeline/context {event_ids}
  → exact transient-cluster membership, bounded to the viewport event limit
  → same context bundle, after filtering each event through user visibility
```

## Core Data Models

### TimelineEvent

Timeline's internal event model carries these fields when a caller supplies an event:

- `event_id`, `source_type`, `source_item_id`
- `occurred_at`, `captured_at` — when the event happened vs. when it was captured
- `title`, `summary` — display text
- `retention_mode` — `retain_raw`, `analyze_only`, or `compressible`
- `content_blocks` — list of `{kind, value, mime_type}`
- `entities`, `tags`, `privacy_labels` — semantic annotations
- `raw_payload_ref` — reference to the original source payload
- `processing_status`, `provenance` — metadata and audit trail

Sources produce `SourceOutput` (L10). The host renders the source text and
persists its neutral `activity_snapshot` with the L1 event. Timeline uses
that metadata to present retained events in the viewport.

The host projection layer also enforces each source output's
`timeline_presentation` policy. Default `full` events keep the historical
behavior: the primary timeline summary mirrors the host-rendered event content.
`compact` and `evidence_only` events use a short title/summary for the primary
timeline while preserving the complete narration/content as L1 evidence for
search, recall, context bundles, and detail drawers. This keeps raw evidence
sources such as OCR screenshots or logs useful without turning the main timeline
into a dump of intermediate text.

### Viewport Response

Assembled by `TimelineViewportBuilder`. Contains:

- `viewport` — metadata: scale, start, end, focus, query, timezone
- `summary` — cluster count, event count, dominant modes
- `overview` — user-facing title, summary, key takeaways, and confidence
- `state_summary` — aggregated mood, stress, engagement, and notable changes
- `state_bands` — valence/stress/engagement bands with confidence
- `state_markers` — detected state shift points
- `source_mix` — source contribution aggregate for UI distribution panels
- `theme_cards` — prioritized review cards with source counts and evidence anchors
- `clusters` — grouped event blocks (transient or episode-backed)
- `period_review` — week/month topics, calendar rows, summary availability,
  active-day coverage and bounded `reading` previews
- `reflections` — empty in viewport reads; full L3 evidence belongs in details
- `raw_events` — individual events (hour scale)

Viewport requests accept a `locale` parameter. Timeline-owned display strings
such as overview titles, fallback summaries, source labels, state labels, and
rule-generated takeaways must honor that locale. Generated memory artifacts
loaded from L3, such as historical reflection content, remain in the language in
which they were originally generated and require regeneration to change language.
New L3 summary generation prompts should honor the active language context so
freshly generated reflections align with the user's selected language while
preserving source names, ids, URLs, file paths, and quoted evidence text.
Diary-style timeline narratives should behave as private timeline editing rather
than poetic journaling: they should foreground what happened, what made the
period distinctive, and what interpretation is directly supported by evidence.
Decorative sensory detail and reusable literary phrasing should be avoided
unless the underlying evidence supports it.

The calendar opens on the current local day. Each scale requests a
calendar-aligned interval, including the current period while it is in
progress. Adjacent navigation steps by the active scale and stops at the
current period. Future calendar rows are omitted from week/month reviews.
Day text requires a readable L3 day row contained in that window.
`overview.day_summary` reports availability and, for an available summary,
its category and exact time bounds. The client drops prose with invalid
provenance while keeping the activity list. A day without eligible text
has no synthetic narrative. Invalid zero-count episode placeholders are
removed from the read projection before theme and cluster assembly.
An empty, unfiltered day may return `latest_record_at` from a single active
history lookup and a separately checked `latest_record_preview`. A date
alone is sufficient. This lookup cannot infer source health.

### Cluster Block

Produced by `TimelineClusterBuilder`:

- `block_id`, `time_start`, `time_end`, `duration_seconds`
- `label`, `summary`, `dominant_mode`, optional original `record_title`
- `source_types`, `event_count`, `keywords`
- `state_snapshot` — optional valence/stress/engagement at cluster time
- `episode_id`, `user_label`, `user_note` — present when backed by a durable L2 episode
- `experiences` — each authorized match includes `experience_id`, `title`
  and an exact shared `event_id`. The default member prefers an assigned
  chapter, then original order. For a multi-member intersection,
  `other_event_ids` contains the remaining visible shared originals.
  Opening a link prefers the current original when it belongs to that
  destination. A chapter caption for a different member is suppressed.
  Pinned experiences come first, followed by most recent end time and stable ID.
- `experience_id`, `experience_title` — the primary entry in this list
- `experience_chapter_id`, `experience_chapter_title` — present only when the same
  cluster also matches that experience's existing durable chapter structure

Source plugins can request transient day grouping of atomic observations by
putting a `timeline_group` object in `SourceOutput.provenance`. Its `key` is
an opaque, stable session key and `gap_seconds` is a positive integer for
the largest gap between consecutive observations in the group. Zero or an
invalid hint keeps observations separate. The host partitions by memory
owner, connection, source ID, source type, key and configured gap. Interleaved
unrelated observations never become members. A visit burst, repository session
or photo group is rebuilt only from the currently visible events. The row
retains all member IDs and counts each observation once. Deleting a member
can split a session on the next read. Existing durable episodes still take
precedence, hourly reads return individual events, and longer period reviews
count original events independently of grouping.

### State Band

Produced by `TimelineStateBandBuilder`:

- `band_id`, `time_start`, `time_end`
- `valence`, `stress_level`, `engagement`, `confidence`
- `label`

State bands are derived from L2 assertions (mood, stress_level, engagement), L2 snapshots, and L3 sentiment summaries. They are not stored facts — they are computed per viewport request.

### Context Bundle

Assembled by `TimelineContextBundleBuilder` for UI detail panels:

- `anchor` — the event or cluster being inspected
- `l1_events` — L1 event previews for the anchor period
- `l2_state_evidence` — assertions and graph edges
- `l3_reflections` — relevant reflections
- `l4_related_procedures` — procedural memory matches
- `chat_excerpts` — related chat turns

Transient clusters carry complete `source_event_ids` separately from their small
representative preview list. Episode rows expose only the matching original
IDs in the visible day. Standalone narratives can have no original IDs.
Detail reads use the corresponding context endpoint. Agent-history
previews can include `user_prompts` recovered from visible events' pinned source
snapshots; these are user-authored requests, not a reconstructed assistant
transcript. Leading runtime envelopes are excluded from presentation. Browser
previews expose an HTTP(S) `url` when present in the source content blocks.
Missing or pruned source text remains unavailable; reads never invent it.
Internal entity/site labels cannot become machine-generated display titles.
These read-side rules also apply to existing records without modifying raw
evidence, user labels, notes, or durable memory assertions.

## Experience organization

Timeline owns the choice of what to suggest. Memory owns the committed
originals, the only durable experience and its allowed uses. Personality and
chat never write the organizer's decisions. A single authorized record can
always be selected directly, including when it has no Episode.

The authenticated history reader resolves the requesting device on the server.
`POST /api/timeline/find` uses explicit text, time and source filters and
returns coverage and a continuation. The reader includes retained archives by default. Each page can
link up to five active experiences from the authorized records on that page.
The first page also matches personal titles and notes independently of the
record text, including while archives are requested. An experience requires
authorization of all of its evidence and a single current member satisfying
all date, source and connection filters together. Archive hits do not grant
access to an experience. `experience_search` distinguishes available lookup
from disabled experience storage independently of L1 coverage.

Calendar responses expose `coverage` independently of generated summary
status. Day and hour views merge original pages in occurrence order before
the 5,000-record display cap. Truncation or unavailable originals surface as
partial coverage. Detail and nearby reads recheck archived records, which
remain read-only even inside mixed groups. Source-declared page identities
scope repeat grouping to the source, connection and profile.

`POST /api/timeline/discover` accepts a description or one readable, uncorrected original
as an anchor. Memory ranks authorized candidates using its shared local
history signals. Results report search coverage separately from vector
availability. Each carries its original and the signals behind the match.
The optional `possible` marker in `reasons` qualifies a tentative result
and must accompany at least one distinct signal. The reader removes
already visible exact hits before grouping the remaining clues, shows
tentative records last and preserves their actual reasons and pair actions.
These ranked results are bounded suggestions. They carry no continuation,
cannot replace exact history pages and never populate a draft automatically.
For a single anchor, show at most three additional records supported only
by the same activity segment, time and similarity, then up to five tentative
leads. The owner can still read the full surrounding history.
A description in the organizer opens the reader for explicit selection.
Only active originals can enter drafts or receive pair feedback. Public find,
discover and nearby windows include retained originals by default. An explicit
active-only filter also excludes archived anchors.

Direct discovery resolves only links from the selected original. Rejections
between two candidates cannot suppress either of their links to that original.
The reader resolves manual and projected entities and active episode members
through the existing indexes. If a reverse lookup would exceed its working
set, each authorized batch probes the same direct memberships exactly.
The limit on resident links never limits results. SQLite transaction stamps
fence entity, episode and experience dependency changes separately from
the visibility revision used for owner feedback.

A confirmed experience contributes evidence only when every member is
active, authorized, uncorrected and eligible in the selected time, source
and connection scope. As in ordinary discovery, the explicitly selected
original is exempt from preview suppression. The complete group is checked
before applying inferred-pair rejections, comparing evidence or trimming
a display tier. Dividing the same inputs into different batches cannot
change the remaining reasons or the ordering of equally ranked peers.

When the owner opens one original, a pair of browser pages with titles
in different scripts can also appear as a semantic suggestion. Both pages
must belong to the same browser connection and profile, have a substantive
path without query parameters and rank as close neighbors of each other
above the local score background. Tiny windows and flat scores abstain.
This comparison can span sites and dates. It does not assert that the
pages are translations of each other. Description searches and proactive
topic suggestions do not use this extra link.

An active inferred neighbor advertises `can_reject` when L2 is available.
The `unrelated` action on `POST /api/timeline/revisit-feedback` records one
unordered pair of authorized IDs. It suppresses that inferred link in both
directions, including topic and update suggestions. Direct query matches,
stable object identity, confirmed membership and manual selections remain
available. Confirmation checks the actual supporting pairs again under the
write lock. Feedback history requires both originals to be readable. Undo
addresses exactly that pair and erasure of either original clears both rows.

`GET /api/timeline/events/{event_id}/around` locates the original and pages
through adjacent records. A scene can link to multiple verified experiences.
Adjacent records are never added to a selection by proximity alone.
Search responses identify a matching original with `focus_event_id`.
An independent title or note match has no linked original until a current
matching member is found. Paging keeps the first verified focus.
The list projects `latest_evidence` and ordered `chapter_titles` from
authorized members. `compact_title` omits repeated provider labels only
where the source is already visible. Original text remains available.
Detail accepts `focus_event_id`. Each `reading_sections` entry includes all
originals up to eight, otherwise the endpoints, two intermediate samples
and any linked member. The current `source_event_ids` determine membership
even when an update response omits the target from its preview.
Unassigned originals have a separate section. Evidence pages accept either
`chapter_id` or `unassigned=true`. An initial focus opens a window containing
that member. `previous_cursor` and `next_cursor` are bound to the selection
and revision. Subsequent requests use a cursor alone.
The reader can therefore open a record beyond the first evidence page
without fetching all earlier pages or inferring its chapter from time.

Experience images are a read projection. The list and detail expose optional
`cover_candidates`, and each reading section optionally exposes `images`.
Memory derives them from authorized, uncorrected members **before** sampling
the text. The original event ID, timestamp, source and optional location travel
with each locator. Source photos also bind the connection and object version.
Manual attachments must still belong to that entry and its current L1 projection.
Within each pool, prefer authored attachments, then order by event time and
stable event ID, deduplicating equal locators. No proximity search, model
request, additional evidence edge or durable asset is created by this read.

The desktop uses device-local, center/content-epoch and profile-scoped
presentation settings. A source needs explicit display consent for that
connection. Only match a saved choice against the current authorized pool,
never load a locator from preference storage. Changing a selection leaves
the annotation revision and independently uploaded cover untouched. Removing
an experience locally clears its selection. A source change invalidates the
reader and any open image, and returning to the window rechecks source images.

The protected timeline asset route supports a single `thumbnail://256/`,
`thumbnail://640/` or `thumbnail://1280/` (wide cover) prefix on the original reference. The gateway issues a
ticket for that exact descriptor. The service holds the source grant through
the in-memory transform, revalidates the binding and visibility after I/O and
does not persist the derivative. Decode failures return unavailable. The
reader requests original bytes only when opening a preview. Releasing the
last reader for a locator retires its cached and pending ticket.

With L2 disabled, authenticated experience, draft, organization, feedback
and suggestion requests return HTTP 503. History search and adjacent
originals remain available through L1, without experience previews.
The separate `POST /api/memory/search` endpoint also supports keyword
queries before core model selection. It keeps its own retrieval scopes
and ranking rules. Timeline uses the personal history reader for exact
originals and selection.

[Same-object suggestions](../backend/src/magi/timeline/experiences/suggestions.py)
use a connection-scoped canonical URL and browser profile with a visit ID,
a NetEase track update ID or a repository and GitHub issue or pull request
number. A track update establishes an observation, not a play count.
Shared directories, location and generic media titles remain available for
manual selection. Groups span at least two service-local dates with at most
14 days between adjacent observations and a total span of at most 90 days.
A unique ongoing target receives only the unsaved difference. Overlapping
targets require manual choice. Asking to see less suppresses the selected
observations in calendar suggestions. Dismissing them suppresses them in
both the calendar and the organizer. These choices can be undone separately.
The three-card cap applies to recommendations. Feedback history is paged
by decision in reverse order with a device-scoped continuation, so older
decisions remain independently reversible.
Supplying start, end and timezone on the suggestions read permits one
cross-day comparison. The anchors are the first and last offered sightings
of the same object or related topic in that window, on different local
dates. Continuation and related update offers are ineligible. Each side can include up to two originals before and
two after the anchor, within thirty minutes, the same local day and the
requested period. Suppressed and corrected originals are excluded. The
comparison is omitted if either anchor is unavailable. Only the offer's
own evidence can enter a draft. Reading nearby records changes no membership.
Calendar offers include only unsaved records inside the half-open viewport
and a count of other eligible dates' records. An explicit expansion during
draft creation reauthorizes the same complete group and includes those other
records. The identity and fingerprint cover the complete group in both cases.
Only the listed in-window observations receive calendar feedback. A draft
keeps its original feedback scope and exact offered set at confirmation.
Future observations, navigation and loading labels, bare profile headings
and browser titles with email addresses cannot establish a revisit. Within the
bounded discovery pool, ongoing stories and changing multi-day evidence rank
ahead of repeated identical visits.
Suppressed observations and members of hidden or completed experiences
are removed before computing date gaps. They cannot bridge separate groups.
Members of ongoing experiences may connect dates without being offered again.

[Cross-day topic suggestions](../backend/src/magi/timeline/experiences/topic_offers.py)
use the existing asynchronous calendar and organizer suggestion surfaces.
A local calendar read up to 32 days samples up to three originals per
bucket across at most 96 buckets. Memory applies owner, device and
withdrawal checks before the bucket limit. Samples exclude archives
because only active originals can enter a draft. Other reads sample the latest 240
authorized originals. All candidates must be current, uncorrected personal
records. Saved, excluded, suppressed and already offered originals drop
out before comparison. The cap remains three cards, with exact continuations
first and at most one related offer. No generated description, new
embedding, separate topic index or membership write occurs during a read.

A `topic` card links two to four unsaved observations from different
service-local dates, at least two hours and at most 90 days apart.
Every pair needs a direct Memory link scoring at least 0.78, supported
by two of shared terms, a shared entity and semantic similarity.
Browser pairs additionally require distinctive common content beyond
page templates. A site entity cannot corroborate a topic, and a single
shared word with high cosine cannot link distant browser pages by itself.
These observations can be reviewed side by side and
are separate from the summary-backed period filters.

For an explicitly opened ongoing experience, `related_update` offers up
to four later observations. Each needs a direct qualifying link to one of
the last 16 saved originals. Only the offered observations can enter a
draft. The target, authorization, suppression decisions and links are
checked again at confirmation against the original offer. A newly
discovered neighbor cannot silently enter the selection.

The independent `runtime_timeline_organization` module registers the
`timeline_organization` target when L1, L2 and the scheduler are available.
It runs every 30 seconds under the memory operation guard, including before
core model selection. Full-clear recovery holds registration.
Each tick consumes up to four pages of 250 L1 changes by
committed sequence. The index holds original IDs, occurrence times and
digested object identities. Progress and the batch commit together. A changed
governance fingerprint rebuilds the index. Status compares the last committed
sequence and policy with live history, including changes since the last tick.
When work remains, `running` also requires an enabled job, a registered
handler and a ready scheduler target. A missing, paused or unavailable
schedule returns `failed` with `scheduler_unavailable`. A manual refresh can
still complete the scan and restore `ready` without waiting for a tick.
The local owner's pending count is a sequence gap across all sources, not a
count of suggestions. Paired clients never receive that count. Browsing overlays one outstanding
page without writing and waits for catch-up when that page cannot cover the
gap. The initial scan considers up to 512 recent objects observed on multiple
local dates, in groups of 64. At least one observation must be in the selected
window. The index checks dates across the complete object before pagination.
Each offer contains at most 5,000 records, matching the selection limit. For
larger groups it retains the first record of each day and fills the remaining
slots with the newest records. Only the displayed selection can be saved.
Unselected records remain available for later additions. Every release
rechecks original access.
The optional [review worker](memory-system/reflection.md) processes one
explicit request per tick. No read, save or continuation invokes the model.

The desktop owns `/timeline/experiences`, its detail route and
`/timeline/drafts/:id`. Draft choices stay private. A blank title displays
the first eligible selected record until the user supplies a label.
Draft previews include the title correction status. Their
`source_event_count` counts selected additions after removing existing
and explicitly excluded members of the destination. The client checks
that destination again when it changes. The revision,
retry and withdrawal contracts are documented in
[structured cognition](memory-system/structured-cognition.md#confirmed-experiences).
The reason for retiring prior experience data and the operating procedure
are in [ADR-0006](timeline-experience-adr.md) and
[shared database cutover](persistence-and-migrations.md#experience-cutover-at-v68).

## Review Surface Product Contract

The timeline page is a personal review workspace, not a raw memory-debug panel.
Each viewport should help the user answer four questions:

- What happened during this time window?
- Which activities, state changes, or themes matter most?
- Which items are worth opening for evidence?
- Why did Magi make this interpretation, and can the user trust it?

The page must therefore separate user-facing interpretation from intermediate
memory artifacts. Raw L1 events, L2 assertions, L3 summaries, and L4 procedures
remain available as evidence, but the primary viewport should present a clear
overview first, then prioritized review units, then drill-down evidence.
For high-volume evidence sources, the primary viewport must prefer the compact
timeline summary produced by the host projection and reserve the full captured
text for evidence/detail contexts.

When the user confirms, rejects, or corrects a derived interpretation from the evidence
drawer, timeline should route that action back to the owning memory layer rather
than storing a timeline-local override. L2 assertion confirmation uses the
confirmation-only feedback API; rejection and editing use the governed correction
API so validation state, replacement assertions, and future snapshots stay aligned
with the user's correction.
Episode-backed review periods expose durable user label, note, and pin metadata
from L2 episodes; transient clusters remain read-only until they are promoted to
durable episodes.
For day navigation, Memory intersects current episode memberships with visible
original event IDs before clustering. The day uses this same intersection for
source icons, activity labels, record navigation and experience lookup. An
unrelated event inside the episode's time range retains its own transient
group. If membership cannot be read, show the originals in transient groups.
The experience and chapter lookup runs in batches.
Transient groups use their visible source events directly. A shared date or
time window never creates a link. Memory rechecks the full membership of each
match against the owner, requesting device, retained source scope and deletion
state, including records outside the displayed day. A failed check omits the
link. Only an existing chapter with a matching original can label a fragment.
The day viewport uses a compact reading surface: the selected date and a short,
expandable overview lead into chronological activity rows. Source artwork from
installed plugins appears beside each row and its evidence; semantic icons remain
available when artwork cannot be loaded. A day header never borrows one episode's
time range or experience status to describe the entire day.
Selection opens a wide evidence column when the content area can accommodate it;
narrower windows show a full-width detail view with a return action. Returning
restores list position and focus. Detail records paginate locally instead of
silently stopping at thirty, merge repeated page URLs, and show captured requests
as requests rather than pretending they are full assistant transcripts.
Existing experience and chapter links are lightweight metadata; independent
fragments do not display a prominent incomplete-state banner. Empty days
keep the same reading surface and expose the manual-entry action instead of
falling back to a dead-end placeholder. Manual notes remain user-authored
records. Adding one does not create or promote an experience.
Day and hour use the same note preview and deletion confirmation.
A failed note lookup has its own retry state. Historical quick entry
uses the day under review and requires an explicit time before saving.
Quick entry keeps its draft open until every selected image has uploaded or
the author has removed it. A failed upload can be retried individually.
Removing a weather chip while editing uses the same revision-checked save
as the text and attachments, producing one replacement memory projection.
Hiding an episode-backed review period invalidates the L2 episode only; timeline
must not delete member L1 source events unless a separate explicit forget action
requests source deletion.

Detailed execution plans, delivery sequencing, and temporary UI workups for the
review surface belong in `docs/dev/` rather than this root architecture
document.

Scheduled diaries use active and candidate episodes to find participating
members. The memory owner loads the exact readable L1 originals. Only current,
cognition-eligible members within the local half-open day can supply excerpts.
Episode times in the prompt come from those excerpts. Cached labels, topics,
entities and independent place hints cannot stand in for original evidence.
An empty selection skips generation.

The scheduler binds the `timeline_diary_narrative` adapter and its privacy
settings before collecting originals. Apply the
[memory model egress rules](memory-system/corrections.md) to each full row
before ranking, deduplication and truncation. A manual note also needs a
current, confirmed projection with model use enabled. Pending replacement,
deletion or explicit exclusion disqualifies it even for a local diary.
Only short episode tags, times and approved text appear in the prompt.

The input fingerprint covers the prompt, short episode IDs and the selected
source identities per episode. An unchanged day reuses its completed diary.
Changed evidence and explicit manual regeneration run the model again.
Diary generation releases the memory guard during inference. After model
admission, each dispatch, including JSON repair and rate-limit retries,
checks the current sources, clear epoch, adapter and privacy rules again.
Publication repeats those checks. A change cancels pending work. Withdrawal
cannot retract a request that has already left the host.

The temporal summary, its exact event links and the generated episode slices
publish in one memory transaction. A new diary replaces all three. A slice
can repeat evidence from anywhere in that prompt, so each slice belongs to
the complete diary. A response without a usable day recap cannot publish
slices. Paired devices must be able to read every source of the diary before
they can see generated slice text, including in standout titles. Missing
authorization leaves independently readable episodes and annotations intact.

Publication checks the selected manual notes again inside the summary write
transaction. In the opposite order, saving an exclusion, reserving a
replacement or requesting deletion makes the previous diary stale and
clears its generated slices in the same transaction. An interrupted cleanup
cannot leave that diary visible. Recovery can still use the old event links.

When deletion or an explicit model exclusion settles, the client invalidates
memory reads even if cleanup returned an error. The timeline drops the old
day immediately. Its normal refresh loads the new day and notes independently.

## Module Responsibilities

### `service.py` — TimelineService

Service facade coordinating the domain:

- `upsert_event()` — sends explicitly supplied relation candidates to the insight pipeline with the caller's edge allowlist
- `get_viewport()` — assembles scale-aware viewport response
- `get_context_bundle()` — assembles cross-layer detail payload

### `viewport_builder.py` — TimelineViewportBuilder

Day/hour reads load events from L1, summaries from L3, and assertions/episodes
from L2. These reads and the cover lookup run concurrently. Overlapping SELECTs
on the same local memory database share a connection within the viewport request.
Each request reads fresh rows. Week/month reads dispatch directly to
`period_review.py` without hydrating a complete period of raw events,
assertions, snapshots, episodes or reflections. The L1
owner aggregates visible-event counts by local day and source. The
exclusive cutoff is the earlier of now and the requested end. Unfiltered
reads with a history owner split each local day at noon and 18:00, using
the requested IANA timezone. Each provider call has at most 32 buckets,
each with up to three previews. SQLite and device-scoped reads interleave
sources within each bucket. Other providers retain their own ordering.
The filtered path uses day buckets. Counts cover the eligible range
independently of preview limits.

Memory owns the cross-tier read in `history_overview.py`. All windows of
one review share the same owner, high-water mark, governance checks and
archive revision. For a local owner without extra predicates or withdrawal
barriers, `event_search_v1` providers apply the owner and watermark to
`read_event_overview` before returning active counts and scored previews.
Paired devices, custom scopes, applicable withdrawal barriers and providers
without that capability require a governed page scan. The host visits the
requested archive interval once. A live ID masks its retained copy even
when the current row is unreadable or outside the interval.

The host combines counts by source, interleaves previews by source rank,
importance, occurrence time and ID, then reopens the selected originals.
Published summaries require readable, uncorrected lineage entirely inside
the elapsed interval. Checks fetch at most 100 original IDs together.
The top-level `coverage` reports incomplete original reads independently of
`period_review.summary_status`. Failed archive access can still leave verified
active records visible. Retained L1 originals contribute to the calendar even
when the active L3 store has no corresponding summary.

For unfiltered reads, Memory pages active experiences in sets of eight by
pinned status and latest non-excluded member in the elapsed interval.
It verifies full access and actual original timestamps. A saved story
can therefore appear even if no member made the ordinary preview sample.
Timeline presents eligible endpoints for up to one experience per week
or two per month. It may also show a distinct moment from the sampled
records, preferring manual notes, other observations and then user
conversation. The sample cannot establish frequency or personal preference.

Passive original previews exclude assistant replies and system/tool
material. Corrected and suppressed originals cannot serve as story
milestones, separate moments or comparison anchors. The date grid can
still show activity counts. Compact labels omit contact and link tokens.
Comparison windows and episode highlights load below the calendar.
A topic can filter only child periods with supporting summaries.

L3 reads use category and time-window filters in storage. Monthly reviews use
available contained week/day summaries when a month summary is missing; partial
cross-month weeks use only evidence inside the selected month. Full summaries
outside the selected window never describe the current period. Filtered reviews
use matching event previews rather than unrelated unfiltered summaries. There
is no persistent review cache or synchronous model generation on this path;
new reads immediately reflect event visibility and active-summary governance.

Day/hour clustering uses these gaps (the cluster helper also supports broader
gaps for non-viewport callers):

| Scale | Clustering gap | Typical window |
|-------|---------------|----------------|
| hour  | 60 seconds    | 1 hour         |
| day   | 5 minutes     | 24 hours       |
| week  | 1 hour        | 7 days         |
| month | 4 hours       | 30 days        |

For day scale, durable L2 episodes are preferred over transient clusters when
available. Uncovered events fall back to gap-based transient clustering. Both
stored `metadata_json` and timeline-owned in-memory metadata provide the neutral
activity snapshot at their read boundary.

`TimelineViewportBuilder` owns viewport orchestration only. Presentation-specific
derivations live in smaller timeline-owned helpers: `viewport_clusters.py`
enriches cluster display fields, `viewport_overview.py` builds the overview
card, `viewport_state_summary.py` builds the compact state summary, and
`viewport_i18n.py` centralizes viewport localization helpers.

### `cluster_builder.py` — TimelineClusterBuilder

Groups events into activity blocks using gap-based splitting and thematic matching (shared entities/tags). Supports two modes:

- transient clustering for events not covered by durable episodes
- episode-backed clusters that reuse L2 episode boundaries

### `state_band_builder.py` — TimelineStateBandBuilder

Synthesizes emotional state from L2 and L3 data. Tone-to-valence mapping:

- positive: 0.75, warm: 0.65, steady: 0.35, neutral: 0.0
- cool: −0.25, low: −0.45, tense: −0.5, anxious: −0.6

Detects state transitions where stress changes ≥ 0.25 and emits shift markers.

### `query_interpreter.py` — TimelineQueryInterpreter

Parses natural language queries into structured constraints:

- time hints: "last week", "today", "yesterday"
- mood hints: warm, tense, low, anxious
- activity hints: game, coding, chat

Returns `TimelineQueryInterpretation` with residual terms and search filters.

### `insight_pipeline.py` — TimelineInsightPipeline

Extracts user graph relations from timeline events. Normalizes to a whitelisted relation set (LIKES, DISLIKES, CARES_ABOUT, INTERACTED_WITH, VISITED, PURCHASED, VIEWED, CREATED, CAPTURED, OWNS, MENTIONED, RELATED_TO). Writes edges to L2 knowledge graph with evidence provenance.

### `context_bundle_builder.py` — TimelineContextBundleBuilder

Assembles rich detail payloads anchored by event or cluster. Pulls data across L1, L2, L3, L4, and chat. Episode-backed anchors fetch all member events and relationships.

### `retention.py`

Tags timeline events with retention metadata for downstream compaction or archival policies.

### `lifecycle.py`

Bootstrap lifecycle module for timeline domain initialization.

## API Surface

```
GET  /timeline/viewport
     ?scale=month|week|day|hour
     &start=<unix_ts>&end=<unix_ts>
     &query=<natural_language>
     &timezone=<tz>&focus=<unix_ts>
     → TimelineViewportResponse

GET  /timeline/context/{anchor_id}
     → TimelineContextBundle (or 404)

POST /timeline/context
POST /timeline/find
GET  /timeline/events/{event_id}/around
POST /timeline/album
POST /timeline/album/imports
POST /timeline/album/review
POST /timeline/album/review/cancel
POST /timeline/album/edition
POST /timeline/keeps
GET  /timeline/suggestions
POST /timeline/revisit-feedback
GET, POST /timeline/organization
GET, POST /timeline/drafts
GET, PATCH, DELETE /timeline/drafts/{draft_id}
POST /timeline/drafts/{draft_id}/cover
POST /timeline/drafts/{draft_id}/commit
GET  /timeline/experiences
GET, PATCH /timeline/experiences/{experience_id}
GET  /timeline/experiences/{experience_id}/evidence
POST /timeline/experiences/apply
POST /timeline/experiences/{experience_id}/cover
POST /timeline/experiences/{experience_id}/review
```

## Frontend Components

The timeline page renders a scale-specific review surface:

| Scale | Components |
|-------|-----------|
| month | ReviewDatePicker + MonthReader (one selection and direct week/day navigation) |
| week  | ReviewDatePicker + PeriodReviewReader (themes, seven days, highlights) |
| day   | ReviewDatePicker + DaySceneReader + EvidenceReader |
| hour  | HourDetail |

Key components:

- `TimelinePage` — request ownership, scale dispatch, and drill-down history
- `AppTitleBar` — scale and search controls
- `ReviewDatePicker` — date heading, calendar selection, and previous/next navigation
- `PeriodReviewReader` and `PeriodMoments` — weekly calendar, comparisons and saved experiences
- `MonthReader` — a local reading, optional single-use selector and an opt-in two-selection trial
- `DaySceneReader` — chronological activities with readable labels and source artwork
- `EvidenceReader` — wide activity/evidence reading surface
- `HourDetail` — individual evidence with timestamps
- `NearbyMoments` — recenterable local context for an original
- `HistoryReader` — search, coverage and explicit multi-query selection
- `ExperienceReading` — chapter previews, selected original and independent expansion
- `SourceIconProvider` — installed plugin artwork shared across the review surface

The main viewport must not render one row per state band as primary content.
Digest generation remains a separate
capability and should not be treated as a prerequisite for the core review
surface.

The permanent calendar sidebar is removed. Date selection lives in the heading;
month/week/day share a compact reading surface and source artwork. Monthly rows
show day numbers by week, weekly rows show weekday/date, and daily activities show times.
Month → week → day navigation retains breadcrumbs, scroll position, and focus.
Changing scale keeps the reading moment separate from the period start.
The shell remembers calendar navigation and collection geometry in memory.
The collection reloads the saved filter and page depth with new cursors.
No titles, note bodies or original records are cached for this navigation.
Return navigation resolves an original or episode by identity against fresh
authorized data. If the target disappeared, the reader reports it. Manual
entry bodies are fetched for day and hour views only. Week
highlights are a separate bounded read. The desktop month calls the album
endpoint directly. It does not also request a viewport, generated diary,
highlights or suggestions. Its date grid is available even on a failed
read. Superseded viewport requests
are aborted, and stale responses cannot replace the active period.

## Dependency Rules

Timeline (L13) may depend on:

- memory (L7) for L1 events, L2 assertions/episodes/edges, L3 summaries, L4 procedures
- awareness (L10) for `SourceOutput` contracts (input only)
- config (L2) for runtime settings
- core (L1) for infrastructure

Timeline must not depend on:

- agent runtime (L12)
- external services (L14)
- transport (L15)

Sources (L10) must not depend on timeline. Source ingestion publishes
committed event notifications. Timeline obtains the events shown in a viewport
through memory's read interfaces.

### Storage ownership

`TimelineService` receives a `TimelineCoverRepository`; database rows are converted
to `TimelineCoverPreference` by `timeline/persistence/sqlite_cover.py`. The service
and HTTP router do not construct database adapters or read another module's database
path. Runtime composition binds the service once and the API receives that instance.
The preference schema is migration-owned (`memory_shared` revision `v59`); it still
shares the default structured database, without runtime DDL.

Private image visibility is checked through each owner's contract: memory checks
manual entries, experiences and drafts through `AssetReferenceRepository`, while
timeline checks its own cover references. Timeline never joins or inspects memory
tables. Mood calendar reads and the aggregate scheduler share the injected
`DailyMoodRepository`. These contracts can be implemented without a SQLite path.
