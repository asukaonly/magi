import { cn } from '@/lib/utils';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation } from 'react-router';
import { useTranslation } from 'react-i18next';
import { Search, X } from 'lucide-react';
import { Checkbox } from '@/components/ui/checkbox';
import { Button } from '@/components/ui/button';
import { Tabs, TabsList, TabsTrigger, TabsContent } from '@/components/ui/tabs';
import { Input } from '@/components/ui/input';
import { LoadingSpinner } from '@/components/ui/loading-spinner';
import { readRecallEventId, useRecallFromRecord } from '@/hooks/useRecallFromRecord';
import { useMemory } from '@/hooks/useMemory';
import { useDeveloperMode } from '@/hooks/useDeveloperMode';
import { shouldSubmitOnEnter } from '@/utils/keyboard';
import { getAssertionDisplayText, getAssertionStatusLabel } from '@/utils/memory-assertion-copy';
import { traceSpeaker, traceTime } from '@/domain/memory/tracePresentation';
import { getMemorySourceLabel } from '@/utils/memory-source-copy';
import type { MemorySearchResultPayload } from '@/api/modules/memory';
import { MemoryEvidenceButton } from '@/components/memory/evidence/MemoryEvidenceButton';
import { memoryEvidenceIds, parseMemoryRecordRef, searchEvidenceTarget } from '@/domain/memory/evidence';
import { EmptyStateAvailableSources } from '@/components/empty-state/EmptyStateAvailableSources';
import { QuickEntrySheet } from '@/components/timeline/manual-entries/QuickEntrySheet';
import { MemoryArchiveHistory } from './MemoryArchiveHistory';
import { RecallResults } from './RecallResults';
import MemoryPageFrame, {
  memoryToolbarItemClass,
  MEMORY_FILTER_INPUT_CLASS,
  MEMORY_EMPTY_PANEL_CLASS,
} from './MemoryPageFrame';

type MemorySearchItem = Record<string, unknown>;

type RecallResultField = keyof Pick<
  MemorySearchResultPayload,
  | 'l0_workbench'
  | 'l1_events'
  | 'l1_evidence_bundles'
  | 'l1_timeline_summary'
  | 'l2_entity_cards'
  | 'l2_relationships'
  | 'l2_assertions'
  | 'l2_episodes'
  | 'l2_experiences'
  | 'l2_state_facts'
  | 'l2_state_history'
  | 'l3_reflections'
  | 'l4_procedures'
  | 'structured_results'
>;

const SEARCH_RESULT_SECTIONS: Array<{
  field: RecallResultField;
  titleKey: string;
}> = [
  { field: 'structured_results', titleKey: 'structured' },
  { field: 'l2_experiences', titleKey: 'experiences' },
  { field: 'l2_episodes', titleKey: 'episodes' },
  { field: 'l2_state_facts', titleKey: 'stateFacts' },
  { field: 'l2_state_history', titleKey: 'stateHistory' },
  { field: 'l2_relationships', titleKey: 'relationships' },
  { field: 'l2_assertions', titleKey: 'assertions' },
  { field: 'l2_entity_cards', titleKey: 'entities' },
  { field: 'l1_events', titleKey: 'events' },
  { field: 'l1_evidence_bundles', titleKey: 'evidenceBundles' },
  { field: 'l1_timeline_summary', titleKey: 'timelineSummary' },
  { field: 'l3_reflections', titleKey: 'summaries' },
  { field: 'l4_procedures', titleKey: 'procedures' },
  { field: 'l0_workbench', titleKey: 'workbench' },
];

type StandardRecallGroupId = 'memories' | 'aboutYou' | 'records' | 'dialogue';

const STANDARD_RESULT_GROUP_ORDER: readonly StandardRecallGroupId[] = [
  'memories',
  'aboutYou',
  'records',
  'dialogue',
];

const STANDARD_GROUP_SOURCE_FIELDS: readonly RecallResultField[] = [
  'l2_experiences',
  'l2_episodes',
  'l3_reflections',
  'structured_results',
  'l2_state_facts',
  'l2_state_history',
  'l2_relationships',
  'l2_assertions',
  'l2_entity_cards',
  'l1_events',
  'l1_timeline_summary',
];

