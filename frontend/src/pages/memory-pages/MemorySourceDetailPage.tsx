import { useSourceSync, isSourceSyncActive as isActiveSyncActivity } from '@/hooks/useSourceSync';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { SourceSyncIssue } from '@/components/sources/SourceSyncIssue';
import { SourceSyncHistory } from '@/components/sources/SourceSyncHistory';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { asEventHandler } from '@/utils/as-event-handler';
import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { Link, useParams, useSearchParams } from 'react-router';
import { useTranslation } from 'react-i18next';
import {
  ArrowLeft,
  CalendarDays,
  MoreHorizontal,
  Pause,
  Play,
  RefreshCw,
  Settings,
  Trash2,
} from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { LoadingSpinner } from '@/components/ui/loading-spinner';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import { SourceBackfillDialog, type SourceBackfillSelection } from '@/components/sources/SourceBackfillDialog';
import { SourceConfigSheet } from '@/components/sources/SourceConfigSheet';
import {
  memoryApi,
  type L1Event,
  type L1EventQueryParams,
  type MemoryDashboard,
} from '@/api/modules/memory';
import { pluginsApi } from '@/api/modules/plugins';
import { mergeConnectionSettings } from '@/utils/plugin-connection-settings';
import {
  sourcesApi,
  type SourceStatusItem,
  type SourceStatusResponse,
  type SourceTodaySummaryResponse,
} from '@/api/modules/sources';
import { useChatShellStore } from '@/stores';
import { getMemorySourceLabel } from '@/utils/memory-source-copy';
import { cn } from '@/lib/utils';
import MemoryPageFrame, { MEMORY_EMPTY_PANEL_CLASS, MEMORY_FILTER_INPUT_CLASS } from './MemoryPageFrame';
import {
  formatInteger,
  formatOverviewTimestamp,
  sourceStatusDotClassName,
  type OverviewTranslateFn,
} from './overview/overviewModel';
import {
  type SourceLedgerRow,
  normalizeSourceKey,
  matchesSourceType,
  findSourceConnection,
  rowFromSource,
  buildSourceLedgerRows,
  isActiveBackfill,
  sourceStatusPresentation,
  notifyBackfillResult,
  getTodayCountMap,
} from './sources/sourceLedger';
import { SourceIcon, MemorySourcesLoading } from './sources/SourcePresentation';
import {
  type SourceDetailTimeRange,
  sourceEventPresentation,
  SourceRecentEvents,
} from './sources/SourceRecentEvents';

const sourceSyncModeLabel = (syncMode: string | null, t: OverviewTranslateFn): string => {
  const normalized = normalizeSourceKey(syncMode);
  if (!normalized) {
    return t('memory.sourcesPage.unknown');
  }
  const key = `memory.sourcesPage.syncModes.${normalized}`;
  const translated = t(key);
  return translated === key ? String(syncMode) : translated;
};

type SourceDetailPrimaryAction = {
  labelKey: string;
  target: 'settings' | 'toggle' | 'sync';
  disabled: boolean;
  loading: boolean;
  icon: 'settings' | 'play' | 'sync';
};

const sourceDetailActionState = (
  row: SourceLedgerRow,
  syncing: boolean,
  backfilling: boolean,
): {
  primary: SourceDetailPrimaryAction | null;
  showBackfill: boolean;
  backfillDisabled: boolean;
} => {
  const setupRequired = row.activationRequired || row.status === 'setup_required';
  const disabled = row.enabled === false || row.status === 'disabled';
  const retrying = row.status === 'retrying' || row.syncActivity?.status === 'retrying';
  const activeBackfill = isActiveBackfill(row.syncActivity);
  const busy = (
    syncing
    || backfilling
    || Boolean(row.running)
    || row.status === 'running'
    || retrying
    || isActiveSyncActivity(row.syncActivity)
  );
  const operational = row.available !== false && !setupRequired && !disabled;
  const showBackfill = operational && row.supportsPullSync && row.status !== 'error';

  if (row.available === false) {
    return {
      primary: {
        labelKey: 'memory.sourcesPage.actions.viewIssue',
        target: 'settings',
        disabled: false,
        loading: false,
        icon: 'settings',
      },
      showBackfill: false,
      backfillDisabled: true,
    };
  }
  if (setupRequired) {
    return {
      primary: {
        labelKey: 'memory.sourcesPage.actions.configure',
        target: 'settings',
        disabled: false,
        loading: false,
        icon: 'settings',
      },
      showBackfill: false,
      backfillDisabled: true,
    };
  }
  if (disabled) {
    return {
      primary: {
        labelKey: 'memory.sourcesPage.actions.enable',
        target: 'toggle',
        disabled: false,
        loading: false,
        icon: 'play',
      },
      showBackfill: false,
      backfillDisabled: true,
    };
  }
  if (!row.supportsPullSync) {
    return { primary: null, showBackfill: false, backfillDisabled: true };
  }
  if (activeBackfill || backfilling) {
    return {
      primary: {
        labelKey: 'memory.sourcesPage.actions.backfilling',
        target: 'sync',
        disabled: true,
        loading: true,
        icon: 'sync',
      },
      showBackfill,
      backfillDisabled: true,
    };
  }
  if (retrying) {
    return {
      primary: {
        labelKey: 'memory.sourcesPage.actions.waitingRetry',
        target: 'sync',
        disabled: true,
        loading: true,
        icon: 'sync',
      },
      showBackfill,
      backfillDisabled: true,
    };
  }
  if (busy) {
    return {
      primary: {
        labelKey: 'memory.sourcesPage.actions.syncing',
        target: 'sync',
        disabled: true,
        loading: true,
        icon: 'sync',
      },
      showBackfill,
      backfillDisabled: true,
    };
  }

  const labelKey = row.status === 'error'
    ? 'memory.sourcesPage.actions.retrySync'
    : row.status === 'never_synced'
      ? 'memory.sourcesPage.actions.startSync'
      : 'memory.sourcesPage.actions.sync';
  return {
    primary: {
      labelKey,
      target: 'sync',
      disabled: false,
      loading: false,
      icon: 'sync',
    },
    showBackfill,
    backfillDisabled: false,
  };
};

