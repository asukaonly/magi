# ADR-0002: Tool Taxonomy — Capability Tools vs Runtime-Control Tools

**Status:** Accepted
**Date:** 2026-06-02
**Deciders:** maintainers (architecture owners)
**Refines:** [ADR-0001 Control-Plane Extraction](./control-plane-extraction-adr.md) (supersedes its Action Items 6–7); builds on the completed Plugin-Boundary Framework A capability ports

## Context

Phase 4 of the control-plane extraction asked: where do the "actuator tools" (`ask_user_question`, `plan_mode`, `todo_write`, `detach_to_background`) live, given they need the control plane (`magi.control`, L4) but currently sit in `magi.tools.builtin` — the plugin-isolation source scope?

The original intent was **uniform tool registration**: every tool (first-party + third-party) is discovered through the plugin runtime; first-party built-ins are wrapped by a `core-tools` plugin. This uniformity is valuable. But forcing *every* tool through the plugin path created a dilemma:

- If built-in tools may import host internals (e.g. `magi.control`) that the plugin contract forbids, built-ins get a **silent privilege** the contract doesn't express — an architectural gap/leak (built-in ≠ external, dishonestly).
- If built-ins are held to the same contract (SDK only), then `plan_mode`/`todo_write` **cannot work** (they intrinsically need control).

This dilemma is the symptom of a **category error**: treating two fundamentally different things as one ("everything is a plugin tool").

## Decision

**Recognize two distinct tool species, unified only at the registry, with capabilities the host chooses to share exposed as SDK ports.**

### 1. Two tool species

| | **Capability tools** | **Runtime-control tools** |
|---|---|---|
| Examples | file, bash, image, memory, web, **ask-user**, **detach** | **plan-mode, todo** |
| Nature | do work in the world | drive the agent's own execution state |
| Contract | inputs + host-granted platform services (SDK ports) → result | manipulate host execution control |
| Substitutability | first-party ≡ third-party; **extensible** | host-owned; **closed, not third-party-extensible** |
| Registration source | plugin discovery (`core-tools` plugin + external plugins) | host runtime (composition root) |
| Import rights | `magi_plugin_sdk` only (never `magi.*` host) | may import `magi.control` directly (first-party) |

The "architectural gap" disappears once runtime-control tools are honestly **outside** the plugin contract — they are not plugins pretending to follow it with secret privileges; they are a small closed host-owned set. The plugin boundary stays honest: **capabilities = sandboxed + extensible; runtime control = host-owned + closed + privileged by design.**

### 2. Single registry, two registration sources

The `ToolRegistry` is **origin-agnostic** — it holds `Tool` instances; the LLM sees and calls all tools uniformly. Unification is preserved where it matters (discovery/invocation). Only the *registration source* differs: the plugin manager registers capability tools; the composition root registers the closed control-tool set. Two sources, one registry. Third parties cannot add to the control-tool set (correct).

### 3. Control-plane capability classification

The host issues grants for specific operations. Plugin code has no import rights to the control plane.

| Operation | Host owner | Available interface |
|---|---|---|
| Ask the user | Control service | A bound `ask` call for the bundled tool. External workers use the explicitly granted `interaction.ask` method. Both bind the original principal, session, deadline and background policy. |
| Continue in the background | Current run | A bound `detach` call on eligible runs only. No external worker grant. |
| Classify a command | SDK | Pure risk classification functions |
| Plan, update todos or spawn a child | Runtime control | Closed host tools |
| Decide or change permissions | Permission gateway | Host only |

The SDK context carries only approved facts and operations for the selected tool. It cannot read or mutate the permission gateway.

### Invocation boundaries

One registration owns the tool instance, package, provider binding, owner and
statistics. Exported function names refer to that exact registration. The
catalog has no implicit name aliases. Re-registering the same instance
creates a fresh identity. A disposer can only retire its own contribution.
The registry checks the registration again after asynchronous validation
and before dispatch. In-process
capabilities receive a projected SDK `CapabilityContext` for execution and
post-processing. A port is selected by the registered implementation and bound
to the validated invocation. Single-use callbacks expire on return, failure or
cancellation. Registry access, approvals, grants and the host context stay with
the caller. Tool discovery and listing expose requestable entries only. The
host rechecks eligibility after awaiting memory advisory data. Shell job
operations are bound to the initiating principal and conversation.