const FACT_STRUCTURED_DOMAINS = new Set(['profile', 'fact', 'assertion', 'relationship', 'entity']);
const MEMORY_STRUCTURED_DOMAINS = new Set(['experience', 'episode', 'summary', 'reflection']);

/** Preserve ranked hits first. Session bundles are containers, not extra records.
 * Only explicit hits in their governed subset may supplement the ranked list.
 */
function standardOriginals(results: MemorySearchResultPayload, includeConversation: boolean): MemorySearchItem[] {
  const originals = getSearchItems(results.l1_events);
  const seen = new Set(originals.map(item => item.event_id));
  for (const bundle of getSearchItems(results.l1_evidence_bundles)) {
    const eligible = new Map(getSearchItems(bundle.answer_events).map(event => [event.event_id, event]));
    for (const id of memoryEvidenceIds(bundle.hit_event_ids)) {
      if (seen.has(id)) continue;
      const event = eligible.get(id);
      if (!event || !pickReadableValue(event, TITLE_FIELDS)) continue;
      const dialogue = event.conversation_only === true || event.l1_retrieval_scope === 'conversation_only'
        || event.author_type === 'assistant';
      if (dialogue && !includeConversation) continue;
      seen.add(id);
      originals.push(dialogue ? { ...event, conversation_only: true } : event);
    }
  }
  return originals;
}

function classifyStandardRecallGroup(
  field: RecallResultField,
  item: MemorySearchItem,
): StandardRecallGroupId | null {
  if (item.conversation_only === true) return 'dialogue';
  if (field === 'l0_workbench' || field === 'l4_procedures') {
    return null;
  }
  if (field === 'l2_experiences' || field === 'l2_episodes' || field === 'l3_reflections') {
    return 'memories';
  }
  if (
    field === 'l2_state_facts'
    || field === 'l2_state_history'
    || field === 'l2_relationships'
    || field === 'l2_assertions'
    || field === 'l2_entity_cards'
  ) {
    return 'aboutYou';
  }
  if (field === 'l1_events' || field === 'l1_timeline_summary') {
    return 'records';
  }
  // Classify structured_results by item semantics instead of blindly by field name:
  // photo/browser/music aggregations belong under Activity Records; fact/assertion items belong under About You.
  const domain = typeof item.domain === 'string' ? item.domain.trim().toLowerCase() : '';
  if (typeof item.assertion_id === 'string' || typeof item.triple_id === 'string' || FACT_STRUCTURED_DOMAINS.has(domain)) {
    return 'aboutYou';
  }
  if (
    typeof item.experience_id === 'string'
    || typeof item.episode_id === 'string'
    || typeof item.summary_id === 'string'
    || MEMORY_STRUCTURED_DOMAINS.has(domain)
  ) {
    return 'memories';
  }
  return 'records';
}

function getEvidenceDedupeKey(item: MemorySearchItem): string | null {
  if (typeof item.assertion_id === 'string' && item.assertion_id.trim()) {
    return `assertion:${item.assertion_id.trim()}`;
  }
  if (typeof item.triple_id === 'string' && item.triple_id.trim()) {
    return `relationship:${item.triple_id.trim()}`;
  }
  if (typeof item.experience_id === 'string' && item.experience_id.trim()) {
    return `experience:${item.experience_id.trim()}`;
  }
  if (typeof item.episode_id === 'string' && item.episode_id.trim()) {
    return `episode:${item.episode_id.trim()}`;
  }
  if (typeof item.summary_id === 'string' && item.summary_id.trim()) {
    return `summary:${item.summary_id.trim()}`;
  }
  if (typeof item.event_id === 'string' && item.event_id.trim()) {
    return `event:${item.event_id.trim()}`;
  }
  const ref = parseMemoryRecordRef(item.record_ref);
  if (ref) {
    return `${ref.kind}:${ref.id}`;
  }
  if (typeof item.id === 'string' && item.id.trim()) {
    return `id:${item.id.trim()}`;
  }
  return null;
}

