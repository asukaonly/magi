# Timeline sources and review

[Product Configuration Guide](../product-configuration-guide.md)

## Timeline Source Management

Timeline source management uses plugin-contributed Sources (data sources).
Each Source belongs to a connection: the connection identifies an account,
folder, or independently configured instance, while `source_type` describes
the kind of data and `source_id` identifies the contribution. Sources of the
same type can therefore belong to different connections. Operational status
and sync actions use `/api/sources`; timeline consumes their ingested output.

Expected product behavior:

- the Data sources overview and navigation combine installed source packages with
  backend-registered Source contributions. Packages without a registered source
  remain visible as installed and needing setup, grouped by their declared display
  group. Their detail page exposes connection creation, configuration, authorization,
  and enablement, including the real state of existing disabled or failed connections.
- active source settings render backend-registered Source contributions with `domain="timeline"`
- the frontend should not assume a fixed source list when the backend can provide dynamic source contributions
- per-source controls govern collection, and the timeline displays retained events for the selected period
- per-source behavior such as sync mode, retention, and source-specific fields should be persisted through plugin settings

This split is intentional:

- source-specific runtime settings belong to the contribution within its owning connection

Timeline sync behavior is now backed by the unified scheduler runtime.

Expected product behavior:

- manual sync should enqueue a one-shot scheduler job for the selected source
- interval sync should register a recurring schedule when the source is enabled
- watch mode may be offered as a source capability, but a source without native watch support may fall back to interval semantics
- source status may expose scheduler-backed state such as last sync, next run, last error, and the latest sync operation's mode, requested backfill range, progress state, and terminal result; source pages should poll while a backfill is active, preserve the selected range across reloads, notify on completion or failure, and then return to the source's ordinary health status
- source actions must represent the next valid operation, not only static source capabilities: unavailable sources lead to their issue details, unconfigured sources lead to configuration, configured but disabled sources lead to enablement, and only operational pull-capable sources expose sync or historical backfill; active or retrying jobs must block duplicate sync requests, and the backend must reject sync requests for unconfigured or disabled sources

## Timeline Review Surface

**Dates only** in the calendar title bar, the calendar's original reader or
the sealed records dialog replaces the reading surface with a plain calendar.
The mask also covers the experience routes. Choosing a
date keeps it covered until **Show records**. This is a temporary display
choice for the open app, including across center changes. It makes no
changes to the source, device grants or memory. Other app sections and
requests already sent are outside the mask.

The main timeline page is a semantic-zoom review surface for the user's own activity and state patterns.

Expected product behavior:

- Day, week and month are the primary views. The clock opens an hour.
  Day and hour interleave personal notes with activities in local time.
  Original titles take precedence over generic grouping labels. A chapter
  name describes the link to an experience. It does not replace the title.
  Source icons use installed plugin artwork when available.
- A daily overview uses text from that day alone. Select a passage and
  choose Find to look for those words within the day, or open the day's
  records without selecting text. On empty days, jump to the latest
  readable date or open source status. Some dates have no suitable preview.
  A failed notes request has a separate retry. Notes added to a past day
  require an explicit time or a switch to now. Both day and hour show the
  attachments and require confirmation before deleting a note.
- A week can feature one saved experience.
  Pinned experiences with eligible records in the period take priority.
  Weekly reviews can also show a separate moment and a calendar of elapsed
  days. Topics narrow the calendar only where supported by the
  corresponding summaries. Highlights and a possible comparison of two
  dates appear below the calendar so they do not shift the reading position.
- day/week/month share a compact date picker, typography, source artwork, and
  reading width. The calendar opens from the date heading; it does not occupy a
  permanent sidebar. Switching scales keeps the local reading moment separate
  from the boundary of the current period. Use the clock beside the date or
  a specific activity to read that hour. Changing month clamps the local day
  to the last day in the destination month. Return to the current period with
  the shortcut next to the date controls. Review pickers stop at the current
  local day, week or month. The current week stays selectable when it crosses
  a month or year boundary. These limits do not apply to scheduling controls.