const sourceEnabledSettingKey = (
  source: SourceStatusItem | undefined,
  sourceName: string,
): string => (
  source?.fields.find((field) => field.key.endsWith('.enabled'))?.key
  ?? `sources.${sourceName}.enabled`
);

const SOURCE_DETAIL_PAGE_SIZE = 50;

const parseDateString = (value: string): Date => {
  const [year, month, day] = value.split('-').map((part) => Number.parseInt(part, 10));
  if (!year || !month || !day) {
    return new Date();
  }
  return new Date(year, month - 1, day);
};

const formatDateString = (date: Date): string => {
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
};

const shiftDateString = (value: string, offsetDays: number): string => {
  const date = parseDateString(value);
  date.setDate(date.getDate() + offsetDays);
  return formatDateString(date);
};

const buildSourceDetailEventParams = ({
  sourceName,
  timeRange,
  query,
  anchorDate,
  customStartDate,
  customEndDate,
  offset,
}: {
  sourceName: string;
  timeRange: SourceDetailTimeRange;
  query: string;
  anchorDate: string;
  customStartDate: string;
  customEndDate: string;
  offset: number;
}): L1EventQueryParams => {
  const params: L1EventQueryParams = {
    source: sourceName,
    limit: SOURCE_DETAIL_PAGE_SIZE,
    offset,
  };
  if (timeRange === 'today') {
    params.start_date = anchorDate;
    params.end_date = anchorDate;
  } else if (timeRange === 'last7Days') {
    params.start_date = shiftDateString(anchorDate, -6);
    params.end_date = anchorDate;
  } else if (timeRange === 'last30Days') {
    params.start_date = shiftDateString(anchorDate, -29);
    params.end_date = anchorDate;
  } else if (timeRange === 'custom') {
    if (customStartDate) {
      params.start_date = customStartDate;
    }
    if (customEndDate) {
      params.end_date = customEndDate;
    }
  }
  const normalizedQuery = query.trim();
  if (normalizedQuery) {
    params.query = normalizedQuery;
  }
  return params;
};

function MemorySourcesError() {
  const { t } = useTranslation('app');
  return <section role="alert" className={MEMORY_EMPTY_PANEL_CLASS}>{t('memory.sourcesPage.error')}</section>;
}

const fallbackSourceRow = (sourceName: string, t: OverviewTranslateFn): SourceLedgerRow => ({
  key: sourceName,
  label: getMemorySourceLabel(t, sourceName),
  pluginId: null,
  icon: null,
  status: 'unknown',
  eventCount: null,
  runtimeKnown: false,
  lastResultCount: null,
  enabled: null,
  running: null,
  lastSyncAt: null,
  lastEventAt: null,
  description: null,
  available: null,
  activationRequired: false,
  supportsPullSync: false,
  syncMode: null,
  storageMode: null,
  nextRunAt: null,
  syncActivity: null,
});

