import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { EntityIdentityDialog } from '@/components/memory/identity/EntityIdentityDialog';
import { EntityTypeReviewCards } from '@/components/memory/identity/EntityTypeReviewCards';
import { entityIdentityApi, type EntityTypeReview, type EntityTypeReviewGroup } from '@/api/modules/entityIdentity';
import { asEventHandler } from '@/utils/as-event-handler';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import MemoryCorrectionDialog from '@/components/memory/correction/MemoryCorrectionDialog';
import type { MemoryCorrectionUiTarget } from '@/components/memory/correction/memoryCorrectionModel';
import {
  memoryApi,
  type L2Assertion,
  type L2ExperienceSeed,
  type L2PendingReview,
} from '@/api/modules/memory';
import { memoryStoriesApi, type StoryItem } from '@/api/modules/memoryStories';
import {
  listNotifications,
  resolveConflict,
  type NotificationItem,
} from '@/api/modules/notifications';
import MemoryPageFrame, { MEMORY_EMPTY_PANEL_CLASS } from './MemoryPageFrame';
import { PendingFilterTabs } from './pending/PendingFilterTabs';
import { PendingMemoryReviewEditDialog } from './pending/PendingMemoryReviewEditDialog';
import { PendingReviewGroups } from './pending/PendingReviewGroups';
import {
  buildPendingFilterOptions,
  isCurrentPlanReview,
  isOpenProfileConflict,
  type ConflictAction,
  type PendingAction,
  type PendingFilter,
  type PendingReviewAction,
} from './pending/pendingModel';
import { isMemoryUpdateStory } from './storyFilters';
import { getPendingAssertionCopy } from '@/utils/memory-assertion-copy';
import { usePendingMemoryCountStore, type PendingMemorySection } from '@/stores/pending-memory-count';

type PendingSection = PendingMemorySection;