- month → week → day navigation keeps return breadcrumbs and restores the
  previous scroll position and focus. Evidence loads only after selecting a day
  activity. Highlights and comparisons open the focused episode or original.
  Day-to-experience links carry the verified member to its chapter. Returning
  resolves it against the refreshed authorized rows, with an unavailable
  message if the member is gone.
- Weekly reviews count readable active and archived originals once,
  using the same date and source rules. A restricted device sees only its
  allowed records. A partial coverage notice means some records could not
  be checked. Summary availability is shown independently.
  The calendar remains usable without summaries or suggestions. Reading
  requires no model. Timeline omits the initial model-selection reminder
  and still reports invalid configuration. Light and dark modes follow
  the desktop appearance preference.
- Comparisons describe repeated observations. A track update does not
  establish a play count. Nearby records may describe unrelated activities.
  Suggestions to save a group or continue an experience stay separate
  from reading. Opening a comparison never adds its context to a draft.
  A calendar suggestion starts with only records from that period.
  A separate action includes eligible records on other dates. Feedback
  from the calendar applies only to the listed records.
- A calendar entry describes a plan. Day rows and evidence distinguish
  upcoming plans from entries whose attendance is unconfirmed. Recurring
  events sharing the same meeting link remain separate occurrences.
- Manual entry editors keep the primary actions visible while the body scrolls.
  Manual entries record past or present events. The local calendar, custom
  clock and backfill fields share that boundary. The editor refreshes it
  at each minute and on return to the app without replacing typed fields.
  Both time pickers reject skipped local times, including dates changed
  after selecting a time. The editor keeps the requested time visible
  until corrected and checks it again before submission. Calendar labels follow the app
  language without changing the recorded instant. Tasks and reminders can
  still be scheduled for the future.
  Closing a changed draft or reloading a conflicting revision requires a discard
  decision. Keeping the draft preserves its edits and attachments. Opening the
  editor or switching modes alone does not prompt. A memory clear immediately
  invalidates both the draft and any pending discard decision.
- Switching a manual entry between quick and long editors preserves its
  formatting. The active editor receives focus on entry. A subsequent
  move back to the mode control keeps focus there for arrow key navigation.
  Editing the plain text replaces the formatted draft. When
  saving over a formatted entry, send the new document if available, or
  explicitly clear the old document so reopening and memory projection
  read the same text.
- `hour` should reveal raw evidence and fine-grained events
- selecting a day activity opens a wide detail column or a full-width reading
  view in narrower windows, backed by the shared context bundle. Back/Escape
  restore the list position and focus. Source links and captured requests are
  available within details, with a load-more action for long groups
- From a record, read the surrounding half hour on each side, move the
  center to another record, return to the starting point or open the full
  reader. Changing the center leaves the original selection intact.
- internal IDs, source keys, and injected runtime envelopes are not activity
  titles or user requests; missing source content is reported without fabrication
- experience organization is an optional detail action. A day does not need an
  experience status banner to be a useful record
- the product may add more source types over time, but the timeline surface should stay source-agnostic at the page-structure level

## One-month album selection

Opening a month uses rules on the connected service. The album can show up to
four excerpts. The calendar remains available with zero matches or a
partial sample. Additional conversation excerpts require a choice for this
month. Only the owner's verified words qualify. Reading photos and running
selection are separate choices. No image bytes go to the selector.

Recurring music can appear as one item with two dated records. Counts
describe observations, including songs from a queue, without assuming a
complete listen or a preference. Radio records cannot supply either
highlighted date. Up to two music groups and two browsing groups can
appear. The two links open the underlying originals independently. **Arrange this month** optionally includes
recurring projects and documentation from recognized sites. Browsing
is off by default and unavailable in an import-only reading. This grant
covers a checked project or documentation name and, when available,
version labels and named page categories such as code or issues.
Unavailable, omitted and model-restricted records cannot
contribute to a group. Coverage counts the reference originals represented
by groups, so more than four originals may be represented.