function SourceDetailHeader({
  row,
  syncing,
  backfilling,
  togglingEnabled,
  clearingRecords = false,
  canClearRecords = false,
  actionsAvailable = true,
  onSync,
  onBackfill,
  onOpenSettings,
  onToggleEnabled,
  onRequestClearRecords,
}: {
  row: SourceLedgerRow;
  syncing: boolean;
  backfilling: boolean;
  togglingEnabled: boolean;
  clearingRecords?: boolean;
  canClearRecords?: boolean;
  actionsAvailable?: boolean;
  onSync: () => void;
  onBackfill: () => void;
  onOpenSettings: () => void;
  onToggleEnabled: () => void;
  onRequestClearRecords?: () => void;
}) {
  const { t, i18n } = useTranslation('app');
  const status = sourceStatusPresentation(row, t);
  const actionState = sourceDetailActionState(row, syncing, backfilling);
  const primaryAction = actionsAvailable ? actionState.primary : null;
  const handlePrimaryAction = () => {
    if (primaryAction?.target === 'settings') {
      onOpenSettings();
    } else if (primaryAction?.target === 'toggle') {
      onToggleEnabled();
    } else if (primaryAction?.target === 'sync') {
      onSync();
    }
  };
  const canPause = (
    actionsAvailable && row.pluginId
    && row.available !== false
    && !row.activationRequired
    && row.status !== 'setup_required'
    && row.enabled !== false
  );
  return (
    <section className="rounded-2xl bg-[hsl(var(--memory-panel-elevated)/0.64)] px-5 py-5 shadow-[0_16px_42px_hsl(var(--memory-shadow)/0.035)] sm:px-6">
      <Link
        to="/memory/sources"
        className="mb-5 inline-flex items-center gap-1.5 text-xs font-medium text-[hsl(var(--memory-muted))] transition-colors duration-200 hover:text-[hsl(var(--memory-title))]"
      >
        <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
        {t('memory.sourcesPage.actions.back')}
      </Link>
      <div className="flex flex-col gap-5 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex min-w-0 items-start gap-4">
          <SourceIcon row={row} className="h-14 w-14 rounded-lg" iconClassName="h-7 w-7" />
          <div className="min-w-0 space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-[1.8rem] font-semibold tracking-tight text-[hsl(var(--memory-title))]">{row.label}</h1>
              <span className="inline-flex items-center gap-1.5 rounded-full bg-[hsl(var(--memory-panel-subtle)/0.68)] px-2.5 py-1 text-xs text-[hsl(var(--memory-body))]">
                <span className={`h-1.5 w-1.5 rounded-full ${sourceStatusDotClassName(status.dotStatus)}`} aria-hidden="true" />
                {status.label}
              </span>
            </div>
            <p className="max-w-3xl text-sm leading-6 text-[hsl(var(--memory-body))]">
              {row.description || t('memory.sourcesPage.descriptionFallback')}
            </p>
            <div className="flex flex-wrap items-center gap-2 pt-0.5 text-xs text-[hsl(var(--memory-muted))]">
              <span>{t('memory.sourcesPage.localOnly')}</span>
              {actionsAvailable ? <>
                <span className="h-1 w-1 rounded-full bg-[hsl(var(--memory-divider))]" aria-hidden="true" />
                <span>{t('memory.sourcesPage.detail.lastSync', { value: formatOverviewTimestamp(row.lastSyncAt, i18n.language) || t('memory.sourcesPage.neverSynced') })}</span>
              </> : null}
              {status.range ? (
                <>
                  <span className="h-1 w-1 rounded-full bg-[hsl(var(--memory-divider))]" aria-hidden="true" />
                  <span>{t('memory.sourcesPage.detail.backfillRange', { range: status.range })}</span>
                </>
              ) : null}
            </div>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2 lg:justify-end">
          {primaryAction ? (
            <button
              type="button"
              className={cn(
                'inline-flex h-10 items-center gap-2 rounded-md bg-[hsl(var(--memory-accent))] px-4 text-sm font-medium text-[hsl(var(--memory-accent-foreground))] shadow-[0_10px_24px_-18px_hsl(var(--memory-shadow)/0.7)] transition-[background-color,transform,box-shadow] duration-200 hover:-translate-y-px hover:bg-[hsl(var(--memory-accent)/0.92)] hover:shadow-[0_14px_28px_-18px_hsl(var(--memory-shadow)/0.8)] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-[hsl(var(--memory-accent)/0.28)] disabled:pointer-events-none disabled:opacity-50',
                primaryAction.loading && 'opacity-70'
              )}
              onClick={handlePrimaryAction}
              disabled={primaryAction.disabled}
            >
              {primaryAction.loading ? (
                <LoadingSpinner className="h-3.5 w-3.5" />
              ) : primaryAction.icon === 'settings' ? (
                <Settings className="h-3.5 w-3.5" aria-hidden="true" />
              ) : primaryAction.icon === 'play' ? (
                <Play className="h-3.5 w-3.5" aria-hidden="true" />
              ) : (
                <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
              )}
              {t(primaryAction.labelKey)}
            </button>
          ) : null}
          {actionsAvailable && actionState.showBackfill ? (
            <button
              type="button"
              className={cn(
                'inline-flex h-10 items-center gap-2 rounded-md bg-[hsl(var(--memory-panel-subtle)/0.62)] px-4 text-sm font-medium text-[hsl(var(--memory-title))] transition-colors duration-200 hover:bg-[hsl(var(--memory-panel-subtle)/0.9)] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-[hsl(var(--memory-accent)/0.18)] disabled:pointer-events-none disabled:opacity-50',
                backfilling && 'opacity-70'
              )}
              onClick={onBackfill}
              disabled={actionState.backfillDisabled}
            >
              {backfilling ? <LoadingSpinner className="h-3.5 w-3.5" /> : <CalendarDays className="h-3.5 w-3.5" aria-hidden="true" />}
              {t('memory.sourcesPage.actions.backfill')}
            </button>
          ) : null}
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                aria-label={t('memory.sourcesPage.actions.more')}
                className="inline-flex h-10 w-10 items-center justify-center rounded-md text-[hsl(var(--memory-body))] transition-colors duration-200 hover:bg-[hsl(var(--memory-panel-subtle)/0.82)] hover:text-[hsl(var(--memory-title))] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-[hsl(var(--memory-accent)/0.18)]"
              >
                <MoreHorizontal className="h-4.5 w-4.5" aria-hidden="true" />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent
              align="end"
              className="border-[hsl(var(--memory-input-border)/0.58)] bg-[hsl(var(--memory-panel-elevated))] p-1.5 text-[hsl(var(--memory-title))] shadow-[0_18px_36px_rgba(15,23,42,0.08)]"
            >
              <DropdownMenuItem className="h-9 rounded-sm px-2.5" onSelect={onOpenSettings}>
                <Settings className="h-4 w-4 text-[hsl(var(--memory-muted))]" aria-hidden="true" />
                {t('memory.sourcesPage.actions.settings')}
              </DropdownMenuItem>
              {canClearRecords && onRequestClearRecords ? (
                <>
                  <DropdownMenuSeparator className="bg-[hsl(var(--memory-divider)/0.72)]" />
                  <DropdownMenuItem
                    destructive
                    className="h-9 rounded-sm px-2.5"
                    onSelect={onRequestClearRecords}
                    disabled={clearingRecords}
                  >
                    <Trash2 className="h-4 w-4" aria-hidden="true" />
                    {t('memory.sourcesPage.actions.clearRecords')}
                  </DropdownMenuItem>
                </>
              ) : null}
              {canPause ? (
                <>
                  <DropdownMenuSeparator className="bg-[hsl(var(--memory-divider)/0.72)]" />
                  <DropdownMenuItem
                    destructive
                    className="h-9 rounded-sm px-2.5"
                    onSelect={onToggleEnabled}
                    disabled={togglingEnabled}
                  >
                    <Pause className="h-4 w-4" aria-hidden="true" />
                    {t('memory.sourcesPage.actions.pause')}
                  </DropdownMenuItem>
                </>
              ) : null}
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>
    </section>
  );
}