export const MemoryPendingPage = () => {
  const { t } = useTranslation('app');
  const [entityReviews, setEntityReviews] = useState<EntityTypeReviewGroup[]>([]);
  const [entityReview, setEntityReview] = useState<EntityTypeReview | null>(null);
  const [reviews, setReviews] = useState<L2PendingReview[]>([]);
  const [assertions, setAssertions] = useState<L2Assertion[]>([]);
  const [stories, setStories] = useState<StoryItem[]>([]);
  const [seeds, setSeeds] = useState<L2ExperienceSeed[]>([]);
  const [conflicts, setConflicts] = useState<NotificationItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [failedSections, setFailedSections] = useState<PendingSection[]>([]);
  const [retryingSection, setRetryingSection] = useState<PendingSection | null>(null);
  const loadVersion = useRef(0);
  const pageSizes = useRef<Partial<Record<PendingSection, number>>>({});
  const [totals, setTotals] = useState<Partial<Record<PendingSection, number>>>({});
  const requestVersions = useRef<Partial<Record<PendingSection, number>>>({});
  const [actionId, setActionId] = useState<string | null>(null);
  const [activeFilter, setActiveFilter] = useState<PendingFilter>('all');
  const [editingReview, setEditingReview] = useState<L2PendingReview | null>(null);
  const [correctionTarget, setCorrectionTarget] = useState<MemoryCorrectionUiTarget | null>(null);
  const [selectedPlanReviewIds, setSelectedPlanReviewIds] = useState<Set<string>>(new Set());

  const load = useCallback(async (onlySection?: PendingSection, more = false, silent = false) => {
    const version = onlySection ? loadVersion.current : ++loadVersion.current;
    if (onlySection) setRetryingSection(onlySection);
    else if (!silent) setLoading(true);
    const loadSection = async <T,>(section: PendingSection, request: (offset: number) => Promise<{ items: T[]; total: number }>, apply: (items: T[]) => void) => {
      if (onlySection && onlySection !== section) return;
      const version = (requestVersions.current[section] ?? 0) + 1;
      requestVersions.current[section] = version;
      const targetSize = (pageSizes.current[section] ?? 25) + (more ? 25 : 0);
      try {
        const items: T[] = [];
        let total = 0;
        do {
          const payload = await request(items.length);
          if (requestVersions.current[section] !== version) return;
          total = payload.total;
          items.push(...payload.items);
          if (payload.items.length === 0) break;
        } while (items.length < targetSize && items.length < total);
        apply(items);
        pageSizes.current[section] = targetSize;
        setTotals((values) => ({ ...values, [section]: total }));
        setFailedSections((items) => items.filter((item) => item !== section));
      } catch {
        if (requestVersions.current[section] !== version) return;
        setFailedSections((items) => items.includes(section) ? items : [...items, section]);
      }
    };
    await Promise.all([
      loadSection('entities', (offset) => entityIdentityApi.reviews(offset), setEntityReviews),
      loadSection('reviews', (offset) => memoryApi.listPendingReviews(25, offset), setReviews),
      loadSection('assertions', async (offset) => (await memoryApi.getDashboard({ pending_limit: 25, pending_offset: offset })).pending_assertions, setAssertions),
      loadSection('stories', (offset) => memoryStoriesApi.list({ limit: 25, offset, surface: 'all', group: 'memory_update', review_state: 'pending_confirmation' }), (items) => setStories(items.filter((story) => story.review_state === 'pending_confirmation' && isMemoryUpdateStory(story)))),
      loadSection('seeds', (offset) => memoryApi.listExperienceSeeds({ status: 'candidate', limit: 25, offset }), setSeeds),
      loadSection('conflicts', (offset) => listNotifications({ limit: 25, offset, profile_conflicts_only: true }), (items) => setConflicts(items.filter(isOpenProfileConflict))),
    ]);
    if (onlySection) setRetryingSection(null);
    else if (loadVersion.current === version) setLoading(false);
  }, []);

  useEffect(() => {
    void load();
    const versions = requestVersions.current;
    return () => {
      loadVersion.current += 1;
      for (const section of Object.keys(versions) as PendingSection[]) versions[section] = (versions[section] ?? 0) + 1;
    };
  }, [load]);

  useCenterRefresh(() => load(undefined, false, true), ["memory", "notifications"]);

  const syncPendingCount = usePendingMemoryCountStore((state) => state.syncFromPendingPage);
  useEffect(() => {
    if (!loading) {
      syncPendingCount(totals, failedSections);
    }
  }, [loading, totals, failedSections, syncPendingCount]);

  const totalCount = Object.values(totals).reduce((sum, count) => sum + count, 0);
  const entityCount = totals.entities ?? 0;
  const memoryCount = (totals.reviews ?? 0) + (totals.assertions ?? 0) + (totals.conflicts ?? 0);
  const experienceCount = totals.seeds ?? 0;
  const observationCount = totals.stories ?? 0;

  const handleAssertion = async (assertion: L2Assertion, action: PendingAction) => {
    if (action === 'rejected') {
      setCorrectionTarget({
        kind: 'assertion',
        id: assertion.assertion_id,
        displaySentence: getPendingAssertionCopy(assertion, t).title,
        editableValue: assertion.trait_value,
        traitName: assertion.trait_name,
        valueOptions: assertion.value_options,
        expectedUpdatedAt: assertion.updated_at ?? undefined,
      });
      return;
    }
    const id = `assertion:${assertion.assertion_id}`;
    setActionId(id);
    try {
      await memoryApi.submitAssertionFeedback(assertion.assertion_id, 'confirmed');
      setAssertions((items) => items.filter((item) => item.assertion_id !== assertion.assertion_id));
      await load('assertions');
    } catch {
      toast.error(t('memory.pending.actionFailed'));
    } finally {
      setActionId(null);
    }
  };

  const handleReview = async (review: L2PendingReview, action: PendingReviewAction) => {
    if (action === 'edit') {
      setEditingReview(review);
      return;
    }
    const id = `review:${review.review_id}`;
    setActionId(id);
    try {
      await memoryApi.resolvePendingReview(review.review_id, {
        action,
        expected_version: review.version,
      });
      setReviews((items) => items.filter((item) => item.review_id !== review.review_id));
      await load('reviews');
      setSelectedPlanReviewIds((items) => {
        const next = new Set(items);
        next.delete(review.review_id);
        return next;
      });
    } catch {
      toast.error(t('memory.pending.actionFailed'));
    } finally {
      setActionId(null);
    }
  };

  const currentPlanReviews = useMemo(() => reviews.filter(isCurrentPlanReview), [reviews]);

  const handlePlanReviewSelection = (reviewId: string, selected: boolean) => {
    setSelectedPlanReviewIds((items) => {
      const next = new Set(items);
      if (selected) next.add(reviewId);
      else next.delete(reviewId);
      return next;
    });
  };

  const handleSelectAllPlanReviews = (selected: boolean) => {
    setSelectedPlanReviewIds(selected
      ? new Set(currentPlanReviews.map((review) => review.review_id))
      : new Set());
  };

  const handleBatchConfirmPlans = async () => {
    const selectedReviews = currentPlanReviews.filter((review) => selectedPlanReviewIds.has(review.review_id));
    if (selectedReviews.length === 0) return;
    setActionId('review-batch');
    try {
      const results = await Promise.allSettled(selectedReviews.map((review) => (
        memoryApi.resolvePendingReview(review.review_id, {
          action: 'confirm',
          expected_version: review.version,
        })
      )));
      const confirmedIds = new Set(selectedReviews
        .filter((_, index) => results[index].status === 'fulfilled')
        .map((review) => review.review_id));
      setReviews((items) => items.filter((item) => !confirmedIds.has(item.review_id)));
      setSelectedPlanReviewIds((items) => new Set(
        Array.from(items).filter((reviewId) => !confirmedIds.has(reviewId)),
      ));
      if (confirmedIds.size > 0) await load('reviews');
      const failedCount = selectedReviews.length - confirmedIds.size;
      if (failedCount === 0) {
        toast.success(t('memory.pending.planBatch.confirmed', { count: confirmedIds.size }));
      } else if (confirmedIds.size > 0) {
        toast.warning(t('memory.pending.planBatch.partialFailure', {
          confirmed: confirmedIds.size,
          failed: failedCount,
        }));
      } else {
        toast.error(t('memory.pending.planBatch.failed'));
      }
    } catch {
      toast.error(t('memory.pending.actionFailed'));
    } finally {
      setActionId(null);
    }
  };

  const handleReviewEdit = async (edit: { trait_value: string }) => {
    if (!editingReview) return;
    const review = editingReview;
    const id = `review:${review.review_id}`;
    setActionId(id);
    try {
      await memoryApi.resolvePendingReview(review.review_id, {
        action: 'confirm_with_edit',
        expected_version: review.version,
        edit,
      });
      setReviews((items) => items.filter((item) => item.review_id !== review.review_id));
      await load('reviews');
      setEditingReview(null);
    } catch {
      toast.error(t('memory.pending.actionFailed'));
    } finally {
      setActionId(null);
    }
  };

  const handleStory = async (story: StoryItem, action: PendingAction) => {
    const id = `story:${story.summary_id}`;
    setActionId(id);
    try {
      await memoryStoriesApi.review(story.summary_id, { review_state: action });
      setStories((items) => items.filter((item) => item.summary_id !== story.summary_id));
      await load('stories');
    } catch {
      toast.error(t('memory.pending.actionFailed'));
    } finally {
      setActionId(null);
    }
  };

  const handleSeed = async (seed: L2ExperienceSeed, action: 'promote' | 'reject') => {
    const id = `seed:${seed.seed_id}`;
    setActionId(id);
    try {
      if (action === 'promote') {
        await memoryApi.promoteExperienceSeed(seed.seed_id);
      } else {
        await memoryApi.rejectExperienceSeed(seed.seed_id);
      }
      setSeeds((items) => items.filter((item) => item.seed_id !== seed.seed_id));
      await load('seeds');
    } catch {
      toast.error(t('memory.pending.actionFailed'));
    } finally {
      setActionId(null);
    }
  };

  const handleConflict = async (notification: NotificationItem, action: ConflictAction) => {
    const id = `conflict:${notification.id}`;
    setActionId(id);
    try {
      await resolveConflict(notification.id, action);
      setConflicts((items) => items.filter((item) => item.id !== notification.id));
      await load('conflicts');
    } catch {
      toast.error(t('memory.pending.actionFailed'));
    } finally {
      setActionId(null);
    }
  };

  const filterOptions = useMemo(() => buildPendingFilterOptions({
    totalCount,
    memoryCount,
    entityCount,
    experienceCount,
    observationCount,
  }), [entityCount, experienceCount, memoryCount, observationCount, totalCount]);
  const visibleFilterOptions = useMemo(() => {
    const categories = filterOptions.filter((option) => option.key !== 'all' && option.count > 0);
    return categories.length >= 2 ? [filterOptions[0], ...categories] : [];
  }, [filterOptions]);
  const effectiveFilter = visibleFilterOptions.some((option) => option.key === activeFilter)
    ? activeFilter
    : 'all';
  const showAll = effectiveFilter === 'all';
  const showEntities = showAll || effectiveFilter === 'entities';
  const showMemory = showAll || effectiveFilter === 'memory';
  const showExperiences = showAll || effectiveFilter === 'experiences';
  const showObservations = showAll || effectiveFilter === 'observations';

  return (
    <MemoryPageFrame
      title=""
      description=""
      hideHeader
      className="max-w-[920px]"
      contentClassName="space-y-4 pb-6"
    >
      <h1 className="sr-only">{t('memory.nav.pending')}</h1>
      {failedSections.map((section) => (
        <section key={section} role="alert" className={`${MEMORY_EMPTY_PANEL_CLASS} flex flex-wrap items-center justify-between gap-3`}>
          <p>{t('memory.pending.loadFailed', { section: t(`memory.pending.loadSections.${section}`) })}</p>
          <Button variant="outline" size="sm" disabled={retryingSection !== null || loading} onClick={() => void load(section)}>
            {retryingSection === section ? <Loader2 className="mr-2 h-4 w-4 animate-spin" aria-hidden="true" /> : null}
            {t('memory.pending.retry')}
          </Button>
        </section>
      ))}
      {loading ? (
        <section className={`${MEMORY_EMPTY_PANEL_CLASS} flex items-center gap-2`}>
          <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
        </section>
      ) : totalCount === 0 && failedSections.length === 0 ? (
        <section className={MEMORY_EMPTY_PANEL_CLASS}>
          <div className="font-semibold text-[hsl(var(--memory-title))]">{t('memory.pending.emptyTitle')}</div>
          <p className="mt-1 text-sm">{t('memory.pending.emptyBody')}</p>
        </section>
      ) : (
        <div className="space-y-4">
          {visibleFilterOptions.length > 0 ? (
            <PendingFilterTabs
              options={visibleFilterOptions}
              activeFilter={effectiveFilter}
              onChange={setActiveFilter}
            />
          ) : null}
          <div className="[&>section+section]:mt-10 [&>section+section]:border-t [&>section+section]:border-[hsl(var(--memory-divider)/0.5)] [&>section+section]:pt-10">
            {showEntities ? (
              <EntityTypeReviewCards
                reviews={entityReviews}
                totalCount={entityCount}
                hideHeader={!showAll}
                busy={actionId !== null}
                onInspect={setEntityReview}
                onReject={async (group) => {
                  setActionId(`entity:${group.entity.entity_id}`);
                  try {
                    await entityIdentityApi.keep(group);
                    await load('entities');
                  } catch {
                    toast.error(t('memory.identity.rejectFailed'));
                  } finally {
                    setActionId(null);
                  }
                }}
              />
            ) : null}
            <PendingReviewGroups
              onChanged={() => { void load(undefined, false, true); }}
              reviews={reviews}
              assertions={assertions}
              stories={stories}
              seeds={seeds}
              conflicts={conflicts}
              actionId={actionId}
              memoryCount={memoryCount}
              experienceCount={experienceCount}
              observationCount={observationCount}
              hideHeader={!showAll}
              showMemory={showMemory}
              showExperiences={showExperiences}
              showObservations={showObservations}
              onReview={asEventHandler(handleReview)}
              selectedPlanReviewIds={selectedPlanReviewIds}
              onPlanReviewSelection={handlePlanReviewSelection}
              onSelectAllPlanReviews={handleSelectAllPlanReviews}
              onBatchConfirmPlans={asEventHandler(handleBatchConfirmPlans)}
              onAssertion={asEventHandler(handleAssertion)}
              onStory={asEventHandler(handleStory)}
              onSeed={asEventHandler(handleSeed)}
              onConflict={asEventHandler(handleConflict)}
            />
          </div>
        </div>
      )}
      {(['entities', 'reviews', 'assertions', 'conflicts', 'stories', 'seeds'] as const).filter((section) => {
        const visible = section === 'entities' ? showEntities : section === 'stories' ? showObservations : section === 'seeds' ? showExperiences : showMemory;
        const count = { entities: entityReviews.length, reviews: reviews.length, assertions: assertions.length, stories: stories.length, seeds: seeds.length, conflicts: conflicts.length }[section];
        return visible && (totals[section] ?? 0) > count;
      }).map((section) => (
        <Button key={section} variant="outline" disabled={loading || retryingSection !== null || actionId !== null} onClick={() => void load(section, true)}>
          {t('memory.pending.loadMore', { section: t(`memory.pending.loadSections.${section}`) })}
        </Button>
      ))}
      {entityReview ? <EntityIdentityDialog key={entityReview.review_id} entity={entityReview.entity} review={entityReview} onClose={() => setEntityReview(null)} onSaved={() => load()} /> : null}
      <MemoryCorrectionDialog
        open={correctionTarget !== null}
        target={correctionTarget}
        initialRecordErrorAction="remove"
        onOpenChange={(open) => {
          if (!open) setCorrectionTarget(null);
        }}
        onSaved={() => load()}
        onConflict={() => load()}
      />
      <PendingMemoryReviewEditDialog
        review={editingReview}
        busy={Boolean(editingReview && actionId === `review:${editingReview.review_id}`)}
        onOpenChange={(open) => {
          if (!open && !actionId) setEditingReview(null);
        }}
        onSubmit={asEventHandler(handleReviewEdit)}
      />
    </MemoryPageFrame>
  );
};

export default MemoryPendingPage;