A separate optional frequency comparison uses up to three preceding
calendar months on the connected service and resets with the month.
It compares the share of recorded days within the same source account
and profile, excluding radio. A brief burst of page loads cannot increase
that share. Two adequately covered previous months are required. Sparse
or incomplete data gives no frequency label. Only the resulting indicator
can accompany this month's item, never prior excerpts.

Single browser titles stay out of both monthly reading and selection requests.
Open history to look up a page deliberately. Short requests to retrieve
recent listening or browsing history are skipped unless explicitly kept.
Sensitive source labels and private browsing flags also suppress passive
previews, without changing the original record.

`POST /api/timeline/album` accepts a calendar month, IANA time zone and
explicit scope. A preview lists the configured recipient name and model,
locality and eligible count. The auxiliary selection can resolve to the
core model. Identical provider names include their instance IDs.
Confirmation is valid once for five minutes and binds the reader, month,
candidate set, recipient and policy.
Only confirmed selections send text excerpts, day numbers, kinds, sources
and temporary references. Activity groups also send the approved subject,
record and day counts, activity mix, frequency indicator when available
and up to three pairs of times, titles of tracks, page types or versions.
The model chooses references. Magi displays the selected pair using
localized wording. The preview indicates when two selection rounds are
planned. These use the same subjects in different orders and only keep
shared choices. No agreement or a vote based only on position can leave
the reading empty. A failed request may be retried. The recipient may be
remote. Already dispatched material cannot be recalled. A changed input invalidates the whole result,
including selections that did not feature that input. No generated caption
or selection is written into memory. Failure leaves the local reading
available. During a model request, stop waiting to cancel the request and
read the same scope using rules. A late selection cannot replace that
reading. The local label refers to a loopback or private endpoint
as seen by the connected service. It may run on another device. In the
optional comparison the rule and model selectors see exactly the same
eligible candidates.

The day page opens as before. From today, **Revisit last month** jumps
directly to the previous month's reading. Selecting a date opens the day.
Selecting an excerpt opens the original and its context. The week rows and
month-scoped search stay accessible when no excerpt qualifies. A previous
month's chat scope does not carry over. A separate blind trial can start
with a new month without rendering the local selection first. The open
calendar alternates the initial order for unseen months only. A rereading
can compare preferences but cannot record another first impression.
Switching to the second selection closes the first question. A submitted
impression is visible again after revealing the selectors. Only
after comparison can the reader reveal the selectors and optionally see
the date range of an explicitly saved experience. Ratings are transient.

In **Arrange this month**, leave model selection off and choose **Check
known originals**. Search the month, select a few results and check the
counts. Closing the dialog discards the list. The check stays out of blind
trials and single-import readings. It uses `POST /api/timeline/album` with
`intent: "check"` and 1–12 distinct original IDs. It rebuilds the month
without keep boosts and without adding the reference IDs to the pool.
The check uses no model, stores no ratings and returns counts only. It
separates unreadable or out-of-range references, intentional exclusions,
eligible omissions, ordinary preview matches, rule picks and the potential
model shortlist after privacy checks and budget limits. A partial scan
cannot establish all causes of a miss. This is an inspection of known
material. Use other, unopened months to assess spontaneous recall.

From a confirmed import choose **Revisit this import**. The month chooser
reads up to 1,200 recent references from that job, then verifies the
originals and their owner. Only explicit timestamps, dated filenames and
document front matter qualify. File modification times, inferred dates and
unknown speakers are excluded. The chooser returns month keys and a
partial-coverage flag. The selected month rechecks that same batch and has
its own 1,200-reference limit. Opening days or weeks returns to ordinary
calendar scope. Selection by a model still needs a separate confirmation.
Deleting the job closes this reading even if another import shares a record.