function mergeDuplicateSearchEntry(
  existing: { field: RecallResultField; item: MemorySearchItem },
  incoming: { field: RecallResultField; item: MemorySearchItem },
): { field: RecallResultField; item: MemorySearchItem } {
  const mergedEvidenceIds = memoryEvidenceIds([
    ...memoryEvidenceIds(existing.item.evidence_event_ids ?? existing.item.evidence_events ?? existing.item.source_event_ids),
    ...memoryEvidenceIds(incoming.item.evidence_event_ids ?? incoming.item.evidence_events ?? incoming.item.source_event_ids),
  ]);
  const mergedItem: MemorySearchItem = {
    ...incoming.item,
    ...existing.item,
    ...(mergedEvidenceIds.length > 0 ? { evidence_event_ids: mergedEvidenceIds } : {}),
  };
  return { field: existing.field, item: mergedItem };
}

const TITLE_FIELDS = [
  'display_text',
  'natural_summary',
  'display_title',
  'user_label',
  'title',
  'headline',
  'label',
  'name',
  'summary',
  'evidence_text',
  'content',
  'event_summary',
  'slice_narrative',
  'user_note',
  'skill_name',
  'procedure',
  'predicate',
  'subject',
  'object',
];

const BODY_FIELDS = [
  'natural_summary',
  'evidence_text',
  'content',
  'summary',
  'description',
  'slice_narrative',
  'slice_sensory_detail',
  'standout_reason',
  'text',
  'value',
  'excerpt',
  'snippet',
  'evidence',
  'activity',
  'result',
  'reason',
  'rationale',
  'details',
];

const META_FIELDS = ['status', 'source_domain', 'source_type', 'source', 'memory_domain'];

// An evidence reference inside a summary is not an independent original hit.
function isOriginalHit(field: RecallResultField, item: MemorySearchItem, id: string): boolean {
  if (field === 'l1_events') return item.event_id === id;
  return field === 'structured_results' && getEvidenceDedupeKey(item) === `event:${id}`;
}

export const MemoryRecallPage = () => {
  const eventId = readRecallEventId(useLocation().state);
  return <RecallView key={eventId} eventId={eventId} />;
};

