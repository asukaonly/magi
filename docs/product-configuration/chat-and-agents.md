# Chat and code agent settings

[Product Configuration Guide](../product-configuration-guide.md)

## Reasoning for one message

Open the lightbulb in the chat composer to select **Auto**, **Fast** or
**Deep**. These strategies let the runtime adjust reasoning within their
respective limits. **Set reasoning depth** appears when the
[active chat model](language-models.md) offers a verified choice. Its menu
lists only the available levels, including On and Off for toggle-only models.
Narrow windows show these choices in the same column.

Selecting a level removes any leading `/auto`, `/fast` or `/deep` modifier.
Typing one of those modifiers or choosing a strategy clears the fixed level.
The lightbulb and submitted user message show the level separately from the
message text. The main chat run uses that level through tool calls, retries
and resumption without automatic escalation. Time and output limits still apply.

The choice belongs to the active draft. It clears on acceptance or session
switch and stays out of saved text drafts and settings. An unresolved send
retains its own choice for retry. Changing the model or available levels
before sending restores Auto and warns the user without discarding text.
The server rejects stale choices. Pending question answers and feedback
do not inherit the choice.

## Chat history and connection recovery

The conversation rail offers **Load more conversations**, and the transcript
starts with recent messages and offers **Load earlier messages**. Loading older
messages preserves the reading position. Background refresh reconciles the
loaded window without moving a reader back to the latest message.

When the server confirms a conversation deletion, its row disappears immediately
even if the next refresh fails. Focus moves to the next conversation, the
preceding one at the end of the list, or **New chat** when the list is empty.
Deleting the selected conversation activates that adjacent conversation and
its draft before refreshing the list. Deleting another row leaves the active
conversation intact. The composer requires a selected conversation so edits
cannot be lost or reassigned while a session list is loading.
Cancelling the dialog returns focus to the original row.

Previously read chat content may appear from a bounded device-local snapshot
while the current center is checked. A saved-content label and last-checked time
distinguish stale transcripts; a failed read does not blank the conversation or
session list. Each center and content epoch has its own cache. Deleting chat
content or clearing memory also removes the corresponding local snapshots.
The cache holds at most eight recent history pages and one session-list page,
up to 1 MiB for seven days. It is a convenience for recent reads, not a promise
that every conversation is available offline. Initial launch attempts to verify
the center identity and current data epoch. If the connection is unreachable,
a previously verified profile offers **Open saved conversations**. This opens
a separate offline reader, with the connection name/address, last connected
time, snapshot time and clear stale-content notice. Missing history and
attachment files require reconnection; settings and server actions are absent.
Unknown or unauthorized profiles, identity/certificate errors and known pending
maintenance cannot use this fallback.

Offline mode can save plain text drafts for existing saved conversations. Drafts
also persist in the live composer, scoped to the center/content epoch/session,
for up to 30 days, 50 conversations and 100 KiB. They do not include attachments,
question answers, recall corrections or reply feedback. Reconnecting never submits a draft; the
user reviews and sends it. Failed persistence must show an unsaved notice,
even if the current process retains the text. The offline editor limits text to
20,000 characters to fit the bounded draft store.

The offline reader retries 30 seconds after a connection attempt completes and
also offers **Reconnect now**. It keeps the snapshot usable during a network
retry. Authorization rejection or another disqualifying result closes the
offline reader; a successful connection finishes identity/epoch checks and
pending cleanup before mounting the live app. Remote connection failure never
starts local Magi as a substitute. Writes continue to use their existing
explicit confirmation and retry flows.

## Conversation Settings

The conversation settings area owns conversation-scoped defaults that are not model-specific.

Current product expectations:

- desktop users can set a default chat workspace directory for new conversations
- the default configuration template should seed the managed local workspace path as `~/.magi/chat-workspace`
- clearing the saved default workspace should fall back to the managed local workspace behavior instead of breaking new conversations
- clearing the default chat workspace should fall back to provider-independent runtime defaults
- per-conversation workspace changes should not overwrite the saved global default
- assistant interjection should default to off until the user enables it
- Magi does not run a separate long-task classifier or expose an automatic-routing threshold; the active agent may request typed detach during execution when the task, remaining budget, and available background runtime justify it
- users can move an eligible active task to the background manually from the chat surface; both model-requested and user-requested detach pass through the same deterministic governance path

The service reads `agent.background_tasks.enabled` at startup. Disabled startup
keeps history and cancellation available, settles unstarted attempts as
cancelled with reason `background_disabled` and pauses unfinished batch jobs.
It starts no dispatcher. New work and retries are refused. Enabling the
service later does not resubmit cancelled work or resume a paused batch.

