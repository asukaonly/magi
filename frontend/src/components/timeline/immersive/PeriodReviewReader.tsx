import type { CalendarReturn } from '../experiences/navigation';
import { Suggestions } from '../experiences/Suggestions';
import { PeriodComparison, PeriodHighlights, PeriodMoments } from './PeriodMoments';
import { ChevronRight, Feather, Image } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { TimelinePeriodReview, TimelineReviewPeriod, TimelineStandoutItem, TimelineViewportResponse } from '@/api/modules/timeline';
import { ProtectedImage } from '@/components/media/ProtectedImage';
import { cn } from '@/lib/utils';
import { readableText } from './scene-presentation';
import { SourceIcon, labelForSource } from './SourceIcon';
import { ReviewDatePicker } from './ReviewDatePicker';

interface Props {
  viewport: TimelineViewportResponse;
  calendar?: CalendarReturn;
  scale: 'week' | 'month';
  dateLabel: string;
  onOpenMoment?: (timestamp: number, eventId: string) => void;
  onOpenExperience?: (experienceId: string, eventId?: string) => void;
  onSelectPeriod?: (period: TimelineReviewPeriod) => void;
  onAddNote?: () => void;
  onOpenCover?: () => void;
  coverUrl?: string | null;
  standoutItems?: TimelineStandoutItem[];
  onSelectStandout?: (item: TimelineStandoutItem) => void;
  selectedTopic: string;
  onSelectTopic: (topic: string) => void;
}

