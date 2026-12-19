import { createPageSnapshots, usePageSnapshot } from '@/hooks/usePageSnapshot';
import type { MemoryFailureFilter } from '@/components/memory/MemoryFailureRecords';
import { MemoryProcessingStatus } from '@/components/memory/MemoryProcessingStatus';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { Link } from 'react-router';
import { useTranslation } from 'react-i18next';
import { ChevronRight, Plus } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { EmptyStateAvailableSources } from '@/components/empty-state/EmptyStateAvailableSources';
import HistoryImportsSection, { type HistoryImportsAvailability } from '@/components/history-imports/HistoryImportsSection';
import { AddSourceSheet } from '@/components/sources/AddSourceSheet';
import { memoryApi, type L1Event, type MemoryDashboard } from '@/api/modules/memory';
import {
  sourcesApi,
  type SourceStatusItem,
  type SourceStatusResponse,
  type SourceTodaySummaryResponse,
} from '@/api/modules/sources';
import { useChatShellStore } from '@/stores';
import { useAppNavigate } from '@/hooks/useAppNavigate';
import { isHistoryImportMemorySource } from '@/utils/memory-source-copy';
import { cn } from '@/lib/utils';
import MemoryPageFrame, { MEMORY_EMPTY_PANEL_CLASS, MEMORY_SECTION_SURFACE_CLASS } from './MemoryPageFrame';
import {
  formatInteger,
  formatOverviewTimestamp,
  sourceStatusDotClassName,
  type OverviewTranslateFn,
} from './overview/overviewModel';
import {
  type SourceLedgerRow,
  coverageLabel,
  normalizeSourceKey,
  sourceLabel,
  findSourceConnection,
  buildSourceLedgerRows,
  isActiveBackfill,
  sourceStatusPresentation,
  notifyBackfillResult,
  getTodayCountMap,
} from './sources/sourceLedger';
import { SourceIcon, MemorySourcesLoading } from './sources/SourcePresentation';

const sourceDetailPath = (sourceName: string): string => (
  `/memory/sources/${encodeURIComponent(sourceName)}`
);

type SourceOverviewPart = 'dashboard' | 'status' | 'today' | 'events';

const EMPTY_SOURCE_READ_ERRORS: Record<SourceOverviewPart, boolean> = {
  dashboard: false, status: false, today: false, events: false,
};

const sourceSyncLabel = (
  row: SourceLedgerRow,
  locale: string,
  t: OverviewTranslateFn,
): string => {
  if (row.builtinRealtime) {
    const time = formatOverviewTimestamp(row.lastEventAt, locale);
    return time ? t('memory.overview.sourceLastActive', { time }) : t('memory.overview.sourceStatus.noEvents');
  }
  return row.runtimeKnown
    ? formatOverviewTimestamp(row.lastSyncAt, locale) || t('memory.sourcesPage.neverSynced')
    : t('memory.sourcesPage.unknownTime');
};

const sourceResultLabel = (row: SourceLedgerRow, t: OverviewTranslateFn): string | null => {
  if (row.builtinRealtime) {
    return null;
  }
  return !row.runtimeKnown
    ? t('memory.sourcesPage.unknown')
    : row.lastResultCount == null
      ? t('memory.sourcesPage.noRecentBatch')
      : t('memory.sourcesPage.lastBatch', { count: row.lastResultCount });
};

const findSourceByName = (
  status: SourceStatusResponse,
  sourceName: string,
  connectionId?: string | null,
): SourceStatusItem | undefined => findSourceConnection(sourceName, status.sources || [], connectionId);

const PULSE_TIME_LABELS = ['00:00', '04:00', '08:00', '12:00', '16:00', '20:00', '24:00'];

const PULSE_ROW_CLASS = 'grid grid-cols-[min(28%,180px)_minmax(0,1fr)] gap-x-6';

// The six columns require 650px of fixed space plus room for the source identity.
const LEDGER_COLUMNS = '@min-[53rem]:grid-cols-[minmax(12rem,1fr)_120px_150px_110px_110px_76px]';

const PULSE_COLORS = ['#2f80d8', '#49b861', '#ef4b3f', '#9061d0', '#f39a2f', '#6f6a63'];

