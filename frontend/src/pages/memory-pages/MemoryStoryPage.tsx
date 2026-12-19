import { createPageSnapshots, usePageSnapshot } from '@/hooks/usePageSnapshot';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { toast } from 'sonner';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowRight } from 'lucide-react';
import {
  memoryStoriesApi,
  type StoryFeedStats,
  type StoryItem,
} from '@/api/modules/memoryStories';
import StoryCard from '@/components/memory/story/StoryCard';
import StoryDetailRail from '@/components/memory/story/StoryDetailRail';
import { formatOverviewStoryPeriod } from './overview/overviewModel';
import MemoryPageFrame, { MEMORY_EMPTY_PANEL_CLASS } from './MemoryPageFrame';
import { Button } from '@/components/ui/button';
import { InlineLoadError } from '@/components/ui/inline-load-error';
import { PanelStatus } from '@/components/ui/panel-status';
import { cn } from '@/lib/utils';

type StoryFilter = 'all' | 'periodic' | 'observations' | 'tasks';

const FILTERS: Array<{ id: StoryFilter; labelKey: string }> = [
  { id: 'all', labelKey: 'memory.stories.filters.all' },
  { id: 'periodic', labelKey: 'memory.stories.filters.periodic' },
  { id: 'observations', labelKey: 'memory.stories.filters.observations' },
  { id: 'tasks', labelKey: 'memory.stories.filters.tasks' },
];

const PAGE_SIZE = 30;

const EMPTY_STATS: StoryFeedStats = {
  highlights: 0,
  periodic: 0,
  observations: 0,
  tasks: 0,
};

const storyEssenceText = (story: StoryItem): string => (
  String(story.essence_prose || '').trim()
);

const storyPreviewText = (story: StoryItem): string => (
  String(story.preview_text || '').trim() || storyEssenceText(story) || story.title || story.content
);

const storyCategoryLabelKey = (story: StoryItem): string => (
  `memory.stories.categories.${story.summary_category}`
);

const groupForFilter = (filter: StoryFilter) => (
  filter === 'all' ? undefined : filter
);

const decrementStatsForStory = (stats: StoryFeedStats, story: StoryItem): StoryFeedStats => {
  if (!story.summary_feed_visible || story.review_state === 'archived') {
    return stats;
  }
  return {
    highlights: Math.max(0, stats.highlights - (story.summary_type === 'insight' ? 1 : 0)),
    periodic: Math.max(0, stats.periodic - (story.feed_group === 'periodic' ? 1 : 0)),
    observations: Math.max(0, stats.observations - (story.feed_group === 'observations' ? 1 : 0)),
    tasks: Math.max(0, stats.tasks - (story.feed_group === 'tasks' ? 1 : 0)),
  };
};

interface StoryFeed {
  items: StoryItem[];
  stats: StoryFeedStats;
  offset: number;
  hasMore: boolean;
}

const feedCache = createPageSnapshots<StoryFeed | null>(null);
const EMPTY_ITEMS: StoryItem[] = [];
const newReadPlan = () => ({ running: false, target: 0, refreshRequired: true });

