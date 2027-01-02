# Personal tasks and delivery

[Product Configuration Guide](../product-configuration-guide.md)

## Personal tasks

Next, Inbox, Projects and Review appear directly in the toolbar. More views
opens Waiting, Someday, All, Completed and Cancelled. The list search applies
to the selected view. Hovering or focusing a task row reveals its delete action.
Touch devices show the action directly. Both the row and task details open the
same confirmation before deleting.

The item editor only requires a title. Its type, status, project, notes,
defer date, due date and reminder are optional. Project choices are loaded on demand in
the action editor. Search covers all returned pages. An existing project
reference remains selected even if the project is absent or a lookup fails.
The project picker is disabled during initial loading. Searching only offers
matching projects. Clear the search and select the standalone option to
remove an existing association.
Closing an edited draft asks whether to keep editing or discard it. Escape
inside a picker cancels that selection first. Saving a different field
preserves the original date and reminder precision.

Task reminders, watch expiry and one-off schedules retain the original instant
when only other fields change, including seconds and the UTC offset during
a clock rollback. Changing to a repeated local minute requires choosing an
offset. Nonexistent local minutes cannot be submitted. Calendar-only dates
remain independent of these conversions.

Tasks → Personal tasks shows next actions, the review inbox, waiting items,
someday items, projects, and completed/cancelled work. Users can create and edit
an item, record progress, continue it in chat, or delete it. Detail shows Markdown
context, source links and paginated change history. Project actions remain
individual items; completing an Agent run never automatically completes a
personal project.

Progress text stays with the open item through status changes, edits and
failed saves. If a detail refresh fails temporarily, the last confirmed
snapshot is read-only. The user can continue writing or retry the read.
Recording progress requires a successful refresh and uses the latest version.
Deletion or loss of access invalidates the snapshot and draft.
Only Record progress submits the draft. Closing the detail or leaving
for another item, a watch or a conversation first offers to keep editing or
discard the draft. Resetting local content or changing centers clears drafts.

Both personal tasks and watches subscribe to the `personal-tasks` resource
at the center. The shared refresh cycle coalesces change hints and reconciles
on focus or after 30 seconds if no hint arrives. Watch criteria, checked
sources and expiry can be discarded only after confirming dismissal. A
failed save leaves the editor open with its changes.
Cancelling watch deletion returns focus to its actions button. After
successful deletion or if the row is gone, focus returns to Create.

The next-action view includes active actions whose defer date has arrived and
whose parent project is active. Due dates do not implicitly create reminders.
The task query tool identifies its view and limits counts to matching tasks.
Calendar events and plans mentioned only in conversation fall outside that scope.
Agent reminder writes require an ISO 8601 string with an explicit UTC offset.
An invalid timestamp is rejected before persistence. A corrected command can
use the same request identifier without creating a duplicate reminder.
Reminder input uses the device timezone; the stored timezone and offset remain
explicit. Only active or waiting items can retain reminders. Completing,
cancelling, deferring to someday, or deleting an item invalidates its reminders.
A project with children requires an explicit cascading delete. The store
checks that the entire selected task and child set is absent before it
commits any deletion receipts. An incomplete deletion rolls back as a unit.
When the task is saved but reminder registration is pending, chat reports
partial completion. It does not create a second task. A synchronization
revision can also record deliberate suppression, such as a paused parent
project. For a task carrying a reminder, the mutation reports registration
only when the scheduler verifies that user's task, revision and instant in
the current pass. Other tasks can fail and retry independently.
Reminders synchronize on task changes and startup. An hourly repair pass checks
persisted schedules. If registration or reconciliation fails, one in-process
timer retries every 30 seconds, including while the scheduler database is
unavailable. Startup retries pending revisions from storage. A reminder that
became due during the interruption can be delivered once within five minutes
of its deadline.
The notification center links a delivered reminder back to the current item.

Each personal task reminder declares its delivery mode via `reminder_delivery`:
`notify` (default when created in Tasks) delivers through the notification
center and system alerts; `chat` (default when a reminder is created or newly
scheduled from conversation unless the user asks for a quiet reminder) also
delivers a persona-voiced reminder message to the originating conversation via
the outreach service. Desktop clients surface fresh due reminders and eligible
inbox alerts as system notifications, sharing the reminder claim identity with
the chat reminder message so one reminder does not trigger duplicate OS banners.

The Agent captures explicit commitments from current user communication without
requiring a special phrase. It does not turn every immediate chat request into
a new to-do. Assistant suggestions, quotations, third-party plans and generic
history imports do not directly create active commitments. Explicit source
proposals enter the inbox for acceptance. Source refresh cannot overwrite user
edits or revive a deleted candidate. Users can start a review themselves; review
suggestions do not silently reorganize their commitments.

## Delivery destinations

The chat composer can override default destinations for one new ordinary message.
Choose default destinations, the current conversation only, or explicit additional
destinations. The choice participates in draft identity, stays unchanged on retry,
and resets after the submitted draft is cleared or the conversation changes.
An active task retains its original destinations; its control replies, recall
feedback, and first-context onboarding do not change that route.

An external message destination must be an
[approved private account](memory-settings.md#private-channel-accounts).
The catalog excludes unconfirmed and group recipients. Removing owner approval
also blocks a queued private message at the next send check, even if an old
destination preference remains. Audio output has its own device selection.

Settings → Channels lists known recipient/thread bindings separately from installed
channel packages. Users can select additional messaging or audio destinations for completed
replies; the originating conversation still receives its reply. Connection and
thread identity remain part of every selection. Unavailable connections remain
visible, and removed destinations must be deselected before saving. Audio-only
devices render readable reply prose through the configured speech engine.

`GET /api/channels/endpoints` discovers destinations. The authenticated
`GET/PUT /api/channels/delivery-preferences` API owns destination selection and
rejects unknown targets. General configuration writes update owned
preference keys individually and cannot overwrite destination selection with an
older settings snapshot.

Channel settings show the 50 most recent external delivery records, including
queued, sent, unconfirmed, failed and expired states. Refresh reads the persistent
ledger; it does not resend messages. Unconfirmed sends may have reached the provider
and are not automatically replayed without provider idempotency. Hidden or cleared
conversations are excluded. Changing destination preferences affects future accepted
messages, not already queued deliveries.


### Queued speech destinations

An audio destination receives one complete PCM16 WAV, capped at 60 seconds and
2 MiB. Markdown prose is cleaned by the existing speech cleaner; code blocks,
tables, URLs and attachments stay in the conversation rather than being read.
Long or unreadable output fails explicitly without partial playback or truncation.
All segments must synthesize before the output channel receives the clip.

Text and speech destinations have independent durable attempts. Synthesis failure
is a definite failure; an uncertain device call is never replayed automatically.
The receipt retains the device's actual evidence: accepted, playing, or completed.
The delivery status panel shows that evidence; acceptance does not imply audible
completion. Refresh reads the last persisted receipt and does not replay or poll
the device. Speech shares the existing engine and clear boundary; cancellation
waits for native inference to drain and discards its late output.
