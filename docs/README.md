# Magi Documentation

`docs/` is the active documentation home for Magi.

Only current project, product, architecture, and implementation guidance should live here. Historical review notes, scratch plans, and one-off execution prompts should be folded into the main docs or removed once the work is complete.

Local-only working drafts, design spikes, and execution plans belong under `docs/dev/`. That directory is intentionally gitignored and should not be treated as repository documentation.

## Core Source Of Truth

These documents are the first stop before changing product behavior, runtime
ownership, or module boundaries.

1. [Project Overview](./project-overview.md)
  Start here for the current product shape, repository layout, and high-level backend architecture.

2. [Product Configuration Guide](./product-configuration-guide.md)
  Use this for onboarding, settings, localization, memory options, tools, plugins, and timeline-facing product behavior.

3. [Layered Agent Architecture](./layered-agent-architecture.md)
  This is the backend boundary and ownership source of truth.

4. [Task-Agent Runtime Architecture](./task-agent-runtime-architecture.md)
  Read this when working on bootstrap, unified agent execution, task agents,
  child runs, scheduler registration, source sync execution, or service and
  transport boundaries.

5. [Timeline Domain Architecture](./timeline-domain-architecture.md)
  Read this when working on timeline viewport assembly, clustering, state bands, insight extraction, or source-to-timeline data flow.

6. [Memory System Design](./memory-system-design.md)
  Maintainer-level implementation design for the lifecycle-based memory model.

7. [Unified Plugin Architecture](./plugin-extension-architecture.md)
  Current design for plugin discovery, contribution registration, marketplace trust,
  install consent, dependency integrity, and settings metadata.

8. [Plugin Development Guide](./plugin-development-guide.md)
  Practical guide for authoring built-in or external plugins.

9. [Backlog](./backlog.md)
  Current development and maintenance follow-ups that are intentionally not mixed into design docs.

## Durable topic chapters

The [Product Configuration Guide](./product-configuration-guide.md) owns
`docs/product-configuration/`. The [Memory System Design](./memory-system-design.md)
owns `docs/memory-system/`. Each guide introduces the domain and links to its
chapter contracts. New chapters must be linked from this index and the owning root guide.

### Memory system

- **Inputs and retention.** [Events and ingestion](memory-system/ingestion.md), [L0 — Short-Term Attention](memory-system/attention.md), [L1 facts and manual entries](memory-system/event-facts.md), [Imported history and authorship](memory-system/history-imports.md), [Retention, Compression, and Deletion](memory-system/retention.md).
- **Structured cognition.** [L2 — Structured Cognition](memory-system/structured-cognition.md), [L2 Projection Pipeline](memory-system/projection.md), [Grounded claims and write policy](memory-system/grounded-claims.md), [Entity extraction and resolution](memory-system/entity-resolution.md), [Profiles and portraits](memory-system/profiles-and-portraits.md).
- **Recall and reflection.** [Embedding identities and index rebuilds](memory-system/vector-indexes.md), [Retrieval and evidence consumption](memory-system/retrieval.md), [L3 — Reflection and Summaries](memory-system/reflection.md), [L4 — Procedural Memory](memory-system/procedures.md).
- **Correction and diagnostics.** [Source withdrawal and chat correction](memory-system/source-deletion.md), [Correction, review and user agency](memory-system/corrections.md), [Memory correctness and diagnostics](memory-system/quality.md).

### Product configuration

- **Getting started.** [Console Setup](product-configuration/console-setup.md), [Onboarding Flow](product-configuration/onboarding.md), [History imports](product-configuration/history-imports.md), [Center connections and devices](product-configuration/centers-and-devices.md), [Desktop settings and lifecycle](product-configuration/desktop-settings.md).
- **Models and conversation.** [LLM Configuration](product-configuration/language-models.md), [Model downloads](product-configuration/model-downloads.md), [Chat and code agent settings](product-configuration/chat-and-agents.md), [AI Personality](product-configuration/personas.md), [Speech input](product-configuration/speech-input.md), [Text-to-speech service](product-configuration/speech-output.md).
- **Tools, sources and data.** [Tool And Plugin Management](product-configuration/tools-and-plugins.md), [Timeline sources and review](product-configuration/timeline.md), [Memory configuration and data management](product-configuration/memory-settings.md), [Background sync diagnostics](product-configuration/background-sync.md), [Personal tasks and delivery](product-configuration/tasks-and-delivery.md).

