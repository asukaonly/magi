# L0 — Short-Term Attention

[Memory System Design](../memory-system-design.md)

`L0` is the bounded, disposable attention state for the current conversation.
It answers one question: what must Magi still keep in mind to receive the next
turn naturally? Its current production source is accepted complete chat turns.
The accepted batch pins its persona ID in each item's existing metadata.
Both analysis and prompt selection filter by that identity before ranking.
Changing persona within the same session cannot transfer a constraint or
reinforce another persona's topic. An unassigned item cannot supply a named
persona's attention. A matching host task can still update its own attempt
or completion status without rewriting the summary or changing its actor.
It is not a new source of truth and not a smaller long-term memory store.

It may hold:

- Current topics, concerns, and the user's immediate intent
- Explicit, time-bounded parts of the user's current situation
- Open loops such as unanswered questions, deferred threads, and promises;
  an executable task is one possible subtype, not the organizing center
- Active people, places, media, projects, or other objects, together with why
  each one matters in the current conversation
- Local constraints, recent decisions, and shared understanding that must
  continue to shape the next reply

Each attention item carries a compact neutral summary, source turn or event
references, whether it was explicit or inferred, confidence and salience,
first-seen and last-reinforced timestamps, and a lifecycle state such as
`active`, `background`, `resolved`, or `superseded`. An inferred item must never be
presented as a user-confirmed fact. Repeated evidence reinforces an item;
answers and explicit closure resolve it; corrections supersede it; a topic
shift lowers its salience. Those semantic updates can retire or background an
item before its fixed deadline; when no later update arrives, time-based
expiry is the safety fallback.

The storage and forgetting contracts reserve both turn and event provenance so
future governed producers can participate without weakening deletion rules.
No source or generic event-ingest path currently creates L0 attention.
Accepted chat outcomes produce semantic attention deltas, while durable
background-task attempt and terminal notifications directly reopen or close
only the task-linked open loop. Those lifecycle notifications never create
personality or durable-memory observations.

L0 is generated only from accepted, complete turns. The user message and the
accepted assistant outcome must already be durable in `chat.db`, and the exact
delivery attempt must be terminal, before the turn can enter attention
analysis. The current user message is therefore never copied into L0 before
answering that same message. Failed, cancelled, stale, superseded, internal
tool-only, or partially persisted turns do not enter the L0 analysis batch or
advance its last-processed marker.

Post-turn understanding is shared rather than duplicated across memory and
personality features. One bounded analysis batch may emit an L0 attention
delta, personality or relationship observations, and candidates for durable
memory. Those outputs remain separate contracts: each owner validates and
stores only its own projection, and no L0 inference becomes durable merely
because it was produced in the same model call.

That same call may flag the final input turn for faster feedback on an explicit
lasting personal preference, change, confirmation, retraction or request to
remember a fact. Only a complete, ordered match of the supplied turn IDs and
a valid final analysis can produce this hint. The batch processor rechecks the
lease and forgetting barriers, then forwards the accepted user's scope, session
and original turn ID to memory on the first attempt. The hint is transient. It
carries no evidence, never creates a projection or changes extraction policy,
and is omitted from frozen analysis and replay. Worker updates and dedicated
command handlers are excluded. The attention schedule stays independent; a
late or missing hint leaves the [projection schedule](projection.md) intact.

The default attention-update policy is:

- Update after three newly accepted complete turns for the session
- Flush after 30 seconds of conversational idle time
- Enforce a 90-second maximum delay from the first pending accepted turn, even
  if later activity keeps resetting the idle timer

Saving attention settings wakes pending batches to recalculate their deadlines. A ten-second fallback picks up configuration edits made outside the settings API.

These values are configurable as
`attention_update_turn_threshold`,
`attention_update_idle_seconds`, and
`attention_update_max_delay_seconds`. Explicit correction, topic closure,
important current-state change, a new local constraint, or a promise that must
be carried forward may trigger an immediate update instead of waiting for the
batch when it matches the scheduler's conservative message patterns or one of
the explicitly urgent fact kinds. Unmatched wording follows the ordinary batch
timers. Repeated enqueue attempts for the same turn are suppressed while the
same scheduler instance still remembers that turn. There is currently no
separate semantic pre-filter that guarantees acknowledgement-only turns never
join a later analysis batch.

