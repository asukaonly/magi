# Entity extraction and resolution

[Memory System Design](../memory-system-design.md)

## L2 Semantic Extraction Boundary (2026-09-07)

Phase 1 remains the semantic interpreter. Each model candidate supplies a closed
`assertion_mode` (`asserted`, `quoted`, `hypothetical`, `conditional`, `question`,
`request`, or `uncertain`), fact kind, linguistic time cue, polarity, evidence
quote, and bounded context references. Only `asserted` propositions proceed to
the grounded Claim ledger. Missing modes, invalid typed cues, unsupported
conditions, and uncertain propositions remain source text in L1 with rejection
diagnostics; they are not silently generalized. Negative asserted Claims follow
the bounded preference-exclusion contract above; negative Claims outside that
contract remain deferred by the scoped-exclusion policy.

Literal Claims retain the extracted value and the complete source surface separately.
A shared deterministic typed-scalar normalizer compares dates and integers across
spelling formats and produces canonical projection values. It never fills a missing
year, truncates a larger number, or substitutes an unsupported scalar.

The host checks types, source ownership, exact source occurrences, structural
Markdown exclusions, current-window support, immediate antecedent identities,
entity/catalog identity, source permissions, target routes, lifecycle, correction,
and forgetting. It does not rescan natural-language clauses to turn a preference
into an episode, reinterpret a valid time cue, or reject an extracted preference
because nearby words look interrogative. Inline natural-language quotation,
hypothesis, conditional meaning, and confirmation semantics belong to extraction.
The Markdown parser enforces explicit document structure (code, blockquotes,
frontmatter, and transcript protocol roles). Ordinary labels, name-like strings,
inline quotation marks, and reporting verbs do not establish authorship; prose
attribution belongs to the same semantic extraction contract.

Before persistence, the host submits all model-proposed self Claims
(`user:self` or the canonical self entity reference) for one bounded authorship
and entailment review per extraction batch. A high confidence score, a direct
citation or an apparently ordinary activity does not establish who acted.
This also covers batches containing only such self Claims, which cost one
additional background call. Empty and third-party-only batches need none.
The default reviewer uses the auxiliary model with thinking disabled.
`agent.memory.l2.strict_core_self_report_review` selects the core reviewer
with reasoning allowed. Each receiving adapter still checks source permissions.

The reviewer sees complete eligible messages with their source roles, the
proposed proposition including polarity and only the cited, bounded antecedents.
The host withholds the extractor's confidence, fact kind and temporal cue.
For an attitude, the reviewer independently judges the scope of the user's
stance under the [grounded Claims contract](grounded-claims.md).
Only a `supported` verdict with a sufficient scope where applicable survives.
A reviewer can reject a proposal and cannot create, rewrite or promote it.
Missing, duplicate or invalid decisions fail response validation. If the
normal format retry also fails, the job fails without unreviewed writes.
Grounding, correction, source governance and assertion lifecycle checks remain
independent.

This review specifically separates the real user from first-person translation,
rewriting, roleplay, quoted speech, and assistant guesses. Disputing an attribution
asserts neither the attributed fact nor its opposite. An explicit requested form
of address remains a self-report; a partial confirmation authorizes only the
confirmed clause. The extraction prompt also displays the host-selected authored
prose spans when structural quotes/code are present. Excluded structural content
is omitted from the extraction prompt; the frozen full text remains intact for
semantic review, grounding and evidence offsets. Separate spans are not joined
into synthetic sentences.

This boundary does not make model output infallible. Exact substring support and
typed modes establish traceability and an explicit contract; they do not prove
entailment or correct speaker interpretation. Semantic quality is measured with
real-provider cases for mixed questions, unconventional preference wording,
requests expressing preferences, quoted/hypothetical statements, negation, and
one-off experiences. Scripted transports verify contract handling, persistence,
correction, forgetting, and retrieval, not model semantic accuracy.

Extractor contract 13 identifies the reviewed self-report extraction path.
Existing immutable Claims and user-governed corrections are not rewritten by an
upgrade. Re-extraction must use the durable source-event projection workflow and
its active source/deletion/lease barriers; route-only replay cannot repair a
previously mistranslated Claim body. No automatic bulk repair of live memory is
performed by this change.

