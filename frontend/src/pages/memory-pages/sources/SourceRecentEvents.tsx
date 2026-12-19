import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import {
  CalendarDays,
  ChevronDown,
  ChevronRight,
  Search,
  Trash2,
} from 'lucide-react';
import { LoadingSpinner } from '@/components/ui/loading-spinner';
import { DateTimeField } from '@/components/ui/date-time-field';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { type L1Event } from '@/api/modules/memory';
import { cn } from '@/lib/utils';
import {
  MEMORY_ACTION_BUTTON_CLASS,
  MEMORY_EMPTY_PANEL_CLASS,
} from '../MemoryPageFrame';
import { formatInteger, formatOverviewTimestamp } from '../overview/overviewModel';

export type SourceDetailTimeRange = 'all' | 'today' | 'last7Days' | 'last30Days' | 'custom';

type SourceDetailPresetTimeRange = Exclude<SourceDetailTimeRange, 'custom'>;

const SOURCE_DETAIL_TIME_RANGES: SourceDetailPresetTimeRange[] = ['all', 'today', 'last7Days', 'last30Days'];

interface SourceEventPresentation {
  title: string;
  domain: string | null;
  visitCount: number | null;
}

const recordValue = (value: unknown): Record<string, unknown> | null => (
  value && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : null
);

const stringValue = (value: unknown): string | null => {
  const normalized = typeof value === 'string' ? value.trim() : '';
  return normalized || null;
};

export const sourceEventPresentation = (event: L1Event): SourceEventPresentation => {
  const metadata = recordValue(event.metadata_json);
  const facets = Array.isArray(metadata?.source_facets)
    ? metadata.source_facets.map(recordValue).filter((facet): facet is Record<string, unknown> => Boolean(facet))
    : [];
  const facetText = (suffix: string) => stringValue(
    facets.find((facet) => stringValue(facet.name)?.endsWith(suffix))?.text
  );
  const facetNumber = (suffix: string) => {
    const value = facets.find((facet) => stringValue(facet.name)?.endsWith(suffix))?.numeric;
    return typeof value === 'number' && Number.isFinite(value) ? value : null;
  };
  const activitySnapshot = recordValue(metadata?.activity_snapshot);
  const provenance = recordValue(activitySnapshot?.provenance);
  const snapshotTitle = stringValue(activitySnapshot?.title);
  const snapshotContentTitle = snapshotTitle?.includes(' · ')
    ? snapshotTitle.split(' · ').slice(1).join(' · ').trim()
    : null;
  const visitCountValue = provenance?.merged_visit_count ?? provenance?.visit_count;
  const visitCount = facetNumber('.visit_count')
    ?? (typeof visitCountValue === 'number' && Number.isFinite(visitCountValue) ? visitCountValue : null)
    ?? (typeof visitCountValue === 'string' && visitCountValue.trim() && Number.isFinite(Number(visitCountValue))
      ? Number(visitCountValue)
      : null);

  return {
    title: facetText('.title') || snapshotContentTitle || event.content,
    domain: facetText('.domain') || stringValue(provenance?.domain),
    visitCount,
  };
};