function RecallView({ eventId }: { eventId: string | null }) {
  const { t, i18n } = useTranslation('app');
  const developerMode = useDeveloperMode();
  const [activeTab, setActiveTab] = useState<'active' | 'history'>('active');
  const [showRawLayers, setShowRawLayers] = useState(false);
  const [showDiagnostics, setShowDiagnostics] = useState(false);
  const [hasSearched, setHasSearched] = useState(false);
  const [entrySheetOpen, setEntrySheetOpen] = useState(false);
  const viewport = useRef<HTMLDivElement>(null);
  const composing = useRef(false);
  const {
    loading, stats, searchQuery, setSearchQuery, searchResults, searching, searchError, handleSearch,
    includeConversation, setIncludeConversation, cancelSearch, searchInterrupted, searchAccessDenied,
  } = useMemory({ initialLoadScope: 'overview', progressiveSearch: true });

  const resetSearch = useCallback(() => {
    setHasSearched(false);
    setSearchQuery('');
    setIncludeConversation(false);
  }, [setSearchQuery, setIncludeConversation]);
  const recordDraft = useRecallFromRecord(eventId, setSearchQuery, resetSearch);
  const { release } = recordDraft;
  useEffect(() => {
    if (searchAccessDenied) release();
  }, [release, searchAccessDenied]);
  const selected = searchAccessDenied ? undefined : recordDraft.selected;
  const speaker = selected && traceSpeaker(selected, t);
  const oneTimeScope = selected?.conversationOnly === true;
  const isDeveloper = developerMode === true;
  const effectiveRawLayers = isDeveloper && showRawLayers;
  const effectiveDiagnostics = isDeveloper && showDiagnostics;

  const displaySections: Array<{
    key: string;
    label: string;
    entries: Array<{ field: RecallResultField; item: MemorySearchItem }>;
  }> = effectiveRawLayers
    ? SEARCH_RESULT_SECTIONS.map((section) => ({
      key: section.field,
      label: t(`memory.recall.sections.${section.titleKey}`),
      entries: getSearchItems(searchResults[section.field]).map((item) => ({
        field: section.field,
        item,
      })),
    })).filter((section) => section.entries.length > 0)
    : (() => {
      const grouped: Record<
        StandardRecallGroupId,
        Array<{ field: RecallResultField; item: MemorySearchItem }>
      > = {
        memories: [],
        aboutYou: [],
        records: [],
        dialogue: [],
      };
      const seenIndexByKey = new Map<string, { groupId: StandardRecallGroupId; index: number }>();

      for (const field of STANDARD_GROUP_SOURCE_FIELDS) {
        const items = field === 'l1_events'
          ? standardOriginals(searchResults, includeConversation)
          : getSearchItems(searchResults[field]);
        for (const item of items) {
          const groupId = classifyStandardRecallGroup(field, item);
          if (!groupId) continue;
          if (field === 'l1_timeline_summary') {
            const originals = memoryEvidenceIds(item.supporting_event_ids);
            if (originals.length === 1 && seenIndexByKey.has(`event:${originals[0]}`)) continue;
          }
          const entry = { field, item };
          const dedupeKey = getEvidenceDedupeKey(item);
          if (dedupeKey) {
            const seen = seenIndexByKey.get(dedupeKey);
            if (seen) {
              grouped[seen.groupId][seen.index] = mergeDuplicateSearchEntry(
                grouped[seen.groupId][seen.index],
                entry,
              );
              continue;
            }
            seenIndexByKey.set(dedupeKey, { groupId, index: grouped[groupId].length });
          }
          grouped[groupId].push(entry);
        }
      }

      return STANDARD_RESULT_GROUP_ORDER
        .map((groupId) => ({
          key: groupId,
          label: t(`memory.recall.groups.${groupId}`),
          entries: grouped[groupId],
        }))
        .filter((group) => group.entries.length > 0);
    })();

  const runSearch = () => {
    if (!searchQuery.trim() || searching) return;
    setHasSearched(true);
    void handleSearch();
  };

  const noResults = displaySections.length === 0;
  const hasLoadedMemoryTotal = typeof stats.stored_records === 'number';
  const memoryTotal = stats.stored_records ?? 0;
  const showColdStartGuide = !recordDraft.status && !loading && hasLoadedMemoryTotal && memoryTotal === 0 && !hasSearched && noResults;
  const showSearching = hasSearched && searching;
  const preview = showSearching && !noResults;
  const degraded = searchResults.trace?.model_budget?.degraded === true;
  const partial = degraded || searchResults.trace?.assertion_semantic_incomplete === true;
  const archive = searchResults.trace?.archive_coverage;
  const continuation = archive?.next_cursor;
  const archiveIncomplete = archive && archive.status !== 'complete';
  const complete = hasSearched && !searching && !searchError && !searchInterrupted && !archiveIncomplete && !partial;
  const selectedHit = selected && hasSearched && displaySections.some(section =>
    section.entries.some(({ field, item }) => isOriginalHit(field, item, selected.event_id)),
  );
  const changeTab = (tab: 'active' | 'history') => {
    if (tab !== activeTab && searching) cancelSearch();
    setActiveTab(tab);
  };

  const activeSearch = (
    <>
      {showColdStartGuide && (
        <div className="mb-6 flex flex-col gap-4">
          <p className="text-sm text-muted-foreground">
            {t('memory.recall.emptyStateIntro')}
          </p>
          <EmptyStateAvailableSources />
          <Button type="button" size="sm" variant="outline" className="self-start rounded-full px-4 text-xs"
            onClick={() => setEntrySheetOpen(true)}>
            {t('memory.recall.manualEntry')}
          </Button>
        </div>
      )}
      <section data-testid="memory-recall-search" className="space-y-4">
        {selected ? (
          <div className="flex items-center justify-between gap-2 text-sm text-muted-foreground">
            <div className="min-w-0 flex-1 space-y-1">
              {speaker && <span className="text-xs font-medium text-foreground">{speaker}</span>}
              <p className="wrap-break-word" role="status">
                {hasSearched || searchQuery !== selected.excerpt
                  ? t('memory.recall.selectedExcerpt', { excerpt: selected.excerpt })
                  : t('memory.recall.fromRecord')}
              </p>
            </div>
            <MemoryEvidenceButton label={t('memory.recall.viewOriginal')} target={{
              recordRef: { kind: 'event', id: selected.event_id }, title: selected.excerpt,
            }} onChanged={recordDraft.reset} />
            <Button size="sm" variant="ghost" className="shrink-0 px-2" aria-label={t('memory.recall.endSelection')}
              onClick={() => { recordDraft.reset(); recordDraft.input.current?.focus(); }}>
              <X className="size-4" aria-hidden />
            </Button>
          </div>
        ) : !searchAccessDenied && recordDraft.status && (
          <p role="status" className="text-sm text-muted-foreground">
            {t(recordDraft.status === 'loading' ? 'common.loading' : 'memory.recall.unavailableRecord')}
          </p>
        )}
        <div className="grid gap-2 md:grid-cols-[minmax(0,1fr)_auto]">
          <Input
            ref={recordDraft.input}
            className={MEMORY_FILTER_INPUT_CLASS}
            value={searchQuery}
            aria-label={t('memory.recall.searchPlaceholder')}
            onChange={(e) => {
              if (recordDraft.status && !selected) recordDraft.release();
              if (oneTimeScope && hasSearched && includeConversation) setIncludeConversation(false);
              setHasSearched(false);
              setSearchQuery(e.target.value);
            }}
            placeholder={t('memory.recall.searchPlaceholder')}
            onCompositionStart={() => { composing.current = true; }}
            onCompositionEnd={() => { composing.current = false; }}
            onBlur={() => { composing.current = false; }}
            onKeyDown={(event) => {
              if (shouldSubmitOnEnter(event, composing.current)) runSearch();
            }}
          />
          <Button onClick={runSearch} disabled={searching || !searchQuery.trim()} aria-label={t('common.search')}>
            {searching ? <LoadingSpinner className="h-4 w-4 text-primary-foreground" /> : <Search className="h-4 w-4" />}
          </Button>
        </div>

        <div className="flex min-h-8 flex-wrap items-center justify-between gap-x-4 gap-y-1">
          <label className="flex w-fit cursor-pointer items-center gap-2 text-sm">
            <Checkbox checked={includeConversation} onChange={(event) => {
              setHasSearched(false);
              setIncludeConversation(event.target.checked);
            }} />
            {t(oneTimeScope ? 'memory.recall.includeThisDialogue' : 'memory.recall.includeConversation')}
          </label>
          {showSearching && (
            <div role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
              <span>{t(preview ? 'memory.recall.searchingMore' : 'memory.recall.searching')}</span>
              <Button variant="ghost" size="sm" className="h-8" onClick={cancelSearch}>{t('common.cancel')}</Button>
            </div>
          )}
        </div>

        {hasSearched && searchInterrupted ? (
          <div role="status" className={MEMORY_EMPTY_PANEL_CLASS}>
            <p>{t('memory.recall.interrupted')}</p>
            {searchQuery.trim() && <Button variant="outline" onClick={runSearch}>{t('common.retry')}</Button>}
          </div>
        ) : null}

        {hasSearched && !searching && archiveIncomplete ? (
          <aside role={archive.errors ? 'alert' : 'status'} className={`${MEMORY_EMPTY_PANEL_CLASS} space-y-2`}>
            {archive.status === 'stale' ? <p>{t('memory.recall.restart')}</p> : null}
            {archive.status === 'skipped' ? <p>{t('memory.recall.skipped')}</p> : null}
            {archive.errors > 0 ? <p>{t('memory.recall.archiveErrors', { issues: archive.errors })}</p> : null}
            {archive.budget_exhausted ? (
              <p>{t('memory.recall.archiveProgress', {
                files: archive.scanned_files, rows: archive.scanned_rows,
              })} {archive.oldest_scanned_ts !== null ? t('memory.recall.earliestBatch', {
                date: new Date(archive.oldest_scanned_ts * 1000).toLocaleDateString(i18n.language),
              }) : null}</p>
            ) : null}
            <div className="flex flex-wrap gap-2">
              {continuation ? (
                <Button variant="outline" onClick={() => { void handleSearch(undefined, continuation); }}>
                  {t('memory.recall.continue')}
                </Button>
              ) : null}
              {archive.errors > 0 || archive.status === 'stale'
                ? <Button variant="outline" onClick={runSearch}>{t('common.retry')}</Button> : null}
              <Button variant="outline" onClick={() => changeTab('history')}>{t('memory.recall.browseArchive')}</Button>
            </div>
          </aside>
        ) : null}

        {complete && selected && !selectedHit ? (
          <div role="status" className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
            <span>{t(oneTimeScope && !includeConversation ? 'memory.recall.outsideDialogue' : 'memory.recall.selectionMiss')}</span>
            <Button variant="outline" size="sm" onClick={() => {
              recordDraft.input.current?.focus();
              recordDraft.input.current?.select();
            }}>{t('memory.recall.tryOtherWords')}</Button>
          </div>
        ) : complete && noResults ? (
          <div className={MEMORY_EMPTY_PANEL_CLASS}>{t('memory.recall.noResults')}</div>
        ) : null}

        {hasSearched && !searching && partial ? <div role="alert" className={MEMORY_EMPTY_PANEL_CLASS}>
          <p>{t(degraded ? 'memory.recall.semanticIncomplete' : 'memory.recall.partial')}</p>
          <Button variant="outline" onClick={runSearch}>{t('common.retry')}</Button>
        </div> : null}

        {searchError ? (
          <div role="alert" className={MEMORY_EMPTY_PANEL_CLASS}>
            <p>{t(searchAccessDenied ? 'memory.recall.accessDenied' : noResults ? 'memory.recall.searchFailed' : 'memory.recall.previewOnly')}</p>
            {!searchAccessDenied && <Button variant="outline" onClick={runSearch}>{t('common.retry')}</Button>}
          </div>
        ) : null}

        {(!noResults || complete) && (
          <RecallResults
            stage={preview ? 'preview' : searchError || archiveIncomplete || partial ? 'partial' : 'complete'}
            viewport={viewport}
            input={recordDraft.input}
            onChanged={() => {
              if (selected) recordDraft.reset();
              else if (searching) cancelSearch();
              else runSearch();
            }}
          >
            {open => noResults ? null : displaySections.map((section) => (
              <section key={section.key} data-testid={`memory-recall-group-${section.key}`} className="space-y-2">
                <div className="flex items-center justify-between gap-3">
                  <h2 className="text-sm font-semibold text-[hsl(var(--memory-title))]">
                    {section.label}
                  </h2>
                  <span className="text-xs text-[hsl(var(--memory-muted))]">
                    {t('memory.recall.resultCount', { count: section.entries.length })}
                  </span>
                </div>
                <div className="grid gap-2">
                  {section.entries.map(({ field, item }, index) => {
                    const assertion = field === 'l2_assertions' || typeof item.assertion_id === 'string';
                    const title = assertion
                      ? getAssertionDisplayText(item)
                      : getSearchItemTitle(item, getResultFallback(field, item, index, t));
                    const body = assertion ? null : getSearchItemBody(item, title);
                    const marked = selected && selectedHit && isOriginalHit(field, item, selected.event_id);
                    const meta = getSearchItemMeta(item, t, effectiveRawLayers);
                    if (item.archived === true) meta.unshift(t('memory.recall.archived'));
                    const occurredAt = item.timestamp ?? item.occurred_at ?? item.time_start ?? item.period_start;
                    if (field === 'l1_events') {
                      const speaker = traceSpeaker(item, t);
                      const time = traceTime(item, i18n.language, t);
                      if (speaker) meta.unshift(speaker);
                      if (time) meta.unshift(time);
                    } else if (typeof occurredAt === 'number' && Number.isFinite(occurredAt) && Math.abs(occurredAt) <= 8.64e12) {
                      meta.unshift(new Date(occurredAt * 1000).toLocaleString(i18n.language));
                    }
                    return (
                      <article
                        key={effectiveRawLayers ? `${field}-${getSearchItemKey(item, index)}` : getEvidenceDedupeKey(item) ?? `${field}-${index}`}
                        className="rounded-lg border border-[hsl(var(--memory-border)/0.46)] bg-[hsl(var(--memory-panel-elevated)/0.62)] px-4 py-3"
                      >
                        <div className="flex flex-col gap-2 sm:flex-row sm:items-start sm:justify-between">
                          <div className="min-w-0 space-y-1">
                            {marked && <span className="inline-flex rounded bg-[hsl(var(--memory-accent-soft))] px-2 py-1 text-xs font-medium text-[hsl(var(--memory-title))]">
                              {t('memory.recall.selectionHit')}
                            </span>}
                            <h3 className="wrap-break-word text-sm font-semibold leading-6 text-[hsl(var(--memory-title))]">
                              {title}
                            </h3>
                            {body ? (
                              <p className="wrap-break-word text-sm leading-6 text-[hsl(var(--memory-body))]">
                                {body}
                              </p>
                            ) : null}
                          </div>
                          {meta.length > 0 ? (
                            <div className="flex flex-wrap gap-1 sm:justify-end">
                              {meta.map((value) => (
                                <span
                                  key={value}
                                  className="rounded-md bg-[hsl(var(--memory-panel-subtle)/0.72)] px-2 py-1 text-xs text-[hsl(var(--memory-muted))]"
                                >
                                  {value}
                                </span>
                              ))}
                            </div>
                          ) : null}
                        </div>
                        <MemoryEvidenceButton target={searchEvidenceTarget(item, title)} onOpen={open} />
                      </article>
                    );
                  })}
                </div>
              </section>
            ))}
          </RecallResults>
        )}

        {isDeveloper ? (
          <div className="space-y-3 pt-1">
            <div className="flex flex-wrap items-center gap-4">
              <button
                type="button"
                aria-pressed={showRawLayers}
                className="text-xs text-[hsl(var(--memory-muted))] underline-offset-2 hover:underline"
                onClick={() => setShowRawLayers((v) => !v)}
              >
                {t('memory.recall.rawLayersToggle')}
              </button>
              <button
                type="button"
                aria-pressed={showDiagnostics}
                className="text-xs text-[hsl(var(--memory-muted))] underline-offset-2 hover:underline"
                onClick={() => setShowDiagnostics((v) => !v)}
              >
                {t('memory.recall.advancedToggle')}
              </button>
            </div>
            {effectiveDiagnostics ? (
              <div data-testid="memory-recall-diagnostics" className="rounded-xl border border-[hsl(var(--memory-border)/0.46)] bg-[hsl(var(--memory-panel-subtle)/0.36)] px-4 py-3 text-xs text-[hsl(var(--memory-muted))]">
                <pre>{JSON.stringify(searchResults.trace ?? {}, (key, value: unknown) => key === 'next_cursor' ? undefined : value, 2)}</pre>
              </div>
            ) : null}
          </div>
        ) : null}
      </section>
    </>
  );

  return (
    <Tabs className="h-full" value={activeTab} onValueChange={value => {
      if (value === 'active' || value === 'history') changeTab(value);
    }}>
      <MemoryPageFrame
        viewportRef={viewport}
        title={t('memory.recall.title')}
        description={t('memory.recall.subtitle')}
        hideHeader
        subToolbar={(
          <TabsList aria-label={t('memory.recall.title')} className="h-auto gap-1 bg-transparent p-0">
            {(['active', 'history'] as const).map((tab) => (
              <TabsTrigger
                key={tab}
                value={tab}
                className={cn(
                  memoryToolbarItemClass(activeTab === tab),
                  'py-0 data-[state=active]:bg-[hsl(var(--memory-accent-soft)/0.62)] data-[state=active]:text-[hsl(var(--memory-title))] data-[state=active]:shadow-none',
                )}
              >
                {t(tab === 'active' ? 'memory.recall.history.active' : 'memory.recall.history.tab')}
              </TabsTrigger>
            ))}
          </TabsList>
        )}
      >
        <TabsContent value="active" className="mt-0">{activeSearch}</TabsContent>
        <TabsContent value="history" className="mt-0"><MemoryArchiveHistory /></TabsContent>
        <QuickEntrySheet
          open={entrySheetOpen}
          onClose={() => setEntrySheetOpen(false)}
          onSaved={() => setEntrySheetOpen(false)}
        />
      </MemoryPageFrame>
    </Tabs>
  );
}