Choose **Keep in Timeline** on one of your own messages to include it
in its original month. The same menu removes the mark. The request names
the session and message. Only an unambiguous readable projection can be
marked. A mark adds no new copy of the conversation and grants no model
access. Calendar omissions and source restrictions still apply. Forgetting
the original removes the reference, and a memory clear removes all marks.

**Add a note today** creates a separate manual entry at the current time.
Only the new text is saved, with model processing off. Other authorized
devices can read the note as an ordinary manual entry. The optional link
opens in both directions only where both originals remain available.
Removing a link leaves the two records intact. Withdrawing the older
record removes access to the link without erasing today's words.

**Seal** keeps the original and excludes it from the calendar, search,
experience evidence, monthly selections, linked notes and suggestions.
A chat turn includes its matching reply when the session and turn are
known. Deleting one message leaves the rest of the turn sealed. The last
deletion removes the turn from the shelf. Restoring a seal never brings
back a deleted message. A note keeps its seal when edited. Other copies,
earlier downloads, the original conversation and independent notes remain
available. Sealing does not remove material already sent to a recipient.

In calendar search, select 2–50 originals to set aside in one operation.
Every selected original must still be readable. If one is unavailable,
the whole selection is rejected. Matching messages from one turn share
one restore handle. Restoring one handle never restores the rest of a batch.

On a paired phone, open the Timeline privacy action on your own sent
message to review the current state and confirm sealing or restoration.
This covers the projected turn and preserves any existing keep. A newer
seal on another device requires a fresh confirmation before restoration.

Open **Sealed records** deliberately to see dates and sources. Opening
the text of one item leaves it sealed. Restoring puts it back under the
usual access and selection rules. Neither opening nor restoring widens
device access. No reminder is sent. Showing less, removing a keep and
forgetting the original remain separate actions.

## Experiences and original records

Timeline has two views. Their links stay centered when changing views.
The calendar at `/timeline` opens first, with the scale and search controls
on the right and the hour picker on the left when viewing one hour. Experiences
at `/timeline/experiences` opens to a collection with All, Ongoing and
Completed filters once the collection has content. The first visit offers
direct search and up to one suggestion. Rows show the user's note, chapter
progression and latest authorized record when available. A draft shortcut
shows unfinished work. Organize opens suggestions and drafts.
Switching tabs preserves the calendar position and the collection's
reading filter, loaded depth and scroll position in the current session.
Polling, focus and timeline refreshes replace the displayed pages together
when the read completes. Chat, memory and source changes can revoke access.
They immediately clear private rows and continuation tokens before checking
access again. A previously empty collection keeps its search action visible
while its suggestion is rechecked separately. A reset clears all pages.
Settings groups hidden experiences and suggestion feedback. Individual
experiences and drafts open at `/timeline/experiences/:id` and
`/timeline/drafts/:id`. There is no Memory route for managing experiences.

- Find accepts a description or exact words. Submitting text starts two reads
  within the chosen dates and permitted sources, including retained archives. The Exact matches view
  searches titles and content across authorized history by default. A reader
  can narrow the time range and source,
  page through results and open the records before and after a match. Partial
  coverage and later corrections have distinct labels. The surrounding
  records provide context. Proximity alone does not join them to an experience.
  Keyword matches separate activity from conversation mentions when both are
  present in the loaded results. Time order remains available. Source options
  include types found in results even if the plugin is no longer installed.
  Widening the nearby window does not reset the search or its selection.
  A matching active original opens its experience at that record. Matches
  on experience text alone open the overview. Archived records are read-only and cannot be added to drafts. Date
  and source filters must match the same original in an experience. The
  reader explicitly reports when experience lookup is unavailable.
- Add another search to look for two distinct items. Each text has its
  own exact pages and suggestions under the same date and source
  controls. Switching between results preserves both searches and the
  records the reader selected. Changing a query or filter clears the results.
  Access changes also clear selections. The reader never splits text on
  conjunctions or assumes the two items happened together.
