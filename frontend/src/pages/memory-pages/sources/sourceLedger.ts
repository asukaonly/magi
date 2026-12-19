import { isSourceSyncActive as isActiveSyncActivity } from '@/hooks/useSourceSync';
import { toast } from 'sonner';
import { type MemorySourceCount } from '@/api/modules/memory';
import {
  type SourceStatusItem,
  type SourceStatusResponse,
  type SourceSyncActivity,
  type SourceTodaySummaryResponse,
} from '@/api/modules/sources';
import { getMemorySourceLabel } from '@/utils/memory-source-copy';
import { sourceSyncRecovery } from '@/utils/source-sync-recovery';
import {
  BUILTIN_EVENT_SOURCE_KEYS,
  sourceStatusLabel,
  combinedSourceStatus,
  type OverviewTranslateFn,
  type SourceCoverageRow,
} from '../overview/overviewModel';

export interface SourceLedgerRow extends SourceCoverageRow {
  description: string | null;
  available: boolean | null;
  coverage?: SourceStatusItem['coverage'];
  excludedCount?: number;
  activationRequired: boolean;
  supportsPullSync: boolean;
  supportsBackfill: boolean;
  syncMode: string | null;
  storageMode: string | null;
  nextRunAt: number | string | null;
  syncActivity: SourceSyncActivity | null;
}

export const normalizeSourceKey = (value: string | null | undefined): string => (
  String(value || '').trim().toLowerCase()
);

export const sourceLabel = (source?: SourceStatusItem | null): string | null => {
  if (!source) {
    return null;
  }
  return (
    String(source.display_name_translated || '').trim()
    || String(source.display_name || '').trim()
    || String(source.source_name || '').trim()
    || null
  );
};

const sourceDescription = (source?: SourceStatusItem | null): string | null => {
  if (!source) {
    return null;
  }
  return (
    String(source.description_translated || '').trim()
    || String(source.description || '').trim()
    || null
  );
};

export const matchesSourceType = (
  source: SourceStatusItem,
  sourceName: string,
): boolean => {
  return normalizeSourceKey(source.source_name) === normalizeSourceKey(sourceName);
};

export const findSourceConnection = (
  sourceName: string,
  sources: SourceStatusItem[],
  connectionId?: string | null,
): SourceStatusItem | undefined => {
  const matches = sources.filter((source) => matchesSourceType(source, sourceName)
    && (!connectionId || source.connection_id === connectionId));
  return matches.length === 1 ? matches[0] : undefined;
};

export const rowFromSource = (
  key: string,
  count: MemorySourceCount | null,
  source: SourceStatusItem | undefined,
  t: OverviewTranslateFn,
  countsKnown = true,
  builtinRealtime = false,
): SourceLedgerRow => {
  const status = builtinRealtime ? 'live' : combinedSourceStatus(source ? [source] : []);
  return {
    key,
    label: sourceLabel(source) || getMemorySourceLabel(t, key),
    pluginId: source?.plugin_id ?? null,
    icon: source?.icon ?? null,
    status,
    eventCount: countsKnown ? count?.event_count ?? 0 : null,
    runtimeKnown: Boolean(source),
    builtinRealtime,
    coverage: source?.coverage,
    excludedCount: source?.last_excluded_count,
    lastResultCount: source?.last_result_count ?? source?.last_raw_result_count ?? null,
    enabled: source ? Boolean(source.enabled) : null,
    running: source?.running == null ? null : Boolean(source.running),
    lastSyncAt: source?.last_sync_at ?? null,
    lastEventAt: count?.last_event_at ?? null,
    description: sourceDescription(source),
    available: source?.available == null ? null : Boolean(source.available),
    activationRequired: Boolean(source?.activation_required),
    supportsPullSync: Boolean(source?.supports_pull_sync),
    supportsBackfill: Boolean(source?.backfill_scopes?.length),
    syncMode: source?.sync_mode ?? null,
    storageMode: source?.storage_mode ?? null,
    nextRunAt: source?.next_run_at ?? null,
    syncActivity: source?.sync_activity ?? null,
  };
};