export const MemoryStoryPage = () => {
  const { t, i18n } = useTranslation('app');
  const [activeFilter, setActiveFilter] = useState<StoryFilter>('all');
  const scope = JSON.stringify([activeFilter, i18n.language]);
  const [feed, setFeed] = usePageSnapshot(feedCache, scope);
  const items = feed?.items ?? EMPTY_ITEMS;
  const stats = feed?.stats ?? EMPTY_STATS;
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [detailId, setDetailId] = useState<string | null>(null);
  const detailStory = items.find(item => item.summary_id === detailId) ?? null;

  const beginRead = useRequestOwner(scope);
  const plan = useRef(newReadPlan());
  const fetchFeed = useCallback(async (action: 'refresh' | 'more' | 'retry' = 'refresh') => {
    const cached = feedCache.cache.peek(scope);
    const read = plan.current;
    if (action === 'more') {
      if (!cached?.hasMore) return;
      // Extend a refresh in progress. A superseding refresh inherits this target too.
      read.target = cached.offset + PAGE_SIZE;
    }
    setLoadingMore(read.target > 0);
    if (action === 'more' && read.running) return;
    // A failed refresh invalidates the append position until a complete snapshot is published.
    if (action === 'refresh') read.refreshRequired = true;
    const append = !read.refreshRequired;
    read.running = true;
    const isCurrent = beginRead('feed');
    setError(null);
    const rows = new Map((append ? cached?.items : undefined)?.map(item => [item.summary_id, item]));
    let offset = append && cached ? cached.offset : 0;
    const depth = Math.max(PAGE_SIZE, cached?.offset ?? 0);
    try {
      for (;;) {
        const payload = await memoryStoriesApi.list({
          limit: PAGE_SIZE, offset, surface: 'summary', group: groupForFilter(activeFilter),
        });
        if (!isCurrent()) return;
        for (const item of payload.items) rows.set(item.summary_id, item);
        // Server offsets count records even when adjacent pages overlap.
        offset += payload.items.length;
        const hasMore = payload.items.length > 0 && offset < payload.total;
        if (!hasMore || offset >= Math.max(depth, read.target)) {
          setFeed({ items: [...rows.values()], stats: payload.stats ?? EMPTY_STATS, offset, hasMore });
          read.refreshRequired = false;
          read.target = 0;
          setDetailId(current => current && rows.has(current) ? current : null);
          break;
        }
      }
    } catch (cause) {
      if (isCurrent()) {
        setError(t('memory.loadFailed', { message: cause instanceof Error ? cause.message : String(cause) }));
      }
    } finally {
      if (isCurrent()) {
        read.running = false;
        setLoadingMore(false);
      }
    }
  }, [activeFilter, beginRead, scope, t, setFeed]);

  useEffect(() => {
    plan.current = newReadPlan();
    setLoadingMore(false);
    setDetailId(null);
    void fetchFeed();
  }, [fetchFeed]);
  useCenterRefresh(() => fetchFeed(), ['memory']);

  const handleArchive = useCallback(async (story: StoryItem) => {
    const activePlan = plan.current;
    try {
      await memoryStoriesApi.review(story.summary_id, { review_state: 'archived' });
      setFeed(current => {
        const existing = current?.items.find(item => item.summary_id === story.summary_id);
        if (!current || !existing) return current;
        return {
          ...current,
          stats: decrementStatsForStory(current.stats, existing),
          items: current.items.map(item => item === existing ? { ...item, review_state: 'archived' } : item),
        };
      });
      if (activePlan === plan.current && activePlan.running) void fetchFeed();
    } catch (cause) {
      toast.error(t('memory.loadFailed', { message: cause instanceof Error ? cause.message : String(cause) }));
    }
  }, [fetchFeed, setFeed, t]);

  const summaryItems = useMemo(
    () => items.filter((story) => story.summary_feed_visible),
    [items]
  );

  const visibleBaseItems = useMemo(
    () => summaryItems.filter((story) => story.review_state !== 'archived'),
    [summaryItems]
  );

  const filteredItems = visibleBaseItems;

  const featuredStory = useMemo(
    () => (
      filteredItems.find((story) => story.featured_rank !== null && story.featured_rank !== undefined)
      || filteredItems[0]
      || null
    ),
    [filteredItems]
  );

  const featuredPeriod = featuredStory ? formatOverviewStoryPeriod(featuredStory, i18n.language) : '';

  const feedStories = useMemo(
    () => filteredItems.filter((story) => story.summary_id !== featuredStory?.summary_id),
    [featuredStory?.summary_id, filteredItems]
  );

  return (
    <MemoryPageFrame
      title={t('memory.stories.title')}
      description={t('memory.stories.subtitle')}
      hideHeader
      subToolbar={(
          <div role="group" aria-label={t('memory.stories.filters.label')} className="flex flex-wrap items-center gap-1">
            {FILTERS.map(({ id, labelKey }) => {
              const count = id === 'all' ? 0 : stats[id];
              return (
                <button key={id} type="button" aria-pressed={activeFilter === id} onClick={() => setActiveFilter(id)}
                  className={cn(
                    'inline-flex h-7 items-center gap-1.5 rounded-md px-2 text-xs text-[hsl(var(--memory-muted))] hover:text-[hsl(var(--memory-title))] focus-visible:ring-2 focus-visible:ring-ring',
                    activeFilter === id && 'bg-[hsl(var(--memory-accent-soft)/0.6)] font-medium text-[hsl(var(--memory-title))]',
                  )}>
                  {t(labelKey)}
                  {count > 0 && <span className="text-xs tabular-nums">{count}</span>}
                </button>
              );
            })}
          </div>
      )}
      contentClassName="pb-6"
    >
      <h1 className="sr-only">{t('memory.stories.title')}</h1>
      <section data-testid="memory-stories-feed" className="space-y-6">
        {error && <InlineLoadError message={error} onRetry={() => void fetchFeed('retry')} />}
        {!feed ? (
          !error && <PanelStatus loading className={MEMORY_EMPTY_PANEL_CLASS} message={t('memory.stories.loading')} />
        ) : (
          <>
            {filteredItems.length === 0 ? (
              <div className={MEMORY_EMPTY_PANEL_CLASS}>
                <p className="text-sm">{t('memory.stories.emptyBody')}</p>
              </div>
            ) : (
              <>
                {featuredStory ? (
                  <article
                    data-testid="memory-stories-featured"
                    className="rounded-r-xl border-l-2 border-[hsl(var(--memory-accent)/0.48)] bg-[hsl(var(--memory-accent-soft)/0.35)] px-6 py-7 sm:px-8 sm:py-8"
                  >
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-2 text-xs text-[hsl(var(--memory-muted))]">
                      <span className="inline-flex rounded-md bg-[hsl(var(--memory-accent-soft)/0.64)] px-2.5 py-1 font-medium text-[hsl(var(--memory-title))]">
                        {t(storyCategoryLabelKey(featuredStory), { defaultValue: featuredStory.summary_category })}
                      </span>
                      {featuredPeriod ? (
                        <span>{featuredPeriod}</span>
                      ) : null}
                      {featuredStory.evidence_event_count > 0 ? (
                        <span>{t('memory.stories.evidenceChip', { count: featuredStory.evidence_event_count })}</span>
                      ) : null}
                    </div>
                    <button
                      type="button"
                      onClick={() => setDetailId(featuredStory.summary_id)}
                      aria-label={t('memory.stories.actions.readFull')}
                      className="group mt-5 block w-full rounded-md text-left focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-[hsl(var(--memory-accent)/0.2)]"
                    >
                      <p
                        data-testid="memory-stories-featured-preview"
                        className="max-w-[760px] whitespace-pre-wrap font-editorial text-[1.15rem] font-normal leading-8 text-[hsl(var(--memory-title))]"
                      >
                        {storyPreviewText(featuredStory)}
                      </p>
                      <span className="mt-5 inline-flex items-center gap-1.5 text-sm font-medium text-[hsl(var(--memory-accent))] transition-colors group-hover:text-[hsl(var(--memory-title))]">
                        {t('memory.stories.actions.readFull')}
                        <ArrowRight className="h-4 w-4 transition-transform duration-200 group-hover:translate-x-0.5" aria-hidden="true" />
                      </span>
                    </button>
                  </article>
                ) : null}

                {feedStories.length > 0 ? (
                  <section data-testid="memory-stories-section-feed" className="space-y-2 pt-2">
                    <div className="flex items-center justify-between gap-3 px-2">
                      <h2 className="text-sm font-semibold text-[hsl(var(--memory-title))]">
                        {t('memory.stories.sections.feed')}
                      </h2>
                      <span className="text-xs text-[hsl(var(--memory-muted))]">
                        {t('memory.stories.sortHint')}
                      </span>
                    </div>
                    <div className="space-y-1">
                      {feedStories.map((story) => (
                        <StoryCard
                          key={story.summary_id}
                          story={story}
                          onArchive={() => void handleArchive(story)}
                          onOpenDetail={() => setDetailId(story.summary_id)}
                        />
                      ))}
                    </div>
                  </section>
                ) : null}
              </>
            )}
            <div className="flex justify-center pt-1">
              {feed.hasMore ? (
                <Button type="button" variant="outline" busy={loadingMore} onClick={() => void fetchFeed('more')}>
                  {loadingMore ? t('memory.stories.pagination.loading') : t('memory.stories.pagination.loadMore')}
                </Button>
              ) : filteredItems.length > 0 ? (
                <span className="text-xs text-[hsl(var(--memory-muted))]">
                  {t('memory.stories.pagination.end')}
                </span>
              ) : null}
            </div>
          </>
        )}
      </section>

      <StoryDetailRail
        story={detailStory}
        onClose={() => setDetailId(null)}
      />
    </MemoryPageFrame>
  );
};

export default MemoryStoryPage;
