# Profiles and portraits

[Memory System Design](../memory-system-design.md)

[Graph rule profiles](../../backend/src/magi/memory/l2/assertions/graph_rule_profiles.py) map eligible predicates and source types to trait rules. The derived assertion evaluator applies those rules to the available observations.

`user_profile_projection` in `memory.db` is the product-facing read model for the
local user profile. It is rebuilt from current L2 profile assertions, records
field sources/conflicts, and derives deterministic fields such as `birth_year`
and `age_years` from `identity.birth_date`. Settings writes are user-authored
evidence: they create an L1 audit event, write confirmed L2 profile assertions,
and then refresh the profile projection and self-portrait projection together.
`natural_summary` is reserved for retained factual descriptions or grounded user
wording, including time and conditions. Settings producers leave it empty when
the structured field already carries the fact; operational diagnostics never
belong in this field. Pending-review edits accept only the semantic value and
reject externally supplied summaries. A changed value invalidates its derived
wording, while an unchanged value preserves it.
Product code and prompt assembly should read the projection first and fall back
to raw L2 assertions only when the projection does not yet exist.
The profile row persists the newest consumed Assertion timestamp and the exact
Assertion IDs used by selected fields and conflicts. Reads compare those inputs,
the subject revision, and the memory clear generation before reusing the row;
ordinary Assertion writes therefore do not depend on a correction revision bump
to invalidate the profile. Assertion-driven refresh always rebuilds Profile
before Portrait so the portrait cannot consume a known-stale profile row.

Protected profile fields use versioned assertions and correction history for
historical reads. Snapshot rebuilds omit their before/after values from trait
evolution, so a corrected name cannot reappear as an ungoverned history entry.

`user_portrait_projection` is the product-facing self-portrait read model for
the local user. It is not an authority over L2 facts. It packages L2 assertions,
explicit profile fields, and governed Assertion review state into a stable `world/review/recent`
page model plus a short `prompt_summary` for main-chat context injection. Raw
graph edges and ToM snapshots do not enter this projection directly because they
lack the assertion-level retention decision. Prompt assembly must use that
human-readable summary when available and must not dump
raw preference dictionaries, internal assertion keys, source tiers, or affinity
metadata into the main model prompt. Clearing L2 cognition artifacts must also
clear profile and portrait projections so local re-imports do not keep stale
user-understanding caches. The four-line prompt budget reserves the admitted
work/communication summary and up to two current Goal lines before filling the
remaining space with other portrait facts. Qualified communication preferences
and explicit addressing prohibitions therefore survive a busy profile with two
active goals. This priority changes the portrait prompt contract and invalidates
older cached summaries; it does not loosen assertion admission rules.
For scoped chat, the cache holds the authorized communication summary,
including the original conditions on advice. Prompt assembly and pre-dispatch
verification use the same summary and evidence revision. A new question
can satisfy a condition without editing, suppressing, or rewriting the fact.

Assertion lists, dashboard candidates, pre-materialization review proposals,
public recall results, correction results/history, and assertion-backed portraits
share the host-owned fact display read model in `l2/assertion_display.py`.
The desktop gateway forwards assertion and relationship lists, snapshot lists,
and individual ToM snapshot reads to their Python read models over authenticated
IPC. It has no native SQLite implementation for these paths: full fact projection,
canonical endpoint names, visibility filtering, and snapshot revision/generation
invalidation must reach the product through the same owner.
`render_assertion_fact` returns a typed description and its completeness, without
UI placeholders or a prompt-admission decision. The owning read boundary chooses
`SummaryPolicy.RETAINED` or `STRUCTURED_ONLY`; correction history explicitly
chooses the latter instead of erasing an input field to signal privacy policy.
Permitted retained wording preserves the factual description or grounded original
words. When it is absent, deterministic rendering uses the existing semantic route descriptors and
batched authoritative entity names. Missing subjects or targets are stated as
unresolved, and unsupported incomplete facts receive an explicit unavailable
description. Entity IDs are never converted into guessed names. Scoped or recent
wording remains part of the fact, independent of lifecycle or confidence labels.
The display operation is read-only and makes no model calls.
Retained wording that contains an explicitly linked subject or entity-object ID
is unavailable rather than complete. This check follows reference roles, not ID
prefixes or regular expressions, and does not reject a legitimate literal value.
Invalid retained wording is not replaced with a sentence derived from retention
scope: a `recent` lifecycle does not prove that the source said "recently".
The controlled summary recovery procedure in Persistence & Migrations regenerates
affected wording from immutable Claims without rerunning extraction or promotion.
Literal value decoding follows the owning field contract: disallowed forms of
address permit a single Claim literal or the string list written by Personal
Profile. Other literal text is not interpreted as JSON based on its appearance.
This read conversion never changes the canonical value submitted by an editor.