export default MemoryRecallPage;

const getSearchItems = (value: unknown): MemorySearchItem[] => (
  Array.isArray(value) ? value.filter(isRecord) : []
);

const isRecord = (value: unknown): value is MemorySearchItem => (
  typeof value === 'object' && value !== null && !Array.isArray(value)
);

const getSearchItemKey = (item: MemorySearchItem, index: number): string => {
  const key = pickReadableValue(item, ['event_id', 'id', 'summary_id', 'episode_id', 'experience_id', 'skill_id']);
  return key || String(index);
};

const getResultFallback = (
  field: string,
  item: MemorySearchItem,
  index: number,
  t: (key: string, options?: Record<string, unknown>) => string
): string => {
  const sourceEventCount = item.source_event_count;
  if ((field === 'l2_episodes' || field === 'l2_experiences') && typeof sourceEventCount === 'number') {
    return t('memory.recall.episodeFallback', { count: sourceEventCount });
  }
  const observationCount = item.observation_count;
  if (typeof observationCount === 'number' && observationCount > 0) {
    return t('memory.recall.observationFallback', { count: observationCount });
  }
  return t('memory.recall.resultFallback', { index: index + 1 });
};

const getSearchItemTitle = (item: MemorySearchItem, fallback: string): string => (
  pickReadableValue(item, TITLE_FIELDS) || fallback
);

