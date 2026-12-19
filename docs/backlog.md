# Magi Backlog

This document tracks concrete, code-backed engineering work that remains open.
Every item must describe a current failure mode or boundary violation and have
an independently verifiable completion condition.

Product choices, speculative abstractions, permanent engineering principles,
and completed migration history do not belong here. Local decision drafts and
implementation spikes belong under `docs/dev/`; durable decisions must be
folded into the relevant source-of-truth document before implementation.

## Active Engineering

### First-run semantic search readiness and L1 status

**Open · first-run testing · batch follow-up**

On a fresh local setup, select the built-in OpenAI provider, finish onboarding
without changing the embedding mode, then chat and open Memory → Overview.
The guide gives no warning that semantic search is off. Overview correctly
reports keyword-only search but offers only a local download, even though
`text-embedding-3-small` (1536 dimensions) is already selected. The observed
run stored four L1 events, zero vectors and four failed embedding states.

[Onboarding](../frontend/src/components/onboarding/memoryModelStatus.ts) checks
the model selection and provider capability without checking the active mode.
The [onboarding save contract](product-configuration/onboarding.md) leaves
memory settings unchanged. With the default mode off, the
[L1 eligibility check](../backend/src/magi/memory/l1/lifecycle.py) still admits
work. The [publication path](../backend/src/magi/memory/l1/embeddings/events.py)
records missing results as failures. An isolated reproduction went from
`pending` to `failed` with zero provider lookups.

Verify together in the next first-run test pass:

- Onboarding and Overview distinguish a selected model from active semantic
  search. A user can find the configured remote option and the local alternative.
  Preserve explicit choices and the [recipient privacy rules](memory-system/vector-indexes.md#recipient-privacy).
- With mode off, fresh eligible events remain searchable by keyword, show
  `disabled`, and trigger no embedding requests or false failures.
- After explicitly enabling embeddings, verify indexing of new records and
  semantic retrieval of eligible earlier records after rebuild. Check that
  privacy skips and actual provider failures remain distinguishable.

### Timeline navigation shifts and Experiences flashes on refresh

**Open · first-run testing · batch follow-up**

Switch between 按时间 and 经历, then leave an empty Experiences library open.
Reproduced in a 1280 CSS px light WebKit window with the real title bar and
library components and a simulated 180 ms response returning unchanged data.

- [AppTitleBar](../frontend/src/components/layout/AppTitleBar.tsx) centers
  navigation in the space left by the scale and search controls on the calendar
  route. Experiences omits those controls. Both links shifted right by 74 px.
- [ModuleNavigation](../frontend/src/components/layout/ModuleNavigation.tsx)
  uses the same selected colors at rest. Hover overrides both selected colors,
  and the day/week/month selector uses a different selected surface. Check
  these states separately when reviewing the reported color difference.
- [usePages](../frontend/src/components/timeline/experiences/usePages.ts)
  sets loading even for a one-page background refresh. The
  [library](../frontend/src/pages/timeline/ExperiencesPage.tsx) replaces its
  empty message, search action and suggestions with filters and a loading
  indicator for about 185 ms. A simulated chat change also triggers immediate
  [invalidation](../frontend/src/hooks/useTimelineInvalidation.ts) before
  the delayed read, hiding the empty view for about 435 ms. The automatic
  [30-second refresh](../frontend/src/realtime/center-refresh.ts) reproduced
  the flash without input. The cause of the more frequent desktop events
  remains unconfirmed.

Acceptance checks for the batch:

- At a fixed window size, switching views keeps each link in place. Verify
  selected, hovered and focused styles in both themes and at narrow widths.
- Observe empty and populated libraries for at least 35 seconds and replay
  repeated change events with delayed responses. Routine refreshes preserve
  controls, focus and scroll without flashing. Real changes still appear.
- On deletion, loss of access or center reset, immediately hide affected
  private data and prevent stale responses from restoring it.

### First sync rejects NetEase Music and Chrome History records

**Open · first-run testing · batch follow-up**

The installed 0.3.6 plugins returned playback or visit times in the payload
but omitted `SourceChange.occurred_at`. The [scope check](../backend/src/magi/awareness/source_ranges.py)
rejected the page [before staging](../backend/src/magi/awareness/scheduler_contrib.py).
Neither connection advanced its checkpoint or stored any records.

The [executor](../backend/src/magi/awareness/source_sync_executor.py) retried
the same validation error after 2, 4 and 8 seconds. Two NetEase jobs took
14.34 and 14.22 seconds and a Chrome job took 14.39 seconds. The Chinese UI
then displayed an English error with a retry action.

One synthetic record reproduced the failure for each installed source.
The same check passed against local plugin sources for NetEase 0.3.10 and
Chrome 0.3.12. Marketplace installation and recovery remain unverified.

Acceptance checks for the batch:

- Test clean marketplace installs and upgrades from 0.3.6. Resume from the
  unchanged checkpoint and verify paginated imports without skips or duplicates.
  Preserve [time bounds and source requirements](plugin-development-guide.md#declaring-historical-source-reads),
  including browser URL and profile checks.
- Reject a missing timestamp once, before writing data or advancing progress.
  Show localized plugin update guidance and retain retries for transient errors.

### Right drawer motion, form consistency and accidental draft loss

**Open · first-run testing · batch follow-up**

In a 1280 × 860 light WebKit fixture with normal motion, the real
[task editor](../frontend/src/pages/tasks-pages/components/PersonalTaskEditor.tsx)
and [source picker](../frontend/src/components/sources/AddSourceSheet.tsx)
measured 576 and 512 CSS px wide. Both touched the top, bottom and right
edges. Both appeared at the final position on every sampled frame and
disappeared before the first frame after close. The shared
[Sheet](../frontend/src/components/ui/sheet.tsx) declares a 200 ms transition,
but it mounts open. The [task page](../frontend/src/pages/tasks-pages/PersonalTasksPage.tsx)
also unmounts the editor on close. Entering a title, pressing Escape and
reopening lost the unsaved title. In the source picker, the search box
scrolled out of view with the simulated catalog.

The task editor mixed 22 px native selects with 40 px inputs and a 198 px
empty notes field. Production TSX contains 25 native selects in 17 files and
18 explicit date, time or datetime-local inputs. The existing
[Select](../frontend/src/components/ui/select.tsx) and
[searchable field](../frontend/src/components/config-forms/fields.tsx)
use different triggers and menus. Settings adds further style overrides.

Acceptance checks for the batch:

- Exercise both flows through a shared drawer shell with inset edges, content
  width presets, consistent header, scrolling body and optional action bar.
  Keep search available while browsing. Preserve non-modal chat side panels.
- Verify intermediate frames on entry and exit, reduced motion, focus return
  and a single active overlay when switching from source selection to setup.
  Escape dismisses the innermost picker first. Closing a modified form via
  Escape, backdrop, cancel or close must allow the user to keep editing.
- Verify shared field styling, keyboard access, menus and calendars across
  both themes, both languages and narrow windows. Test empty selections,
  existing project links, arbitrary reminder minutes, clearing values and
  [independent due dates and reminders](product-configuration/tasks-and-delivery.md#personal-tasks).
  Check the remaining call sites and guard against new unreviewed native
  pickers outside the shared controls.

## Related references

For external message and question delivery,
see the [delivery ledger](./persistence-and-migrations.md#external-message-delivery-ledger)
and [question lifecycle](./persistence-and-migrations.md#durable-questions-and-first-answer-arbitration).