The API retains `trait_value`, target identity, evidence, temporal scope and
lifecycle unchanged. The required `display_text` and `display_status`
(`complete`, `partial`, or `unavailable`) distinguish an incomplete fact from a
missing projection contract; completeness is not confidence or confirmation.
The frontend rejects absent, empty or invalid projection fields instead of
falling back to a raw summary or value. `entity_name`, `target_entity_name`, and
`value_options` are presentation fields. The frontend shares one fact adapter
across lists, details, pending lanes and correction surfaces; it does not rebuild
sentences from enum values. Portrait items retain `correction_value`,
`correction_trait_name` and `correction_value_options` separately from their text.
About You identifies confirmed manual corrections with no event links by
their correction provenance and last update date. It never shows private
correction notes as portrait facts. A missing target remains incomplete.
The page offers to focus a separate user-authored record without replacing
the existing draft or silently binding the new record to an ambiguous target.
Distinct assertions keep their own identity even when their semantic value or
unresolved description is identical. Correction history renders each immutable
version from its permitted structured fields and the existing forgetting filters;
it never re-exposes historical free-text summaries or borrows the currently
selected record's description. Assertion list search and its matching count also
resolve authoritative subject and target names, so a corrected fact remains
findable by its object when its previous summary has been invalidated.
This display rule does not make review Assertions prompt
facts. Only independently grounded interest and preference Claims may use the tentative path.
Profile-conflict notifications use this same structured fact renderer. Their
read projection rebuilds both sides from the retained assertions, so previously
stored enum-based titles and bodies do not bypass the display contract. Missing,
expired or forgotten sides remain unavailable; copied source summaries are not
restored through notifications. Notification resolution payloads and suppression
rules retain their existing ownership. The dismissed-suggestion read projection
uses the localized review title for profile conflicts, including already stored
dismissals, so the restore list does not expose an old internal trait name.
L2 retrieval owns both the retained-reference lookup and maintenance scan for
shadow conflicts. These operations share the same live-side and slot-pairing
rules, including expiry and forgetting, and read both sides in one transaction.
The notification projection consumes those pairs with an explicit
`STRUCTURED_ONLY` summary policy; neither it nor notification creation owns a
second SQL query or lifecycle exclusion list. Stored references are resolved
exactly, while new scans select the latest live authority in the existing slot.
Portrait wording and prompt selection are deterministic host logic. There is no
optional portrait LLM post-processor in the runtime path. Product items and prompt
inputs are separate projections of the same admitted facts. Prompt inputs carry
only complete descriptions, never UI items or unavailable/unresolved display
messages; the existing source ordering, line budgets, scope and tentative-Claim
admission rules still apply. A transient freshness,
input, or rebuild failure retains the last successfully persisted projection and
marks the product response stale; when no successful row exists, the product
returns unavailable/omits prompt context and does not persist an empty projection.
Prompt fallback additionally requires the current persisted prompt contract, so
an older cache cannot inject sentences assembled from UI placeholders. A valid
current-contract cache keeps the same last-good behavior on transient failures.
Prompt contract v2 additionally excludes unverified entity reference text. Every
assertion-backed world, review and recent item carries a signature of its shared
fact description and completeness. Freshness compares all of these signatures,
including items outside the prompt line budget, so a stale page description
cannot survive merely because the prompt omitted that item.
Only a successful dependency read whose real result is empty may materialize an
empty profile or portrait. Projection failures are logged with projection kind,
stage, cache-retention decision, user ID, and error type without evidence text.