When all background slots are occupied, admitted task IDs wait in the manager
queue. They do not consume foreground execution. An existing `queue_when_full`
key is inert and can be removed from local configuration.

The task list and sidebar count all unfinished tasks, including pending,
running, cancelling and waiting for user input. The list API computes
`active_count` and `total` across all pages matching the same user, session
and status filters. A task waiting for input releases its execution slot
and stays visible in the count. The gateway sends a `state.changed` hint for
`background-tasks`. The list and any open detail drawer refresh independently.
Opening a task on another page leaves the page membership and count unchanged.

For background agent attempts, `agent.background_tasks.default_task_timeout_seconds`
sets the default duration in whole seconds (minimum 1, default 1,800). A task or
schedule may set its own positive `timeout_seconds`. Omit it to use the runtime
default. Time waiting for a free slot is excluded. Execution and user input
waits count toward the same limit.

### Feedback on one reply

Open the menu on a completed assistant bubble and choose **This reply missed
the mark**. The composer shows the selected excerpt and holds the ordinary
draft aside. Type up to 1,600 characters in the temporary feedback draft.
Cancelling returns to the original draft. Feedback stays in the current chat,
without attachments, skill invocations or additional delivery targets.

Each new feedback draft starts at **Just this time**. The exchange remains
in chat history, without authorizing a lasting preference. For a clear ongoing
request select **With this persona** for a relationship convention or **All
personas** for a general communication preference. Scope limits what may be
learned. The existing evidence checks and memory settings still apply.
Feedback never edits a persona's definition. Use the persona editor to
change its character and use the citation controls to correct recall.

The server checks the selected message and its author. If the target is no
longer available or another persona is active, the draft is not sent as an
ordinary message. An uncertain send can be retried with the same identity,
target and scope. Editing or cancelling a draft, switching sessions or
receiving a pending question stops a delayed send or retry. The app may
still check whether a request already reached the server. A late receipt
clears only the submitted draft, preserving newer edits and question answers.

### Looking up a saved record

Ask a standalone question such as “Search my records for the winter ferry”
or “请查一下我的记忆，我相机放在哪里了？”. In an owner chat, Magi searches
retained records across sessions within the current chat privacy scope. It
does not contact the original source to check its present state. The assistant
uses the results to answer the full question. To request just the matching
entry, use a quoted search term such as `Search my notes for "winter ferry"`.
A short supported entry can appear as a dated quote with a citation. Partial evidence,
conflicts, incomplete archive coverage, permission failures and timeouts
have different replies. Narrow the dates or continue in **Search memories**
when a search is incomplete.

For a combined request such as searching records and making a table, the
search supplies evidence to the original task. A follow-up changing the
output format can still use the read. A new refusal stops the active turn and
keeps the follow-up for separate delivery. Quoted commands never initiate
a search. A personal question alone can initiate a native chat check.
External records follow the [owner setting](memory-settings.md).

In ordinary chat a failed memory lookup without supporting evidence ends
with a status message. A printed tool name or call alone cannot establish
a result. The chat stream holds potential whole-reply tool syntax until it
can distinguish that syntax from prose. Multi-tool tasks keep the normal
completion checks so other operations can still be reported.

“Don't search my records” or “不要查我的记忆” disables fresh memory
lookups, profile hints, persona journal entries and recent activity summaries
for that turn. The current conversation and any content you supply remain in
scope. Rechecking an earlier answer uses its surviving citations, without
opening a new search.

### Chat progress and activity details

Sending a message returns the chat to the bottom. While the reader stays there,
the viewport follows the waiting indicator, growing replies and composer size
changes. Scrolling up pauses this following until the reader returns to the
bottom or sends another message; loading older history preserves its visible row.

An active assistant turn has one lightweight progress surface. Before reply text
arrives it shows three dots, or the latest user-facing note supplied with the
main model's tool calls. Reasoning output never becomes a progress note just
because it contains text. Reasoning, prior progress notes, tool arguments,
execution plans and trace statistics are collapsed behind **View activity**;
new events do not reopen the details. No additional model request generates
status copy. The chat prompt encourages occasional concise, evidence-based
updates in the user's language, followed by continued execution.

Once reply text starts, the progress summary disappears. Completing a turn
collapses its details and removes interim announcements from the main transcript;
those announcements remain available in the reply's activity details. The final
answer must include important findings, completed actions, deliverables and
unresolved problems. Questions, permissions, attachments and background results
retain their own surfaces. Failed, cancelled, blocked and interrupted outcomes
remain explicit; available stop and background actions stay reachable while a
turn is active. Activity display is independent of the reasoning preference.
Live reasoning/tool narration follows the existing in-session stream retention;
reopening a conversation uses persisted interim messages and the retained trace,
not a new promise to persist every streamed reasoning fragment.

