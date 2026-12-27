# L4 — Procedural Memory

[Memory System Design](../memory-system-design.md)

`L4` distills "how to do things better next time" execution experience.

It answers:

- What approach usually works best here?
- Which workflows frequently fail?
- Which workflow should be prioritized next time?
- Which tools or strategies should be avoided?

`L4` does not recount historical facts; it distills future execution guidelines.

Authoritative tool execution truth lives in `runtime_trace.trace_tools`. Exact tool attempts, provider challenges, errors, latency, and success counts should be read from runtime trace when a surface needs auditable execution facts. The current L4 store also maintains denormalized procedural rollups such as `total_attempts`, `success_rate`, bounded `l4_execution_traces`, circuit-breaker state, strategy hints, and context affinity for skill learning and fast advisory reads. Treat those L4 fields as cached procedural overlays that must be reconcilable with runtime trace, not as the canonical source for execution-history inspection.

### User task defaults

A recurring-task instruction has one active revision per owner, persona,
task category, literal task name and named aspect. A statement without an
aspect defines a task-wide default. The ordinary post-turn observer can locate
literal names and propose a set or withdrawal. The host requires a complete
user statement, future intent or explicit removal, a valid accepted turn and
the matching persona. Quoted, temporary, critical and ambiguous instructions
are ineligible. A worker update, a tool success and a relationship-only reply
cannot install defaults. The stored instruction is the user's exact statement,
including negation. Matching normalizes width, case and word boundaries. A
previously registered aspect named in the sentence can resolve an omitted
label. Multiple matches are ambiguous.

The current record uses L4 source governance. The order of acceptance wins
over worker completion order. A replacement gets independent source links.
Identical repetitions keep complete lineage. The small `l4_task_defaults` index
keeps the slot digest, opaque record id, accepted timestamp and revision so
a delayed older statement cannot undo deletion. It retains no instruction.
A full clear resets both stores. No unscoped row can enter this index through
inference or a data backfill.

The prompt reader filters by identity and current task before limiting
results. It omits withdrawn, disallowed and masked instructions. The same
view must still be current at dispatch. The current request overrides a
default. Access, recipients, execution and side effects always require
their own authority. These instructions never enter workflow listings,
generic strategy search, full-text or vector indexing, or strategy learning.

### Recording and learning

The runtime reads the live `agent.memory.l4` policy. With L4 disabled or
the runtime policy unavailable, new execution events do not enter L4.
Disabling `skill_extraction_enabled` keeps the bounded trace history, counters
and breaker updates. It prevents strategy model requests and publication,
including when a breaker opens. The provider checks again after queueing
and the writer rechecks inside the publication transaction. A result that
loses permission leaves its pending traces available for a later attempt.

The base `strategy_extraction_threshold` defaults to 5 and accepts integers
1–50. At each accepted event, the required pending count is the integer
square root of the base times the greater of the base and total attempts,
capped at 50 retained traces. A newly opened breaker can trigger an earlier
sample. The first event counts. Re-enabling extraction evaluates pending
work on the next event. Only covered traces are marked as processed.
Empty or malformed advice, non-finite or out-of-range scores, and
model-supplied trace provenance cannot replace existing advice or consume
samples. Trace counts and publication times come from the host.

Tool results and task output belong to traces. Recording an attempt never
writes a strategy or changes its revision. A successful strategy publication
updates search and embedding projections. Explicit task preferences have
their own writer. Tool hints require structured strategy data.

Every source-backed L4 update records an unbounded skill-to-event link in
addition to the bounded source list on the visible skill row. Because a learned
aggregate cannot safely subtract one contributor after the fact, forgetting any
linked source conservatively retires the affected skill and removes its L4
search, vector, and trace projections. The durable source tombstone prevents the
same event from recreating or updating procedural state. This does not rewrite
the separate authoritative runtime trace; retention and deletion of runtime
execution truth remain governed by the runtime-trace domain.

Hybrid strategy recall returns current procedural advice across sessions.
A historical date applies to facts and summary periods. It does not imply
that a skill existed or had its current behavior on that date. For an explicit
source or domain filter, the service reads the full skill-to-event links
alongside the visible sample, requires evidence for every attempt, and
checks the originals against the request and receiving model. BM25 and
keyword paths skip disallowed skills before filling their fusion budgets.
The service checks the selected skills again before reranking. A retained
connection scope continues to restrict hybrid planning to original L1 events.

`L4` vector index uses `skill` as the parent object and `chunk` as the retrieval unit.

`L1` / `L2` / `L3` / `L4` vector write pipelines share a common embedding pipeline; each layer defines only its own text builder, chunk strategy, parent-table status writeback, and retrieval collapse logic.

Examples:

- Common workflow templates
- Circuit-breaker states for unstable tools
- Successful strategy templates for task categories
- Context-dependent execution preferences
- Explicit task-handling preferences stated by the user

---