Attention updates run asynchronously and never delay display or delivery of an
accepted reply. One runtime-scoped service schedules bounded analysis while the
chat-owned outbox retains accepted work durably. Updates for one session are
serialized and at most two model analyses run across distinct sessions. Stable
accepted-outcome identity is distinct from source-turn identity, so separate
durable deliveries are not collapsed. Background identity also includes its
attempt. Each model request contains at most twenty turns. The in-memory queue
holds at most sixty turns per session; eviction or a shutdown does not settle the
durable outcome. Recovery can admit it again after capacity becomes available.

Batch membership and model analysis are frozen before applying effects. A failed
attempt uses durable exponential backoff with five attempts, after which the
unfinished batch remains visible for manual retry. An L0 revision conflict can
refresh only the attention patch against the latest frame while retaining frozen
personality observations. Each destination commits its receipt with its own effect
and the outbox acknowledges those destinations separately. A restart between an
effect and its acknowledgement therefore cannot duplicate the update. The stores
do not form one cross-database transaction; partial completion is recoverable.

Durable and runtime forgetting barriers are checked before and after analysis,
before L0 writes and before each personality or observation write. Source mutation
or removal revokes its batch and frozen analysis; surviving outcomes are regrouped
without the removed evidence. Durable clear markers also block work before physical
source deletion finishes. Completed-effect receipts remain authoritative during
recovery and explicit retries.

Each queued turn therefore carries the durable accepted response's own commit
time, not the later time at which its detached enqueue task happened to run.
Every activated durable forget request advances the runtime memory epoch and
establishes a conservative post-turn boundary. Prepared chat intents do not
take effect until their runtime deletion barrier is activated. Exact raw chat
turns discovered by deletion pages receive a shared per-turn cutoff. A late
write is governed by the source turn's accepted time rather than by the later
time at which analysis happened, including when L0 is disabled and only
personality processing is active. Permanent event and session barriers remain
separate from temporal turn cutoffs. A genuinely new accepted outcome after a
temporal cutoff may form new attention unless its durable source identity was
permanently forgotten.

Removing or replacing one chat-agent instance does not stop the shared service.
Runtime shutdown gives the scheduler a bounded flush window, then cancels remaining
work. Cancellation retains durable work and an abrupt process exit leaves a fenced
lease that can be recovered after expiry. Startup restores checkpointed attention
and recovers the outbox references; it does not scan historical transcripts to
create new work retroactively. Ordinary prompt assembly continues to use the
canonical Model Context ownership described in the runtime architecture.

### Turn-local prompt selection

The L0 workbench retains the governed attention frame. Its prompt projection is
read-only and capped at twelve items. Selection never reinforces, reactivates,
resolves, or deletes an item. Direct evidence must reach confidence 0.5 and
inferred evidence 0.7. Active items require salience 0.35, background items
0.15. A caller with no query receives eligible active items only.

For a current message, eligible active constraints stay in force. Other items
compete on normalized content terms and exact linked identifiers. A match to
stored background stays labelled as reference-only. A single segmented CJK
character can suggest at most one active referent, rendered as background,
only in the absence of stronger matches. An elliptical follow-up can similarly
carry a recent active item grounded in the preceding user exchange or its turn
ID. Without a visible exchange, the last processed turn is the continuity cue.
A new topic normally leaves unrelated items out even if their stored status
is still active.

During ordinary chat, context assembly may pass at most two complete exchanges
from the session's current model-visible history, each side limited to 512
characters. Runtime envelopes, tool calls, unbound messages and the current
turn are excluded. Only the latest user side can support continuity. Terms
already mentioned in either reply suppress implicit repeats. A more specific
new match can displace an already mentioned item sharing only the broader
topic. Explicitly returning to the earlier subject can select it again.
Assistant text supplies no evidence for a new match. These transient hints
are never stored, appended to a prompt, or used as a long-term search query.
Ordinary memory opt-outs still bypass the entire projection. L0 itself does
not enter the L1-L4 retrieval index.

### Checkpoints and lifetime

All L0 state is optional and disposable. Expiry or eviction changes only what
short-term guidance may be supplied to a later prompt; it never cancels,
retries, resumes, or recovers chat work. Live runs, pending interruptions,
cancellation controls, tool results, and execution checkpoints remain owned by
the chat/runtime domains. Chat owns the full transcript and rolling
conversation summaries. `L1` and `L2` own durable evidence and current durable
facts, while personality owns relationship depth and Magi's dynamic persona
state.