- The Related records view shows up to 30 ranked candidates with reasons such as
  shared terms or similar content. Originals already shown in the loaded
  exact results are omitted. The reader offers a switch only when both
  groups have results. Coverage and semantic search availability are shown
  separately. A ranking failure allows retry while exact results remain
  readable. For long searches a delayed hint suggests narrower dates or
  sources. The discovery request can use the gateway's five-minute POST
  budget while exact results remain available. Changing access invalidates both views. Date-only searches and
  paging do not trigger ranking. A text search reports no matches only
  after both reads finish. Incomplete coverage limits that message to the
  records checked.
- **Possible matches** appear below stronger suggestions when a search or
  an original turns up weaker clues. If these are the only additional
  results, the switch from Exact matches is labeled Possible matches.
  Check each original and use Around this time to see what else happened.
  You choose which records to include. No clue is selected automatically.
- From an uncorrected original, including an archived one, in Around this time, choose Find
  related records to look beyond the time window. The current source filter
  still applies. Surrounding records remain readable while the search runs or
  after a failure. Cancel a pending search or retry without losing the original
  and current selection. Pair feedback requires two active originals. For long originals the reader keeps the
  related results and return control in reach. Return to nearby records to browse the
  time window again. Relationships are clues and do not establish that two
  records belong to the same experience.
- If two records are unrelated, use the action beneath an inferred match
  to stop suggesting this pair in related results and topic reviews. Both
  originals, exact search results, manual selections and saved experiences
  stay intact. If the reader has a text search open, its ranked results
  refresh on rejection and undo. Independent matches remain eligible.
  Undo the decision beside the removed result or later in
  Organization settings under Suggestion feedback. Open suggestion lists
  refresh after the reader closes and the change is acknowledged, so the
  in-place undo action stays available even when the list would lose a row.
- Select records to collect a set across keywords, filters and surrounding
  windows in one open reader. Inspect, remove or clear the selection before
  continuing. Closing, failed authorization or invalidation drops it. Archived
  records can be read but cannot be selected. Draft creation checks access again.
- Check individual originals in activity details or Find. A draft starts with
  exactly that selection. Entering a description or date range in Organize
  opens Find in selection mode with nothing preselected. A phrase with no
  exact matches offers shorter excerpts to search in the same date range.
  Only explicitly chosen IDs are sent to draft creation. Draft text and
  original content stay out of URLs.
- Review the selected originals before committing. A draft can create an
  experience or add records to an ongoing one. Adding preserves the existing
  title, note, cover and chapters. For a new experience, the first selected
  record can supply the display title. Adding a title, note or cover is
  optional. The editor separates records already in the target from those
  previously removed. Confirmation requires at least one new record.
  Unfinished drafts show an editable or derived title, date and number of
  additions. A stale edit stops and requires checking the local changes
  before reloading. Source access changes invalidate private reads.
- Confirmation opens the saved experience. The reader keeps the user's
  note and the accepted review separate. Sections with a summary or photos
  initially fold the originals unless a linked original needs focus.
  A section without either shows its records immediately. On expansion,
  a section of up to eight originals shows every record by date. Longer sections include the first
  and last record, two intermediate samples and the linked original, if any.
  Expand around that record and read earlier or later pages independently.
  Paging moves the reading position to the adjacent new record and keeps
  the original selection. Records outside chapters remain accessible.
  Follow a record to its day or read
  adjacent records in place. Detail separates the user's words from
  system reviews. Edit chapters,
  remove or restore individual records, save a selection separately, or
  complete and reopen an experience. Hidden experiences can be restored in
  the hidden list. Confirming deletion removes the organization and keeps the
  originals. Forgetting originals remains a separate Memory operation.
- Show less on calendar affects calendar recommendations only. Dismiss
  suggestion applies to both the calendar and organization suggestions.
  Undo either decision from the immediate notification or the Suggestion
  feedback filter. Undoing one decision leaves the other in effect.
