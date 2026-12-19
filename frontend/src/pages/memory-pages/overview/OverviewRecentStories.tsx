import { ChevronRight } from 'lucide-react';
import { Link } from 'react-router';
import { useTranslation } from 'react-i18next';
import type { StoryItem } from '@/api/modules/memoryStories';
import { formatOverviewStoryPeriod, sanitizeMemoryText, storyDisplayTitle } from './overviewModel';

export function OverviewRecentStories({ stories }: { stories: StoryItem[] }) {
  const { t, i18n } = useTranslation('app');
  const [leadStory, ...olderStories] = stories;
  if (!leadStory) return null;
  const leadPeriod = formatOverviewStoryPeriod(leadStory, i18n.language);

  return (
    <section className="space-y-3.5">
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-lg font-semibold tracking-[-0.015em] text-[hsl(var(--memory-title))]">
          {t('memory.overview.sections.recent')}
        </h2>
        <Link to="/memory/stories" className="inline-flex items-center gap-1 text-xs font-medium text-[hsl(var(--memory-muted))] transition-colors hover:text-[hsl(var(--memory-title))]">
          {t('memory.overview.actions.viewAllStories')}
          <ChevronRight className="h-3.5 w-3.5" aria-hidden="true" />
        </Link>
      </div>
      <Link to="/memory/stories" data-testid="memory-overview-lead-story"
        className="group block rounded-r-xl border-l-2 border-[hsl(var(--memory-accent)/0.48)] bg-[hsl(var(--memory-accent-soft)/0.32)] px-5 py-4 transition-colors hover:bg-[hsl(var(--memory-accent-soft)/0.48)] dark:border-primary dark:focus-visible:outline-ring">
        <div className="flex flex-wrap items-center gap-2 text-xs text-[hsl(var(--memory-muted))]">
          <span className="inline-flex rounded-md bg-[hsl(var(--memory-accent-soft)/0.68)] px-2 py-0.5 font-medium text-[hsl(var(--memory-title))] dark:text-primary">
            {storyDisplayTitle(leadStory, t)}
          </span>
          {leadPeriod && <span>{leadPeriod}</span>}
        </div>
        <p className="mt-2.5 line-clamp-3 text-[14.5px] leading-7 text-[hsl(var(--memory-title))]">
          {sanitizeMemoryText(leadStory.preview_text || leadStory.content, t)}
        </p>
      </Link>
      {olderStories.length > 0 && (
        <div className="divide-y divide-[hsl(var(--memory-divider)/0.34)] rounded-xl border border-[hsl(var(--memory-border)/0.55)] bg-[hsl(var(--memory-panel))] px-4">
          {olderStories.slice(0, 3).map((story) => (
            <Link key={story.summary_id} to="/memory/stories" className="block py-3 transition-opacity hover:opacity-85">
              <div className="flex flex-wrap items-baseline gap-2">
                <span className="text-sm font-medium text-[hsl(var(--memory-title))]">{storyDisplayTitle(story, t)}</span>
                <span className="text-xs text-[hsl(var(--memory-muted))]">{formatOverviewStoryPeriod(story, i18n.language)}</span>
              </div>
              <p className="mt-1 line-clamp-2 text-sm leading-6 text-[hsl(var(--memory-body))]">
                {sanitizeMemoryText(story.preview_text || story.content, t)}
              </p>
            </Link>
          ))}
        </div>
      )}
    </section>
  );
}