export function PeriodReviewReader({
  viewport, calendar, scale, dateLabel, onSelectPeriod, onAddNote, onOpenCover, coverUrl,
  standoutItems = [], onSelectStandout, onOpenMoment, onOpenExperience, selectedTopic, onSelectTopic,
}: Props) {
  const { t, i18n } = useTranslation('app');
  const locale = i18n.resolvedLanguage || i18n.language;
  const review = viewport.period_review;
  const topics = review?.topics ?? [];
  const now = Date.now() / 1000;
  const dayStarts = new Set(review?.periods.filter(period => period.start <= now).map(period => period.start));
  const canFilter = (topic: TimelinePeriodReview['topics'][number]) => topic.period_starts.some(start => dayStarts.has(start));
  const selected = topics.find(topic => topic.topic_id === selectedTopic && canFilter(topic));
  const periods = (review?.periods ?? []).filter(period =>
    period.start <= now && (!selected || selected.period_starts.includes(period.start)));
  const hasRecords = Boolean(viewport.summary.event_count);
  const filtered = Boolean(viewport.viewport.query?.trim());
  const monthly = scale === 'month';
  const date = (timestamp: number, weekday = false) => new Date(timestamp * 1000).toLocaleDateString(locale, { month: 'numeric', day: 'numeric', ...(weekday ? { weekday: 'short' } : {}) });
  const summary = readableText(viewport.overview.essence_prose || viewport.overview.summary);
  const reading = <>
    {!selected && !filtered && hasRecords && <PeriodMoments reading={review?.reading} monthly={monthly}
      onOpenMoment={onOpenMoment} onOpenExperience={onOpenExperience}/>}
    {topics.length > 0 ? <section className="mb-7" aria-label={t('timeline.period.topics')}>
      <h2 className="mb-3 text-[13px] font-medium text-muted-foreground">{t(scale === 'week' ? 'timeline.period.weekTopics' : 'timeline.period.topics')}</h2>
      <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,14rem),1fr))] gap-4">
        {topics.map(topic => {
          const content = <>
            <span className="block text-[16px] font-medium leading-6 wrap-anywhere">{topic.title}</span>
            {topic.summary && <span className="mt-1.5 line-clamp-2 text-[13px] leading-5 text-muted-foreground">{topic.summary}</span>}
            {topic.source_types.length > 0 && <span className="mt-3 flex gap-1.5"><Sources sources={topic.source_types} /></span>}
          </>;
          const base = 'min-w-0 border-t-2 border-border/65 px-1 py-3 text-left';
          if (!canFilter(topic)) return <div key={topic.topic_id} className={base}>{content}</div>;
          const pressed = selected?.topic_id === topic.topic_id;
          return <button key={topic.topic_id} type="button" aria-pressed={pressed}
            onClick={() => onSelectTopic(pressed ? '' : topic.topic_id)}
            className={cn(base, 'transition-colors hover:bg-muted/40 focus-visible:ring-2 focus-visible:ring-ring',
              pressed && 'border-primary/65 bg-muted/40')}>
            {content}
          </button>;
        })}
      </div>
    </section> : null}
    {(hasRecords || selected) && <section aria-label={t(scale === 'month' ? 'timeline.period.weeks' : 'timeline.period.days')}>
      <div className="mb-2 flex items-center justify-between gap-3">
        <h2 className="text-[13px] font-medium text-muted-foreground">{selected ? `${selected.title} · ` : ''}{t(scale === 'month' ? 'timeline.period.weeks' : 'timeline.period.days')}</h2>
        {selected ? <button type="button" onClick={() => onSelectTopic('')} className="text-[12px] text-muted-foreground underline underline-offset-4">{t('timeline.period.showAll')}</button> : null}
      </div>
      <div className="divide-y divide-border/55 border-y border-border/55">
        {periods.map(period => <button key={period.start} id={`review-period-${period.target_start}`} type="button" onClick={() => onSelectPeriod?.(period)}
          className="grid w-full grid-cols-[90px_minmax(0,1fr)_14px] items-center gap-3 rounded-md px-1.5 py-3 text-left hover:bg-muted/40 focus-visible:ring-2 focus-visible:ring-ring sm:grid-cols-[118px_minmax(0,1fr)_72px_14px]">
          <span className="text-[12px] leading-5 tabular-nums text-muted-foreground">{scale === 'week' ? date(period.start, true) : `${date(period.start)}–${period.end > now ? t('timeline.readPeriod.toToday') : date(period.end - 1)}`}</span>
          <span className={cn('line-clamp-2 text-[14px] leading-6 wrap-anywhere', !period.event_count && 'text-muted-foreground')}>
            {period.summary || (period.event_count ? t('timeline.period.recordedSources', { sources: period.source_types.slice(0, 3).map(source => labelForSource(source, t)).join('、') }) : t('timeline.period.noRecords'))}
          </span>
          <span className="hidden justify-end gap-1.5 sm:flex"><Sources sources={period.source_types.slice(0, 3)} /></span>
          <ChevronRight className="h-3.5 w-3.5 text-muted-foreground" aria-hidden="true" />
        </button>)}
      </div>
    </section>}
  </>;
  return <div className="mx-auto w-full max-w-[960px] px-5 py-7 text-foreground sm:px-8 lg:px-10" data-testid="period-review">
    <header className="mb-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <ReviewDatePicker dateLabel={dateLabel} />
        <div className="flex items-center gap-2 text-muted-foreground">
          {onAddNote ? <button type="button" onClick={onAddNote} className="inline-flex items-center gap-1.5 rounded-md px-2 py-1.5 text-[13px] hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring"><Feather className="h-4 w-4" />{t('timeline.review.addNote')}</button> : null}
          {onOpenCover ? <button type="button" onClick={onOpenCover} aria-label={t('timeline.cover.open')} className="flex h-8 w-8 items-center justify-center overflow-hidden rounded-md hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring">{coverUrl ? <ProtectedImage data-testid="timeline-period-cover" src={coverUrl} alt="" className="h-full w-full object-cover" /> : <Image className="h-4 w-4" />}</button> : null}
        </div>
      </div>
      {summary && summary !== topics.map(topic => topic.title).join(' · ') ? <p className="mt-3 max-w-[860px] text-[15px] leading-7 wrap-anywhere">{summary}</p> : null}
      {!hasRecords && <p className="mt-3 text-sm text-muted-foreground">{t('timeline.period.empty')}</p>}
    </header>
    {reading}
    {/* Late episode and suggestion responses must not move the calendar under the pointer. */}
    {!selected && !filtered && hasRecords && <PeriodHighlights reading={review?.reading}
      items={standoutItems.filter(item => item.start >= viewport.viewport.start && item.start < viewport.viewport.end && item.start <= now)}
      onSelect={onSelectStandout}/>}
    {calendar && !selected && !filtered && hasRecords &&
      <Suggestions calendar={calendar} range={{ start: viewport.viewport.start, end: viewport.viewport.end, timezone: calendar.timezone }}>
        {match => match && <PeriodComparison match={match} onOpen={onOpenMoment}/>}
      </Suggestions>}
  </div>;
}

function Sources({ sources }: { sources: string[] }) {
  return <>{sources.map(source => <SourceIcon key={source} sourceType={source} className="h-[18px] w-[18px] shrink-0" />)}</>;
}
