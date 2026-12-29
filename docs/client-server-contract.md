# Client–Server Contract

Magi clients present product state and collect explicitly authorized device data.
The service owns conversation acceptance, execution, persistence, plugin execution,
memory, scheduling and conflict arbitration. iOS, Android and desktop use the same
HTTP product boundary; a desktop's local service launcher is not part of that boundary.

The [offline sample service](product-configuration/onboarding.md#offline-sample-service)
has an independent loopback gateway, a per-visit token and a separate worker.
Its `/api/demo/` routes are absent from every deployment and from the public
product export. A sample client must keep its transport and caches separate
from all configured centers.

## Feedback on a chat reply

`POST /api/messages/send` accepts optional `reply_feedback_scope` with a nonempty
text (at most 1,600 characters), session and `reply_to_message_id`. The default
feedback control sends `turn`; `relationship` or `user` require a separate user
choice. Omit the field for normal quotes. These are learning ceilings, never
commands to change a persona or to save a preference unconditionally.

The service resolves the selected final bubble in a completed, visible
exchange for the signed-in owner, session and active persona. It binds the
target identifiers and scope to the accepted user message and its projection,
without copying the old answer. Retrying a client turn preserves this decision.
Feedback cannot answer a pending ask, change delivery destinations, invoke
a skill or double as recall correction. Use the ordinary memory controls for
correction, explicit storage and forgetting.

## Contract ownership

- Product contracts cover sessions, messages, turn status, interactions, personal
  tasks, timeline entries, attachments and notifications.
- Memory browsing, search, evidence, correction and user-directed forgetting are
  product surfaces. `/api/memory/library` provides a compact, governed projection
  of the existing portrait, event, story and retrieval owners; it never exposes
  embeddings or raw storage metadata. Exact evidence reads use the same visible
  event scope and forgetting filters as the desktop memory browser.
  For the events view, `total` is a lower bound while another page is available.
  A search result of kind `experience` carries the owner-preferred title,
  attribution, occurrence time, version and at most three authorized original
  IDs. Resolve the full evidence using the protected
  `GET /api/timeline/experiences/{experience_id}/evidence` and its continuation.
  Require the same version throughout. Reauthorize before showing an experience
  and discard its evidence when the device, data epoch or access changes.
  The iOS client keeps experience search results and evidence pages in memory
  only. Each preview includes the correction status. Opening a preview fetches
  that original through `GET /api/memory/library/evidence/{event_id}`.
  Desktop history search and surrounding records use the [personal history
  routes](memory-system/event-facts.md#reading-personal-history) separately.
  These routes are outside the native product contract.
- Management contracts cover server settings, plugin installation/configuration,
  memory maintenance and diagnostics. A client implements only the management
  surfaces it presents. It does not reproduce worker bootstrap or plugin loading.
- Device collection is a separately authorized contribution to a source. It does
  not grant configuration, arbitrary tool execution or plugin installation rights.

The gateway's authenticated `/api/openapi.json` describes reachable native and
Python operations. `contracts/api/gateway_routes.json` owns native route access;
Python product routes must pass `_PUBLIC_ROUTE_METHODS`. Generated JSON contracts
under `contracts/api/` are language-independent. The TypeScript models and validators
are one consumer, not the protocol definition or a requirement for native clients.
`contracts/api/client-surface.json` classifies reachable HTTP operations into
product, optional management and device surfaces. This is an implementation
catalog, not a replacement for gateway authorization. Some existing management
responses remain dynamic; their presence in OpenAPI does not make them core
client obligations.

`contracts/api/client-product.json` combines the reachable product operations,
authentication, service identity and product event schemas for native client
generation. It is exported from the public Python routers and the native gateway
contract, including request bodies and HTTP methods. Independent clients pin the
source commit and synchronize this file; they do not maintain a second wire schema.
The export also contains optional plugin management and device observation
operations for clients presenting those surfaces. Inclusion is not a permission
grant: collector credentials retain their existing source-only restrictions.

## Versioned task, inbox and chat writes

Send the captured `x-magi-data-epoch` with `POST /api/personal-tasks/mutations`,
`POST /api/notifications/mark-read`, `POST /api/notifications/dismiss-all`,
`POST /api/notifications/{notification_id}/dismiss`,
`DELETE /api/messages/session/{session_id}/message/{message_id}` and
`POST /api/messages/session/{session_id}/detach-run`. The header is optional for
unconditional requests. When supplied, a stale epoch returns 409 before a write.
Discard stale snapshots and keep earlier pending commands isolated.

A successful message deletion with `cleanup_pending: true` means the message
has been removed and cleanup is still pending. A detach response with
`success: false` means there was no active run to detach.

Persist the exact task mutation and request ID before dispatch. A task mutation
with the same owner, request ID and command resolves its stored receipt in the
write transaction. A replay returns the current item or its deletion receipt,
even when the original response was lost. Reusing an ID with changed content
returns 409. Never issue a new ID to retry an uncertain creation.

### Keep a message in its original month

Send the captured `x-magi-data-epoch` and the exact owner `session_id` and
`message_id` to `POST /api/timeline/keeps/read`. To change the mark use
`POST /api/timeline/keeps` with the same identifiers and a required boolean
`keep`. Both return `{ "kept": true }` or `{ "kept": false }`. A supplied stale
epoch is rejected with 409 before resolving the original. The mark belongs to
the center. It is a reference to a visible, projected user message and carries
no message text, copy of an attachment, or permission to send it to a model.

On an uncertain write, check the exact pair again in the same data generation.
Do not replay an old choice over a newer one made on another device. An
unavailable original (including pending projection or withdrawal) is not a
negative receipt. Leave the conversation intact and allow a later check.

### Manage a chat turn from a sent message

Send the same reference and data epoch to `POST /api/timeline/seals/chat/read`.
The required `seal_id` is null for an available turn or a 32-character
lowercase hexadecimal handle for its current seal. The service resolves the
owner's exact projected message and its turn. Clients cannot supply a turn
ID, a reply or text. An unavailable original has no receipt.

After explicit confirmation, `POST /api/timeline/seals/chat` adds `seal: true`
and `seal_id: null` to the reference to seal the turn. To restore it, send
`seal: false` and the exact handle just reviewed. A different current handle
returns 409. Both return the resulting seal status. Persist the intended
change before dispatch. Resolve uncertain outcomes by reading the same
reference again, never by submitting the previous command automatically.

## Notifications and device push

The durable `/api/notifications` inbox carries an optional typed `target`: a chat,
personal task, memory, or extensions destination. `GET /api/notifications/{id}`
requires `x-magi-data-epoch` and rechecks visibility before opening a notification,
so clearing/restoring data between the identity read and inbox read cannot reuse an old ID. Clients fetch current interaction
state in the target conversation; opening never approves a permission or answers a
question. Deleted, resolved, or previous-data-generation targets are not replayed.
Important control requests and terminal background tasks materialize once per
request/attempt; personal-task reminders retain their existing scheduler ownership.
Chat deletion also removes its associated notification content.

`GET/PUT/DELETE /api/notifications/push` manages only the authenticated paired owner
device's APNs subscription. The Rust gateway owns tokens, credential revocation,
provider signing and HTTP/2 delivery; Python owns the bounded, content-free feed of
eligible unread inbox records. Collector grants cannot subscribe. Registrations bind
to the service data epoch, preserve their delivery position on token rotation, and
start at the current tail on first registration or a new epoch. Unsubscribing and
subscribing again deliberately skips existing inbox records.

APNs is optional and off until configured and explicitly enabled on the device.
Only interaction requests, terminal background tasks and due personal reminders
qualify; ordinary streaming progress and connection changes do not. Each subscribed
iOS device receives these inbox alerts independently of the desktop chat-banner
claim policy. Push contains only a localized generic alert, server ID, data epoch,
and notification ID; no transcript, task title, health record, credential or URL.
The app validates the service/epoch and reads authoritative content after a tap.

The delivery position advances after APNs accepts a notification; transient failures
back off up to five minutes, and invalid tokens are retired. Interaction/reminder
alerts expire after five minutes and task-result alerts after a day, avoiding stale
catch-up floods. A timeout after APNs acceptance can cause a retry (the same collapse
ID is reused); APNs acceptance is not proof that the phone displayed or read it.
The in-app inbox remains available without push. The app suppresses foreground
system banners and keeps the normal inbox/chat presentation.

## Exact send confirmation and turn state

`contracts/api/frontend-client.json` is generated from production public routes.
It includes paths, request unions and closed response schemas:

| Operation | Meaning |
| --- | --- |
| `POST /api/messages/confirmation` | Read whether the exact turn or question answer was accepted; never dispatch work |
| `GET /api/messages/session/{session_id}/turn/{turn_id}` | Read acceptance and execution/presentation status from a consistent chat-store snapshot |

A turn confirmation carries `kind: turn`, `session_id`, and the stable `turn_id`
originally supplied as `client_turn_id`. An answer confirmation carries
`kind: ask_response`, `session_id`, `request_id`, and the exact `answer`. Do not
infer either result from the last page of messages or the latest question.

Receipts return `confirmed`, `absent`, or `concluded` with `safe_to_retry`.
Retry only when authorized by a successful receipt and reuse the original identity
and payload. A timeout or unavailable store is unknown, not absence. The response
is an observation, not a reservation; concurrent requests still arbitrate through
the existing acceptance/answer transaction. An answered question remains
confirmable after a newer question opens and after restart. A different answer,
expired/cancelled question, or retired turn is not retryable. Worker restart
cancels questions whose continuations no longer exist; it does not revive permissions.

Turn snapshots read the persisted user-message anchor and `chat_turns` together.
An accepted anchor can precede runtime scheduling (`queued`). Deleted/archived
sessions and retired identities are `retired`; they cannot be recreated by retry.
`terminal` describes execution. `response_complete` describes complete persisted
response segments. `presentation_ends_at_ms` describes when all persisted bubbles
may be displayed. A terminal execution can still have future presentation work.
`revision` is an opaque chat-read revision, not a runtime sequence number.

Desktop uses these endpoints for uncertain-send confirmation and pending-turn
reconciliation. History remains the content snapshot. Local rendering can delay
bubbles, but cannot decide whether a command was durably accepted. Personal tasks
remain a separate domain from chat turns and execution traces.

## Product events and optional diagnostics

Service protocol version 3 exposes event contract version 1. `/api/server/info`
advertises `client_contract` with the schema and stream addresses. The default
`GET /api/events?scope=product` uses `ProductEvent`, exported in
`contracts/api/frontend-product-events.json` and included in the combined OpenAPI.
Each envelope contains `contract_version`, `server_id`, `epoch`, `sequence`,
`event_id`, `event_type` and the event-specific `data` directly. Clients do not
decode a runtime notification wrapper or remap internal channel names.

The gateway projects a closed set of product events: persisted message changes,
turn/presentation status, display text previews, context usage, interaction
pointers, chat memory projection hints, notification counts and resource invalidations. Unknown runtime
channels never enter this stream. Tool arguments, reasoning deltas and trace
updates stay in the authenticated, optional `scope=diagnostics` stream. Desktop
subscribes to diagnostics while its trace drawer is open; the normal chat uses
only product events. Background/delegation updates invalidate their product
snapshots instead of exposing their execution transport as the core protocol.

The gateway checks a chat event's user, session and applicable turn
against the stored notification identity before product publication.
It drops mismatches. A message change names the
same message as its embedded row and, when present, the same session as
its summary. A turn event always has a turn ID. `agent_response` carries
an accepted final message or rhythm segment with its own durable message
ID. `agent_response_chunk` carries a preview. Its per-turn `seq` starts at
zero and advances on every event, including status, reset and flush. This is
independent of SSE envelope order. Clients ignore duplicate or older chunks,
discard draft text on gaps or errors, and wait for `text_reset` or a committed
reply before displaying more text. Stream completion alone never concludes a
turn. A committed surface or terminal state closes the draft.
`turn_ux_plan` carries a committed silence or reaction with no assistant
message identity. A reaction decorates the original user turn.

The desktop client validates chat events against their generated product
schemas and the active account before changing the transcript, retiring a
message, or settling a pending request. Message and session identities must
also agree inside the event. An invalid update can trigger a history refresh
but cannot complete a pending turn. Session lists and history must match
the requested user and, where applicable, session and turn even for an
empty page. A page's context usage belongs to the same user and session.
An accepted reply updates the same row
by message ID on both the live and history paths. History rows and upserted
rows always include `attachments` as an array, empty for a text-only
message or status card. Only the owning turn can
settle. Durable history and session timestamps are milliseconds. The client
converts event timestamps from seconds at the boundary and preserves the
server's total message count across partial pages.

The drawer owns one read for the selected session and turn. A matching
diagnostic update or final response, a sequence gap, or a reconnect can wake
the reader. Overlapping wakeups queue one refresh. Closing the view, changing
sessions, clearing the session or losing diagnostic access cancels the read
and discards the detail and any model inputs. A failed or missing response
clears the displayed data. There is no turn-keyed cache of trace snapshots.

`chat_memory_projected` contains only `user_id`, `session_id` and `message_id`
of a user message whose projection has committed. A client waiting for that
exact message re-reads its authorized receipt immediately. Completion can yield
an empty receipt. The event carries no evidence, candidate, outcome or action
and does not open a notification or invalidate unrelated memory views.
Clients retain bounded polling for missed events and reconcile pending receipts
when the stream reconnects. The receipt read still checks live source visibility.

Each stream has independent epochs, sequence numbers, bounded retention and
subscriber capacity. Keep cursors per server **and scope**. Reset/clear invalidates
both streams. Gaps, expired cursors or malformed product data require re-reading
authoritative snapshots. The stream is a wake-up/display mechanism, never a
durable acceptance receipt. The gateway emits mutation hints after successful writes. Query and preview POSTs, including confirmation, embedding preflight and provider catalog reads, complete without broadcasting a state change.

Timeline album reads, import month lookup, keep status, reflection lookup
and the sealed shelf are read-only POSTs. The two album paths also support
caller cancellation. Only an explicit boolean on `POST /api/timeline/keeps`
writes a mark. Successful keep, seal and release actions publish a memory
change so connected readers can withdraw stale selections.

`frontend/src/client/http.ts` owns host-independent authenticated HTTP dispatch:
origin confinement, connection cancellation and read-only replay after session
renewal. The credential owner is injected. `SseClient` takes the service identity,
URL and authenticated fetch function; it imports no Tauri runtime. Desktop
composition supplies its existing credential storage and connection lifecycle.
Other platforms can implement these contracts in their own language and share
the JSON schemas and protocol scenarios without importing React or desktop launch
details. Service plugins own processing and product metadata; clients render
declared controls. Optional device collection has an explicit host boundary below.


## Device observation capabilities

`contracts/api/frontend-device.json` exports reachable operations and their
production schemas. Swift, Kotlin, Rust and TypeScript clients use the same wire
contract; a client does not need the Python SDK or a copy of a server plugin.

| Responsibility | Owner |
| --- | --- |
| Local system permissions, reading device data, durable offline queue | Device adapter |
| Capability/schema declaration, data validation, source-to-plugin resolution | Service |
| Normalization, source checkpointing, memory/timeline processing | Service source plugin |
| Server launch and local plugin worker lifecycle, when explicitly enabled | Platform host; never the product transport layer |

An owner creates a source-scoped collector grant for a configured, enabled source
connection. The device pairs and renews its own revocable credential. Then:

1. Read `/api/server/info` for server identity and data generation, and
   `GET /api/delivery/collector/{connection_id}` for `CollectorScope`.
2. Match the capability (`capability_id`, `protocol`, `schema_id`, `schema_version`)
   against a locally implemented adapter. `payload_schema` describes the portable
   upsert body; never execute code from this descriptor. Version 1 supports only
   `direction: observe`, `protocol: source.change.v1`, `supports_resources: false`.
3. POST the capability identity and the captured `connection_epoch` to the same
   collector path to claim collection.
   The service checks the declaration and connection generation under the source
   execution lock before changing ownership. The response contains `claimed_by`;
   local collection starts only for that device's authenticated client identity.
4. Persist observations before advancing the local collection checkpoint. Submit
   a `DeliveryBatch` to `/api/delivery/events`, with stable producer/event/stream/
   sequence identifiers and `kind: source_observation`. Its payload contains the
   captured connection generation, source type, capability identity and a `change`
   (object identity, revision, operation, observation time, portable body).
5. Remove local work only after an exact accepted receipt for the same server,
   data generation and event. Acceptance means durably admitted, not processed.
   Unknown outcomes retry the original event. Revocation, generation changes or
   unsupported schemas keep old work quarantined for explicit recovery.

At scope lookup, claim, durable admission and processing, the service checks
that the source is enabled and that the owner has granted `processing_consent`
when the source declares it. Device permission does not grant processing consent.
The [plugin development guide](./plugin-development-guide.md#receiving-durable-background-facts)
defines the optional `x-magi-object-id` and `x-magi-interval` annotations in
`payload_schema`.

The gateway injects authenticated device/source identity; caller-supplied identity
headers do not confer authority. Collector credentials cannot read chats/settings,
subscribe to SSE, execute tools, install plugins or send arbitrary `plugin_event`
messages. The service resolves the receiver from the bound source and validates the
schema before durable admission. Processing validates it again so an upgrade cannot
reinterpret previously accepted data. Connection content clears retire old epochs.

Plugin package versions may differ across device and service. The Git adapter is
validated with different package versions and the same observation schema. The
Python collector is an optional adapter host; native mobile adapters may produce
the same envelopes directly. New data formats require an explicit schema revision;
there is no fallback to the former package-version-based collector protocol.

This protocol does not advertise device actions, remote tool execution, uploaded
resource references or a general mobile plugin loader. Those require their own
capability, authorization and result contracts before being enabled. Device
observation schemas must not embed secrets or service filesystem configuration.

### Shared source data browsing

Owner clients use `/api/sources/shared` and its connection/source-scoped `records`
and `history` routes. Collector credentials cannot use these product reads.
The catalog includes retained source connections and currently registered device
collectors, so another paired client can browse data without claiming collection.
Records project only current accepted source revisions and recheck their L1
receipt visibility. Staged, deleted, governed-skipped and forgotten records are
not exposed. Opaque descending revision cursors paginate records; optional
top-level JSON field/date selectors are validated and bound by the source store.

History is a recent, per-observation receipt view, not a complete archival audit
or proof of a generated memory. `pending` means received, `claimed` processing,
`completed` processed, and `failed` requires retry. It retains no extra source
payload, uses the existing global 1,000-completed-delivery bound, and does not
count HTTP retries as new sends. The scoped retry route requeues only the selected
failed observation. Source clear/disconnect and full data clear erase the same
existing owners; these reads introduce no separate content store. Clients may
cache reads under server/client/data-epoch identity and must invalidate that cache
after local clear or forgetting. Local unsent observations remain owned by the
collector journal and must not be presented as service receipts.

### Multiple routes to one service

A client connection is identified by `server_id` and `client_id`, independently
of its network addresses. Route changes do not change local journals, drafts,
media caches, epochs, collector identities or idempotency keys. Clients may
select a verified user-configured HTTP or HTTPS route on foreground/network
changes or transport failure. Local and public HTTP addresses are allowed; the
iOS client shows a concise plaintext notice without blocking pairing or saving.
HTTPS retains normal certificate validation. Redirect rejection applies to every
route, and clients never silently rewrite the selected scheme. Signed identity
proofs do not encrypt HTTP traffic or protect initial HTTP pairing from an
intermediary. Transport choice belongs to the user.

Authenticated `/api/server/info` includes the service's persistent Ed25519
`identity_key` (standard base64). A client pins this key using its paired
address before accepting additional addresses. Credential-free
`GET /api/health?nonce=<64 lowercase hex characters>` returns `status`,
`server_id`, `nonce`, `identity_key` and a base64 `signature` over UTF-8
`magi-route-v1\n{server_id}\n{nonce}`. Verify both the pinned key and a fresh
nonce before sending any existing credential to a new address. Plain health
requests remain a minimal liveness check. Proof responses must not be cached.

Only reads may be retried automatically on another route. An uncertain write
retains its exact operation identity and uses the existing receipt protocol
before any replay. Route switching never implies a new logical connection or
a business-data epoch change. Event reconnection preserves the replay cursor.

### Speech product endpoints and cross-session message search

`contracts/api/client-product.json` includes the product-facing speech routes
(`/api/speech/asr/status`, `/api/speech/asr/transcriptions/{request_id}`,
`/api/speech/asr/transcriptions/{request_id}/cancel`,
`GET /api/speech/tts/settings`, and `/api/speech/tts/syntheses*`) while keeping
ASR/TTS model management and configuration writes on the management surface.
Capture the ASR runtime, configuration revision and data epoch before recording.
Transcription request IDs consist of a 13-digit Unix timestamp in milliseconds
and a lowercase UUID separated by a hyphen. Upload a single PCM16 mono WAV at
16 kHz, within both limits in the exported request body. A configuration change
requires a new recording. Read receipts and cancel using the original identity.
TTS segment reads return binary WAV data.

`GET /api/messages/search` performs bounded, authenticated full-text search
over active visible conversation messages (`user_text`, `ask_response`,
`command_invocation`, and visible assistant messages), excluding deleted or
archived sessions, replaced messages, internal status records and rhythm segments
whose presentation time has not arrived. The service fixes the user to its
canonical owner. Searches match literal substrings after lowercasing and
collapsing whitespace runs on both sides. Wildcards have no special meaning.
Omit `session_id` for cross-session reads. Blank IDs are invalid.
Pass the opaque `next_before` as `before` with the same query and session scope
to continue in descending creation, sequence and message identity order. A changed
session-list revision returns 409. Discard previous hits and restart on a revision
or data epoch change.

### Pairing QR payload

A paired desktop may display a version 1 QR payload for an active grant.
The complete JSON must fit in 412 UTF-8 bytes. For example,

```json
{"v":1,"code":"<64 lowercase hex characters>","addresses":["https://magi.example:8443"],"server_id":"<service UUID>","identity_key":"<base64 Ed25519 public key>"}
```

Include at most four distinct HTTP or HTTPS origins, all using the same scheme.
Exclude loopback and unspecified addresses. Never add HTTP alternatives to an
HTTPS address. With any candidates, both `server_id` and `identity_key` are
required and come from the paired service's authenticated `/api/server/info`.
Before sending the code, verify the candidate against that identity using the
credential-free nonce proof above. Only these probes may try multiple addresses.
Submit the grant once to the first verified candidate. Never retry a pairing
write at another address after an uncertain outcome. Verify each additional
route before registering it.

If there is no usable candidate, send only `v`, `code` and an empty `addresses`
array. The scanner fills in the code and leaves the address for the user to
confirm. The desktop clears the payload on dialog close or grant expiry.