The opt-in authorship suite uses the auxiliary extraction model and core review
model from an explicitly selected runtime LLM configuration. It covers four conversation source profiles, both
positive recall and false attribution, recorded live-model errors, and isolated
Claim/assertion/portrait persistence. It reads credentials from that file but
never reads conversation history or writes the user's runtime memory. Run from
the repository root:

```sh
MAGI_LIVE_LLM_CONFIG=/absolute/path/to/llm.yaml \
MAGI_LIVE_REPORT_DIR=/tmp/magi-authorship-results \
PYTHONPATH=backend/src:sdk/src python -m pytest \
  backend/tests/memory/l2/test_live_self_report_authorship.py -q -n 4
```

Without the explicit configuration the live suite is skipped. Reports contain
only synthetic inputs/results, model identity and token usage, never credentials.
These are bounded regression cases, not a population-level accuracy guarantee;
the second semantic judgment can also make mistakes. Ordinary offline tests replay
provider outputs to verify rejection, failure handling and persistence boundaries.


## Ordered entity extraction contract (2026-09-08)

`l2/entity_types.py` owns the ordered type definitions, boundaries, examples,
aliases, labels, and structured-source applicability. Phase 1 renders its type
instructions from this registry. Brand identities and named service offerings
are distinct from organizations, software and products; `service` no longer
normalizes to `software`. Five source-state categories remain registered but
are only reused from source-owned identities during free-form extraction.

Names and type compatibility are candidate signals, never identity proof.
Ambiguous existing referents must not be arbitrarily assigned or silently
reclassified. Extractor contract 8 combines the revised entity instructions with
the source-name extraction contract.

Single and batch disambiguation request closed JSON objects. The provider bridge checks the decision fields and types, including a mention key on each batch row. Display and merge hints may be omitted. Confidence must be between zero and one and is required for a match or a new candidate. Matching still requires sufficient confidence and an identifier from the candidates disclosed for that mention. A format retry does not relax either check.

The system prefix contains stable instructions only. JSON format-retry feedback
is appended to the dynamic request, leaving the cacheable system unchanged.
Request-local E/C labels identify evidence and antecedents; the host restores
durable event IDs only in reference fields before grounding. Source text is
never transformed by reference encoding. Cross-session context does not expose
its session UUID. Captured temporal anchors remain available for temporal
interpretation; removing them requires historical/timezone semantic validation.


## Catalog identity resolution (2026-09-08)

All persisted entity references are opaque. Ingestion and graph/assertion writes
never rewrite an ID prefix to match a proposed category. Workers, snapshots,
and episode hints read current categories from the catalog. Episode previews
preserve each requested reference and resolve names and categories together
through catalog redirects. They omit unresolved identities. A catalog read
failure must remain distinguishable from a successful empty result. An explicit model
reference must exist; it cannot mint a catalog ID. Existing catalog identity
and classification are preserved during ordinary extraction. A stale cache
entry cannot recreate a missing identity. Only an approved new entity receives
a host allocation, keyed by the projection decision for idempotent replay.

In a private chat, exact or current fact lookup checks shared person names
before candidate pruning. Only introductions supported by user-authored text
inside the same session, source, date, owner and model-visibility restrictions
can participate. If two identities share a name, every mention must be covered
by a unique, more specific published name. A narrower tool rewrite cannot
supply a missing qualifier. A search can still list matching, authorized
introductions. Their identities remain unresolved. The answer and action
context carries a clarification request with no candidate facts, linked
context or assets. The lookup does not expand to live sources.
Explicit enumeration and historical dialogue follow their own retrieval modes.
This check does not infer identities from strings in unlinked records.
Ordinary chat also rechecks any introductions included in working context
before dispatch.

