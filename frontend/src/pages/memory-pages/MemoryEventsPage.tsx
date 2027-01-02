import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { AlertCircle, RefreshCw } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { DateTimeField } from '@/components/ui/date-time-field';
import { LoadingSpinner } from '@/components/ui/loading-spinner';
import { SelectField } from '@/components/config-forms/fields';
import { L1Tab } from '@/components/memory';
import { useMemory } from '@/hooks/useMemory';
import { buildMemorySourceOptions, getMemorySourceLabel } from '@/utils/memory-source-copy';
import MemoryPageFrame, {
  MEMORY_ACTION_BUTTON_CLASS,
  MEMORY_FILTER_INPUT_CLASS,
} from './MemoryPageFrame';
import { MemoryPagination, PAGE_SIZE } from './MemoryPagination';

const normalizeDateRange = (startDate: string, endDate: string) => {
  const normalizedStartDate = startDate.trim();
  const normalizedEndDate = endDate.trim();

  if (!normalizedStartDate || !normalizedEndDate) {
    return { start: normalizedStartDate || undefined, end: normalizedEndDate || undefined };
  }

  return normalizedStartDate > normalizedEndDate
    ? { start: normalizedEndDate, end: normalizedStartDate }
    : { start: normalizedStartDate, end: normalizedEndDate };
};

