import { useSourceSync, isSourceSyncActive as isActiveSyncActivity } from '@/hooks/useSourceSync';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { SourceSyncIssue } from '@/components/sources/SourceSyncIssue';
import { SourceSyncHistory } from '@/components/sources/SourceSyncHistory';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { asEventHandler } from '@/utils/as-event-handler';
import { sourceBindingKey } from '@/lib/sourceIdentity';
import { InlineLoadError } from '@/components/ui/inline-load-error';
import { useSourcePreviews } from './sources/useSourcePreviews';
import { useSourceDetailMetadata } from './sources/useSourceDetailMetadata';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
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
import { ChoiceField } from '@/components/ui/select';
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
  type ForgetSourcePreview,
  type L1Event,
} from '@/api/modules/memory';
import { sourceRecordAccounts } from './sources/sourceRecordAccounts';
import { SourceForgetDialog } from './sources/SourceForgetDialog';
import { useSourceHistory } from './sources/useSourceHistory';
import { pluginsApi } from '@/api/modules/plugins';
import { mergeConnectionSettings } from '@/utils/plugin-connection-settings';
import {
  sourcesApi,
  type SourceStatusItem,
} from '@/api/modules/sources';
import { cn } from '@/lib/utils';
import MemoryPageFrame from './MemoryPageFrame';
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
  SourceRecentEvents,
  SourcePreviewControls,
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
  const showBackfill = operational && row.supportsPullSync && row.supportsBackfill && row.status !== 'error';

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

function MemorySourcesError({ source, connection, retry }: {
  source: string;
  connection: string | null;
  retry: () => void;
}) {
  const { t } = useTranslation('app');
  const { controls } = useSourcePreviews(source, connection, [], []);
  return <section>
    <InlineLoadError message={t('memory.sourcesPage.error')} onRetry={retry} />
    <SourcePreviewControls controls={controls} name={id => id} verified={false} checking={false} />
  </section>;
}

function SourceDetailHeader({
  row,
  todayCount,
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
  todayCount: number;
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
    <section className="rounded-2xl bg-[hsl(var(--memory-panel-elevated)/0.64)] px-4 py-3 shadow-[0_16px_42px_hsl(var(--memory-shadow)/0.035)] sm:px-6">
      <Link
        to="/memory/sources"
        className="mb-2 inline-flex items-center gap-1.5 text-xs font-medium text-[hsl(var(--memory-muted))] transition-colors duration-200 hover:text-[hsl(var(--memory-title))]"
      >
        <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
        {t('memory.sourcesPage.actions.back')}
      </Link>
      <div className="flex flex-col gap-2 md:flex-row md:items-center md:justify-between">
        <div className="flex min-w-0 items-start gap-3">
          <SourceIcon row={row} className="size-10 shrink-0 rounded-lg" iconClassName="size-5" />
          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="wrap-anywhere text-xl font-semibold tracking-tight text-[hsl(var(--memory-title))]">{row.label}</h1>
              <span className="inline-flex items-center gap-1.5 rounded-full bg-[hsl(var(--memory-panel-subtle)/0.68)] px-2.5 py-1 text-xs text-[hsl(var(--memory-body))]">
                <span className={`h-1.5 w-1.5 rounded-full ${sourceStatusDotClassName(status.dotStatus)}`} aria-hidden="true" />
                {status.label}
              </span>
            </div>
            <p className="max-w-3xl wrap-anywhere text-sm leading-5 text-[hsl(var(--memory-body))]">
              {row.description || t('memory.sourcesPage.descriptionFallback')}
            </p>
            <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-[hsl(var(--memory-muted))]">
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
                'inline-flex h-10 items-center gap-2 rounded-md bg-[hsl(var(--memory-accent))] px-4 text-sm font-medium text-[hsl(var(--memory-accent-foreground))] shadow-[0_10px_24px_-18px_hsl(var(--memory-shadow)/0.7)] transition-[background-color,transform,box-shadow] duration-200 hover:-translate-y-px hover:bg-[hsl(var(--memory-accent)/0.92)] hover:shadow-[0_14px_28px_-18px_hsl(var(--memory-shadow)/0.8)] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50',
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
                'inline-flex h-10 items-center gap-2 rounded-md bg-[hsl(var(--memory-panel-subtle)/0.62)] px-4 text-sm font-medium text-[hsl(var(--memory-title))] transition-colors duration-200 hover:bg-[hsl(var(--memory-panel-subtle)/0.9)] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring disabled:pointer-events-none disabled:opacity-50',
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
                className="inline-flex h-10 w-10 items-center justify-center rounded-md text-[hsl(var(--memory-body))] transition-colors duration-200 hover:bg-[hsl(var(--memory-panel-subtle)/0.82)] hover:text-[hsl(var(--memory-title))] focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-ring"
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
                    {t(actionsAvailable ? 'memory.sourcesPage.actions.clearRecords' : 'memory.sourcesPage.actions.clearAllAccounts')}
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
      <SourceDetailStats row={row} todayCount={todayCount} includeRuntime={actionsAvailable} />
    </section>
  );
}

