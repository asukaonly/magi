import { createPageSnapshots, usePageSnapshot } from '@/hooks/usePageSnapshot';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { APP_EVENTS, dispatchCustomAppEvent } from '@/constants/events';
import { toast } from 'sonner';
import { asEventHandler } from '@/utils/as-event-handler';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { CheckCircle2, Download, Loader2, Search } from 'lucide-react';
import { Button } from '@/components/ui/button';
import type { MemoryFailureFilter } from '@/components/memory/MemoryFailureRecords';
import { MemoryProcessingStatus } from '@/components/memory/MemoryProcessingStatus';
import { LoadingSpinner } from '@/components/ui/loading-spinner';
import MemoryCorrectionDialog from '@/components/memory/correction/MemoryCorrectionDialog';
import type { MemoryCorrectionUiTarget } from '@/components/memory/correction/memoryCorrectionModel';
import {
  memoryApi,
  type EmbeddingVectorStatus,
  type L2PendingReview,
  type MemoryDashboard,
} from '@/api/modules/memory';
import {
  localEmbeddingApi,
  RECOMMENDED_LOCAL_EMBEDDING_MODEL_ID,
} from '@/api/modules/local-embedding';
import { sourcesApi, type SourceStatusResponse } from '@/api/modules/sources';
import { memoryStoriesApi, type StoryItem } from '@/api/modules/memoryStories';
import MemoryPageFrame, { MEMORY_EMPTY_PANEL_CLASS } from './MemoryPageFrame';
import { OverviewEmptyState } from './overview/OverviewEmptyState';
import { usePendingMemoryCountStore } from '@/stores/pending-memory-count';
import { OverviewPendingCallout, OverviewPendingSection } from './overview/OverviewPendingSection';
import { OverviewRecentStories } from './overview/OverviewRecentStories';
import { OverviewSourceCoverage } from './overview/OverviewSourceCoverage';
import { OverviewSummary } from './overview/OverviewSummary';
import { PendingMemoryReviewEditDialog } from './pending/PendingMemoryReviewEditDialog';
import {
  buildPendingItems,
  buildRecentStories,
  buildSourceRows,
  type PendingOverviewItem,
} from './overview/overviewModel';

const dashboardCache = createPageSnapshots<MemoryDashboard | null>(null);
const storiesCache = createPageSnapshots<StoryItem[]>([]);
const reviewsCache = createPageSnapshots<L2PendingReview[]>([]);
const embeddingStatusCache = createPageSnapshots<EmbeddingVectorStatus | null>(null);