- Photo settings lets you show photos from a connected source in monthly
  readings and all experiences on this device. Each connection starts off.
  Earlier experience-only grants cannot enable this broader reading.
  The album returns only eligible source and connection keys before the
  choice. A matching request can return protected locators. Source photos
  and their captions never enter the model candidate set. The account name
  comes from the host, with an ID when two labels collide. The choice is
  scoped to this center, profile, source, plugin, connection and revision.
  Rebinding a connection requires a new choice, even if the ID stays the same.
  The reader verifies the current binding before requesting a ticket. If the
  status read fails or the account is disconnected, you can still remove the
  saved choice. Source detail previews use a separate choice. The underlying
  access must still be valid. The collection settings also list previous
  display choices. Turning display off hides those photos without deleting
  records or changing permissions for other uses. Manually attached photos
  and uploaded covers remain independent.
- Choose a cover from member photos, let Magi choose automatically, or hide
  it. An uploaded cover takes priority by default. Use Organize to upload or
  remove one. Choose chapter photos independently from that chapter's originals.
  The reader opens with a short landscape photo above the title and dates.
  The list and reader choose the same cover from an upload or an accessible
  member. The first chapter skips an adjacent duplicate automatically, unless
  the user specifically chose it. Without an accessible cover the reader starts
  with the title. Portraits, very wide photos and
  small images appear uncropped alongside the title. For landscape photos,
  use Photo settings to choose one of five vertical crop positions or a side view. This is
  a device-local choice for that experience and image. It never grants access,
  edits a record or adds evidence. The list keeps a small thumbnail.
  Three or more sections have a linked contents row. A chapter shows up to two photos before expansion.
  Open a photo for the original record and a link to its day. Missing or
  inaccessible photos leave the text available. No stock images are used.
  Source images, including an open original, are concealed while the app is
  hidden. On visibility recovery or window focus the viewer retires its old
  tickets and rechecks access before displaying the images again. Previously
  unavailable source images can retry on resume only under the current
  account choice and membership. An unrelated plugin update conceals images
  during the recheck without closing the settings sheet or resetting its focus.
- Organization settings control automatic discovery and model assistance
  separately. Model assistance starts off. Review requests use permitted
  original excerpts and require confirmation before the result is adopted.
  Manual organization and Find remain available without a model.

Calendar links preserve the selected period, navigation trail and focus in
navigation state. Returning reads authorized data again. A missing original
is never replaced with another item just because its timestamp is close.
See [ADR-0006](../timeline-experience-adr.md) for the ownership and revision
rules.

## Explicit attention watches

Personal Tasks → Review shows your current actions, tasks marked waiting,
and recent confirmed changes. Open an entry to inspect the task or watch
and its supporting records. This on-demand sample leaves the full lists
available. It does not infer a reply, change a task or trigger a notice.

Tasks → Watching (`/tasks/watches`) holds explicit “keep an eye on this” requests.
Users can create one in chat or the page, choose a condition and saved-source
scope, optionally set an expiry, and edit/pause/resume/stop/delete it. In chat,
each proposed watch change requires one-time confirmation of the operation and
its arguments. If a source changes during confirmation, start a new turn and
select it again. The Watching page remains directly editable. Personal task detail can open a linked watch; closing or deleting that item stops the
watch. No assistant-inferred interest silently becomes a standing instruction.