interface PulseMark {
  left: number;
  width: number;
  heavy: boolean;
}

const dayBoundsFromSummary = (todaySummary: SourceTodaySummaryResponse | null): { start: number; end: number } => {
  const date = todaySummary?.date || new Date().toISOString().slice(0, 10);
  const startMs = new Date(`${date}T00:00:00`).getTime();
  const start = Number.isFinite(startMs) ? startMs / 1000 : new Date().setHours(0, 0, 0, 0) / 1000;
  return { start, end: start + 24 * 60 * 60 };
};

const buildPulseMarks = (
  events: L1Event[],
  dayStart: number,
  dayEnd: number,
): PulseMark[] => {
  if (events.length === 0 || dayEnd <= dayStart) {
    return [];
  }
  const sorted = [...events]
    .map((event) => Number(event.timestamp || 0))
    .filter((timestamp) => Number.isFinite(timestamp) && timestamp >= dayStart && timestamp <= dayEnd)
    .sort((left, right) => left - right);
  if (sorted.length === 0) {
    return [];
  }

  const groups: number[][] = [];
  const mergeWindowSeconds = 45 * 60;
  sorted.forEach((timestamp) => {
    const current = groups[groups.length - 1];
    if (!current || timestamp - current[current.length - 1] > mergeWindowSeconds) {
      groups.push([timestamp]);
      return;
    }
    current.push(timestamp);
  });

  const dayLength = dayEnd - dayStart;
  return groups.map((group) => {
    const first = group[0];
    const last = group[group.length - 1];
    const left = ((first - dayStart) / dayLength) * 100;
    const durationWidth = ((last - first) / dayLength) * 100;
    const countWidth = group.length > 1 ? 1.8 + group.length * 0.65 : 0.7;
    const heavy = group.length > 1;
    const width = Math.min(Math.max(durationWidth, countWidth), 12);
    return { left: heavy ? Math.min(left, 100 - width) : left, width, heavy };
  });
};

function SourceEmptyState({
  onSourceConnected,
  onBrowseSources,
}: {
  onSourceConnected: () => void;
  onBrowseSources: () => void;
}) {
  const { t } = useTranslation('app');

  return (
    <section
      className="mx-auto flex min-h-[clamp(32rem,72vh,46rem)] w-full max-w-3xl items-start px-4 pt-[clamp(5rem,13vh,8rem)]"
      data-testid="memory-sources-empty"
    >
      <div className="w-full">
        <div className="max-w-xl">
          <h1 className="text-2xl font-semibold tracking-[-0.03em] text-[hsl(var(--memory-title))]">
            {t('memory.sourcesPage.empty.title')}
          </h1>
          <p className="mt-3 text-sm leading-7 text-[hsl(var(--memory-body))]">
            {t('memory.sourcesPage.empty.body')}
          </p>
          <p className="mt-4 text-xs leading-5 text-[hsl(var(--memory-muted))]">
            {t('memory.sourcesPage.empty.privacy')}
          </p>
        </div>

        <div className="mt-8 max-w-2xl">
          <EmptyStateAvailableSources
            variant="source_page"
            i18nNamespace="app"
            i18nKeyPrefix="timeline"
            onConnectDone={onSourceConnected}
            onBrowseAll={onBrowseSources}
          />
        </div>
      </div>
    </section>
  );
}

function OngoingSourceEmptyState({
  hasHistoryImports,
  onBrowseSources,
  onOpenRecords,
}: {
  hasHistoryImports: boolean;
  onBrowseSources: () => void;
  onOpenRecords?: () => void;
}) {
  const { t } = useTranslation('app');

  return (
    <section
      className={cn(
        MEMORY_SECTION_SURFACE_CLASS,
        'flex flex-col gap-5 sm:flex-row sm:items-center sm:justify-between'
      )}
      data-testid="memory-sources-ongoing-empty"
    >
      <div className="min-w-0 space-y-1.5">
        <h2 className="text-lg font-semibold tracking-[-0.015em] text-[hsl(var(--memory-title))]">
          {t('memory.sourcesPage.ongoingEmpty.title')}
        </h2>
        <p className="max-w-2xl text-sm leading-6 text-[hsl(var(--memory-body))]">
          {t(
            hasHistoryImports
              ? 'memory.sourcesPage.ongoingEmpty.bodyWithHistory'
              : 'memory.sourcesPage.ongoingEmpty.body'
          )}
        </p>
      </div>
      <div className="flex shrink-0 flex-wrap items-center gap-2">
        {onOpenRecords ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="h-8 rounded-lg px-2.5 text-xs text-[hsl(var(--memory-muted))] hover:text-[hsl(var(--memory-title))]"
            onClick={onOpenRecords}
          >
            {t('memory.processing.records.title')}
          </Button>
        ) : null}
        <Button
          type="button"
          variant="secondary"
          size="sm"
          className="shrink-0 rounded-lg px-4"
          onClick={onBrowseSources}
        >
          <Plus className="h-3.5 w-3.5" aria-hidden="true" />
          {t('memory.sourcesPage.ongoingEmpty.action')}
        </Button>
      </div>
    </section>
  );
}