The attention-update schedule and the checkpoint schedule are distinct.
Attention-update settings decide when accepted turns are understood; the
checkpoint interval decides how quickly an already changed L0 projection is
persisted. A dirty-state checkpoint remains debounced. Successful commits
acknowledge the dirty version captured under the checkpoint lock, coalescing
changes that arrived while the writer was waiting. Later mutations remain dirty
for another pass, and transient failures retain pending work for retry. Normal
shutdown flushes changed live sessions. Restart restore keeps only valid,
still-relevant bounded items and discards malformed rows individually.

Expiry is based on the attention item's meaning, not the chat transcript's
retention. The current defaults are six hours for `situation`, 24 hours for
`focus`, `active_object`, `constraint`, and `consensus`, and 72 hours for
`open_loop`. Reinforcement refreshes the kind-specific deadline. Resolved and
superseded items are retained for one hour for inspection but are not injected
into prompts. Expiry is enforced when attention is read or restored; periodic
maintenance removes an idle L0 session only after its remaining attention has
also expired. A row may therefore remain physically present until a read,
checkpoint, or maintenance pass, even though it is already logically
ineligible for prompt use.

L0 may compose chat-owned information in its expert workbench view without
becoming its owner. In particular, context-window usage belongs to the accepted
chat outcome in `chat.db`: it must survive L0 expiry, restore after restart, and
follow visible-answer deletion semantics. Prompts and the chat meter read the
durable chat record.

Attention items that depend on source turns or events retain those references.
When a source is forgotten, affected items are removed or recomputed in live
state and checkpoints. Prompt reads and restart restore recheck source
tombstones, per-turn cutoffs, entity projection blocks, and governed time
ranges so incomplete cleanup cannot re-expose an item. Task attempt and
completion updates change lifecycle state without replacing the original
evidence time. This prevents a later task notification from making old evidence
look newer than its deletion cutoff. Shared per-turn cutoffs survive an
ordinary L0 clear and are removed only by full-memory clear. Full-memory clear
removes dormant rows and vector content from every persisted memory layer even
when that optional layer is disabled in the current runtime.
Normal expiry and checkpoint maintenance never weaken these barriers.

### Shared analysis validation

Live responses must echo the complete ordered outcome IDs and all five
bounded interaction fields. An invalid binding or score goes through the
outbox retry policy before any effects are frozen. Missing rows cannot count
as successful interactions. Only supplied milestone keys may be nominated.
Attention patches use `action` and current `source_turn_ids`, plus
`target_item_id` for every operation except add. Observer entries use
`kind` and nested `arguments`. Invalid optional effects are discarded and
counted in diagnostics without recording the model content.

### Optional links to earlier dialogue

When a batch contains only ordinary user chat for one owner and L1 is available,
the same model call can propose one earlier reference per current turn.
The host locates the first source turn in that session's L1 sequence. It considers
up to five complete user/assistant pairs in the preceding 31 event slots,
excluding the current batch, corrected or withdrawn originals, and pairs that
cannot be shared with the selected analysis adapter. The chat owner verifies
both messages, complete visible reply segments and the original persona ID
against the accepted transcript. The check repeats before model dispatch and
after the call. Unassigned batches cannot import earlier pairs. Missing or ambiguous
originals reduce coverage. Outbox replay never samples the newest conversation
tail. The prompt uses the shared multilingual estimator and retains both ends of
each long exchange to a combined 128-token target, with a 1024-token envelope
for history. These are provider-independent estimates.

H labels refer only to the supplied history and B labels to earlier rows of the
same validated batch. Neither namespace is an evidence ID. References use
`answers`, `continues`, or `resumes`. They are optional navigation hints,
never instructions, relationship evidence, or permission to close a task.
Each link needs a literal excerpt of the current user statement and a unique
excerpt of the referenced pair. Each must occur both in the original text
and in the visible excerpt from the same speaker. A join across a truncation
or a guess at omitted text is insufficient. Quotes are checked in memory
and discarded. The model should omit links when any row leaves the specific
referent ambiguous, including multiple alternatives in one older turn.
A pre-dispatch check after model queueing and a post-response check drop the
attempt when historical sources have become unavailable or restricted.
Only current rows can support attention patches and observations. The outbox
freezes resolved source-turn IDs and relationship types without saving the
historical text. A revision refresh can replace only attention. Link settlement
is independently acknowledged, with a fresh original-source check on retry.
See [L1 facts](event-facts.md) and [retrieval](retrieval.md) for storage and use.
