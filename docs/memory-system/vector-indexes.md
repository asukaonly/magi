# Embedding identities and index rebuilds

[Memory System Design](../memory-system-design.md)

`L2` embedding uses a shared embedding pipeline across all layers; each layer defines its own text builder, chunk strategy, parent-table status writeback, and retrieval collapse logic. The entity catalog uses single-entity-single-vector without chunking. All L2 parent tables record unified embedding observation fields (`embedding_status`, `embedding_profile_id`, `last_embedded_at`); `knowledge_graph` also records these fields for relation-edge vectors. Runtime settings expose a persistent vector rebuild job for `L1`, `L2` entities, `L2` edges, `L3`, and `L4`.

## L1 eligibility

The embedding mode and the L1 vector switch govern both writes and searches.
With mode off, L1 stores new records as `disabled`, keeps keyword search
available and skips profile lookups, indexing and rebuilds. Selecting a model
alone does not turn on vector processing. After explicit activation, new
events are indexed and a rebuild covers eligible earlier records. The same
recipient checks apply in both paths. A privacy exclusion is `skipped` and an
unsuccessful provider call remains `failed`.

## L2 entity queries

During extraction preparation, history and candidates may share one successful
query encoding for the same original in the same task. Reuse requires identical
text, model profile, recipient, policy and execution generation. A cache hit
rechecks the source and query permissions. The catalog always ranks again with
the caller's own limit. An empty catalog needs no encoding. Mention resolution
uses its own source set and does not inherit a batch-wide authorization.

The embedding service checks remote mode and recipient identity at dispatch,
including after limiter waits. Off mode never selects the remote adapter.
The host selects nonblank permitted positions, admits one call and maps the
returned vectors back through those positions. The provider index must identify
every requested input exactly once. A missing, duplicate or out-of-range index,
an invalid number or inconsistent vector width rejects the whole response.
The configured projection width wins over a known model default. Other widths
remain unknown until measured. The adapter never replays a failed batch as
individual queries. Worker retries re-enter the authorization path.
Usage remains in the embedding category, with separate purposes for entity
queries, resolution and index writes. No query text is recorded in these tags.

## Recipient privacy

