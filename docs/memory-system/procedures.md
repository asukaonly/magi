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