## Code Agent Settings

The code agent settings area controls whether Magi may hand larger code changes to installed external coding CLIs.

Expected behavior:

- this screen edits user defaults independently of the selected chat workspace;
  project TOML may override the default adapter, model and task timeout.
  Execution is off until enabled by the user. Only user settings can enable
  delegation, change executable paths, set tool rules, set approval policy or
  grant automatic application. Invalid project options are rejected before use.
  Passive detection while disabled does not execute a CLI. An explicit rescan
  can run the version probe. An explicit path must resolve to an executable
  at the configured absolute location. Changing either path invalidates cached
  availability. Dispatch resolves current paths independently of the display
  cache and never starts an unrelated version probe. Project settings cannot
  point to a different owner.
  The registry checks user enablement for discovery and again at execution.
  The service checks before registering work and after asynchronous admission,
  and rechecks the current user preference before automatically applying a diff.
  A changed or invalid settings snapshot stops admission. Auto-apply also
  requires the approved snapshot to remain current.
- Model precedence is the per-call choice, the workspace model, the user model
  and finally the CLI default. An explicit empty model in the merged settings
  selects the CLI default. Raw extra arguments are rejected. CLI input uses
  stdin with filtered file hints, without adding a writable artifact directory.
- Codex accepts `read-only` or `workspace-write` and an explicit
  `never`, `on-request` or `untrusted` approval policy. The non-interactive
  process cannot answer human prompts. A request for approval may therefore
  leave work unperformed. A read-only run returning changes fails and publishes
  no patch.
- Claude Code tool rules are arrays with one rule per string. Only the tool
  names in the allowed list are offered. Preapproved rule patterns and deny
  rules are passed separately in non-interactive mode. Cost limits are positive.
  Path and Git instructions in the task bundle are model guidance. Neither
  that guidance nor a CLI tool list is an operating system sandbox.
- changes stay in an editable draft until Save; failure retains the draft and
  successful saves display the validated canonical response
- code tool settings return a revision covering user defaults, project overrides,
  and workspace identity. PATCH and project reset require the original revision;
  a stale request returns 409, and a missing revision returns 428. All file writers
  share a guard through validation, persistence, and the returned receipt.
  Background center refresh updates pristine editors; dirty drafts retain their
  original version and conflicts require an explicit discard-and-reload action.
- detected executable paths are hints, separate from an explicitly saved override;
  clearing an override restores automatic detection
- timeouts must be whole seconds from 60 through 3600; writers validate the merged
  model before touching TOML and reject invalid adapters or unknown settings
- users can disable external code tooling from settings
- users can choose a preferred tool or let Magi automatically pick an installed tool
- the default preferred tool should be automatic selection
- detected executable paths should be visible and editable without exposing internal tool names
- global constraints such as blocked paths, git commit/push guidance, and default timeout should use the same form styling as the rest of settings
- a code delegation card must remain recoverable after reopening a conversation;
  the saved assistant message carries its explicit code-delegation identities
- ordinary background-task identities are a separate product concept and must
  never be interpreted as code-delegation identities
- deleting the owning message, conversation, session, or all memory removes
  unshared code-task logs, diffs, temporary worktrees, and private branches;
  edits already applied to the user's main project remain in place

The [chat page](../../frontend/src/pages/Chat.tsx) binds the timeline and composer to the active session. [Turn recovery](../../frontend/src/hooks/useChatPendingTurnRecovery.ts) reconciles interrupted streams with persisted turns. [Chat commands](../../frontend/src/hooks/useChatPageCommands.ts) handle slash commands, tool and skill selection, and history clearing. The [history viewport](../../frontend/src/hooks/useChatHistoryViewport.ts) owns scroll position and loading older messages.

Right-clicking inside a selected text fragment in a user or assistant message
keeps native selection actions available. Elsewhere in the message, right-click,
Shift+F10 and the context-menu key open the whole-message actions.

### Citation freshness

Offline chat snapshots keep independent messages and omit recall citations
and summaries. Current center memory changes retire in-memory citations and
invalidate pending reads. A connected session can reload eligible citations
from the server. Other devices reconcile on notification or reconnect.

### User and persona attribution

Chat instructions distinguish a user's first-person statement from persona
traits and ask for clarification when a name refers to multiple people.
Answer support checks a direct dietary restriction against a statement by the
user. An unrelated activity or character preference cannot establish it.
Prompt guidance alone cannot guarantee correct attribution in generated text.