The chat model, embedding adapter and Chroma endpoint are separate recipients.
A native embedding model or a local adapter with local vector storage can index
local-only originals. If either vector recipient is external or unknown, the
pipeline checks the original records and rendered chunks under the
[model egress rules](corrections.md#user-agency-and-privacy). It repeats this
check after queueing for each remote model batch. An explicit exclusion applies
even when automatic filtering is off. Direct query embeddings also check
free text before the provider call.

Incremental writes, pending workers and rebuilds use the same checks. L1 reads
the current event and compares the embedding input. L2 resolves names, aliases,
edge support and the full claim evidence ledger. L3 uses summary source IDs
and L4 uses skill event links. A missing, inactive, restricted or unresolvable
original prevents the whole parent from leaving, including when only one
member of a group is affected. This can reduce external semantic coverage
for archived evidence, independent names and skills without complete links.
A privacy skip detaches the current vector and marks that parent `skipped`.
The source data stays available under its own read policy. A rebuild counts
parents examined, including these skips. Changing a rule cannot recall material
already delivered to a provider. Rebuild to reevaluate existing index entries.

Owner history requires both a local embedding identity and an index that
explicitly supports local reads. L1 rechecks visible chunks before the read.
SQLite resolves just those IDs against the active profile and dimension, then
reads individual vector rows as immutable float32 views for the current request.
The L1 vector connection uses an 8 MiB SQLite page cache budget. Results,
visibility decisions and decoded vectors are never cached between requests.

## On-demand L1 inventory

The deep storage report describes physical rows in the selected local
databases. It does not assess model recall or current authorization.
It counts active parents, active parents with chunk rows and their chunks,
excluding orphans and deleted parents. For an eligible active parent with
no chunks, visible text in the first 128 characters contributes one to a
conservative chunk estimate. Long, blank-prefixed or projection-only input
can require more. The report never re-chunks text or opens an encoder.

Each archive file contributes its own original count, including historical
revisions in different files. A retained block contributes only when it
joins to an original and its declared chunk count and dimensions match the
float32 blob length. No vector values are read. The counts include other
profiles and cannot prove current-model compatibility or valid vector values.
An archive without a projection table contributes zero indexed blocks.

The estimate multiplies the active chunk estimate plus existing retained
chunks by the configured local dimension and four bytes. It excludes
unindexed archive inputs, registry overhead, other layers and unused pages.
It is neither additional bytes to allocate nor recoverable disk space.
Only local model metadata is inspected. Missing dimensions, unavailable
owners, incompatible schemas and interrupted reads leave affected totals
unknown. The semantic scan has a six-second sub-budget within the shared
inspection deadline and returns only aggregated numbers.

## Retained originals

An L1 rebuild also repairs missing local archive vectors when the index
offers local reads, the encoder has a native profile and the archive owner
supports conditional publication. Restoring a portable archive or changing
the native model can require substantial compute and disk space. There is
no remote fallback for this step.

The SQLite owner visits newest revisions first in pages of up to 32
originals and 8 MiB of JSON. It filters withdrawal, correction, time-range
and audit barriers before encoding. Active events shadow archived copies.
Eligible originals count towards rebuild progress, including complete
blocks that already match the profile and need no new inference. The
initial active-event estimate can grow during this phase.

Publication rechecks the live profile, operation generation, active events
and governance. An archive write transaction compares the batch timestamp
and original payload digest before replacing any blocks. Missing or changed
originals, incomplete encodings and lost authorization stop the repair.
Completed pages survive cancellation. A retry reads current eligibility
again and can reuse those pages. The repair does not rehydrate events or
edit archived originals.

## Batch publication

All five index paths supply a text-builder version and an explicit storage
privacy policy. Model invocation uses the selected recipient. Publication
rechecks the same profile and configuration generation even for incremental
writes. A missing method is a contract error.

The pipeline submits each prepared vector batch once. A failed publication
does not mark its parents ready or replay individual chunks. SQLite owns the
local transaction and the remote index owns journal recovery. Ordinary
indexing reports the failed batch. A rebuild propagates the write failure.

## Online rebuilds

Vector rebuilds are online refreshes, not destructive clear-and-refill jobs. Each
layer captures a fixed parent-row high-water mark and scans it with a stable,
monotonic row key, so concurrent retirement or deletion cannot shift the next
page. The rebuild does not globally clear existing vectors or chunk metadata.
Each item is embedded, checked again against its current parent, and then
published under the layer's normal embedding-write guard. Vector rows and parent
metadata use separate database transactions, so this is not a per-item atomic
swap; retrieval still requires a current parent or chunk mapping, and stale
late results remove only the identity they just wrote. This keeps same-identity
maintenance rebuilds searchable while preserving an older usable identity when
a hard-switch result becomes stale.

After a hard embedding-identity change, old vectors remain stored for safe
recovery but are not queried with the incompatible new model; coverage for the
new identity grows as the online rebuild advances. A normal write or delete that
reaches the index after the rebuild starts takes precedence over an older
rebuild result for the same parent. Failure or cancellation never performs a
global rollback and must not erase the sole usable copy; already published
current results and already pruned true orphans may remain. A successful rebuild
prunes vectors without a valid current parent or chunk and removes superseded
model copies only for parents it actually refreshed. Configuration saves that
change vector execution first pause new rebuild starts and cancel and await the
active rebuild before refreshing the runtime. The same boundary advances a
process-local execution generation around the save and refresh; every shared
embedding pipeline captures that generation before model work and checks it
again at the serialized vector-publication gate. A result from an older
configuration is discarded instead of being published as a newer normal write,
and published parent metadata keeps the exact vector identity stamped at that
gate. All chunks of one parent must share one profile and dimension before
any write. L1 through L4 consume the published profile directly, including
when the configured input profile differs from the output identity.
Independent identity checks still fail a job if its embedding identity
changes through another runtime path. The coordinator is process-local under
the current single Python sidecar model; a future multi-process runtime must
replace it with a database lease and durable generation before allowing
concurrent rebuild owners.

An atomic cutover between incompatible embedding identities would require a
complete shadow index, write replay or dual-write coverage, and roughly double
the temporary vector storage. It is intentionally outside the current rebuild
contract; do not describe a hard model switch as having zero search-coverage
transition time.

Local embedding pooling respects the tokenizer attention mask. Last-token
pooling selects the rightmost valid token for each row, including shorter rows
with left padding; a token count is not a position. Normalization preserves the
selected vector direction. CLS and mean pooling retain their own token-selection
rules.

Decoder embedding models receive an empty key/value cache for each sub-batch.
The ONNX input declarations determine each cache tensor's precision (float16
or float32), independently of the weight variant. An unsupported declaration
fails before inference.

The managed Qwen3 Embedding 0.6B preset adds a personal-history retrieval
instruction when encoding a non-empty local history search question. Document
embedding, other query paths and external directories keep their original
inputs. Query-only changes leave stored vectors and index identity intact.

