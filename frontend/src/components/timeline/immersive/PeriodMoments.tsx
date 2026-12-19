import { ChevronRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { TimelinePeriodReview, TimelineStandoutItem } from '@/api/modules/timeline';
import type { Suggestion } from '@/api/modules/timelineExperiences';
import { cn } from '@/lib/utils';
import { formatClock, readableText } from './scene-presentation';
import { isCalendarSource, observationLabel, SourceIcon } from './SourceIcon';

type Reading = TimelinePeriodReview['reading'];
type Moment = NonNullable<Reading['detail']>;
type Open = (timestamp: number, eventId: string) => void;

function formatDate(timestamp: number, language: string) {
  return new Date(timestamp * 1000).toLocaleDateString(language, {month: 'short', day: 'numeric'});
}

function MomentRow({ item, id, anchor, heading, onOpen }: {
  item: Omit<Moment, 'chapter'> & { chapter?: string };
  id: string;
  anchor?: boolean;
  heading?: string;
  onOpen?: Open;
}) {
  const { t, i18n } = useTranslation('app');
  const date = formatDate(item.timestamp, i18n.language);
  const time = formatClock(item.timestamp);
  const source = observationLabel(item.source, item.timestamp, t);
  return <button type="button" id={id}
    aria-label={t('timeline.readPeriod.open', { date, time, source, title: item.title })}
    onClick={() => onOpen?.(item.timestamp, item.event_id)}
    className={cn(
      'group grid w-full min-w-0 grid-cols-[1rem_minmax(0,1fr)_auto] items-start gap-x-2.5 rounded-md px-2 py-2.5 text-left text-sm leading-6 transition-colors hover:bg-muted/60 focus-visible:ring-2 focus-visible:ring-ring',
      anchor && 'bg-primary/8 font-medium text-primary hover:bg-primary/12',
    )}>
    <span title={source} className="mt-1"><SourceIcon sourceType={item.source} className="h-4 w-4"/></span>
    <span className="min-w-0 wrap-anywhere">
      <time className="mr-2 inline-block text-xs tabular-nums text-muted-foreground">{anchor === undefined ? date + ' · ' : ''}{time}</time>
      {isCalendarSource(item.source) && heading !== item.title && <span className="mr-2 text-xs text-muted-foreground">{source}</span>}
      {item.chapter && item.chapter !== heading && <span className="mr-2 font-medium text-primary">{item.chapter}</span>}
      {heading === item.title ? source : item.title}
    </span>
    <ChevronRight aria-hidden className="mt-1 h-4 w-4 text-muted-foreground/65 group-hover:text-primary dark:text-muted-foreground" />
  </button>;
}

export function PeriodMoments({reading, monthly, onOpenMoment, onOpenExperience}: {
  reading?: Reading;
  monthly: boolean;
  onOpenMoment?: Open;
  onOpenExperience?: (experienceId: string, eventId?: string) => void;
}) {
  const {t} = useTranslation('app');
  const stories = reading?.stories ?? [];
  const detail = reading?.detail;
  return <>
    {stories.length > 0 && <section className="mb-7">
      <h2 className="mb-1 text-[13px] font-medium text-muted-foreground">
        {t(monthly ? 'timeline.readPeriod.monthStories' : 'timeline.readPeriod.weekStories')}
      </h2>
      <div className="divide-y divide-border/60">{stories.map(story =>
        <article key={story.experience_id} className="py-2">
          <h3><button type="button" id={`review-story-${story.experience_id}`}
            aria-label={t('timeline.readPeriod.story', {title: story.title})}
            onClick={() => onOpenExperience?.(story.experience_id, story.moments[story.moments.length - 1].event_id)}
            className="mb-2 flex max-w-full items-center gap-1.5 rounded-sm text-left text-lg font-semibold leading-snug wrap-anywhere hover:text-primary focus-visible:ring-2 focus-visible:ring-ring">
            {story.title}<ChevronRight aria-hidden className="h-4 w-4 shrink-0 text-primary" />
          </button></h3>
          <div className="ml-1 border-l-2 border-primary/25 pl-2">
            {story.moments.map(row => <MomentRow key={row.event_id} id={`review-member-${story.experience_id}-${row.event_id}`}
              item={row} heading={story.title} onOpen={onOpenMoment}/>)}
          </div>
        </article>)}</div>
    </section>}
    {detail && <section className="mb-7 rounded-lg bg-primary/[0.045] px-2 pb-1 pt-3">
      <h2 className="px-2 text-[13px] font-medium text-primary">
        {t(monthly ? 'timeline.readPeriod.monthDetails' : 'timeline.readPeriod.weekDetails')}
      </h2>
      <MomentRow item={detail} id={`review-detail-${detail.event_id}`} onOpen={onOpenMoment}/>
    </section>}
  </>;
}

export function PeriodComparison({ match, onOpen }: {match: Suggestion; onOpen?: Open}) {
  const {t, i18n} = useTranslation('app');
  const windows = match.comparison;
  if (!windows) return null;
  const headline = windows[1].records.find(row => row.event_id === windows[1].anchor_id)?.title;
  const description = t(`timeline.readPeriod.compare.${match.reason}`);
  return <section className="mt-8" aria-label={description}>
    <p className="mb-1.5 text-[13px] font-medium text-muted-foreground">{description}</p>
    <h2 className="text-lg font-semibold leading-snug wrap-anywhere">{headline}</h2>
    <div className="mt-4 grid grid-cols-[repeat(auto-fit,minmax(min(100%,20rem),1fr))] gap-x-7 gap-y-4">
      {windows.map(day => <div key={day.anchor_id} className="min-w-0 border-t border-border/70 pt-2">
        <h3 className="mb-1 px-2 text-sm font-medium">{formatDate(day.records[0].timestamp, i18n.language)}</h3>
        {day.records.map(row => <MomentRow key={row.event_id} item={row} anchor={day.anchor_id === row.event_id}
          heading={day.anchor_id === row.event_id ? headline : undefined}
          onOpen={onOpen} id={`review-comparison-${day.anchor_id}-${row.event_id}`}/>)}
      </div>)}
    </div>
    {windows.some(day => day.records.length > 1) &&
      <p className="mt-2 text-xs leading-5 text-muted-foreground">{t('timeline.readPeriod.adjacent')}</p>}
  </section>;
}

export function PeriodHighlights({reading, items, onSelect}: {
  reading?: Reading;
  items: TimelineStandoutItem[];
  onSelect?: (item: TimelineStandoutItem) => void;
}) {
  const {t, i18n} = useTranslation('app');
  const seen = new Set(reading?.stories.flatMap(story => [story.title, ...story.moments.map(row => row.title)]));
  if (reading?.detail) seen.add(reading.detail.title);
  const highlights = [];
  for (const item of items) {
    // Standouts come from a separate episode endpoint with unabridged user labels.
    const title = readableText(item.title).replace(/(?:https?:\/\/|www\.)[^\s<>，。！？、]+|[\w.+%'-]+@[\w.-]+/gi, '…');
    if (!/[\p{L}\p{N}]/u.test(title) || seen.has(title)) continue;
    seen.add(title);
    highlights.push({item, title});
    if (highlights.length === 3) break;
  }
  if (!highlights.length) return null;
  return <section aria-label={t('timeline.period.highlights')} className="mt-7">
    <h2 className="mb-2 text-[13px] font-medium text-muted-foreground">{t('timeline.period.highlights')}</h2>
    <div className="divide-y divide-border/55 border-y border-border/55">{highlights.map(({item, title}) =>
      <button key={item.episode_id} type="button" id={`review-standout-${item.episode_id}`}
        onClick={() => onSelect?.(item)}
        className="flex w-full items-center gap-4 rounded-md px-2 py-2.5 text-left hover:bg-muted/40 focus-visible:ring-2 focus-visible:ring-ring">
        <span className="w-[76px] shrink-0 text-xs tabular-nums text-muted-foreground">{formatDate(item.start, i18n.language)}</span>
        <span className="line-clamp-2 min-w-0 flex-1 text-sm wrap-anywhere">{title}</span>
        <ChevronRight aria-hidden className="h-3.5 w-3.5 shrink-0 text-muted-foreground"/>
      </button>)}</div>
  </section>;
}