function SourceDetailStats({ row, todayCount, includeRuntime = true }: { row: SourceLedgerRow; todayCount: number; includeRuntime?: boolean }) {
  const { t, i18n } = useTranslation('app');
  const stats = [
    { label: t('memory.sourcesPage.columns.stored'), value: row.eventCount === null ? t('memory.sourcesPage.unknown') : formatInteger(row.eventCount) },
    { label: t('memory.sourcesPage.columns.today'), value: formatInteger(todayCount) },
    ...(row.coverage ? [{ label: t('memory.sourcesPage.coverageTitle'), value: coverageLabel(row, t, i18n.language) }] : []),
    ...(includeRuntime ? [
      { label: t('memory.sourcesPage.detail.nextRun'), value: formatOverviewTimestamp(row.nextRunAt, i18n.language) || t('memory.sourcesPage.notScheduled') },
      { label: t('memory.sourcesPage.detail.syncMode'), value: sourceSyncModeLabel(row.syncMode, t) },
    ] : []),
  ];
  return (
    <dl
      data-testid="source-detail-facts"
      className="mt-2 flex flex-wrap items-center gap-x-5 gap-y-1 border-t border-[hsl(var(--memory-divider)/0.6)] pt-2"
    >
      {stats.map((stat) => (
        <div
          key={stat.label}
          className="flex min-w-0 items-baseline gap-2"
        >
          <dt className="shrink-0 text-xs text-[hsl(var(--memory-muted))]">{stat.label}</dt>
          <dd className="break-words text-sm font-semibold text-[hsl(var(--memory-title))]">{stat.value}</dd>
        </div>
      ))}
    </dl>
  );
}