Local model fingerprinting and native runtime cleanup run off the event loop.
Profile reads check model and sidecar file signatures before reusing a digest,
including during rebuild validation. A lookup that overlaps a model replacement
or a mode switch resolves the current profile again. Queue statistics read
worker state directly.
Each embedding request retains its session and tokenizer through all sub-batches,
including when the idle timer unloads the manager's current model.

## L2 background publication

Chat feedback still requires a committed projection with validated evidence.
An entity vector is a derived search index and does not gate a profile change
or the corresponding receipt. Queries used for grounding and disambiguation
remain on the read path.

The L2 catalog owns the edge publisher used for background work, manual
drains and rebuilds. It checks the same live policy as entity indexing. A
disabled layer or unavailable configuration leaves work pending and permits
deletion of retained vectors. Without an encoder there is no publication
worker. Only the background worker handles retry delays. Manual drains
propagate errors to their caller.

With asynchronous embeddings enabled, catalog writes record `pending` in
the source transaction. The partial index on pending entity IDs doubles as
the recovery queue (`v77_entity_index`). Name, type, alias or attribution
changes invalidate the old vector and advance a per-write nonce, including
edits that return to the original text. Repeated mention timestamps do not
invalidate a ready input. The catalog tracks both the configured input profile
and the actual published vector identity because dimensions can be resolved
at encoding time. Explicitly writing a skipped row rechecks eligibility.

A separate entity worker coalesces wake-ups for 100 ms, pages 64 identities
at a time and checks for missed work on startup and every 30 seconds. An
unpublished row remains pending across cancellation and provider failure.
A policy rejection removes the vector before setting the skipped state.
Entity and edge workers use the same clear barrier and lifecycle. Owners
without a worker process their own writes inline.

A semantic reader joins any active entity batch and attempts to catch up
the pending set before ranking. The pass is bounded by the initial backlog
and does not hold a database transaction across model calls. If the index
cannot catch up, a warning records reduced coverage. Only ready rows matching
the query profile can be returned. If a stale hit took a candidate slot,
a scoped search reranks the eligible rows. Switching models may still require
an online rebuild for full coverage.

Committed graph writes wake the L2 edge embedding worker. Its indexed fallback
scan uses the validated L2 interval from the startup configuration (30 seconds
by default). Provider failures back off while pending edges remain eligible for
recovery.

The background status endpoint counts L1 events and L3 summaries as pending
from enqueue through completion of the embedding write. Items a worker has
dequeued count as active while it waits for the rest of a batch. Canceled and
failed batches release their active count. Check per-source embedding status
and indexed vectors when measuring coverage.
L1 and L3 workers retry a failed asynchronous batch once after a short delay.
If it fails again, they log the failure and continue with the next batch.
The stored parents remain available for a vector rebuild.

Vector indexes must separate incompatible embeddings by hard identity. Remote embedding identity is `model + dimension + text_builder_version`; provider ID, base URL, API format, and provider type are provenance and may produce a soft warning but not a forced table split. Local embedding identity is `model_file_hash + dimension + text_builder_version`, where `model_file_hash` is derived from the ONNX model and tokenizer/config sidecar files. The sqlite-vec registry stores the hard index identity, so changing models or text-builder versions does not silently query stale vectors. When operators intentionally change embedding identity, Settings warns before saving and the rebuild job can regenerate all layer vectors in the background.

The digest includes the selected graph's sibling `<graph>.onnx_data`
when present, including in an `onnx/` subdirectory. Other variants do not
affect it. Indexes built before external weights were included must be
rebuilt for split-weight models. A single-file model retains its identity.
The digest does not interpret arbitrary ONNX external file references or
registry pooling and normalization settings. Changes to document pooling or
normalization must version the affected index identity and require a rebuild.

## Scoped nearest neighbors

For a scoped search the layer owner supplies the current vector ID to parent
mapping. Each parent competes once with its closest eligible child. SQLite
scores batches of permitted row IDs by exact L2 distance with the selected
identity, dimension and optional partition. The batch size limits transfer,
not the total number of eligible vectors. Above 4,096 eligible IDs SQLite
may first check a short exact vec0 prefix in that partition. After filtering
to permitted children and collapsing parents, the Kth winner must be
strictly closer than the prefix boundary. Missing winners, a tie at the
boundary or an inconclusive prefix require a full scoped distance scan.
This shortcut never estimates the background distribution used by owner
history and does not apply to approximate or remote providers.

