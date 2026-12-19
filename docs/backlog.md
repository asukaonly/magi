# Magi Backlog

This document tracks concrete, code-backed engineering work that remains open.
Every item must describe a current failure mode or boundary violation and have
an independently verifiable completion condition.

Product choices, speculative abstractions, permanent engineering principles,
and completed migration history do not belong here. Local decision drafts and
implementation spikes belong under `docs/dev/`; durable decisions must be
folded into the relevant source-of-truth document before implementation.

## Active Engineering

### Distinguish remote timeline removals from ordinary edits

The [gateway](../crates/magi-gateway/src/api/mod.rs) publishes the resource
name for successful writes. An [experience edit](../frontend/src/api/modules/timelineExperiences.ts)
and an experience deletion can both use PATCH on the same path. A second
client receiving only `resource: timeline` cannot distinguish the two before
the next read. In contrast, [chat, memory and source invalidation](../frontend/src/hooks/useTimelineInvalidation.ts)
clears populated private views even for changes that leave access intact.

Verify with two clients connected to one center. Remove or hide an experience
on one client and delay the other client's refresh. The second client should
hide the affected content as soon as removal is signaled, without allowing an
older response to restore it. An unrelated, known non-destructive edit should
preserve focus, scroll position and existing rows until fresh data arrives.
Keep private content out of event hints.

## Related references

For external message and question delivery,
see the [delivery ledger](./persistence-and-migrations.md#external-message-delivery-ledger)
and [question lifecycle](./persistence-and-migrations.md#durable-questions-and-first-answer-arbitration).