Phase 1 recalls relevant catalog candidates with aliases and bounded original
source context. A batch sends identical event text once and groups the mentions
that use it. Each mention supplies one current sentence label. The host binds
its surface, aliases, structured hints and disambiguation context to the cited
source. It rechecks the text, authorship, owner and session before resolution.
Namesakes in other sentences, including another declaration of a nickname,
cannot supply identity proposals. A profile literal keeps its own span and
does not exclude the same spelling in independent evidence. Only a Claim
from the same sentence can lower the allocation threshold for a mention.
Single and multiple mentions use the same resolution entry point and decision
checks. Only keys sent to the current recipient may receive a match or a
new-identity decision. Undisclosed and omitted mentions remain unresolved.
Supplemental resolution permits cross-type candidates and
applies validated matches to concrete entities as well as concepts. A returned
ID must belong to the supplied candidate set. Explicitly distinct objects—and
concrete grounded mentions with no competing catalog candidates and no invalid
explicit ID—may allocate independent opaque identities; unresolved ambiguity
does not. Claim-referenced grounded entities may allocate with moderate
confidence while unreferenced standalone mentions retain the stricter high-confidence
threshold. Display names and categories are not allocation keys, even for two homonyms in the same
event. Resolution memoization is scoped to evidence and the individual local
mention, never a global name-to-object binding. Subsequent extraction resolves
against catalog evidence instead of reproducing an ID from text. Host allocation
keys bind each projection attempt and local mention to its allocated ID, so retries
reuse the allocation without merging a different same-named decision. These
bindings share the durable source-binding ledger and its forgetting barriers.

The name/type mergeability whitelist and automatic alias shortcut are removed.
Maintenance reports same-name identity-review candidates instead of merging
them by popularity or category. The governed merge primitive retains its
transactional graph/assertion/correction/forget rekey responsibilities.


## Explicit entity classification and identity changes (2026-09-08)

`EntityIdentityService` owns type reviews, identity previews and explicit merge
commands. Ordinary extraction preserves the catalog type and records a versioned,
evidence-backed proposal when its observed type differs. Rejecting a proposal is
a retained user decision; replaying model output does not reopen it. Forgotten
source events are removed from proposal support, and unsupported reviews disappear.

A type correction retains the entity ID. A merge retains the selected survivor,
flattens durable redirects, and moves source bindings and replay barriers. Source
keys are hashed and scoped by producer; new source identities do not include the
type. The v52 upgrade recovers existing source-key bindings from exact retained L1
source hints without renaming entities or inferring identity from display labels.
It does not rewrite immutable Claims or automatically merge old duplicate rows.
Missing redirect targets and explicitly forgotten identities cannot recreate catalog
rows. A source binding whose derived catalog row was lost by routine cleanup can
be repaired in place only by its exact deterministic producer ID, with current
queue-issued projection leases and nonempty, unblocked source evidence. Unknown
allocations, redirected identities, classification reviews and prior identity
operations remain closed to reconstruction; names and model classification never
prove a lost identity. Repairs preserve the existing binding and original ID.

Revision v57 separates explicit entity erasure into content-free identity tombstones,
including direct catalog forgetting, and backfills retained entity-forget operations
and missing redirect endpoints. Ordinary maintenance preserves source bindings,
identity decisions and reviews, pending publications, and retained Claim references.
Forgetting a source event still removes unsupported private catalog text: that old
evidence cannot rebuild it, while new independent evidence may relearn an otherwise
ungoverned producer identity. Explicit entity forgetting bars that same identity even
with new evidence; full memory clear removes this barrier. Backups, restore and readable
exports retain the tombstones. Non-repairable identities terminate their current
projection attempt with a content-free reason, and remain eligible for explicit retry
after the underlying governance issue is resolved. A nonempty source set already
fully blocked by forgetting remains an acknowledged no-op, so one erased entity
cannot fail unrelated work in the same batch. Empty or partly unblocked evidence
does not bypass the identity tombstone. No upgrade starts model calls or bulk
replays; recovery uses the existing bounded projection queue.

Previews are read-only and fingerprint the affected rows, correction history and
forgetting barriers. Apply recomputes that fingerprint under one write transaction;
stale previews fail with 409. A request ID identifies exactly one immutable command.
Catalog changes, graph/assertion governance rekeys, versioned Claim references,
source-link outbox revisions, audit and derivation jobs commit together. Existing
correction-lineage revert blocks remain effective; entity merges do not promise a
blind inverse operation. The audit retains IDs, type transitions and counts, not
source quotes or display names.

