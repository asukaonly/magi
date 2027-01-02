import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import {
  CalendarDays,
  ChevronDown,
  Search,
} from 'lucide-react';
import { Input } from '@/components/ui/input';
import { MEMORY_FILTER_INPUT_CLASS } from '@/components/memory/memoryFieldStyles';
import { Button } from '@/components/ui/button';
import { DateTimeField } from '@/components/ui/date-time-field';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { cn } from '@/lib/utils';

export type SourceDetailTimeRange = 'all' | 'today' | 'last7Days' | 'last30Days' | 'custom';

type SourceDetailPresetTimeRange = Exclude<SourceDetailTimeRange, 'custom'>;

const SOURCE_DETAIL_TIME_RANGES: SourceDetailPresetTimeRange[] = ['all', 'today', 'last7Days', 'last30Days'];

export interface SourceFilters {
  timeRange: SourceDetailTimeRange;
  customStartDate: string;
  customEndDate: string;
  queryDraft: string;
  queryLimit?: number;
  minDate?: string;
  maxDate?: string;
  onTimeRangeChange: (value: SourceDetailTimeRange) => void;
  onApplyCustomRange: (startDate: string, endDate: string) => void;
  onQueryDraftChange: (value: string) => void;
  onSearch: () => void;
}

export function SourceRecordFilters({
  timeRange, customStartDate, customEndDate, queryDraft, queryLimit, minDate, maxDate,
  onTimeRangeChange, onApplyCustomRange, onQueryDraftChange, onSearch,
}: SourceFilters) {
  const { t } = useTranslation('app');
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
    <form className="flex flex-col gap-2 sm:flex-row sm:items-center" onSubmit={submitSearch}>
        <Popover open={timePickerOpen} onOpenChange={handleTimePickerOpenChange}>
          <PopoverTrigger asChild>
            <button
              type="button"
              className="inline-flex h-10 w-full min-w-38 items-center justify-between gap-2 rounded-md bg-[hsl(var(--memory-panel-subtle)/0.58)] px-3 text-sm text-[hsl(var(--memory-title))] transition-colors duration-200 hover:bg-[hsl(var(--memory-panel-subtle)/0.88)] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring sm:w-fit"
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
            className="w-80 max-w-[calc(100vw-1rem)] border-[hsl(var(--memory-input-border)/0.68)] bg-[hsl(var(--memory-panel-elevated))] p-2 text-[hsl(var(--memory-title))] shadow-[0_18px_36px_hsl(var(--shadow-color)/0.08)] dark:shadow-[0_18px_36px_hsl(var(--shadow-color)/0.45)]"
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
                    min={minDate}
                    max={draftCustomEndDate || maxDate}
                    onChange={setDraftCustomStartDate}
                  />
                </div>
                <div className="flex flex-col gap-1">
                  <span>{t('memory.sourcesPage.detail.customEnd')}</span>
                  <DateTimeField
                    label={t('memory.sourcesPage.detail.customEnd')}
                    value={draftCustomEndDate}
                    min={draftCustomStartDate || minDate}
                    max={maxDate}
                    onChange={setDraftCustomEndDate}
                  />
                </div>
              </div>
              <Button variant="outline"
                onClick={applyCustomRange}
                disabled={!draftCustomStartDate && !draftCustomEndDate}
              >
                {t('memory.sourcesPage.detail.applyCustomRange')}
              </Button>
            </div>
          </PopoverContent>
        </Popover>
          <div className="relative min-w-0 sm:w-[250px]">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[hsl(var(--memory-muted))]" aria-hidden="true" />
            <Input
              value={queryDraft}
              maxLength={queryLimit}
              onChange={(event) => onQueryDraftChange(event.target.value)}
              aria-label={t('memory.sourcesPage.detail.searchPlaceholder')}
              placeholder={t('memory.sourcesPage.detail.searchPlaceholder')}
              className={cn(MEMORY_FILTER_INPUT_CLASS, 'h-10 rounded-md pl-9 pr-11')}
            />
            <button
              type="submit"
              aria-label={t('memory.sourcesPage.detail.searchAction')}
              className="absolute right-1 top-1/2 inline-flex h-8 w-8 -translate-y-1/2 items-center justify-center rounded-sm text-[hsl(var(--memory-muted))] transition-colors duration-200 hover:bg-[hsl(var(--memory-panel-subtle)/0.82)] hover:text-[hsl(var(--memory-title))] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
            >
              <Search className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>
    </form>
  );
}