function SourceDetailStats({ row, todayCount, includeRuntime = true }: { row: SourceLedgerRow; todayCount: number; includeRuntime?: boolean }) {
  const { t, i18n } = useTranslation('app');
  const stats = [
    { label: t('memory.sourcesPage.columns.stored'), value: row.eventCount === null ? t('memory.sourcesPage.unknown') : formatInteger(row.eventCount) },
    { label: t('memory.sourcesPage.columns.today'), value: formatInteger(todayCount) },
    ...(includeRuntime ? [
      { label: t('memory.sourcesPage.detail.nextRun'), value: formatOverviewTimestamp(row.nextRunAt, i18n.language) || t('memory.sourcesPage.notScheduled') },
      { label: t('memory.sourcesPage.detail.syncMode'), value: sourceSyncModeLabel(row.syncMode, t) },
    ] : []),
  ];
  return (
    <dl
      data-testid="source-detail-facts"
      className="flex flex-wrap items-center gap-x-5 gap-y-2 rounded-xl bg-[hsl(var(--memory-panel-subtle)/0.42)] px-5 py-3.5"
    >
      {stats.map((stat) => (
        <div
          key={stat.label}
          className="flex min-w-0 items-baseline gap-2 after:ml-3 after:h-1 after:w-1 after:shrink-0 after:rounded-full after:bg-[hsl(var(--memory-divider))] after:content-[''] last:after:hidden"
        >
          <dt className="text-xs text-[hsl(var(--memory-muted))]">{stat.label}</dt>
          <dd className="truncate text-sm font-semibold text-[hsl(var(--memory-title))]">{stat.value}</dd>
        </div>
      ))}
    </dl>
  );
}