function SourcePulseSection({
  rows,
  dashboard,
  todaySummary,
  todayEvents,
  sourceStatusKnown,
  todayEventsKnown,
}: {
  rows: SourceLedgerRow[];
  dashboard: MemoryDashboard | null;
  todaySummary: SourceTodaySummaryResponse | null;
  todayEvents: L1Event[];
  sourceStatusKnown: boolean;
  todayEventsKnown: boolean;
}) {
  const { t } = useTranslation('app');
  const todayCounts = getTodayCountMap(todaySummary);
  const latestEventBySource = new Map<string, number>();
  for (const source of todaySummary?.sources ?? []) {
    if (source.last_event_at == null) continue;
    const key = normalizeSourceKey(source.source_name);
    latestEventBySource.set(key, Math.max(latestEventBySource.get(key) ?? 0, source.last_event_at));
  }
  const pulseRows = rows
    .filter((row) => (todayCounts.get(normalizeSourceKey(row.key)) || 0) > 0)
    .slice(0, 5);
  const eventGroups = todayEvents.reduce((groups, event) => {
    const source = normalizeSourceKey(event.source);
    if (!source) {
      return groups;
    }
    const items = groups.get(source) || [];
    items.push(event);
    groups.set(source, items);
    return groups;
  }, new Map<string, L1Event[]>());
  const dayBounds = dayBoundsFromSummary(todaySummary);
  const todayCount = todaySummary
    ? Array.from(todayCounts.values()).reduce((sum, count) => sum + count, 0)
    : dashboard?.deltas?.today?.l1_events ?? null;
  const backlogCount = dashboard?.processing_backlog?.total_pending ?? null;
  const errorCount = sourceStatusKnown ? rows.filter((row) => row.status === 'error').length : null;
  const hasPulseSignal = (
    (todayCount ?? 0) > 0
    || todayEvents.length > 0
    || pulseRows.length > 0
    || (backlogCount ?? 0) > 0
    || (errorCount ?? 0) > 0
  );

  if (!hasPulseSignal) {
    return null;
  }

  return (
    <section
      className={MEMORY_SECTION_SURFACE_CLASS}
      data-testid="memory-sources-pulse"
    >
      <div className="flex flex-col gap-5 xl:flex-row xl:items-start xl:justify-between">
        <div className="min-w-0 space-y-1.5">
          <h2 className="text-lg font-semibold tracking-[-0.015em] text-[hsl(var(--memory-title))]">
            {t('memory.sourcesPage.sections.pulse')}
          </h2>
          <p className="max-w-2xl text-sm leading-6 text-[hsl(var(--memory-body))]">
            {t('memory.sourcesPage.pulseSubtitle')}
          </p>
        </div>

        <dl className="grid grid-cols-3 gap-x-8 gap-y-4 xl:min-w-88 xl:justify-end">
          <div>
            <dt className="text-xs text-[hsl(var(--memory-muted))]">{t('memory.sourcesPage.pulseStats.today')}</dt>
            <dd className="mt-1.5 text-2xl font-semibold text-[hsl(var(--memory-title))]">{todayCount === null ? t('memory.sourcesPage.unknown') : formatInteger(todayCount)}</dd>
          </div>
          <div>
            <dt className="text-xs text-[hsl(var(--memory-muted))]">{t('memory.sourcesPage.pulseStats.backlog')}</dt>
            <dd className="mt-1.5 text-2xl font-semibold text-[hsl(var(--memory-title))]">{backlogCount === null ? t('memory.sourcesPage.unknown') : formatInteger(backlogCount)}</dd>
          </div>
          <div>
            <dt className="text-xs text-[hsl(var(--memory-muted))]">{t('memory.sourcesPage.pulseStats.errors')}</dt>
            <dd className={cn(
              'mt-1.5 text-2xl font-semibold',
              (errorCount ?? 0) > 0 ? 'text-red-600' : 'text-[hsl(var(--memory-title))]'
            )}>
              {errorCount === null ? t('memory.sourcesPage.unknown') : formatInteger(errorCount)}
            </dd>
          </div>
        </dl>
      </div>

      {pulseRows.length > 0 ? (
        <div className="@container mt-7 pb-1">
          <div className={PULSE_ROW_CLASS}>
            <div className="relative col-start-2 h-4 text-xs font-medium text-[hsl(var(--memory-muted))]">
              {PULSE_TIME_LABELS.map((label, index) => (
                <span
                  key={label}
                  className="absolute -translate-x-1/2 first:translate-x-0 last:-translate-x-full @max-[32rem]:even:hidden"
                  style={{ left: `${index * 100 / (PULSE_TIME_LABELS.length - 1)}%` }}
                >
                  {label}
                </span>
              ))}
            </div>
          </div>

          <div className="mt-4 space-y-4">
            {pulseRows.map((row, index) => {
              const sourceKey = normalizeSourceKey(row.key);
              const color = row.status === 'error' ? '#ef3b2d' : PULSE_COLORS[index % PULSE_COLORS.length];
              const sourceEvents = eventGroups.get(sourceKey) || [];
              const fallbackEventAt = latestEventBySource.get(sourceKey);
              const marks = buildPulseMarks(
                sourceEvents.length > 0 || fallbackEventAt == null
                  ? sourceEvents
                  : [{
                      event_id: `${row.key}:last-event`,
                      event_type: 'SOURCE_EVENT',
                      source: row.key,
                      timestamp: fallbackEventAt,
                      content: '',
                      memory_domain: 'activity',
                      retention_class: 'normal',
                      importance_score: 0,
                      cognition_eligible: true,
                    }],
                dayBounds.start,
                dayBounds.end,
              );
              return (
                <div
                  key={row.key}
                  data-testid={`source-pulse-row-${row.key}`}
                  className={PULSE_ROW_CLASS}
                >
                  <div className="flex min-w-0 items-center gap-3">
                    <span
                      className="h-2.5 w-2.5 shrink-0 rounded-full shadow-[0_0_0_3px_hsl(var(--memory-panel-subtle)/0.7)]"
                      style={{ backgroundColor: color }}
                      aria-hidden="true"
                    />
                    <span className="truncate text-base font-medium text-[hsl(var(--memory-title))]" title={row.label}>{row.label}</span>
                  </div>

                  <div className="relative h-8">
                    <div className="absolute inset-0 flex justify-between" aria-hidden="true">
                      {PULSE_TIME_LABELS.map((label) => (
                        <span key={label} className="h-full w-px bg-[hsl(var(--memory-divider)/0.58)]" />
                      ))}
                    </div>
                    <div className="absolute left-0 right-0 top-1/2 h-px -translate-y-1/2 bg-[hsl(var(--memory-divider)/0.48)]" aria-hidden="true" />
                    {marks.length > 0 ? (
                      marks.map((mark, markIndex) => (
                        <span
                          key={`${row.key}-${markIndex}`}
                          className="absolute top-1/2 -translate-y-1/2 rounded-full"
                          style={{
                            left: `${mark.left}%`,
                            width: mark.heavy ? `${mark.width}%` : '8px',
                            transform: mark.heavy ? undefined : `translateX(-${mark.left}%)`,
                            height: '8px',
                            backgroundColor: color,
                            opacity: mark.heavy ? 0.68 : 0.82,
                          }}
                          aria-hidden="true"
                        />
                      ))
                    ) : (
                      <span
                        className="absolute left-0 right-0 top-1/2 h-1 -translate-y-1/2 rounded-full bg-[hsl(var(--memory-panel-subtle)/0.62)]"
                        aria-hidden="true"
                      />
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      ) : todaySummary && todayEventsKnown ? (
        <div className={cn(MEMORY_EMPTY_PANEL_CLASS, 'mt-5')}>{t('memory.sourcesPage.pulseEmpty')}</div>
      ) : null}
    </section>
  );
}

function SourceLedgerSection({
  rows,
  todaySummary,
  onBrowseSources,
  onOpenRecords,
}: {
  rows: SourceLedgerRow[];
  todaySummary: SourceTodaySummaryResponse | null;
  onBrowseSources: () => void;
  onOpenRecords?: () => void;
}) {
  const { t, i18n } = useTranslation('app');
  const todayCounts = getTodayCountMap(todaySummary);

  return (
    <section className={MEMORY_SECTION_SURFACE_CLASS}>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="space-y-1">
          <h2 className="text-lg font-semibold tracking-[-0.015em] text-[hsl(var(--memory-title))]">
            {t('memory.sourcesPage.sections.ledger')}
          </h2>
          <p className="text-sm leading-6 text-[hsl(var(--memory-body))]">
            {t('memory.sourcesPage.ledgerSubtitle')}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span className="mr-1 text-xs text-[hsl(var(--memory-muted))]">
            {t('memory.sourcesPage.localOnly')}
          </span>
          {onOpenRecords ? (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="h-8 rounded-lg px-2.5 text-xs text-[hsl(var(--memory-muted))] hover:text-[hsl(var(--memory-title))]"
              onClick={onOpenRecords}
            >
              {t('memory.processing.records.title')}
            </Button>
          ) : null}
          <Button
            type="button"
            data-testid="memory-sources-add"
            variant="secondary"
            size="sm"
            className="h-8 rounded-lg px-3.5"
            onClick={onBrowseSources}
          >
            <Plus className="h-3.5 w-3.5" aria-hidden="true" />
            {t('memory.sourcesPage.actions.add')}
          </Button>
        </div>
      </div>

      <div className="@container mt-5 space-y-1">
        <div className={cn(LEDGER_COLUMNS, 'hidden gap-3 px-3 pb-2 text-xs text-[hsl(var(--memory-muted))] @min-[53rem]:grid')}>
          <div>{t('memory.sourcesPage.columns.source')}</div>
          <div>{t('memory.sourcesPage.columns.status')}</div>
          <div>{t('memory.sourcesPage.columns.lastSync')}</div>
          <div>{t('memory.sourcesPage.columns.today')}</div>
          <div>{t('memory.sourcesPage.columns.stored')}</div>
          <div className="text-right">{t('memory.sourcesPage.columns.action')}</div>
        </div>
        {rows.map((row) => {
          const status = sourceStatusPresentation(row, t);
          const syncLabel = sourceSyncLabel(row, i18n.language, t);
          const resultLabel = sourceResultLabel(row, t);
          return (
            <Link
              key={row.key}
              data-testid={`source-ledger-${row.key}`}
              to={sourceDetailPath(row.key)}
              className={cn(
                LEDGER_COLUMNS,
                'group grid grid-cols-[minmax(0,2.5fr)_repeat(3,1fr)_auto] items-center gap-3 rounded-xl px-3 py-4 transition-colors duration-200',
                'hover:bg-[hsl(var(--memory-panel-subtle)/0.58)] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring',
              )}
            >
              <div className="flex min-w-0 items-center gap-3">
                <SourceIcon row={row} />
                <div className="min-w-0">
                  <div className="text-sm font-semibold text-[hsl(var(--memory-title))] [overflow-wrap:anywhere]">{row.label}</div>
                  <div className="truncate text-xs text-[hsl(var(--memory-muted))]">
                    {row.description || t('memory.sourcesPage.descriptionFallback')}
                  </div>
                </div>
              </div>
              <div className="flex items-start gap-2 text-xs text-[hsl(var(--memory-body))]">
                <span className={`mt-1 h-2 w-2 shrink-0 rounded-full ${sourceStatusDotClassName(status.dotStatus)}`} aria-hidden="true" />
                <span className="min-w-0">
                  <span className="block">{status.label}</span>
                  {status.range ? (
                    <span className="mt-0.5 block truncate text-[11px] text-[hsl(var(--memory-muted))]">{status.range}</span>
                  ) : null}
                </span>
              </div>
              <div className="text-xs leading-5 text-[hsl(var(--memory-muted))] @max-[53rem]:order-last @max-[53rem]:col-span-full @max-[53rem]:flex @max-[53rem]:flex-wrap @max-[53rem]:gap-x-3">
                <div>{syncLabel}</div>
                {resultLabel ? <div>{resultLabel}</div> : null}
                {row.coverage && <div className="whitespace-normal">{coverageLabel(row, t, i18n.language)}</div>}
              </div>
              <div>
                <div className="text-sm font-semibold text-[hsl(var(--memory-title))]">
                  {todaySummary ? formatInteger(todayCounts.get(normalizeSourceKey(row.key)) || 0) : t('memory.sourcesPage.unknown')}
                </div>
                <div className="text-xs text-[hsl(var(--memory-muted))] @min-[53rem]:hidden">{t('memory.sourcesPage.columns.today')}</div>
              </div>
              <div>
                <div className="text-sm font-semibold text-[hsl(var(--memory-title))]">{row.eventCount === null ? t('memory.sourcesPage.unknown') : formatInteger(row.eventCount)}</div>
                <div className="text-xs text-[hsl(var(--memory-muted))] @min-[53rem]:hidden">{t('memory.sourcesPage.columns.stored')}</div>
              </div>
              <div className="flex items-center gap-1 text-xs font-medium text-[hsl(var(--memory-muted))] transition-colors group-hover:text-[hsl(var(--memory-title))] justify-end">
                <span>{t('memory.sourcesPage.actions.view')}</span>
                <ChevronRight className="h-3.5 w-3.5 transition-transform duration-200 group-hover:translate-x-0.5" aria-hidden="true" />
              </div>
            </Link>
          );
        })}
      </div>
    </section>
  );
}

const dashboardCache = createPageSnapshots<MemoryDashboard | null>(null);
const todaySummaryCache = createPageSnapshots<SourceTodaySummaryResponse | null>(null);
const todayEventSnapshotCache = createPageSnapshots<{ date: string; items: L1Event[] } | null>(null);

export const MemorySourcesPage = () => {
  const { t, i18n } = useTranslation('app');
  const scope = JSON.stringify([i18n.language, new Date().toDateString()]);
  const navigate = useAppNavigate();
  const setActivePanel = useChatShellStore((state) => state.setActivePanel);
  const setSettingsNavigationIntent = useChatShellStore((state) => state.setSettingsNavigationIntent);
  const [dashboard, setDashboard] = usePageSnapshot(dashboardCache, scope);
  const [recordsFilter, setRecordsFilter] = useState<MemoryFailureFilter | null>(null);
  // Live source availability must be confirmed again when this view opens.
  const [sourceStatus, setSourceStatus] = useState<SourceStatusResponse | null>(null);
  const [todaySummary, setTodaySummary] = usePageSnapshot(todaySummaryCache, scope);
  const [todayEventSnapshot, setTodayEventSnapshot] = usePageSnapshot(todayEventSnapshotCache, scope);
  const [loading, setLoading] = useState(!dashboard && !sourceStatus);
  const [readErrors, setReadErrors] = useState(EMPTY_SOURCE_READ_ERRORS);
  const [historyImportsAvailability, setHistoryImportsAvailability] =
    useState<HistoryImportsAvailability>('loading');
  const [sourceRefreshVersion, setSourceRefreshVersion] = useState(0);
  const [addSourceOpen, setAddSourceOpen] = useState(false);
  const notifiedBackfillJobsRef = useRef(new Set<string>());

  const beginRead = useRequestOwner();
  const loadOverview = useCallback(async (silent = false) => {
    const isCurrent = beginRead('source-overview');
    if (!isCurrent()) return;
    if (!silent) setLoading(true);
    const read = async <T,>(part: SourceOverviewPart, request: Promise<T>, onSuccess: (value: T) => void) => {
      const ownsPart = beginRead(`sources:${part}`);
      try {
        const value = await request;
        if (!ownsPart()) return;
        onSuccess(value);
        setReadErrors(current => ({ ...current, [part]: false }));
      } catch (error) {
        if (!ownsPart()) return;
        console.error(`Failed to load source overview ${part}:`, error);
        setReadErrors(current => ({ ...current, [part]: true }));
      }
    };
    const todayRequest = sourcesApi.getTodaySummary();
    await Promise.all([
      read('dashboard', memoryApi.getDashboard({ pending_limit: 8 }), setDashboard),
      read('status', sourcesApi.getStatus(), setSourceStatus),
      read('today', todayRequest, setTodaySummary),
      read('events', todayRequest.then(async (summary) => {
        const page = await memoryApi.getL1Events({ start_date: summary.date, end_date: summary.date, limit: 500, offset: 0 });
        return { date: summary.date, items: page.items };
      }), setTodayEventSnapshot),
    ]);
    if (isCurrent()) setLoading(false);
  }, [beginRead, setDashboard, setSourceStatus, setTodaySummary, setTodayEventSnapshot]);
  useEffect(() => { void loadOverview(!!dashboardCache.cache.get(scope)); }, [loadOverview, sourceRefreshVersion, scope]);
  useCenterRefresh(() => loadOverview(true), ["memory","sources","plugins"]);

  const allRows = useMemo(
    () => buildSourceLedgerRows(dashboard?.source_counts ?? null, sourceStatus, t),
    [dashboard?.source_counts, sourceStatus, t],
  );
  const rows = useMemo(
    () => allRows.filter((row) => !isHistoryImportMemorySource(row.key)),
    [allRows],
  );
  const activeBackfillJobs = useMemo(() => (sourceStatus?.sources ?? []).filter((source) => isActiveBackfill(source.sync_activity)), [sourceStatus]);
  const activeBackfillKey = activeBackfillJobs
    .map((source) => `${source.connection_id}:${source.source_name}:${source.sync_activity?.job_id || ''}`)
    .sort()
    .join('|');

  useEffect(() => {
    if (!activeBackfillKey) {
      return undefined;
    }
    let cancelled = false;
    let polling = false;
    const tracked = activeBackfillJobs.map((source) => ({
      sourceName: source.source_name,
      connectionId: source.connection_id,
      label: `${sourceLabel(source)} · ${source.connection_display_name}`,
      jobId: source.sync_activity?.job_id || '',
    }));
    const poll = async () => {
      if (polling) {
        return;
      }
      polling = true;
      const isCurrent = beginRead('sources:status');
      try {
        const nextStatus = await sourcesApi.getStatus();
        if (cancelled || !isCurrent()) {
          return;
        }
        let finished = false;
        tracked.forEach((item) => {
          const nextSource = findSourceByName(nextStatus, item.sourceName, item.connectionId);
          const nextActivity = nextSource?.sync_activity;
          if (isActiveBackfill(nextActivity)) {
            return;
          }
          if (!nextSource || nextActivity?.job_id !== item.jobId || !['success', 'failed'].includes(nextActivity.status)) return;
          const notificationKey = `${item.connectionId}:${item.jobId}`;
          if (!notifiedBackfillJobsRef.current.has(notificationKey)) {
            notifiedBackfillJobsRef.current.add(notificationKey);
            notifyBackfillResult(nextSource, item.label, t);
          }
          finished = true;
        });
        setSourceStatus(nextStatus);
        setReadErrors(current => ({ ...current, status: false }));
        if (finished) await loadOverview(true);
      } catch (error) {
        if (!cancelled && isCurrent()) {
          console.error('Failed to refresh source sync status:', error);
          setReadErrors(current => ({ ...current, status: true }));
        }
      } finally {
        polling = false;
      }
    };
    const intervalId = window.setInterval(() => void poll(), 1000);
    return () => {
      cancelled = true;
      window.clearInterval(intervalId);
    };
  }, [activeBackfillKey, activeBackfillJobs, t, beginRead, loadOverview, setSourceStatus]);

  const openSourceMarketplace = () => {
    setSettingsNavigationIntent({
      section: 'pluginsMarketplace',
      origin: 'memory_sources',
      onSourceInstallDone: (info, entryCount) => {
        setSourceRefreshVersion((version) => version + 1);
        if (entryCount === 1 && info?.sourceName) {
          const connectionQuery = info.connectionId
            ? `?connection=${encodeURIComponent(info.connectionId)}`
            : '';
          navigate(`${sourceDetailPath(info.sourceName)}${connectionQuery}`);
          return;
        }
        navigate('/memory/sources');
      },
    });
    setActivePanel('settings');
  };

  const openAddSourceSheet = () => {
    setAddSourceOpen(true);
  };

  const hasReadError = Object.values(readErrors).some(Boolean);
  const todayEventsKnown = todayEventSnapshot !== null && todayEventSnapshot.date === todaySummary?.date;
  const todayEvents = todayEventsKnown ? todayEventSnapshot.items : [];
  const canConfirmEmpty = !loading && dashboard !== null && sourceStatus !== null && !hasReadError;
  const waitingForFirstData = loading && dashboard === null && sourceStatus === null;

  return (
    <MemoryPageFrame title={t('memory.sourcesPage.title')} description={t('memory.sourcesPage.subtitle')} hideHeader>
      <div className="space-y-6">
        <h1 className="sr-only">{t('memory.sourcesPage.title')}</h1>
        {dashboard ? <MemoryProcessingStatus
          pending={dashboard.processing_backlog.l2.extract_pending + dashboard.processing_backlog.l2.reconcile_pending + dashboard.processing_backlog.l2.snapshot_pending}
          failed={dashboard?.processing_backlog.l2.projection_failed ?? 0}
          postTurn={dashboard.processing_backlog.post_turn}
          onRetried={() => void loadOverview(true)}
          onRefresh={() => void loadOverview(true)}
          hideRecordsTrigger
          recordsFilter={recordsFilter}
          onRecordsFilterChange={setRecordsFilter}
        /> : null}
        {hasReadError ? (
          <section role="alert" className={MEMORY_EMPTY_PANEL_CLASS}>
            <p>{t('memory.overview.partialError')}</p>
            <Button variant="outline" disabled={loading} onClick={() => void loadOverview()}>{t('common.retry')}</Button>
          </section>
        ) : null}
        {waitingForFirstData || (!hasReadError && rows.length === 0 && historyImportsAvailability === 'loading') ? (
          <MemorySourcesLoading />
        ) : rows.length === 0 ? (
          <>
            {canConfirmEmpty && historyImportsAvailability === 'empty' ? (
              <SourceEmptyState
                onSourceConnected={() => setSourceRefreshVersion((version) => version + 1)}
                onBrowseSources={openAddSourceSheet}
              />
            ) : canConfirmEmpty ? (
              <OngoingSourceEmptyState
                hasHistoryImports={historyImportsAvailability === 'available'}
                onBrowseSources={openAddSourceSheet}
                onOpenRecords={dashboard ? () => setRecordsFilter({}) : undefined}
              />
            ) : null}
            <SourcePulseSection
              rows={rows}
              dashboard={dashboard}
              todaySummary={todaySummary}
              todayEvents={todayEvents}
              sourceStatusKnown={sourceStatus !== null}
              todayEventsKnown={todayEventsKnown}
            />
          </>
        ) : (
          <>
            <SourcePulseSection
              rows={rows}
              dashboard={dashboard}
              todaySummary={todaySummary}
              todayEvents={todayEvents}
              sourceStatusKnown={sourceStatus !== null}
              todayEventsKnown={todayEventsKnown}
            />
            <SourceLedgerSection
              rows={rows}
              todaySummary={todaySummary}
              onBrowseSources={openAddSourceSheet}
              onOpenRecords={dashboard ? () => setRecordsFilter({}) : undefined}
            />
          </>
        )}
        <HistoryImportsSection onAvailabilityChange={setHistoryImportsAvailability} />
        <AddSourceSheet
          open={addSourceOpen}
          onOpenChange={setAddSourceOpen}
          onConnected={(info) => {
            setSourceRefreshVersion((version) => version + 1);
            if (info?.sourceName) {
              const connectionQuery = info.connectionId
                ? `?connection=${encodeURIComponent(info.connectionId)}`
                : '';
              navigate(`${sourceDetailPath(info.sourceName)}${connectionQuery}`);
            }
          }}
          onOpenFullMarketplace={openSourceMarketplace}
        />
      </div>
    </MemoryPageFrame>
  );
};

export default MemorySourcesPage;