L1 and the vector store can have different owners. The optional
`event_search_v1` port projects eligible children from the event owner with a
fixed event high-water mark. SQLite returns at most 4,096 ID pairs per page,
ordered by occurrence, event sequence and chunk index. The projection can also
intersect a bounded vector prefix with the same filters and embedding profile.
Only host policy checks and requested excerpts need to load those originals.
A full scan carries the current winners between pages. A document may span
pages and still competes once. Additional excerpts revisit only the winners.

A provider without this projection supplies filtered events through the base
port, with visibility checked in child batches. The host can still search
that provider with either vector engine. Only the projection guarantees a
stable keyset under concurrent insertion. The remote deadline covers the
entire streamed distance scan.

Both hybrid L1 retrieval and the event store's direct `search_events` apply
the event scope before ranking distinct parents. Direct searches can attach
more matching excerpts from those parents. Their keyword fallback pages
through matching records until enough events satisfy all terms or the scope
is exhausted. The low-level `vector_search` ranks individual chunks.

Chroma uses the local journal to select published, immutable record IDs. For
up to 256 selected IDs per collection, Magi requests their embeddings by ID
and computes distances locally without sending the search vector to Chroma.
Larger batches use the [Chroma v2 query API](https://docs.trychroma.com/reference/chroma-api/record/query-collection)
with an ID filter. For more than 1,024 candidates a single bounded neighbor
prefix per collection can satisfy a broad request. If it does not contain
enough eligible parents, search scoped batches of at most 1,024 IDs under
one configured remote deadline. Recheck returned IDs against the local
journal. Broad search still depends on provider recall and availability.
Final authorization and the interpretation of relevance remain with the caller.

For ranked owner history, `event_search_v1.scan_event_history` returns a
compact projection in occurrence order under the same owner, filters and
high-water mark as the history reader. It preserves all source metadata,
withdrawal identities and original text. SQLite seeks through pages of at
most 1,000 rows or 1 MiB of text and metadata. An indivisible oversized
original travels alone. Providers without the port and arbitrary retained
source predicates use the full record reader instead.

The host checks device access, withdrawals, corrections and omissions before
scoring. Each work unit can hold 1,000 originals, 2,048 expected chunks or
8 MiB of estimated text and metadata, whichever comes first. A large single
original stays intact. These bounds never shorten the requested date range.
The reader reopens and reauthorizes selected originals before release.

Owner history reads use the active local profile. The in-process reader can
verify a sole child alongside its parent. Other children are checked in
batches of at most 500 IDs. This is a transport batch size.
The last chunk of a long document is eligible even after thousands of
other chunks. A scan binds the query encoding and model identity to the
request. A later batch cannot contribute vectors from a different profile.

## Exact local history scoring

The optional `LocalVectorScorer` takes only an ordered mapping of authorized
children to parents, one hard identity, dimension and local query vector.
It returns the highest float32 cosine and number of present children per
parent. It applies no top-K cutoff or confidence policy. Both raw history
comparison and storage-side scoring use the same normalization and dot product.
Query comparison contracts each row independently in float32. BLAS can select
different reduction orders at different batch sizes and break exact ties for
identical originals. The shared row-wise kernel keeps ties independent of
page boundaries. Last-bit scores can differ from a matrix-vector BLAS kernel.

SQLite selects point reads for narrow or scattered batches. For the bundled
little-endian sqlite-vec 0.1.9 layout, a dense batch can read physical blocks
in one statement with its model registry and location map. The reader checks
the extension and table format, bounds block transfer to 8 MiB, and verifies
each requested slot's validity and row ID before copying authorized rows into
the work matrix. An unrecognized layout or failed slot check uses vec0 point
reads. No raw block cache survives a query. The index revision combines the
connection lifetime, its change counter and SQLite's external data version.
It fences vector reuse only. Event access and governance have separate owners.

The SQLite handle can reuse a bounded physical plan for the same ordered
authorized child IDs and model. The LRU holds a digest, slot locations and
physical row IDs for at most 2,048 plans and 1,200,000 locations. Every use
checks both change counters in the same statement as the new block reads,
verifies the slots again, and recomputes scores for the current query and
parent mapping. Closing the handle discards its plans.

When the event owner has verified exactly one child per original,
`OrderedLocalVectorScorer` can return one float32 score per requested
position and a separate count of present rows. Missing children keep
their position as NaN. Its block and point plans share the same arithmetic
as grouped requests, with no per-original dictionary reduction.

L1 supplies either a verified mapping from the event owner or visibility
checks in batches of 500 IDs. Active history can combine those pages for
scoring. A document spanning several work units still contributes its best
chunk, and a missing or invisible child lowers coverage. The local profile
and query encoding are shared with the raw path for retained originals and
anchors. A profile change cannot mix vector spaces within one request.