export const MemorySourceDetailPage = () => {
  const params = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedConnectionId = searchParams.get('connection');
  const { t } = useTranslation('app');
  const setActivePanel = useChatShellStore((state) => state.setActivePanel);
  const setSettingsNavigationIntent = useChatShellStore((state) => state.setSettingsNavigationIntent);
  const sourceName = decodeURIComponent(params.sourceName || '');
  const [dashboard, setDashboard] = useState<MemoryDashboard | null>(null);
  const [sourceStatus, setSourceStatus] = useState<SourceStatusResponse | null>(null);
  const [todaySummary, setTodaySummary] = useState<SourceTodaySummaryResponse | null>(null);
  const [events, setEvents] = useState<L1Event[]>([]);
  const [eventsTotal, setEventsTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [eventsLoading, setEventsLoading] = useState(true);
  const [loadingMore, setLoadingMore] = useState(false);
  const [metadataReady, setMetadataReady] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [backfillDialogOpen, setBackfillDialogOpen] = useState(false);
  const [configSheetOpen, setConfigSheetOpen] = useState(() => searchParams.get('configure') === '1');
  const [togglingEnabled, setTogglingEnabled] = useState(false);
  const [eventToForget, setEventToForget] = useState<L1Event | null>(null);
  const [forgettingEvent, setForgettingEvent] = useState(false);
  const [clearDialogScope, setClearDialogScope] = useState<string | null>(null);
  const [clearPreviewCount, setClearPreviewCount] = useState<number | null>(null);
  const [clearPreviewFailed, setClearPreviewFailed] = useState(false);
  const [clearingRecords, setClearingRecords] = useState(false);
  const [timeRange, setTimeRange] = useState<SourceDetailTimeRange>('all');
  const [customDateRange, setCustomDateRange] = useState({ start: '', end: '' });
  const [queryDraft, setQueryDraft] = useState('');
  const [query, setQuery] = useState('');
  const actionGenerationRef = useRef(0);
  const metadataRequestRef = useRef(0);
  const eventsRequestRef = useRef(0);
  useEffect(() => {
    actionGenerationRef.current += 1;
    setTogglingEnabled(false);
    setBackfillDialogOpen(false);
    setEventToForget(null);
    setForgettingEvent(false);
    setClearDialogScope(null);
    setClearingRecords(false);
    return () => { actionGenerationRef.current += 1; };
  }, [sourceName, selectedConnectionId]);


  const loadMetadata = useCallback(async (cancelledRef?: { cancelled: boolean }, silent = false, isCurrent: () => boolean = () => true) => {
    const request = ++metadataRequestRef.current;
    const active = () => !cancelledRef?.cancelled && isCurrent() && metadataRequestRef.current === request;
    if (!silent) {
      setLoading(true);
      setMetadataReady(false);
      setError(null);
    }
    try {
      const [dashboardPayload, sourcePayload, todayPayload] = await Promise.all([
        memoryApi.getDashboard({ pending_limit: 8 }),
        sourcesApi.getStatus(),
        sourcesApi.getTodaySummary(),
      ]);
      if (!active()) {
        return;
      }
      setDashboard(dashboardPayload);
      setSourceStatus(sourcePayload);
      setTodaySummary(todayPayload);
      setMetadataReady(true);
    } catch (err) {
      if (active() && !silent) {
        setError(err instanceof Error ? err.message : String(err));
        setMetadataReady(false);
      }
    } finally {
      if (active() && !silent) {
        setLoading(false);
      }
    }
  }, []);

  const loadedEventCount = useRef(0);
  const loadEvents = useCallback(async (options?: {
    offset?: number;
    silent?: boolean;
    append?: boolean;
    cancelledRef?: { cancelled: boolean };
    isCurrent?: () => boolean;
  }) => {
    const request = ++eventsRequestRef.current;
    const active = () => !options?.cancelledRef?.cancelled && (options?.isCurrent?.() ?? true) && eventsRequestRef.current === request;
    const offset = options?.offset ?? 0;
    const append = Boolean(options?.append);
    if (append) {
      setLoadingMore(true);
    } else if (!options?.silent) {
      setLoadingMore(false);
      setEventsLoading(true);
    }
    if (!options?.silent) setError(null);
    try {
      const nextEvents: L1Event[] = [];
      const targetSize = options?.silent ? Math.max(1, loadedEventCount.current) : 1;
      let total = 0;
      do {
        const eventsPayload = await memoryApi.getL1Events(buildSourceDetailEventParams({
          sourceName, timeRange, query,
          anchorDate: todaySummary?.date || formatDateString(new Date()),
          customStartDate: customDateRange.start, customEndDate: customDateRange.end,
          offset: offset + nextEvents.length,
        }));
        if (!active()) return;
        const page = eventsPayload.items || [];
        nextEvents.push(...page);
        total = eventsPayload.total ?? nextEvents.length;
        if (!page.length) break;
      } while (nextEvents.length < targetSize && offset + nextEvents.length < total);
      loadedEventCount.current = offset + nextEvents.length;
      setEvents((current) => (append ? [...current, ...nextEvents] : nextEvents));
      setEventsTotal(total);
    } catch (err) {
      if (active() && !options?.silent) {
        setError(err instanceof Error ? err.message : String(err));
      }
    } finally {
      if (active()) {
        if (append) {
          setLoadingMore(false);
        } else {
          setEventsLoading(false);
        }
      }
    }
  }, [sourceName, timeRange, query, todaySummary?.date, customDateRange.start, customDateRange.end]);

  useEffect(() => {
    const cancelledRef = { cancelled: false };
    void loadMetadata(cancelledRef);
    return () => {
      cancelledRef.cancelled = true;
      metadataRequestRef.current += 1;
    };
  }, [sourceName, loadMetadata]);

  useEffect(() => {
    if (!metadataReady) {
      return undefined;
    }
    const cancelledRef = { cancelled: false };
    void loadEvents({ cancelledRef });
    return () => {
      cancelledRef.cancelled = true;
      eventsRequestRef.current += 1;
    };
  }, [metadataReady, loadEvents]);

  useCenterRefresh(() => Promise.all([
    loadMetadata(undefined, metadataReady),
    metadataReady && !eventsLoading && !loadingMore ? loadEvents({ silent: true }) : Promise.resolve(),
  ]), ["memory","sources","plugins"]);

  const rows = useMemo(
    () => buildSourceLedgerRows(dashboard?.source_counts ?? null, sourceStatus, t),
    [dashboard?.source_counts, sourceStatus, t],
  );
  const row = rows.find((item) => normalizeSourceKey(item.key) === normalizeSourceKey(sourceName))
    || fallbackSourceRow(sourceName, t);
  const sourceConnections = (sourceStatus?.sources ?? []).filter((source) => matchesSourceType(source, sourceName));
  const selectedSource = findSourceConnection(sourceName, sourceConnections, selectedConnectionId);
  const clearConnectionId = selectedSource?.connection_id ?? null;
  const clearScope = metadataReady && (selectedSource || (!selectedConnectionId && sourceConnections.length === 0))
    ? JSON.stringify([sourceName, clearConnectionId])
    : null;
  const clearSourceLabel = selectedSource ? `${row.label} · ${selectedSource.connection_display_name}` : row.label;
  const clearRecordsDialogOpen = clearScope !== null && clearDialogScope === clearScope;
  const ownClear = useRequestOwner(JSON.stringify([clearScope, clearDialogScope]));
  const loadClearPreview = useCallback(async () => {
    if (!clearRecordsDialogOpen) return;
    const isCurrent = ownClear('preview');
    setClearPreviewCount(null);
    setClearPreviewFailed(false);
    try {
      const preview = await memoryApi.previewForgetSource(sourceName, clearConnectionId);
      if (isCurrent()) setClearPreviewCount(preview.record_count);
    } catch {
      if (isCurrent()) setClearPreviewFailed(true);
    }
  }, [clearRecordsDialogOpen, clearConnectionId, sourceName, ownClear]);
  useEffect(() => {
    if (clearRecordsDialogOpen) void loadClearPreview();
    else {
      setClearDialogScope(null);
      setClearPreviewCount(null);
      setClearPreviewFailed(false);
      setClearingRecords(false);
    }
  }, [clearRecordsDialogOpen, loadClearPreview]);

  const runtimeRow = selectedSource ? { ...row, ...rowFromSource(row.key, null, selectedSource, t), eventCount: row.eventCount, lastEventAt: row.lastEventAt } : row;
  const sync = useSourceSync(selectedSource, {
    onStatus: setSourceStatus,
    onComplete: async (source) => {
      if (source.sync_activity?.mode === 'backfill') notifyBackfillResult(source, row.label, t);
      const generation = actionGenerationRef.current;
      const isCurrent = () => actionGenerationRef.current === generation;
      await Promise.all([loadMetadata(undefined, true, isCurrent), loadEvents({ isCurrent })]);
    },
  });
  const sourceSyncActivity = sync.source?.sync_activity;
  const syncing = sync.busy === 'latest';
  const backfilling = sync.submitting === 'backfill';
  const activeBackfill = sync.busy === 'backfill';
  const todayCount = getTodayCountMap(todaySummary).get(normalizeSourceKey(row.key)) || 0;
  const hasMore = events.length < eventsTotal;

  const handleSync = async () => {
    if (!selectedSource) return;
    const generation = actionGenerationRef.current;
    const isCurrent = () => actionGenerationRef.current === generation;
    try {
      if (!await sync.request()) return;
      if (!isCurrent()) return;
      await loadMetadata(undefined, true, isCurrent);
    } catch (err) {
      if (!isCurrent()) return;
      toast.error(t('memory.sourcesPage.feedback.syncFailed', {
        message: err instanceof Error ? err.message : String(err),
      }));
    }
  };

  const handleBackfill = async (selection: SourceBackfillSelection) => {
    if (!selectedSource) return;
    const generation = actionGenerationRef.current;
    const isCurrent = () => actionGenerationRef.current === generation;
    try {
      if (!await sync.request({
        mode: 'backfill',
        backfillScope: selection.scope,
        backfillStartDate: selection.startDate,
        backfillEndDate: selection.endDate,
      })) return;
      if (!isCurrent()) return;
      toast.success(t('memory.sourcesPage.feedback.backfillQueued', { source: row.label }));
      setBackfillDialogOpen(false);
      if (!isCurrent()) return;
      await loadMetadata(undefined, true, isCurrent);
    } catch (err) {
      if (!isCurrent()) return;
      toast.error(t('memory.sourcesPage.feedback.syncFailed', {
        message: err instanceof Error ? err.message : String(err),
      }));
    }
  };

  const handleOpenSettings = () => {
    setConfigSheetOpen(true);
  };

  const handleConfigSheetOpenChange = (open: boolean) => {
    setConfigSheetOpen(open);
    if (!open && searchParams.get('configure') === '1') {
      const next = new URLSearchParams(searchParams);
      next.delete('configure');
      setSearchParams(next, { replace: true });
    }
  };

  const handleToggleEnabled = async () => {
    if (!selectedSource) return;
    const generation = actionGenerationRef.current;
    const isCurrent = () => actionGenerationRef.current === generation;
    if (runtimeRow.activationRequired || runtimeRow.status === 'setup_required') {
      handleOpenSettings();
      return;
    }
    const pluginId = selectedSource?.plugin_id || row.pluginId;
    if (!pluginId) {
      toast.error(t('memory.sourcesPage.feedback.toggleFailed', { message: 'missing_plugin' }));
      return;
    }
    const nextEnabled = selectedSource.enabled === false;
    setTogglingEnabled(true);
    try {
      const connection = await pluginsApi.getConnection(pluginId, selectedSource.connection_id);
      if (!isCurrent()) return;
      if (connection.connection_id !== selectedSource.connection_id || connection.plugin_id !== pluginId) throw new Error('Connection response identity mismatch');
      await pluginsApi.updateConnection(pluginId, selectedSource.connection_id, {
        expected_revision: selectedSource.connection_revision,
        settings: mergeConnectionSettings(connection.settings, {
          [sourceEnabledSettingKey(selectedSource, sourceName)]: nextEnabled,
        }),
      });
      if (!isCurrent()) return;
      toast.success(t(
        nextEnabled
          ? 'memory.sourcesPage.feedback.resumeSuccess'
          : 'memory.sourcesPage.feedback.pauseSuccess',
        { source: row.label },
      ));
      if (!isCurrent()) return;
      await loadMetadata(undefined, true, isCurrent);
    } catch (err) {
      if (!isCurrent()) return;
      toast.error(t('memory.sourcesPage.feedback.toggleFailed', {
        message: err instanceof Error ? err.message : String(err),
      }));
    } finally {
      if (isCurrent()) setTogglingEnabled(false);
    }
  };

  const handleSearch = () => {
    setQuery(queryDraft.trim());
  };

  const handleApplyCustomRange = (startDate: string, endDate: string) => {
    setCustomDateRange({ start: startDate, end: endDate });
    setTimeRange('custom');
  };

  const handleLoadMore = () => {
    void loadEvents({ offset: events.length, append: true });
  };

  const handleConfirmForgetEvent = async () => {
    if (!eventToForget) return;
    const targetId = eventToForget.event_id;
    const generation = actionGenerationRef.current;
    const isCurrent = () => actionGenerationRef.current === generation;
    setForgettingEvent(true);
    try {
      await memoryApi.deleteL1Event(targetId);
      if (!isCurrent()) return;
      setEvents((current) => current.filter((item) => item.event_id !== targetId));
      setEventsTotal((current) => Math.max(0, current - 1));
      loadedEventCount.current = Math.max(0, loadedEventCount.current - 1);
      setEventToForget(null);
      toast.success(t('memory.sourcesPage.feedback.forgetEventSuccess'));
      await loadMetadata(undefined, true, isCurrent);
    } catch (err) {
      if (!isCurrent()) return;
      toast.error(t('memory.sourcesPage.feedback.forgetEventFailed', {
        message: err instanceof Error ? err.message : String(err),
      }));
    } finally {
      if (isCurrent()) setForgettingEvent(false);
    }
  };

  const handleConfirmClearRecords = async () => {
    if (!clearRecordsDialogOpen || !clearPreviewCount || clearingRecords) return;
    const isCurrent = ownClear('confirm');
    setClearingRecords(true);
    try {
      const result = await memoryApi.forgetSource(sourceName, clearConnectionId);
      if (!isCurrent()) return;
      const totalDeleted = result.l1_events_deleted + result.archived_events_deleted;
      setClearDialogScope(null);
      toast.success(t('memory.sourcesPage.feedback.clearRecordsSuccess', {
        source: clearSourceLabel,
        count: totalDeleted,
      }));
      const generation = actionGenerationRef.current;
      const samePage = () => generation === actionGenerationRef.current;
      await Promise.all([loadMetadata(undefined, true, samePage), loadEvents({ silent: true, isCurrent: samePage })]);
    } catch (err) {
      if (!isCurrent()) return;
      toast.error(t('memory.sourcesPage.feedback.clearRecordsFailed', {
        message: err instanceof Error ? err.message : String(err),
      }));
    } finally {
      if (isCurrent()) setClearingRecords(false);
    }
  };


  return (
    <MemoryPageFrame title={row.label} description={t('memory.sourcesPage.subtitle')} hideHeader>
      {loading && !dashboard ? (
        <MemorySourcesLoading />
      ) : error ? (
        <MemorySourcesError />
      ) : (
        <div className="space-y-4">
          {sourceConnections.length > 1 || selectedConnectionId ? (
            <div className="space-y-2 rounded-xl bg-[hsl(var(--memory-panel-subtle)/0.42)] px-5 py-4">
              <label className="flex flex-col gap-2 text-sm sm:flex-row sm:items-center sm:gap-3">
                <span className="shrink-0">{t('plugins.connections.title')}</span>
                <select value={selectedSource?.connection_id ?? ''} onChange={(event) => {
                  const next = new URLSearchParams(searchParams);
                  if (event.target.value) next.set('connection', event.target.value);
                  else next.delete('connection');
                  setSearchParams(next);
                }} className={cn(MEMORY_FILTER_INPUT_CLASS, 'min-w-0 w-full sm:max-w-sm')}>
                  <option value="">{t('plugins.connections.choose')}</option>
                  {sourceConnections.map((source) => <option key={source.connection_id} value={source.connection_id}>{source.connection_display_name}</option>)}
                </select>
              </label>
              {!selectedSource ? <p className="text-sm text-[hsl(var(--memory-muted))]">{t('memory.sourcesPage.chooseConnection')}</p> : null}
              <p className="text-xs leading-5 text-[hsl(var(--memory-muted))]">{t('memory.sourcesPage.connectionScope')}</p>
            </div>
          ) : null}
          <SourceDetailHeader
            row={runtimeRow}
            actionsAvailable={Boolean(selectedSource)}
            syncing={syncing}
            backfilling={backfilling || activeBackfill}
            togglingEnabled={togglingEnabled}
            clearingRecords={clearingRecords}
            canClearRecords={clearScope !== null}
            onSync={asEventHandler(handleSync)}
            onBackfill={() => setBackfillDialogOpen(true)}
            onOpenSettings={handleOpenSettings}
            onToggleEnabled={asEventHandler(handleToggleEnabled)}
            onRequestClearRecords={() => setClearDialogScope(clearScope)}
          />
          <SourceDetailStats row={runtimeRow} todayCount={todayCount} includeRuntime={Boolean(selectedSource)} />
          {selectedSource?.last_error ? <SourceSyncIssue
            key={`${selectedSource.connection_id}:${selectedSource.last_error}`}
            message={selectedSource.sync_activity?.error || selectedSource.last_error}
            failure={selectedSource.sync_activity?.failure}
            sourceName={selectedSource.source_name}
            onAuthorize={selectedSource.activation_flow?.authorize_on_confirm ? async () => {
              const generation = actionGenerationRef.current;
              const result = await sourcesApi.requestAuthorization(selectedSource.source_name, selectedSource.connection_id, selectedSource.current_settings);
              if (actionGenerationRef.current !== generation) return;
              if (!result.authorized) throw new Error(result.message || t('sourceRecovery.permissionTitle'));
              await handleSync();
            } : undefined}
          /> : null}
          <SourceRecentEvents
            events={events}
            total={eventsTotal}
            loading={eventsLoading}
            loadingMore={loadingMore}
            hasMore={hasMore}
            timeRange={timeRange}
            customStartDate={customDateRange.start}
            customEndDate={customDateRange.end}
            queryDraft={queryDraft}
            onTimeRangeChange={setTimeRange}
            onApplyCustomRange={handleApplyCustomRange}
            onQueryDraftChange={setQueryDraft}
            onSearch={handleSearch}
            onLoadMore={handleLoadMore}
            onRequestForgetEvent={setEventToForget}
          />
          {selectedSource ? <SourceSyncHistory
            key={`${selectedSource.connection_id}:${selectedSource.source_name}`}
            sourceName={selectedSource.source_name}
            connectionId={selectedSource.connection_id}
            refreshKey={`${sourceSyncActivity?.job_id ?? ''}:${sourceSyncActivity?.status ?? ''}:${sourceSyncActivity?.attempt_count ?? 0}`}
          /> : null}
          <SourceBackfillDialog
            open={backfillDialogOpen}
            sourceLabel={selectedSource ? `${row.label} · ${selectedSource.connection_display_name}` : row.label}
            isSubmitting={backfilling}
            onOpenChange={setBackfillDialogOpen}
            onConfirm={handleBackfill}
          />
          <SourceConfigSheet
            open={configSheetOpen}
            onOpenChange={handleConfigSheetOpenChange}
            sourceLabel={selectedSource ? `${row.label} · ${selectedSource.connection_display_name}` : row.label}
            selectedSourceName={selectedSource?.source_name ?? sourceName}
            selectedConnectionId={selectedSource?.connection_id ?? selectedConnectionId}
            statuses={sourceStatus?.sources ?? []}
            onRefreshSources={async () => {
              await loadMetadata(undefined, true);
            }}
            onBrowseMarketplace={() => {
              setConfigSheetOpen(false);
              setSettingsNavigationIntent({ section: 'pluginsMarketplace' });
              setActivePanel('settings');
            }}
          />
          <Dialog
            open={eventToForget !== null}
            onOpenChange={(open) => {
              if (!open && !forgettingEvent) setEventToForget(null);
            }}
          >
            <DialogContent>
              <DialogHeader>
                <DialogTitle>{t('memory.sourcesPage.detail.forgetEventConfirmTitle')}</DialogTitle>
                <DialogDescription>
                  {t('memory.sourcesPage.detail.forgetEventConfirmDescription')}
                </DialogDescription>
              </DialogHeader>
              {eventToForget ? (
                <p className="rounded-md bg-muted/40 px-3 py-2 text-sm text-foreground">
                  {sourceEventPresentation(eventToForget).title}
                </p>
              ) : null}
              <DialogFooter>
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setEventToForget(null)}
                  disabled={forgettingEvent}
                >
                  {t('memory.sourcesPage.detail.forgetCancel')}
                </Button>
                <Button
                  type="button"
                  variant="destructive"
                  onClick={asEventHandler(handleConfirmForgetEvent)}
                  disabled={forgettingEvent}
                >
                  {t('memory.sourcesPage.detail.forgetEventConfirmAction')}
                </Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>
          <Dialog
            open={clearRecordsDialogOpen}
            onOpenChange={(open) => {
              if (!open && !clearingRecords) setClearDialogScope(null);
            }}
          >
            <DialogContent>
              <DialogHeader>
                <DialogTitle>
                  {t(clearConnectionId === null ? 'memory.sourcesPage.detail.clearAllAccountsTitle' : 'memory.sourcesPage.detail.clearRecordsConfirmTitle', { source: clearSourceLabel })}
                </DialogTitle>
                <DialogDescription>
                  {clearPreviewFailed ? t('memory.sourcesPage.detail.clearPreviewFailed')
                    : clearPreviewCount === null ? t('memory.sourcesPage.detail.clearPreviewLoading')
                    : t('memory.sourcesPage.detail.clearRecordsConfirmDescription', { source: clearSourceLabel, count: clearPreviewCount })}
                </DialogDescription>
              </DialogHeader>
              <DialogFooter>
                {clearPreviewFailed ? (
                  <Button variant="outline" onClick={asEventHandler(loadClearPreview)}>{t('common.retry')}</Button>
                ) : null}
                <Button
                  type="button"
                  variant="outline"
                  onClick={() => setClearDialogScope(null)}
                  disabled={clearingRecords}
                >
                  {t('memory.sourcesPage.detail.forgetCancel')}
                </Button>
                <Button
                  type="button"
                  variant="destructive"
                  onClick={asEventHandler(handleConfirmClearRecords)}
                  disabled={!clearPreviewCount || clearingRecords}
                >
                  {t('memory.sourcesPage.detail.clearRecordsConfirmAction')}
                </Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>
        </div>
      )}
    </MemoryPageFrame>
  );
};

export default MemorySourceDetailPage;