export const MemoryOverviewPage = () => {
  const { t, i18n } = useTranslation('app');
  const locale = i18n.language;
  const totalPendingCount = usePendingMemoryCountStore((state) => state.totalCount);
  const [recordsFilter, setRecordsFilter] = useState<MemoryFailureFilter | null>(null);
  const [dashboard, setDashboard] = usePageSnapshot(dashboardCache, locale);
  // Live source availability must be confirmed again when this view opens.
  const [sourceStatus, setSourceStatus] = useState<SourceStatusResponse | null>(null);
  const [stories, setStories] = usePageSnapshot(storiesCache, locale);
  const [reviews, setReviews] = usePageSnapshot(reviewsCache, locale);
  const [loading, setLoading] = useState(!dashboard && !sourceStatus);
  const [error, setError] = useState<string | null>(null);
  const [dismissedIds, setDismissedIds] = useState<Set<string>>(() => new Set());
  const [actionBusyId, setActionBusyId] = useState<string | null>(null);
  const [correctionTarget, setCorrectionTarget] = useState<MemoryCorrectionUiTarget | null>(null);
  const [editingReview, setEditingReview] = useState<L2PendingReview | null>(null);
  const [embeddingStatus, setEmbeddingStatus] = usePageSnapshot(embeddingStatusCache, locale);
  const [localDownloadState, setLocalDownloadState] = useState<'idle' | 'downloading' | 'failed'>('idle');
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const beginRead = useRequestOwner();
  const load = useCallback(async (silent = false) => {
      const isCurrent = beginRead('overview');
      if (!silent) setLoading(true);
      const [reviewResult, dashboardResult, sourceResult, storyResult, embeddingResult] = await Promise.allSettled([
        memoryApi.listPendingReviews(8),
        memoryApi.getDashboard({ pending_limit: 8 }),
        sourcesApi.getStatus(),
        memoryStoriesApi.list({ limit: 12, offset: 0, surface: 'all' }),
        memoryApi.getEmbeddingVectorStatus(),
      ]);
      if (!isCurrent()) return;
      if (reviewResult.status === 'fulfilled') setReviews(reviewResult.value.items);
      setDashboard(dashboardResult.status === 'fulfilled' ? dashboardResult.value : null);
      setSourceStatus(sourceResult.status === 'fulfilled' ? sourceResult.value : null);
      if (storyResult.status === 'fulfilled') setStories(storyResult.value.items);
      if (embeddingResult.status === 'fulfilled') setEmbeddingStatus(embeddingResult.value);
      const coreResults = [reviewResult, dashboardResult, sourceResult, storyResult];
      const failures = coreResults.filter((result) => result.status === 'rejected').length;
      setError(failures ? String(failures) : null);
      setLoading(false);
      return failures === 0;
  }, [beginRead, setDashboard, setSourceStatus, setStories, setReviews, setEmbeddingStatus]);

  useEffect(() => {
    if (localDownloadState !== 'downloading') {
      return undefined;
    }
    let cancelled = false;
    const poll = async () => {
      try {
        const status = await localEmbeddingApi.getDownloadStatus(RECOMMENDED_LOCAL_EMBEDDING_MODEL_ID);
        if (cancelled || !mountedRef.current) {
          return;
        }
        if (status.status === 'completed') {
          setLocalDownloadState('idle');
          void load(true);
        } else if (status.status === 'failed' || status.status === 'cancelled') {
          setDownloadError(status.error);
          setLocalDownloadState('failed');
        }
      } catch {
        // Keep polling while transfer finishes.
      }
    };
    const interval = window.setInterval(() => {
      void poll();
    }, 1500);
    return () => {
      cancelled = true;
      window.clearInterval(interval);
    };
  }, [localDownloadState, load]);

  const handleEnableLocalSemantic = useCallback(async () => {
    setDownloadError(null);
    setLocalDownloadState('downloading');
    try {
      const status = await localEmbeddingApi.downloadModel(
        RECOMMENDED_LOCAL_EMBEDDING_MODEL_ID,
        undefined,
        { autoEnable: true },
      );
      if (!mountedRef.current) {
        return;
      }
      if (status.status === 'completed') {
        setLocalDownloadState('idle');
        await load(true);
      } else if (status.status === 'failed' || status.status === 'cancelled') {
        setDownloadError(status.error);
        setLocalDownloadState('failed');
      }
    } catch {
      if (mountedRef.current) {
        setLocalDownloadState('failed');
      }
    }
  }, [load]);
  useEffect(() => { void load(!!dashboardCache.cache.get(locale)); }, [load, reloadToken, locale]);
  useCenterRefresh(() => load(true), ["memory", "sources", "plugins", "notifications"]);

  const sourceCoverageReady = dashboard !== null && sourceStatus !== null;
  const sourceRows = useMemo(
    () => buildSourceRows(dashboard?.source_counts ?? null, sourceStatus, t),
    [dashboard?.source_counts, sourceStatus, t],
  );
  const pendingItems = useMemo(
    () => buildPendingItems(dashboard, stories, reviews, dismissedIds, t),
    [dashboard, stories, reviews, dismissedIds, t],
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
    action: 'confirmed' | 'rejected' | 'edit',
  ) => {
    if (item.kind === 'review' && action === 'edit') {
      setEditingReview(item.payload);
      return;
    }
    if (action === 'edit') return;
    if (item.kind === 'assertion' && action === 'rejected') {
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
      if (item.kind === 'review') {
        await memoryApi.resolvePendingReview(item.payload.review_id, {
          action: action === 'confirmed' ? 'confirm' : 'reject',
          expected_version: item.payload.version,
        });
      } else if (item.kind === 'assertion') {
        await memoryApi.submitAssertionFeedback(item.payload.assertion_id, 'confirmed', item.payload.updated_at ?? undefined);
        dispatchCustomAppEvent(APP_EVENTS.CENTER_STATE_CHANGED, { resource: 'memory' });
      } else {
        await memoryStoriesApi.review(item.payload.summary_id, { review_state: action });
      }
      dismissItem(item.id);
    } catch {
      toast.error(t('memory.pending.actionFailed'));
      await load(true);
    } finally {
      setActionBusyId(null);
    }
  };

  const handleReviewEdit = async (edit: { trait_value: string }) => {
    if (!editingReview) return;
    const review = editingReview;
    const id = `review:${review.review_id}`;
    setActionBusyId(id);
    try {
      await memoryApi.resolvePendingReview(review.review_id, {
        action: 'confirm_with_edit',
        expected_version: review.version,
        edit,
      });
      dismissItem(id);
      setEditingReview(null);
    } finally {
      setActionBusyId(null);
    }
  };

  const l1Identity = embeddingStatus?.active_identities?.l1 ?? null;
  const activeRebuildJob =
    embeddingStatus?.latest_job && !embeddingStatus.latest_job.terminal
      ? embeddingStatus.latest_job
      : null;
  const rebuildPercent = useMemo(() => {
    if (!activeRebuildJob || activeRebuildJob.total_items <= 0) {
      return 0;
    }
    return Math.min(100, Math.round((activeRebuildJob.processed_items / activeRebuildJob.total_items) * 100));
  }, [activeRebuildJob]);
  const semanticSearchReady = Boolean(
    l1Identity && (l1Identity.mode === 'remote' || (l1Identity.mode === 'local' && l1Identity.identity_known)),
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
        <OverviewEmptyState diskUsageBytes={dashboard?.statistics.disk_usage_bytes} />
      ) : (
        <div className="space-y-6">
          {error ? <section role="alert" className={MEMORY_EMPTY_PANEL_CLASS}>
            <p>{t('memory.overview.partialError')}</p>
            <Button variant="outline" disabled={loading} onClick={() => void load()}>{t('memory.portrait.loadFailed.retry')}</Button>
          </section> : null}
          {pendingItems.length > 0 ? (
            <OverviewPendingSection
              items={pendingItems.slice(0, 3)}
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
            {embeddingStatus ? (
              <section
                data-testid="memory-overview-semantic-status"
                className="flex max-w-full flex-wrap items-center gap-2 px-1 text-xs"
              >
                <div className="flex items-center gap-2 text-muted-foreground">
                  {activeRebuildJob || localDownloadState === 'downloading' ? (
                    <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-foreground" aria-hidden="true" />
                  ) : semanticSearchReady ? (
                    <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-600 dark:text-emerald-400" aria-hidden="true" />
                  ) : (
                    <Search className="h-3.5 w-3.5 shrink-0 opacity-75" aria-hidden="true" />
                  )}
                  <span>
                    {localDownloadState === 'downloading'
                      ? t('memory.overview.semanticSearch.downloading')
                      : localDownloadState === 'failed'
                        ? t('memory.overview.semanticSearch.failed')
                        : activeRebuildJob
                          ? t('memory.overview.semanticSearch.indexing', { percent: rebuildPercent })
                          : semanticSearchReady
                            ? l1Identity?.mode === 'local'
                              ? t('memory.overview.semanticSearch.readyLocal')
                              : t('memory.overview.semanticSearch.readyRemote')
                            : t('memory.overview.semanticSearch.keywordOnly')}
                  </span>
                  {localDownloadState === 'failed' && downloadError && <span role="alert" className="break-words text-destructive">{downloadError}</span>}
                </div>
                {!semanticSearchReady && localDownloadState !== 'downloading' ? (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    data-testid="memory-overview-enable-local-embedding"
                    className="h-7 px-2.5 text-xs"
                    onClick={() => void handleEnableLocalSemantic()}
                  >
                    <Download className="mr-1.5 h-3.5 w-3.5" aria-hidden="true" />
                    {localDownloadState === 'failed'
                      ? t('memory.overview.semanticSearch.retry')
                      : t('memory.overview.semanticSearch.enableLocal')}
                  </Button>
                ) : null}
              </section>
            ) : null}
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
      <PendingMemoryReviewEditDialog
        review={editingReview}
        busy={Boolean(editingReview && actionBusyId === `review:${editingReview.review_id}`)}
        onOpenChange={(open) => {
          if (!open && !actionBusyId) setEditingReview(null);
        }}
        onSubmit={asEventHandler(handleReviewEdit)}
      />
    </MemoryPageFrame>
  );
};

export default MemoryOverviewPage;
