import { createPageSnapshots, usePageSnapshot } from '@/hooks/usePageSnapshot';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { APP_EVENTS, dispatchCustomAppEvent } from '@/constants/events';
import { toast } from 'sonner';
import { asEventHandler } from '@/utils/as-event-handler';
import { useCallback, useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { OverviewSemanticSearch } from './overview/OverviewSemanticSearch';
import { Button } from '@/components/ui/button';
import type { MemoryFailureFilter } from '@/components/memory/MemoryFailureRecords';
import { MemoryProcessingStatus } from '@/components/memory/MemoryProcessingStatus';
import { LoadingSpinner } from '@/components/ui/loading-spinner';
import MemoryCorrectionDialog from '@/components/memory/correction/MemoryCorrectionDialog';
import type { MemoryCorrectionUiTarget } from '@/components/memory/correction/memoryCorrectionModel';
import {
  memoryApi,
  type EmbeddingVectorStatus,
  type MemoryDashboard,
} from '@/api/modules/memory';
import { sourcesApi, type SourceStatusResponse } from '@/api/modules/sources';
import { memoryStoriesApi, type StoryItem } from '@/api/modules/memoryStories';
import MemoryPageFrame, { MEMORY_EMPTY_PANEL_CLASS } from './MemoryPageFrame';
import { OverviewEmptyState } from './overview/OverviewEmptyState';
import { usePendingMemoryCountStore } from '@/stores/pending-memory-count';
import { OverviewPendingCallout, OverviewPendingSection } from './overview/OverviewPendingSection';
import { OverviewRecentStories } from './overview/OverviewRecentStories';
import { OverviewSourceCoverage } from './overview/OverviewSourceCoverage';
import { OverviewSummary } from './overview/OverviewSummary';
import {
  buildPendingItems,
  buildRecentStories,
  buildSourceRows,
  type PendingOverviewItem,
} from './overview/overviewModel';

const dashboardCache = createPageSnapshots<MemoryDashboard | null>(null);
const storiesCache = createPageSnapshots<StoryItem[]>([]);

export const MemoryOverviewPage = () => {
  const { t, i18n } = useTranslation('app');
  const locale = i18n.language;
  const totalPendingCount = usePendingMemoryCountStore((state) => state.totalCount);
  const [recordsFilter, setRecordsFilter] = useState<MemoryFailureFilter | null>(null);
  const [dashboard, setDashboard] = usePageSnapshot(dashboardCache, locale);
  // Live source availability must be confirmed again when this view opens.
  const [sourceStatus, setSourceStatus] = useState<SourceStatusResponse | null>(null);
  const [stories, setStories] = usePageSnapshot(storiesCache, locale);
  const [loading, setLoading] = useState(!dashboard && !sourceStatus);
  const [error, setError] = useState<string | null>(null);
  const [dismissedIds, setDismissedIds] = useState<Set<string>>(() => new Set());
  const [actionBusyId, setActionBusyId] = useState<string | null>(null);
  const [correctionTarget, setCorrectionTarget] = useState<MemoryCorrectionUiTarget | null>(null);
  const [embeddingStatus, setEmbeddingStatus] = useState<EmbeddingVectorStatus | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const beginRead = useRequestOwner();
  const load = useCallback(async (silent = false) => {
      const isCurrent = beginRead('overview');
      if (!silent) setLoading(true);
      const [dashboardResult, sourceResult, storyResult, embeddingResult] = await Promise.allSettled([
        memoryApi.getDashboard({ pending_limit: 3 }),
        sourcesApi.getStatus(),
        memoryStoriesApi.list({ limit: 12, offset: 0, surface: 'all' }),
        memoryApi.getEmbeddingVectorStatus(),
      ]);
      if (!isCurrent()) return;
      setDashboard(dashboardResult.status === 'fulfilled' ? dashboardResult.value : null);
      setSourceStatus(sourceResult.status === 'fulfilled' ? sourceResult.value : null);
      if (storyResult.status === 'fulfilled') setStories(storyResult.value.items);
      setEmbeddingStatus(embeddingResult.status === 'fulfilled' ? embeddingResult.value : null);
      const coreResults = [dashboardResult, sourceResult, storyResult];
      const failures = coreResults.filter((result) => result.status === 'rejected').length;
      setError(failures ? String(failures) : null);
      setLoading(false);
      return failures === 0;
  }, [beginRead, setDashboard, setSourceStatus, setStories, setEmbeddingStatus]);

  useEffect(() => { void load(!!dashboardCache.cache.get(locale)); }, [load, reloadToken, locale]);
  useCenterRefresh(() => load(true), ["memory", "sources", "plugins", "notifications", "config"]);

  const sourceCoverageReady = dashboard !== null && sourceStatus !== null;
  const sourceRows = useMemo(
    () => buildSourceRows(dashboard?.source_counts ?? null, sourceStatus, t),
    [dashboard?.source_counts, sourceStatus, t],
  );
  const pendingItems = useMemo(
    () => buildPendingItems(dashboard, dismissedIds, t),
    [dashboard, dismissedIds, t],
  );
  const recentStories = useMemo(
    () => buildRecentStories(stories, t),
    [stories, t],
  );
  const hasOverviewContent = (
    (dashboard?.statistics.stored_records ?? 0) > 0
    || (dashboard?.processing_backlog.total_pending ?? 0) > 0
    || (dashboard?.processing_backlog.l2.projection_failed ?? 0) > 0
    || (dashboard?.processing_backlog.post_turn?.failed ?? 0) > 0
    || dashboard?.processing_backlog.post_turn === null
    || sourceRows.length > 0
    || pendingItems.length > 0
    || recentStories.length > 0
  );

  const dismissItem = (id: string) => {
    setDismissedIds((current) => new Set([...current, id]));
  };

  const handlePendingAction = async (
    item: PendingOverviewItem,
    action: 'confirmed' | 'rejected',
  ) => {
    if (action === 'rejected') {
      setCorrectionTarget({
        kind: 'assertion',
        id: item.payload.assertion_id,
        displaySentence: item.title,
        editableValue: item.payload.trait_value,
        traitName: item.payload.trait_name,
        valueOptions: item.payload.value_options,
        expectedUpdatedAt: item.payload.updated_at ?? undefined,
      });
      return;
    }
    setActionBusyId(item.id);
    try {
      await memoryApi.submitAssertionFeedback(item.payload.assertion_id, 'confirmed', item.payload.updated_at ?? undefined);
      dispatchCustomAppEvent(APP_EVENTS.CENTER_STATE_CHANGED, { resource: 'memory' });
      dismissItem(item.id);
    } catch {
      toast.error(t('memory.pending.actionFailed'));
      await load(true);
    } finally {
      setActionBusyId(null);
    }
  };

  const semanticStatus = embeddingStatus && (
    <OverviewSemanticSearch status={embeddingStatus} onStatus={setEmbeddingStatus} />
  );
  return (
    <MemoryPageFrame title={t('memory.overview.title')} description={t('memory.overview.subtitle')} hideHeader>
      <h1 className="sr-only">{t('memory.overview.title')}</h1>
      {loading && dashboard === null && sourceStatus === null && !hasOverviewContent ? (
        <section className={MEMORY_EMPTY_PANEL_CLASS}>
          <div className="flex items-center gap-2">
            <LoadingSpinner className="h-4 w-4" />
            <span>{t('memory.overview.empty.loading')}</span>
          </div>
        </section>
      ) : !loading && !hasOverviewContent && !error ? (
        <>
          <OverviewEmptyState diskUsageBytes={dashboard?.statistics.disk_usage_bytes} />
          {semanticStatus}
        </>
      ) : (
        <div className="space-y-6">
          {error ? <section role="alert" className={MEMORY_EMPTY_PANEL_CLASS}>
            <p>{t('memory.overview.partialError')}</p>
            <Button variant="outline" disabled={loading} onClick={() => void load()}>{t('memory.portrait.loadFailed.retry')}</Button>
          </section> : null}
          {pendingItems.length > 0 ? (
            <OverviewPendingSection
              items={pendingItems}
              totalPendingCount={totalPendingCount}
              actionBusyId={actionBusyId}
              onAction={asEventHandler(handlePendingAction)}
            />
          ) : hasOverviewContent && totalPendingCount !== null && totalPendingCount > 0 ? (
            <OverviewPendingCallout count={totalPendingCount} />
          ) : null}
          {recentStories.length > 0 ? <OverviewRecentStories stories={recentStories} /> : null}
          <OverviewSourceCoverage
            rows={sourceRows}
            processingBacklog={dashboard?.processing_backlog.total_pending ?? null}
            complete={sourceCoverageReady}
            onOpenRecords={dashboard ? () => setRecordsFilter({}) : undefined}
            processingBanner={dashboard && (
              <MemoryProcessingStatus
                pending={dashboard.processing_backlog.l2.extract_pending + dashboard.processing_backlog.l2.reconcile_pending + dashboard.processing_backlog.l2.snapshot_pending}
                failed={dashboard.processing_backlog.l2.projection_failed ?? 0}
                postTurn={dashboard.processing_backlog.post_turn}
                onRetried={() => void load(true)}
                onRefresh={() => void load(true)}
                hideRecordsTrigger
                recordsFilter={recordsFilter}
                onRecordsFilterChange={setRecordsFilter}
              />
            )}
          />
          {(dashboard || embeddingStatus) && <footer className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 border-t border-[hsl(var(--memory-divider)/0.45)] px-1 pt-4">
            {dashboard ? <OverviewSummary dashboard={dashboard} sourceCount={sourceCoverageReady ? sourceRows.length : null} /> : null}
            {semanticStatus}
          </footer>}

        </div>
      )}
      <MemoryCorrectionDialog
        open={correctionTarget !== null}
        target={correctionTarget}
        initialRecordErrorAction="remove"
        onOpenChange={(open) => {
          if (!open) setCorrectionTarget(null);
        }}
        onSaved={() => setReloadToken((current) => current + 1)}
        onConflict={() => setReloadToken((current) => current + 1)}
      />
    </MemoryPageFrame>
  );
};

export default MemoryOverviewPage;