Identity operations also own derivation jobs alongside assertion/relationship
corrections. Every job has exactly one owner. Snapshot, profile, portrait and L3
rebuilds retain subject revisions and profile-before-portrait ordering. All current
extraction batches are fenced and requeued after a user identity decision because
an in-flight candidate set may predate its first recorded mention. This conservative
retry is limited to explicit identity changes; it does not reset unrelated completed
projections. L1 entity links are republished through the existing versioned outbox,
including unrelated members of superseded atomic batches. Full memory clear removes
identity governance and source bindings; exports retain them for inspection.

The authenticated memory API exposes `/l2/entities/changes/preview`,
`/l2/entities/changes/apply`, `/l2/entities/reviews`, review rejection and
`/l2/entities/identity-audit`. Historical homonyms are review candidates, not confirmed
duplicates. Misinterpreted historical Claim bodies still require explicit source
re-extraction through the existing lease, correction and forgetting protections.


Maintenance resolves dangling graph and assertion references only through confirmed
durable identity redirects. Source-backed catalog reconstruction is the separate,
lease-fenced repair described above; maintenance never invents a missing identity. ID prefix, name spelling, mention count, and substring hits in evidence
never authorize a repair. Source hints without a producer key receive event-local,
ordinal identities; replay bindings retain their original ID even when a later
classification differs. The source adapter should provide a stable object key
when it can establish identity across events. The retired global name/type hash
and concept-specific identity shortcut are no longer runtime paths.

For externally authored `EXTERNAL_ACTIVITY` events, L2 validates structured hint
names and types before writing catalog entries or adding Phase 1 context. A
clean endpoint referenced by an admissible graph hint on the same event can
materialize. A passive graph reference needs a producer ID, a matching source
key or a declared content role. Repeating an unclassified display label in
both hint arrays provides no additional evidence. An unreferenced hint needs an explicit source profile opt-in
(`materialize_unreferenced_entity_hints: true`). Explicit navigation, page
title, search, task and UI roles exclude an object from eager admission. URLs
and query strings remain ineligible even when hidden behind a clean source key.
A notification prefix on an unclassified passive title defers it to extraction.
A declared work can start with a parenthesized number. Punctuation and title
length within the shared storage limit cannot determine the referent.
The original L1 content and metadata remain available as evidence.

`resolve_extraction_profile` prepends passive-activity guidance to both default
and plugin profiles. Phase 1 can extract grounded referents from the
original text, including platforms as software and named creative works as
media. User-authored extraction and grounded model results continue to use the
language-independent shape contract in `valid_entity_name()`.

The management entity drawer exposes classification correction and identity merge.
In Developer Mode, **Manage Memory → Manual Maintenance** groups classification
proposals by stable entity ID before counting and pagination. The classification
panel sits above the historical namesake audit. Each row shows the current and
suggested types and can expand to show source evidence. Accepting opens an impact
preview. When several types are proposed, the operator selects one first.
Accepting one closes its competing proposals in the same transaction. Matching
display names alone never establish identity.

Operators can keep the current classification for one group or for all groups on
the visible page. `POST /l2/entities/reviews/keep-batch` validates every group
fingerprint in one write transaction, then rejects all pending proposals for
those groups. If any group is missing or has changed, the transaction rolls
back and the API returns HTTP 409. Replaying source observations preserves
recorded decisions.

Every classification change previews the
surviving name/type, affected records, and up to three active source references
per entity. The client rejects mismatched responses and reuses an operation key
when retrying an uncertain write. A changed preview requires another review.
Entity search includes all categories and supports pagination.

Model disagreement alone does not establish a new fact or authorize a memory
rewrite. Public entity classification, personal assertions and identity merges
have different authority requirements. A future automated classification verifier
must be independently enabled and evaluated against original evidence, preserve
user decisions, abstain when the referent or category is unresolved, and revalidate
the complete affected state before applying anything. The current workflow uses
the stored evidence and runs without background model calls or external searches.

`contracts/api/entity-types.json` and frontend types, validators and locale labels
are generated from the backend registry and public response models. Knowledge,
management, correction and identity surfaces use the same type label helper.
The knowledge overview recognizes self only through explicit identity bindings,
never through matching names, aliases or ID suffixes.