export const buildSourceLedgerRows = (
  counts: MemorySourceCount[] | null,
  status: SourceStatusResponse | null,
  t: OverviewTranslateFn,
): SourceLedgerRow[] => {
  const sources = status?.sources || [];
  const statusLoaded = status != null;
  const rows = new Map<string, SourceLedgerRow>();

  const sourceKeys = new Set([
    ...(counts ?? []).map((source) => normalizeSourceKey(source.source)),
    ...sources.map((source) => normalizeSourceKey(source.source_name)),
  ]);
  sourceKeys.forEach((key) => {
    if (!key) return;
    const count = counts?.find((item) => normalizeSourceKey(item.source) === key) ?? null;
    const matches = sources.filter((source) => matchesSourceType(source, key));
    const sourceName = count?.source || matches[0]?.source_name || key;
    const builtinRealtime = statusLoaded && matches.length === 0 && BUILTIN_EVENT_SOURCE_KEYS.has(key);
    const row = rowFromSource(
      sourceName,
      count,
      matches.length === 1 ? matches[0] : undefined,
      t,
      counts !== null,
      builtinRealtime,
    );
    if (matches.length > 1) {
      // Event totals belong to the semantic source. Runtime facts from one
      // account must not stand in for the whole source.
      row.status = combinedSourceStatus(matches);
      const commonLabel = sourceLabel(matches[0]);
      row.label = commonLabel && matches.every((source) => sourceLabel(source) === commonLabel)
        ? commonLabel : getMemorySourceLabel(t, key);
      const commonIcon = matches[0]?.icon;
      row.icon = matches.every((source) => source.icon === commonIcon) ? commonIcon ?? null : null;
      row.pluginId = null;
      row.enabled = matches.some((source) => source.enabled);
      row.running = matches.some((source) => source.running);
      const gapCount = matches.reduce((sum, item) => sum + (item.coverage?.gap_count ?? 0), 0);
      if (gapCount) row.coverage = { latest: 'partial', gap_count: gapCount };
      row.lastResultCount = null;
      row.lastSyncAt = null;
      row.syncMode = null;
      row.nextRunAt = null;
      row.syncActivity = null;
      row.supportsPullSync = false;
    }
    rows.set(key, row);
  });

  return Array.from(rows.values()).sort((left, right) => (
    (right.eventCount ?? 0) - (left.eventCount ?? 0)
    || Number(Boolean(right.lastResultCount)) - Number(Boolean(left.lastResultCount))
    || left.label.localeCompare(right.label)
  ));
};

export const isActiveBackfill = (activity: SourceSyncActivity | null | undefined): boolean => (
  activity?.mode === 'backfill'
  && isActiveSyncActivity(activity)
);

const backfillRangeLabel = (
  activity: SourceSyncActivity | null | undefined,
  t: OverviewTranslateFn,
): string | null => {
  if (!isActiveBackfill(activity)) {
    return null;
  }
  if (
    activity?.backfill_scope === 'custom'
    && activity.backfill_start_date
    && activity.backfill_end_date
  ) {
    return `${activity.backfill_start_date} – ${activity.backfill_end_date}`;
  }
  const scope = activity?.backfill_scope;
  if (!scope) {
    return null;
  }
  const key = `sourceBackfill.ranges.${scope === 'last_7_days' ? 'last7Days' : scope === 'last_30_days' ? 'last30Days' : scope}`;
  const translated = t(key);
  return translated === key ? null : translated;
};

export const sourceStatusPresentation = (
  row: SourceLedgerRow,
  t: OverviewTranslateFn,
): { label: string; dotStatus: string; range: string | null } => {
  if (isActiveBackfill(row.syncActivity)) {
    const activityStatus = row.syncActivity?.status;
    const statusKey = activityStatus === 'retrying'
      ? 'memory.sourcesPage.backfillStatus.retrying'
      : activityStatus === 'queued'
        ? 'memory.sourcesPage.backfillStatus.queued'
        : 'memory.sourcesPage.backfillStatus.running';
    return {
      label: t(statusKey, { count: row.syncActivity?.attempt_count || 0 }),
      dotStatus: ['queued', 'retrying'].includes(activityStatus || '') ? 'stale' : 'running',
      range: backfillRangeLabel(row.syncActivity, t),
    };
  }
  return {
    label: sourceStatusLabel(row.status, t),
    dotStatus: row.status,
    range: null,
  };
};

export const notifyBackfillResult = (
  source: SourceStatusItem | undefined,
  displayName: string,
  t: OverviewTranslateFn,
): void => {
  const activity = source?.sync_activity;
  if (activity?.status === 'failed' || source?.status === 'error') {
    toast.error(t('memory.sourcesPage.feedback.backfillFailed', {
      source: displayName,
      message: sourceSyncRecovery(activity?.failure)?.action === 'updatePlugin'
        ? t('sourceRecovery.updatePluginHelp')
        : activity?.error || source?.last_error || t('memory.sourcesPage.unknown'),
    }));
    return;
  }
  toast.success(t('memory.sourcesPage.feedback.backfillCompleted', { source: displayName }));
};

export const getTodayCountMap = (todaySummary: SourceTodaySummaryResponse | null): Map<string, number> => {
  const counts = new Map<string, number>();
  (todaySummary?.sources || []).forEach((source) => {
    const key = normalizeSourceKey(source.source_name);
    counts.set(key, (counts.get(key) ?? 0) + Math.max(0, Number(source.count || 0)));
  });
  return counts;
};

export const coverageLabel = (row: SourceLedgerRow, t: OverviewTranslateFn, locale: string): string => {
  const report = row.coverage;
  if (!report) return '';
  const parts: string[] = [];
  if (row.excludedCount) parts.push(t('memory.sourcesPage.excluded', { count: row.excludedCount }));
  if (report.gap_count) {
    parts.push(t('memory.sourcesPage.gaps', { count: report.gap_count }));
    if (report.first_gap) {
      const format = new Intl.DateTimeFormat(locale, { dateStyle: 'medium', timeStyle: 'short' });
      const { start, end } = report.first_gap;
      if ([start, end].every((value) => Number.isFinite(value) && Math.abs(value) <= 8.64e12)) {
        parts.push(t('memory.sourcesPage.gapRange', { start: format.format(start * 1000), end: format.format(end * 1000) }));
      }
    }
  } else {
    parts.push(t(`memory.sourcesPage.coverageStatus.${report.latest}`));
  }
  return parts.join(' · ');
};