const getSearchItemBody = (item: MemorySearchItem, title: string): string | null => {
  return pickReadableValue(item, BODY_FIELDS, new Set([title]));
};

const getSearchItemMeta = (item: MemorySearchItem, t: (key: string) => string, raw: boolean): string[] => {
  const values: string[] = [];
  for (const field of META_FIELDS) {
    const value = item[field];
    if (typeof value !== 'string' || !value.trim()) continue;
    const formatted = field === 'status'
      ? getAssertionStatusLabel(value, t)
      : field === 'memory_domain'
        ? translatedMetadata(t, `memory.l1.domains.${value}`)
        : getMemorySourceLabel(t, value);
    if (formatted && !values.includes(formatted)) {
      values.push(formatted);
    }
  }
  if (raw) {
    for (const key of ['score', 'confidence', 'importance_score']) {
      const score = item[key];
      if (typeof score === 'number' && Number.isFinite(score)) values.push(`${key} ${score.toFixed(2)}`);
    }
  }
  return raw ? values : values.slice(0, 3);
};

const translatedMetadata = (t: (key: string) => string, key: string): string | null => {
  const label = t(key);
  return label === key ? null : label;
};

const pickReadableValue = (
  item: MemorySearchItem,
  fields: string[],
  exclude: Set<string> = new Set()
): string | null => {
  for (const field of fields) {
    const formatted = formatMemoryValue(item[field]);
    if (formatted && !exclude.has(formatted)) {
      return formatted;
    }
  }
  return null;
};

const formatMemoryValue = (value: unknown): string | null => {
  if (typeof value === 'string') {
    const normalized = value.replace(/\s+/g, ' ').trim();
    if (
      !normalized
      || normalized === 'no signals'
      || normalized.includes('first_entity[')
      || normalized.includes('duration[')
      || /^[a-z_]+:[0-9a-f]{8,}/i.test(normalized)
    ) {
      return null;
    }
    return normalized || null;
  }
  if (typeof value === 'number' || typeof value === 'boolean') {
    return String(value);
  }
  if (Array.isArray(value)) {
    const parts = value
      .map((item) => formatMemoryValue(item))
      .filter((item): item is string => Boolean(item));
    return parts.length > 0 ? parts.slice(0, 4).join(' · ') : null;
  }
  if (isRecord(value)) {
    return pickReadableValue(value, [...TITLE_FIELDS, ...BODY_FIELDS])
      || Object.entries(value)
        .map(([, nestedValue]) => formatMemoryValue(nestedValue))
        .filter((item): item is string => Boolean(item))
        .slice(0, 3)
        .join(' · ')
      || null;
  }
  return null;
};