Each creation, edit or resume starts a new observation window. Only records
captured during that window and admitted after it began qualify. A device
may upload those observations out of order. A pause closes the window.
A connected source must identify one enabled, queryable account with the
same settings revision. A missing or ambiguous account stops progress.
An explicit edit with the current source starts a new grant. This also
applies after upgrading definitions saved with source labels alone.
The service inspects at most hourly and spends at most two model checks per
rolling day on each watch, with up to 24 eligible records per check. Watches
never search the web. The last successful check time excludes attempts that
failed or are still queued. The page shows pending coverage, budget deferral
and loss of a saved source separately. A watch waits for the pending records
before announcing a change. If the originals cannot fit in a check, the page
asks for review and keeps the position. A backlog can outlast the deadline.
There are at most ten active watches. The existing memory-summarizer model handles condition
checks and a second review for positive results; usage is billed through the
existing provider and usage reporting.
Before each model request leaves the capacity queue, the service checks
the current watch, expiry, access rules and cited source versions. Pausing,
removing or changing a watch invalidates a queued check and its review.

A match appears with its evidence and a discussion action. The watch finishes
until the user resumes it. From 22:00 to 08:00 local time the result stays
available on this page and the application-center notice waits. Only a still
valid result within its deadline can trigger a new notice after quiet hours.
This explicit delegation is independent of persona background-reflection and
proactive-sharing switches. Disabling persona sharing does not cancel requested
watches or reminders. Results invalidated by source deletion/correction are
withdrawn; the page distinguishes failed evaluation, withdrawn results, empty
state and unavailable reads. Offline time does not promise real-time monitoring.
When discussing explicit watches, the assistant must query their current state
before claiming progress or a last check. No notification does not prove that
the watched event has not happened: source freshness, service availability and
check budgets limit coverage.

### History range selection

First-run setup presents the same source selection and initial time controls
as a regular installation. Onboarding can suggest recent days and a schedule.
The values the user submits take precedence over those suggestions. Technical
page limits remain separate from authorization. Granting calendar access
allows listing calendars. The first read requires explicit calendar IDs,
with separate history and future windows.

History actions show only the scopes the installed source declares. Polling
alone does not authorize a historical read. Seven and thirty day reads include
today up to confirmation in the service's calendar time zone. Custom dates
include the full last day. Each page uses the same bounds and connection grant.
Changing permissions invalidates outstanding historical work. A backfill does
not change normal progress or enable ongoing access to older material.

Browser connections declare the shared `browser_history` capability. Chrome,
Edge, Firefox and Safari use scoped pulls. For recent days the first pull
fixes a lower bound at local midnight on the first authorized day. For
“from now” the bound is the admission time of the first sync, even if the
database is empty. Subsequent pulls keep that bound across restarts and
apply it before the page limit, including when a browser imports older rows.
Full history still requires explicit selection. Only Chrome currently declares
separate historical backfills.

The host binds progress to the selected location, profile and initial range,
then verifies each visit's URL, profile and observation time before staging or
replaying a page. The plugin resolves the local file and reads its native
timestamp format. Changing the selection starts a new position. If Firefox
cannot resolve a unique default or the default changes, select an explicit
profile. If existing progress cannot be attributed to the selected range,
create a new connection and choose its range. Previous records remain saved.
Repeated visits have individual identities even when the timeline groups them.

### Source grants, receipts and coverage

Source selection is checked before queueing, staging and processing a pending
page. Calendar IDs, browser profiles, canonical repository paths and photo
members must fit the chosen connection. An empty calendar selection allows
no collection. Queued pushes are bound to the original connection revision.
For dated photos the host accepts individual assets with known capture times.
The NetEase metadata callback needs the HTTPS enrichment declaration, and
Last.fm lookups additionally require an explicit strategy and permitted input.

Local Git reads require a nonempty list of selected repositories. A paired
device can own that selection when the center has no local repositories.
Only a validated observation from the currently bound client can use this
grant. A center repository list, when present, further restricts observations
to matching absolute device paths. The center compares those names without
traversing its own filesystem. Replays must pass the same binding and scope
checks as the first submission.

The latest check and unresolved dated windows describe different things.
The source list and details show policy exclusions and unverified windows
separately from the number imported. A successful run does not establish
completeness. Retained source evidence carries the same gap information into
recall and cannot support an exhaustive answer across an unresolved interval.