Portrait projection is a qualification layer above raw assertions. Assertion
promotion owns evidence thresholds and retention; portrait projection consumes
that decision instead of reimplementing source-specific thresholds. Assertions
with `stable` or `persistent` temporal scope may enter `world` when their family
and trait semantics match. Assertions with short-lived or `recent` temporal
scope enter `recent`, while unresolved durable candidates enter `review`. Tool,
device, app, browser, and place names are inventory signals by default: they can
support a higher-level project,
preference, or collaboration-style assertion, but they must not enter the
portrait world as raw profile items. Assertions that fail this gate can remain
L2 facts, review material, or recent clues, but they must not enter `world` or
`prompt_summary`.
The product-facing portrait world uses four stable groups: identity facts,
long-running work, preferences/interests, and collaboration style. Graph
relationships become visible only after graph-to-assertion promotion has produced
a governed recent or durable assertion.
`goal_profile` is always recent context, never portrait world or ToM core-trait
material. The portrait renders a current goal from its literal Claim target as
`近期计划：<target>` and may carry that deterministic line into the bounded
prompt summary without allowing model wording to replace it. When the assertion
expires or disappears, or when a newer Claim route or projection outcome changes
its eligibility, the cached portrait is stale and must rebuild so an obsolete
plan is not retained.
Historical goals whose source time cannot establish currentness remain governed
pending reviews. The product may let the user select and confirm several such
plans together, but each selection resolves through the ordinary versioned
review contract and becomes user-feedback authority. Unselected plans remain
pending for later; omission from a batch is never interpreted as rejection.
The self-portrait API returns this grouped projection directly. It does not
return a second raw-observation shape, and the frontend must not reclassify
assertions or graph material with its own policy.
The materialized portrait has one current shape and no compatibility reader.
Its persisted `prompt_contract_version` records whether prompt generation met
the current fact-input contract. A mismatched version invalidates the cache and
requires rebuilding; it never selects an older rendering path. Migration marks
existing rows unqualified without altering their source assertions or evidence.
Materialized portrait rows are cacheable, not permanently authoritative: reads
and prompt assembly must rebuild them when newer profile or assertion inputs
exist. User feedback or correction on a user assertion
should enqueue a debounced portrait projection refresh after the assertion
update succeeds. The delay is controlled by
`agent.memory.l2.portrait_projection_refresh_delay_seconds`, and multiple
assertion changes for the same user within that window are coalesced. The first change
starts the window. Changes during an active refresh schedule one follow-up refresh.
Each window uses the current validated delay. A failed settings read is logged
and skips that window. The next change can schedule a new refresh.

Bootstrap is only responsible for injecting the first assistant opening for a
persona. After that opening is persisted, all profile extraction returns to the
normal chat -> L1 -> L2 pipeline; bootstrap must not own a separate user-profile
extraction path. The first opening may use only the governed portrait prompt
summary; it must not sample raw imported L1 events or source summaries directly.
If onboarding begins the first real chat with a user-authored answer instead,
that answer is persisted as an ordinary chat message and follows the same L1 and
L2 pipeline. Its first-context marker may select narrower extraction guidance,
batch it promptly, suppress one-turn episode or relationship derivation, and
consume the persona's one-shot opening state, but it must not create a parallel
profile write path. Empty or low-signal extraction is a valid outcome and must
not be presented as a successful durable memory.
For a validated preferred-name question, extraction distinguishes offering a
nickname (including a polite request) from asking about a name. Only the user's
answer supplies evidence. An offer establishes a form of address, not a legal
name. The usual assertion, scope and exact-evidence checks still apply.
Recent portrait lines remain tentative, while durable lines have already passed
the normal assertion promotion boundary. A completed source backfill triggers
the L2 derive task. Graph-derived assertions use the span of their original
observations on first write. A change to the derived fields or supporting
evidence enqueues the same debounced portrait refresh used by ordinary assertion changes. This keeps
cold-start personalization timely without creating a second profile pipeline.

Periodic assertion reconciliation advances a numeric entity-scan cursor across
bounded runs. Equal timestamps do not skip entities. A stale check updates the
assertion and rebuilds its snapshot only when evidence changes its derived state,
confidence, or validation time.

The active form of address is a global, durable field. A tentative address stays
in review, and a recent suggestion cannot set the display name. Portrait prompt
contract v4 presents the active address once in identity, with the originating
Assertion and event references attached to the editable field. The communication
dictionary and the same Assertion must not add extra copies in working style.

Portrait prompt contract v5 excludes tentative identity and communication Claims
even when their associated Assertion is still in review. Only interest and
preference Claims can enter the provisional self-report lines. Temporary
instructions and unconfirmed protected fields cannot set the user profile or
direct future replies. Repetition alone does not promote a protected tentative
field. Explicit standing communication instructions and manual confirmations
use the governed stable field. A forbidden address cannot become the fallback
display name through the user's real name.
