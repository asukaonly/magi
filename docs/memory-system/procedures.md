# L4 — Procedural Memory

[Memory System Design](../memory-system-design.md)

`L4` stores two kinds of evidence with different uses. An explicit user
instruction can guide a later task. Execution attempts can show the
reliability of an operation. Repeated success says nothing about whether a
user accepted a particular result or wants it repeated.

The shared memory migrations own L4 tables. Open migrated storage before
calling the skill or trace repositories. All L4 readers and writers use the
same table names from `memory/l4/table_names.py`.

For auditable attempts, provider challenges, errors and latency, read
`runtime_trace.trace_tools`. L4 maintains denormalized counters,
`success_rate`, a bounded `l4_execution_traces` history and breaker state.
These aggregates must be reconcilable with runtime trace.

### User task defaults

A recurring-task instruction has one active revision per owner, persona,
task category, literal task name and named aspect. A statement without an
aspect defines a task-wide default. The ordinary post-turn observer can locate
literal names and propose a set or withdrawal. It distinguishes a standing
directive from a quotation, a past success, an opt-out or a temporary exception.
A directive can contain a quoted value. At least some authored text must remain
outside the quotes. The host requires a verbatim directive
covering the complete accepted user statement, a literal task and any named
aspect, and the matching persona. A possible removal cannot install a new
default. A worker update, a tool success and a relationship-only reply
cannot install defaults. The stored instruction is the user's exact statement,
including negation. Matching normalizes width, case and word boundaries. A
previously registered aspect named in the sentence can resolve an omitted
label. Multiple matches are ambiguous unless an explicit removal enumerates
the exact registered aspects. Apply that list in a single transaction or
leave all aspects unchanged.

The observer can propose only set or withdrawal. A missing aspect can refer
to the unnamed slot and never grants permission to clear named aspects.
Only an unambiguous whole user command to withdraw **all** defaults of the
named task establishes a scope withdrawal. Retire all older and equal
revisions, including the unnamed one, with their source links. Keep a
separate version for the task digest, even if no aspects exist yet or the
withdrawal source is later forgotten. A later accepted aspect is independent
of this earlier withdrawal. Replays and out-of-order deliveries cannot
restore earlier content. Other task scopes and identities are unaffected.

When the same aspect was originally left unnamed, a later statement naming
that literal aspect replaces the matching task-wide slot. An erased slot
retains a task partition digest so a delayed observation without a reliable
aspect cannot bypass the ordering check. An erased task-wide instruction
also blocks ambiguous older named updates. Other owners, personas and tasks
remain independent.

The current record uses L4 source governance. The order of acceptance wins
over worker completion order. A replacement gets independent source links.
Identical repetitions keep complete lineage. The small `l4_task_defaults` index
keeps the task and slot digests, opaque record id, accepted timestamp and revision so
a delayed older statement cannot undo deletion. It retains no instruction.
A full clear resets both stores. No unscoped row can enter this index through
inference or a data backfill.

The prompt reader filters by identity and current task before limiting
results. It omits withdrawn, disallowed and masked instructions. The same
view must still be current at dispatch. The current request overrides a
default. Access, recipients, execution and side effects always require
their own authority. These instructions never enter workflow listings,
generic search, full-text or vector indexing. An accepted template is a
default only when the user explicitly tells Magi to reuse it and identifies
what to use. A file write, a successful delivery and text produced by a tool
never supply this authority.

### Execution reliability

The runtime checks the live `agent.memory.l4` policy before recording an
attempt or reading a discovery advisory. A disabled or unavailable policy
blocks both. Each accepted attempt updates statistics, bounded traces, source
links and breaker state together. Explicit tool discovery can use availability
and measured reliability to order eligible candidates. Input, output and error
text stay in bounded traces. Neither repetition nor an open breaker invokes
a model to write reusable advice. An unreviewed receipt can otherwise steer
later tool arguments across unrelated tasks.

Only operation name and category contribute to search and embeddings.
Index jobs carry an ID and reload current identity and evidence. Publication
rechecks the active parent, identity and update time. Backup staging applies
the same visibility rule to full-text and pending vector state.

Migration `v81_l4_attempts` discards generated advice on tool and workflow
rows, retires the sampling backlog and removes its search text and chunks.
Affected active vectors require refreshed chunks before recall. Index rebuild
prunes orphaned vectors. Downgrading restores only the former schema.
Statistics and explicit user defaults retain their separate ownership.

Every source-backed L4 update records an unbounded skill-to-event link in
addition to the bounded source list on the visible skill row. Because a learned
aggregate cannot safely subtract one contributor after the fact, forgetting any
linked source conservatively retires the affected skill and removes its L4
search, vector, and trace projections. The durable source tombstone prevents the
same event from recreating or updating procedural state. This does not rewrite
the separate authoritative runtime trace; retention and deletion of runtime
execution truth remain governed by the runtime-trace domain.

Hybrid recall returns current operation statistics across sessions.
A historical date applies to facts and summary periods. It does not imply
that a skill existed or had its current behavior on that date. For an explicit
source or domain filter, the service reads the full skill-to-event links
alongside the visible sample, requires evidence for every attempt, and
checks the originals against the request and receiving model. BM25 and
keyword paths skip disallowed skills before filling their fusion budgets.
The service checks the selected skills again before reranking. A retained
connection scope continues to restrict hybrid planning to original L1 events.

The L4 vector index uses the skill as the parent and the chunk as the
retrieval unit. It shares the embedding pipeline with L1, L2 and L3. Each
layer owns its text builder, chunking, parent status and result grouping.