export const MemorySourceDetailPage = () => {
  const params = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedConnectionId = searchParams.get('connection') || null;
  const { t } = useTranslation('app');
  const sourceName = decodeURIComponent(params.sourceName || '');
  const metadata = useSourceDetailMetadata(sourceName);
  const { dashboard, sourceStatus, todaySummary, refresh: loadMetadata } = metadata;
  const [backfillDialogOpen, setBackfillDialogOpen] = useState(false);
  const [configSheetOpen, setConfigSheetOpen] = useState(() => searchParams.get('configure') === '1');
  const [togglingEnabled, setTogglingEnabled] = useState(false);
  const [eventToForget, setEventToForget] = useState<L1Event | null>(null);
  const [clearDialogScope, setClearDialogScope] = useState<string | null>(null);
  const [clearPreview, setClearPreview] = useState<ForgetSourcePreview | null>(null);
  const [clearPreviewFailed, setClearPreviewFailed] = useState(false);
  const [clearingRecords, setClearingRecords] = useState(false);
  const [timeRange, setTimeRange] = useState<SourceDetailTimeRange>('all');
  const [customDateRange, setCustomDateRange] = useState({ start: '', end: '' });
  const [queryDraft, setQueryDraft] = useState('');
  const [query, setQuery] = useState('');
  const actionGenerationRef = useRef(0);
  useEffect(() => {
    actionGenerationRef.current += 1;
    setTogglingEnabled(false);
    setBackfillDialogOpen(false);
    setEventToForget(null);
    setClearDialogScope(null);
    setClearingRecords(false);
    return () => { actionGenerationRef.current += 1; };
  }, [sourceName, selectedConnectionId]);

  const history = useSourceHistory({
    sourceName, connection: selectedConnectionId, timeRange, query,
    customStartDate: customDateRange.start, customEndDate: customDateRange.end, enabled: metadata.ready,
  });

  const refresh = async () => {
    const status = loadMetadata();
    await Promise.all([status, history.refresh(status)]);
  };
  const resources = ['memory', 'sources', 'plugins'];
  if (sourceName === 'chat') resources.push('chat');
  useCenterRefresh(refresh, resources);

  const rows = useMemo(
    () => buildSourceLedgerRows(dashboard?.source_counts ?? null, sourceStatus, t),
    [dashboard?.source_counts, sourceStatus, t],
  );
  const row = rows.find((item) => normalizeSourceKey(item.key) === normalizeSourceKey(sourceName))
    || rowFromSource(sourceName, null, undefined, t, false);
  const sourceConnections = (sourceStatus?.sources ?? []).filter((source) => matchesSourceType(source, sourceName));
  const accounts = sourceRecordAccounts(sourceConnections, history.records, selectedConnectionId, t);
  const selectedSource = !selectedConnectionId && accounts.options.length > 1
    ? undefined : findSourceConnection(sourceName, sourceConnections, selectedConnectionId);
  const clearConnectionId = selectedSource?.connection_id ?? null;
  const clearScope = metadata.verified && (selectedSource || (!selectedConnectionId && sourceConnections.length === 0))
    ? JSON.stringify([sourceName, selectedSource && sourceBindingKey(selectedSource)])
    : null;
  const accountLabel = selectedSource ? `${row.label} · ${accounts.name(selectedSource.connection_id)}` : row.label;
  useEffect(() => {
    if (!metadata.verified) setEventToForget(null);
  }, [metadata.verified]);
  const clearRecordsDialogOpen = clearScope !== null && clearDialogScope === clearScope;
  const ownClear = useRequestOwner(JSON.stringify([clearScope, clearDialogScope]));
  const loadClearPreview = useCallback(async () => {
    if (!clearRecordsDialogOpen) return;
    const isCurrent = ownClear('preview');
    setClearPreview(null);
    setClearPreviewFailed(false);
    try {
      const preview = await memoryApi.previewForgetSource(sourceName, clearConnectionId);
      if (isCurrent()) setClearPreview(preview);
    } catch {
      if (isCurrent()) setClearPreviewFailed(true);
    }
  }, [clearRecordsDialogOpen, clearConnectionId, sourceName, ownClear]);
  useEffect(() => {
    if (clearRecordsDialogOpen) void loadClearPreview();
    else {
      setClearDialogScope(null);
      setClearPreview(null);
      setClearPreviewFailed(false);
      setClearingRecords(false);
    }
  }, [clearRecordsDialogOpen, loadClearPreview]);

  const runtimeRow = selectedSource ? { ...row, ...rowFromSource(row.key, null, selectedSource, t), eventCount: row.eventCount, lastEventAt: row.lastEventAt } : row;
  const sync = useSourceSync(selectedSource, {
    onComplete: async (source) => {
      if (source.sync_activity?.mode === 'backfill') notifyBackfillResult(source, row.label, t);
      await refresh();
    },
  });
  const sourceSyncActivity = sync.source?.sync_activity;
  const syncing = sync.busy === 'latest';
  const backfilling = sync.submitting === 'backfill';
  const activeBackfill = sync.busy === 'backfill';
  const todayCount = getTodayCountMap(todaySummary).get(normalizeSourceKey(row.key)) || 0;

  const handleSync = async () => {
    if (!selectedSource) return;
    const generation = actionGenerationRef.current;
    const isCurrent = () => actionGenerationRef.current === generation;
    try {
      if (!await sync.request()) return;
      if (!isCurrent()) return;
      await loadMetadata();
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
      await loadMetadata();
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
      await loadMetadata();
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

  const handleConfirmClearRecords = async () => {
    if (!clearRecordsDialogOpen || !clearPreview?.record_count || clearingRecords) return;
    const isCurrent = ownClear('confirm');
    setClearingRecords(true);
    try {
      const result = await memoryApi.forgetSource(sourceName, clearConnectionId, clearPreview.preview_token);
      if (!isCurrent()) return;
      history.remove();
      const totalDeleted = result.l1_events_deleted + result.archived_events_deleted;
      setClearDialogScope(null);
      toast.success(t('memory.sourcesPage.feedback.clearRecordsSuccess', {
        source: accountLabel,
        count: totalDeleted,
      }));
      await refresh();
    } catch (err) {
      if (!isCurrent()) return;
      setClearPreview(null);
      setClearPreviewFailed(true);
      if (err && typeof err === 'object' && 'status' in err && err.status === 409) return;
      toast.error(t('memory.sourcesPage.feedback.clearRecordsFailed', {
        message: err instanceof Error ? err.message : String(err),
      }));
    } finally {
      if (isCurrent()) setClearingRecords(false);
    }
  };


  return (
    <MemoryPageFrame title={row.label} description={t('memory.sourcesPage.subtitle')} hideHeader>
      {!metadata.ready ? (
        metadata.failed
          ? <MemorySourcesError source={sourceName} connection={selectedConnectionId} retry={() => { void loadMetadata(); }} />
          : <MemorySourcesLoading />
      ) : (
        <div className="space-y-3">
          {metadata.failed && <InlineLoadError message={t('memory.overview.partialError')} onRetry={() => { void refresh(); }} />}
          <SourceDetailHeader
            row={runtimeRow}
            todayCount={todayCount}
            actionsAvailable={metadata.verified && Boolean(selectedSource)}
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
          {accounts.options.length > 1 || selectedConnectionId ? (
            <div className="flex flex-col gap-2 px-4 text-sm sm:flex-row sm:items-center sm:gap-3 sm:px-6">
              <span className="shrink-0">{t('plugins.connections.title')}</span>
              <ChoiceField
                ariaLabel={t('plugins.connections.title')}
                className="sm:max-w-64"
                value={selectedConnectionId ?? ''}
                options={[
                  { value: '', label: t('plugins.connections.choose') },
                  ...accounts.options,
                ]}
                onChange={id => {
                  const next = new URLSearchParams(searchParams);
                  if (id) next.set('connection', id);
                  else next.delete('connection');
                  setSearchParams(next);
                }}
              />
              <p className="text-xs leading-5 text-[hsl(var(--memory-muted))]">
                {t(!selectedSource && !selectedConnectionId ? 'memory.sourcesPage.chooseConnection' : 'memory.sourcesPage.connectionScope')}
              </p>
            </div>
          ) : null}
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
            key={JSON.stringify([sourceName, selectedConnectionId])}
            events={history.records}
            source={sourceName}
            connection={selectedConnectionId}
            connections={sourceConnections}
            accounts={accounts}
            verified={metadata.verified && history.verified}
            checking={!metadata.failed && (history.checking || (history.verified && !metadata.verified))}
            loading={history.loading}
            loadingMore={history.loadingMore}
            hasMore={history.hasMore}
            partial={history.partial}
            failed={history.failed}
            retry={refresh}
            timeRange={timeRange}
            customStartDate={customDateRange.start}
            customEndDate={customDateRange.end}
            queryDraft={queryDraft}
            onTimeRangeChange={setTimeRange}
            onApplyCustomRange={handleApplyCustomRange}
            onQueryDraftChange={setQueryDraft}
            onSearch={handleSearch}
            onLoadMore={history.loadMore}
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
            timeZone={selectedSource?.backfill_timezone}
            scopes={selectedSource?.backfill_scopes ?? []}
            sourceLabel={accountLabel}
            isSubmitting={backfilling}
            onOpenChange={setBackfillDialogOpen}
            onConfirm={handleBackfill}
          />
          <SourceConfigSheet
            open={configSheetOpen}
            onOpenChange={handleConfigSheetOpenChange}
            sourceLabel={accountLabel}
            selectedSourceName={selectedSource?.source_name ?? sourceName}
            selectedConnectionId={selectedSource?.connection_id ?? selectedConnectionId}
            statuses={sourceStatus?.sources ?? []}
            onRefreshSources={refresh}
          />
          {eventToForget && metadata.verified && <SourceForgetDialog
            key={eventToForget.event_id}
            record={eventToForget}
            account={accounts.recordName(eventToForget)}
            onClose={() => setEventToForget(null)}
            onRemoved={id => {
              history.remove(id);
              setEventToForget(null);
              void loadMetadata();
            }}
          />}
          <Dialog
            open={clearRecordsDialogOpen}
            onOpenChange={(open) => {
              if (!open && !clearingRecords) setClearDialogScope(null);
            }}
          >
            <DialogContent>
              <DialogHeader>
                <DialogTitle>
                  {t(clearConnectionId === null ? 'memory.sourcesPage.detail.clearAllAccountsTitle' : 'memory.sourcesPage.detail.clearRecordsConfirmTitle', { source: accountLabel })}
                </DialogTitle>
                <DialogDescription>
                  {clearPreviewFailed ? t('memory.sourcesPage.detail.clearPreviewFailed')
                    : clearPreview === null ? t('memory.sourcesPage.detail.clearPreviewLoading')
                    : t('memory.sourcesPage.detail.clearRecordsConfirmDescription', { source: accountLabel, count: clearPreview.record_count })}
                </DialogDescription>
              </DialogHeader>
              <DialogFooter>
                {clearPreviewFailed ? (
                  <Button variant="outline" onClick={asEventHandler(loadClearPreview)}>{t('common.retry')}</Button>
                ) : null}
                <Button type="button" variant="outline" onClick={() => setClearDialogScope(null)} disabled={clearingRecords}>
                  {t('memory.sourcesPage.detail.forgetCancel')}
                </Button>
                <Button
                  type="button"
                  variant="destructive"
                  onClick={asEventHandler(handleConfirmClearRecords)}
                  disabled={!clearPreview?.record_count || clearingRecords}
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