export function SourceRecentEvents({
  events,
  total,
  loading,
  loadingMore,
  hasMore,
  timeRange,
  customStartDate,
  customEndDate,
  queryDraft,
  onTimeRangeChange,
  onApplyCustomRange,
  onQueryDraftChange,
  onSearch,
  onLoadMore,
  onRequestForgetEvent,
}: {
  events: L1Event[];
  total: number;
  loading: boolean;
  loadingMore: boolean;
  hasMore: boolean;
  timeRange: SourceDetailTimeRange;
  customStartDate: string;
  customEndDate: string;
  queryDraft: string;
  onTimeRangeChange: (value: SourceDetailTimeRange) => void;
  onApplyCustomRange: (startDate: string, endDate: string) => void;
  onQueryDraftChange: (value: string) => void;
  onSearch: () => void;
  onLoadMore: () => void;
  onRequestForgetEvent?: (event: L1Event) => void;
}) {
  const { t, i18n } = useTranslation('app');
  const [timePickerOpen, setTimePickerOpen] = useState(false);
  const [draftCustomStartDate, setDraftCustomStartDate] = useState(customStartDate);
  const [draftCustomEndDate, setDraftCustomEndDate] = useState(customEndDate);

  const timeRangeLabel = (value: SourceDetailTimeRange): string => {
    if (value === 'custom') {
      return t('memory.sourcesPage.detail.timeRange.custom');
    }
    if (value === 'today') {
      return t('memory.sourcesPage.detail.timeRange.today');
    }
    if (value === 'last7Days') {
      return t('memory.sourcesPage.detail.timeRange.last7Days');
    }
    if (value === 'last30Days') {
      return t('memory.sourcesPage.detail.timeRange.last30Days');
    }
    return t('memory.sourcesPage.detail.timeRange.all');
  };
  const selectedTimeRangeLabel = () => {
    if (timeRange !== 'custom') {
      return timeRangeLabel(timeRange);
    }
    if (customStartDate && customEndDate) {
      return `${customStartDate} - ${customEndDate}`;
    }
    return customStartDate || customEndDate || timeRangeLabel('custom');
  };
  const handleTimePickerOpenChange = (open: boolean) => {
    if (open) {
      setDraftCustomStartDate(customStartDate);
      setDraftCustomEndDate(customEndDate);
    }
    setTimePickerOpen(open);
  };
  const selectPresetTimeRange = (value: SourceDetailPresetTimeRange) => {
    onTimeRangeChange(value);
    setTimePickerOpen(false);
  };
  const applyCustomRange = () => {
    onApplyCustomRange(draftCustomStartDate, draftCustomEndDate);
    setTimePickerOpen(false);
  };
  const submitSearch = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    onSearch();
  };
  return (
    <section className="rounded-2xl bg-[hsl(var(--memory-panel-elevated)/0.58)] px-5 py-5 shadow-[0_16px_42px_hsl(var(--memory-shadow)/0.035)] sm:px-6">
      <div className="flex flex-col gap-4 xl:flex-row xl:items-center xl:justify-between">
        <div className="space-y-1">
          <h2 className="text-lg font-semibold tracking-[-0.015em] text-[hsl(var(--memory-title))]">
            {t('memory.sourcesPage.detail.recentTitle')}
          </h2>
          <span className="text-xs text-[hsl(var(--memory-muted))]">
            {t('memory.sourcesPage.detail.recentCountDetailed', {
              total: formatInteger(total),
              shown: formatInteger(events.length),
            })}
          </span>
        </div>
        <form className="flex flex-col gap-2 sm:flex-row sm:items-center" onSubmit={submitSearch}>
        <Popover open={timePickerOpen} onOpenChange={handleTimePickerOpenChange}>
          <PopoverTrigger asChild>
            <button
              type="button"
              className="inline-flex h-10 w-full min-w-38 items-center justify-between gap-2 rounded-md bg-[hsl(var(--memory-panel-subtle)/0.58)] px-3 text-sm text-[hsl(var(--memory-title))] transition-colors duration-200 hover:bg-[hsl(var(--memory-panel-subtle)/0.88)] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-[hsl(var(--memory-accent)/0.18)] sm:w-fit"
            >
              <span className="inline-flex min-w-0 items-center gap-2">
                <CalendarDays className="h-3.5 w-3.5 text-[hsl(var(--memory-muted))]" aria-hidden="true" />
                <span className="truncate">{selectedTimeRangeLabel()}</span>
              </span>
              <ChevronDown className="h-3.5 w-3.5 text-[hsl(var(--memory-muted))]" aria-hidden="true" />
            </button>
          </PopoverTrigger>
          <PopoverContent
            align="start"
            className="w-80 max-w-[calc(100vw-1rem)] border-[hsl(var(--memory-input-border)/0.68)] bg-[hsl(var(--memory-panel-elevated))] p-2 text-[hsl(var(--memory-title))] shadow-[0_18px_36px_rgba(15,23,42,0.08)]"
          >
            <div className="grid gap-1">
              {SOURCE_DETAIL_TIME_RANGES.map((value) => (
                <button
                  key={value}
                  type="button"
                  className={cn(
                    'flex h-9 items-center justify-between rounded-sm px-3 text-sm transition-colors',
                    timeRange === value
                      ? 'bg-[hsl(var(--memory-panel-subtle)/0.76)] text-[hsl(var(--memory-title))]'
                      : 'text-[hsl(var(--memory-body))] hover:bg-[hsl(var(--memory-panel-subtle)/0.56)]'
                  )}
                  onClick={() => selectPresetTimeRange(value)}
                >
                  {timeRangeLabel(value)}
                  {timeRange === value ? (
                    <span className="h-1.5 w-1.5 rounded-full bg-[hsl(var(--memory-accent))]" aria-hidden="true" />
                  ) : null}
                </button>
              ))}
            </div>
            <div className="my-2 h-px bg-[hsl(var(--memory-divider)/0.56)]" />
            <div className="grid gap-2 px-1 pb-1">
              <div className="grid gap-2 text-xs text-muted-foreground min-[360px]:grid-cols-2">
                <div className="flex flex-col gap-1">
                  <span>{t('memory.sourcesPage.detail.customStart')}</span>
                  <DateTimeField
                    label={t('memory.sourcesPage.detail.customStart')}
                    value={draftCustomStartDate}
                    max={draftCustomEndDate}
                    onChange={setDraftCustomStartDate}
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <span>{t('memory.sourcesPage.detail.customEnd')}</span>
                  <DateTimeField
                    label={t('memory.sourcesPage.detail.customEnd')}
                    value={draftCustomEndDate}
                    min={draftCustomStartDate}
                    onChange={setDraftCustomEndDate}
                  />
                </div>
              </div>
              <button
                type="button"
                className={cn(
                  MEMORY_ACTION_BUTTON_CLASS,
                  'inline-flex w-full items-center justify-center',
                  !draftCustomStartDate && !draftCustomEndDate ? 'opacity-50' : ''
                )}
                onClick={applyCustomRange}
                disabled={!draftCustomStartDate && !draftCustomEndDate}
              >
                {t('memory.sourcesPage.detail.applyCustomRange')}
              </button>
            </div>
          </PopoverContent>
        </Popover>
          <div className="relative min-w-0 sm:w-[300px]">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[hsl(var(--memory-muted))]" aria-hidden="true" />
            <input
              value={queryDraft}
              onChange={(event) => onQueryDraftChange(event.target.value)}
              placeholder={t('memory.sourcesPage.detail.searchPlaceholder')}
              className="h-10 w-full rounded-md border border-[hsl(var(--memory-input-border)/0.54)] bg-[hsl(var(--memory-input-bg)/0.76)] pl-9 pr-11 text-sm text-[hsl(var(--memory-title))] outline-hidden transition-[border-color,background-color,box-shadow] duration-200 placeholder:text-[hsl(var(--memory-muted))] focus:border-[hsl(var(--memory-accent)/0.42)] focus:bg-[hsl(var(--memory-input-bg))] focus:shadow-[0_0_0_3px_hsl(var(--memory-accent)/0.08)]"
            />
            <button
              type="submit"
              aria-label={t('memory.sourcesPage.detail.searchAction')}
              className="absolute right-1 top-1/2 inline-flex h-8 w-8 -translate-y-1/2 items-center justify-center rounded-sm text-[hsl(var(--memory-muted))] transition-colors duration-200 hover:bg-[hsl(var(--memory-panel-subtle)/0.82)] hover:text-[hsl(var(--memory-title))] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-[hsl(var(--memory-accent)/0.18)]"
            >
              <Search className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
        </form>
      </div>
      <div className="mt-5 divide-y divide-[hsl(var(--memory-divider)/0.56)]">
        {loading ? (
          <div className={MEMORY_EMPTY_PANEL_CLASS}>
            <div className="flex items-center gap-2">
              <LoadingSpinner className="h-4 w-4" />
              <span>{t('memory.sourcesPage.detail.eventsLoading')}</span>
            </div>
          </div>
        ) : events.length > 0 ? (
          events.map((event) => {
            const presentation = sourceEventPresentation(event);
            return (
              <article
                key={event.event_id}
                className="group grid gap-1.5 py-4 transition-colors duration-200 md:grid-cols-[132px_minmax(0,1fr)_auto] md:items-start md:gap-5 md:px-2 md:hover:bg-[hsl(var(--memory-panel-subtle)/0.28)]"
              >
                <time className="text-xs leading-6 text-[hsl(var(--memory-muted))]">
                  {formatOverviewTimestamp(event.timestamp, i18n.language) || t('memory.sourcesPage.unknownTime')}
                </time>
                <div className="min-w-0">
                  <div className="line-clamp-2 text-sm font-medium leading-6 text-[hsl(var(--memory-title))]">
                    {presentation.title}
                  </div>
                  {presentation.domain || presentation.visitCount ? (
                    <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-[hsl(var(--memory-muted))]">
                      {presentation.domain ? <span>{presentation.domain}</span> : null}
                      {presentation.domain && presentation.visitCount ? (
                        <span className="h-1 w-1 rounded-full bg-[hsl(var(--memory-divider))]" aria-hidden="true" />
                      ) : null}
                      {presentation.visitCount ? (
                        <span>{t('memory.sourcesPage.detail.visitCount', { count: presentation.visitCount })}</span>
                      ) : null}
                    </div>
                  ) : null}
                </div>
                {onRequestForgetEvent ? (
                  <button
                    type="button"
                    onClick={() => onRequestForgetEvent(event)}
                    aria-label={t('memory.sourcesPage.detail.forgetEventAria', { title: presentation.title })}
                    className="inline-flex h-8 items-center gap-1 self-start rounded-md px-2 text-xs text-[hsl(var(--memory-muted))] opacity-0 transition-opacity duration-150 hover:bg-destructive/10 hover:text-destructive focus-visible:opacity-100 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-destructive/30 group-hover:opacity-100"
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{t('memory.sourcesPage.detail.forgetEvent')}</span>
                  </button>
                ) : null}
              </article>
            );
          })
        ) : (
          <div className={MEMORY_EMPTY_PANEL_CLASS}>{t('memory.sourcesPage.detail.eventsEmpty')}</div>
        )}
      </div>
      {!loading && hasMore ? (
        <div className="mt-4 flex justify-center">
          <button
            type="button"
            className={cn(MEMORY_ACTION_BUTTON_CLASS, 'inline-flex items-center gap-2')}
            onClick={onLoadMore}
            disabled={loadingMore}
          >
            {loadingMore ? <LoadingSpinner className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5 rotate-90" aria-hidden="true" />}
            {loadingMore ? t('memory.sourcesPage.detail.loadingMore') : t('memory.sourcesPage.detail.loadMore')}
          </button>
        </div>
      ) : null}
    </section>
  );
}