## Scoped Architecture References

Use these when a change touches the named subsystem. They are durable root docs,
but they are narrower than the core source-of-truth set.

- [Client–Server Contract](./client-server-contract.md)
  Product protocols, authoritative status and client/runtime ownership across desktop and mobile.

- [Conversation Rhythm Architecture](./conversation-rhythm-architecture.md)
  Read this when working on multi-bubble assistant turns, chat presentation planning, or rhythm-friendly prompt behavior.

- [Identity Architecture](./identity-architecture.md)
  Read this when working on canonical user identity, self references, or channel identity mapping.

- [Persona Runtime Architecture](./persona-runtime-architecture.md)
  Read this when working on persona schema, persona prompt behavior, relationship-depth layers, dynamic persona state, or per-turn persona planning.

- [MCP Client Integration](./mcp-integration.md)
  Reference for connecting Magi to external Model Context Protocol servers: config format, transports, permission model, and troubleshooting.

- [Memory Data Portability](./memory-data-portability.md)
  Backup contents, readable export visibility, restore recovery, and their implementation and test owners.

- [Persistence & Migrations](./persistence-and-migrations.md)
  Read this when working on SQLite schema, runtime DB layout, Alembic environments, or migration workflow.

- [Plugin Suggestion Descriptor](./plugin-suggestion-descriptor.md)
  Reference for plugin suggestion metadata consumed by product surfaces.

## Architecture Records

These root docs are durable decision or migration records. They provide history
and rationale, but new temporary plans should still start in local-only
`docs/dev/` and only graduate to the root when they become lasting reference.

- [Agent Runtime Seam ADR](./agent-runtime-seam-adr.md)
- [Superseded Context Decider Routing ADR](./contextdecider-routing-redesign-adr.md)
  Historical record of the failure mode that led to the unified runtime; it is
  not current implementation guidance.
- [Control Plane Extraction ADR](./control-plane-extraction-adr.md)
- [Domain Task Agents ADR](./domain-task-agents-adr.md)
- [Tool Taxonomy ADR](./tool-taxonomy-adr.md)
- [Timeline and Experience Ownership ADR](./timeline-experience-adr.md)
  Proposed for review. Covers experience curation, evidence governance,
  retrieval and acceptance criteria. The current guides remain authoritative.

## Audience Guide

- Open source users
  Start with [Project Overview](./project-overview.md).

- New contributors
  Read [Project Overview](./project-overview.md), then [Layered Agent Architecture](./layered-agent-architecture.md), then [Task-Agent Runtime Architecture](./task-agent-runtime-architecture.md).

- Agent runtime maintainers
  Use [Layered Agent Architecture](./layered-agent-architecture.md) for ownership rules and [Task-Agent Runtime Architecture](./task-agent-runtime-architecture.md) for the current bootstrap and runtime wiring, including pull-sync execution and queue recovery.

- Persona and prompt maintainers
  Read [Persona Runtime Architecture](./persona-runtime-architecture.md), then [Product Configuration Guide](./product-configuration-guide.md) for user-facing configuration behavior.

- Memory maintainers
  Trace a new note or conversation through [memory ingestion](memory-system/ingestion.md#how-data-enters-the-memory-system). For a withdrawal, follow [source deletion](memory-system/source-deletion.md#canonical-source-deletion). For an interrupted restore, start with [vault recovery](./memory-data-portability.md#recover-and-rebuild). The [memory change and test index](./memory-system-design.md#find-the-owner-of-a-change) lists the implementing modules and focused tests.

- Schema and storage maintainers
  Read [Persistence & Migrations](./persistence-and-migrations.md) before touching any SQLite DDL or migration file.

- Plugin maintainers
  Read [Unified Plugin Architecture](./plugin-extension-architecture.md) and [Plugin Development Guide](./plugin-development-guide.md).

- Release maintainers
  Start with [Project Overview](./project-overview.md) for the current desktop distribution and GitHub Release automation flow.

## Maintenance Rules

- Keep `docs/` aligned with the current codebase, not historical intent.
- When implementation changes alter runtime ownership or product behavior, update the relevant document in the same change when practical.
- Keep durable architecture in the indexed guides and their chapters. Track open work in [Backlog](./backlog.md).
- Put temporary plans, design explorations, and review scratchpads in local-only `docs/dev/`, then fold durable conclusions back into the main docs.