export const MemoryEventsPage = () => {
  const { t } = useTranslation('app');
  const { loading, stats, l1Events, l1Total, l1LoadFailed, queryL1Events } = useMemory({ initialLoadScope: 'l1' });
  const [contentQuery, setContentQuery] = useState('');
  const [sourceFilter, setSourceFilter] = useState('');
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [offset, setOffset] = useState(0);
  const [appliedFilters, setAppliedFilters] = useState<
    { query?: string; source?: string; start_date?: string; end_date?: string } | undefined
  >(undefined);

  const sources = useMemo(
    () => Array.from(new Set([sourceFilter, ...l1Events.map(event => event.source)]
      .filter((source): source is string => Boolean(source)))).sort(),
    [l1Events, sourceFilter]
  );

  const formatSourceLabel = (source: string) => getMemorySourceLabel(t, source);
  const sourceOptions = useMemo(() => buildMemorySourceOptions(t, sources), [sources, t]);
  const globalEventCount = stats.l1.event_count || l1Total || l1Events.length;
  const matchingEventCount = l1Total ?? l1Events.length;

  const buildSearchFilters = () => {
    const { start, end } = normalizeDateRange(startDate, endDate);
    const filters = {
      query: contentQuery.trim() || undefined,
      source: sourceFilter || undefined,
      start_date: start,
      end_date: end,
    };
    return Object.values(filters).some(Boolean) ? filters : undefined;
  };

  const handleSearch = async () => {
    const filters = buildSearchFilters();
    setAppliedFilters(filters);
    setOffset(0);
    await queryL1Events({ ...filters, offset: 0 });
  };

  const handleReset = async () => {
    setContentQuery('');
    setSourceFilter('');
    setStartDate('');
    setEndDate('');
    setAppliedFilters(undefined);
    setOffset(0);
    await queryL1Events(undefined);
  };

  const handlePageChange = async (newOffset: number) => {
    setOffset(newOffset);
    await queryL1Events({ ...appliedFilters, offset: newOffset });
  };

  return (
    <MemoryPageFrame
      className="max-w-[1280px]"
      title={t('memory.nav.dev.events')}
      description={t('memory.pages.events.subtitle')}
      actions={
        <Button
          variant="outline"
          className={MEMORY_ACTION_BUTTON_CLASS}
          onClick={() => void queryL1Events(appliedFilters)}
          disabled={loading}
        >
          {loading ? <LoadingSpinner className="mr-2 h-4 w-4" /> : null}
          {t('memory.refresh')}
        </Button>
      }
      headerMeta={(
        <dl className="flex flex-wrap items-center justify-start gap-x-4 gap-y-1 text-xs lg:justify-end">
          <div className="flex items-center gap-1.5 whitespace-nowrap">
            <dt className="text-[hsl(var(--memory-muted))]">{t('memory.l1.totalEvents')}</dt>
            <dd className="font-semibold text-[hsl(var(--memory-title))]">{globalEventCount}</dd>
          </div>
          <div className="flex items-center gap-1.5 whitespace-nowrap">
            <dt className="text-[hsl(var(--memory-muted))]">{t('memory.pages.events.matchedEventsLabel')}</dt>
            <dd className="font-semibold text-[hsl(var(--memory-title))]">{matchingEventCount}</dd>
          </div>
        </dl>
      )}
      scrollable={false}
      contentClassName="flex min-h-0 flex-1 flex-col pb-0"
      filters={(
        <form
          className="grid gap-x-3 gap-y-2.5 text-sm lg:grid-cols-[minmax(0,1.52fr)_minmax(340px,1fr)_minmax(140px,0.44fr)_auto] lg:items-end"
          onSubmit={(event) => {
            event.preventDefault();
            void handleSearch();
          }}
        >
          <div className="space-y-1">
            <label className="text-[13px] font-medium text-[hsl(var(--memory-title))]" htmlFor="memory-events-content">
              {t('memory.pages.events.contentLabel')}
            </label>
            <Input
              id="memory-events-content"
              className={MEMORY_FILTER_INPUT_CLASS}
              value={contentQuery}
              onChange={(event) => setContentQuery(event.target.value)}
              placeholder={t('memory.pages.events.searchPlaceholder')}
            />
          </div>
          <fieldset className="grid min-w-0 grid-cols-2 gap-2">
            <legend className="sr-only">{t('memory.pages.events.dateRangeLabel')}</legend>
            <div className="space-y-1">
              <label className="text-[13px] font-medium text-[hsl(var(--memory-title))]" htmlFor="memory-events-start-date">
                {t('memory.pages.events.startDateLabel')}
              </label>
              <DateTimeField
                id="memory-events-start-date"
                label={t('memory.pages.events.startDateLabel')}
                className="h-9"
                value={startDate}
                onChange={setStartDate}
              />
            </div>
            <div className="space-y-1">
              <label className="text-[13px] font-medium text-[hsl(var(--memory-title))]" htmlFor="memory-events-end-date">
                {t('memory.pages.events.endDateLabel')}
              </label>
              <DateTimeField
                id="memory-events-end-date"
                label={t('memory.pages.events.endDateLabel')}
                className="h-9"
                value={endDate}
                onChange={setEndDate}
              />
            </div>
          </fieldset>
          <div className="space-y-1">
            <span className="text-[13px] font-medium text-[hsl(var(--memory-title))]">
              {t('memory.pages.events.sourceFilterLabel')}
            </span>
            <SelectField
              ariaLabel={t('memory.pages.events.sourceFilterLabel')}
              value={sourceFilter}
              onChange={setSourceFilter}
              options={sourceOptions}
              placeholder={t('memory.filters.all')}
              triggerClassName="h-9"
              searchable
            />
          </div>
          <div className="flex items-end gap-1.5">
            <Button type="submit" variant="outline" className={MEMORY_ACTION_BUTTON_CLASS} disabled={loading}>
              {t('memory.search')}
            </Button>
            <Button
              type="button"
              variant="ghost"
              className="h-9 rounded-sm px-3 text-sm text-[hsl(var(--memory-body))]"
              onClick={() => void handleReset()}
              disabled={loading}
            >
              {t('memory.pages.events.resetButton')}
            </Button>
          </div>
        </form>
      )}
    >
      {loading ? (
        <div className="flex min-h-0 flex-1 items-center justify-center">
          <LoadingSpinner />
        </div>
      ) : l1LoadFailed ? (
        <div className="flex min-h-0 flex-1 items-start justify-center px-6 pt-[clamp(3.5rem,11vh,7rem)]" role="alert">
          <div className="max-w-md text-center">
            <AlertCircle className="mx-auto h-5 w-5 text-status-error" aria-hidden="true" />
            <h2 className="mt-3 text-base font-semibold text-[hsl(var(--memory-title))]">
              {t('memory.pages.events.loadFailedTitle')}
            </h2>
            <p className="mt-2 text-sm leading-6 text-[hsl(var(--memory-body))]">
              {t('memory.pages.events.loadFailedBody')}
            </p>
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="mt-4 rounded-lg px-4"
              onClick={() => void queryL1Events(appliedFilters)}
            >
              <RefreshCw className="mr-2 h-4 w-4" aria-hidden="true" />
              {t('memory.pages.events.retryButton')}
            </Button>
          </div>
        </div>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col gap-3">
          <div className="min-h-0 flex-1 overflow-y-auto pr-1">
            <L1Tab
              stats={{ event_count: l1Events.length }}
              events={l1Events}
              showStats={false}
              showHeader={false}
              formatSourceLabel={formatSourceLabel}
            />
          </div>
          <MemoryPagination
            total={l1Total}
            offset={offset}
            limit={PAGE_SIZE}
            loading={loading}
            onPageChange={(newOffset) => void handlePageChange(newOffset)}
          />
        </div>
      )}
    </MemoryPageFrame>
  );
};

export default MemoryEventsPage;