The SDK owns validation of delegation identities and the canonical workspace
layout. Both execution and cleanup use the same validated paths. Chat retains
durable artifact ownership and only the host runs deletion for a cleared
conversation.

### 4. Enforcement (plugin-isolation contract)

- Both `tools.builtin` and `tools.code_agent` may import their own implementation modules, SDK and libraries. The entire host package is forbidden, including future host modules. Keep each implementation package initializer free of re-exports.
- The host selects a projection by exact implementation type. Its inventory covers both platform catalogs. Unrecognized types cannot enter execution or postprocessing. The SDK imports no host modules. The only bundled plugin import from Magi is the capability inventory in `plugins/core-tools/plugin.py`.
- The skill execution engine is a host integration. Plugin skill content is loaded through the skill loader and receives no control-plane import rights.
- The bundled plugin registers only the capability catalog. Runtime control tools register as one reversible group at service startup and are retired at shutdown. Plugin reload never owns those registrations.
- Capability tools (incl. `ask_user_question`, `detach`) stay in the plugin scope and use SDK ports only.
- Runtime-control tools live in `magi.control.tools` (outside the plugin source scope) and legally import the control plane.

## Options Considered

- **A — keep "everything is a plugin", privilege built-ins:** rejected; this IS the leak (built-in ≠ external, dishonestly).
- **B — hold all tools to the SDK-only contract:** rejected; `plan_mode`/`todo` cannot function.
- **C — two species, single registry, ports for shared capabilities (chosen):** preserves uniformity at the registry, eliminates the gap by honest categorization, and shares exactly the capabilities the host intends (ask/detach) via the established SDK-port mechanism.

## Consequences

Model exposure is a separate axis from this taxonomy. The explicit policy in
`magi.tools.system_tools` distinguishes resident, contextual, and deferred
schemas. A `control` category does not automatically add a tool to every model
request. The execution loop admits contextual controls from current runtime
state; discovery offers deferred capabilities. Neither policy changes ownership,
plugin import rights, or execution authorization. See the current
[runtime architecture](./task-agent-runtime-architecture.md#initial-capability-resolution)
for the stable chat core and admission conditions.

**Easier**
- The plugin boundary is honest and uniform: plugins never import host internals; the only "privilege" (control tools) is explicit, closed, and outside the contract — not a hidden hole.
- Plugins *gain* ask-user and detach (via ports) — strictly more capable than "control forbidden entirely".
- `ask_user`/`detach` tools need NO relocation — they become ordinary capability tools using a port (Phase-2 pattern), staying in `tools.builtin`.
- Future tools have a clear decision rule: "does it do work (capability → plugin path + SDK) or drive agent execution state (control → host path)?"

**Harder / implementation follow-through**
- A second registration source (composition root for control tools) — small, justified complexity; the registry model must support host-driven registration (it already supports plugin registration).
- Per-capability judgment is required when new control-ish capabilities appear (classify as shareable-capability vs host-control). This ADR's table is the precedent.
- The skills boundary was resolved by treating `magi.skills` as host execution machinery, injecting the agent execution dependency, and keeping third-party skill content runtime-guarded.

## Action Items (supersede ADR-0001 AI 6–7)

1. [x] Added SDK interaction and detach ports on `ToolExecutionContext`, with host adapters in the capability builder.
2. [x] Migrated `ask_user_question_tool` and `detach_to_background_tool` to injected ports while keeping them as capability tools.
3. [x] Added `magi.control.tools` for plan/todo and `magi.agent.runtime_tools` for agent spawning, with host-side registration.
4. [x] Added `magi.control` to plugin-isolation forbidden modules.
5. [x] Retired the control edges and reduced the plugin-isolation baseline to zero; the rollout exit check passed.
