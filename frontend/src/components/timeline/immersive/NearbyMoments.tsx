import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowRight } from 'lucide-react';
import { historyApi, type HistoryEvent, type HistoryWindow } from '@/api/modules/timelineHistory';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import { cn } from '@/lib/utils';
import { isCalendarSource, labelForSource, observationLabel, SourceIcon } from './SourceIcon';
import { formatClock, readableText } from './scene-presentation';
import { RecordCaption } from '../RecordCaption';

interface Props {
  original: string;
  onAround: (id: string) => void;
  onFocusMoment?: (timestamp: number, eventId: string) => void;
}

/** A small reading window. Moving its center never adds a record to a selection. */
export function NearbyMoments({ original, onAround, onFocusMoment }: Props) {
  const { t, i18n } = useTranslation('app');
  const [center, setCenter] = useState(original);
  const [page, setPage] = useState<HistoryWindow | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const begin = useRequestOwner(center);
  const focused = useRef<HTMLButtonElement>(null);
  const moved = useRef(false);
  const initialDay = useRef<string>();
  useTimelineInvalidation(() => {
    begin('nearby');
    setPage(null);
    setFailed(true);
  });
  useEffect(() => {
    const current = begin('nearby');
    setPage(null);
    setFailed(false);
    void historyApi.around(center, {limit: 3}).then(result => {
      if (!current()) return;
      initialDay.current ??= new Date(result.anchor.timestamp * 1000).toDateString();
      setPage(result);
    }).catch(() => {
      if (current()) setFailed(true);
    });
  }, [begin, center, attempt]);
  useEffect(() => {
    if (page && moved.current) {
      moved.current = false;
      onFocusMoment?.(page.anchor.timestamp, page.anchor.event_id);
      focused.current?.focus({preventScroll: true});
      focused.current?.scrollIntoView?.({block: 'nearest'});
    }
  }, [onFocusMoment, page]);

  const move = (record: HistoryEvent) => {
    moved.current = true;
    setCenter(record.event_id);
  };
  const renderMoment = (record: HistoryEvent) => {
    const active = record.event_id === center;
    const title = readableText(record.title) || readableText(record.summary) || readableText(record.content)
      || labelForSource(record.source_type, t);
    const source = observationLabel(record.source_type, record.timestamp, t);
    const date = new Date(record.timestamp * 1000);
    const correction = record.correction_status === 'uncorrected' ? '' : t(`timeline.find.${record.correction_status}`);
    return <button key={record.event_id} type="button" ref={active ? focused : undefined}
      aria-current={active ? 'true' : undefined}
      onClick={() => active ? onAround(record.event_id) : move(record)}
      className={cn('grid w-full grid-cols-[auto_16px_minmax(0,1fr)] items-baseline gap-x-2 rounded-md px-2 py-2 text-left text-sm hover:bg-muted/55 focus-visible:outline-hidden focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring',
        active && 'bg-primary/8 font-medium text-primary')}>
      <time className="text-xs tabular-nums">
        {date.toDateString() !== initialDay.current &&
          <span className="block">{date.toLocaleDateString(i18n.language, {month: 'short', day: 'numeric'})}</span>}
        {formatClock(record.timestamp)}
      </time>
      <SourceIcon sourceType={record.source_type} className="relative top-0.5 size-3.5"/>
      <span className="min-w-0 wrap-anywhere">
        <span className="line-clamp-2 leading-5"><RecordCaption title={title} compact={record.compact_title}/></span>
        <span className={isCalendarSource(record.source_type) ? 'text-xs text-muted-foreground' : 'sr-only'}>{source}</span>
        {correction && <span className="block text-xs text-muted-foreground">{correction}</span>}
        <span className="sr-only">{t(active ? 'timeline.readDay.read' : 'timeline.find.around')}</span>
      </span>
    </button>;
  };
  return <section className="mt-5 border-t border-border/60 pt-4" aria-label={t('timeline.find.around')}>
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h3 className="text-sm font-medium">{t('timeline.find.around')}</h3>
      {center !== original && <button type="button" onClick={() => {
        moved.current = true;
        setCenter(original);
      }} className="rounded-sm text-xs text-primary hover:underline">{t('timeline.readDay.back')}</button>}
    </div>
    {failed ? <div role="alert" className="mt-3 text-sm text-muted-foreground">
      {t('timeline.readDay.aroundFailed')}
      <button type="button" onClick={() => setAttempt(value => value + 1)} className="ms-2 text-primary hover:underline">{t('timeline.review.retry')}</button>
    </div> : page && page.anchor.event_id === center ? <>
      {page.coverage === 'partial' && <p role="status" className="mt-2 text-xs text-muted-foreground">{t('timeline.find.partial')}</p>}
      {page.before.length || page.after.length || center !== original || page.anchor.correction_status !== 'uncorrected' ? <>
        <p className="my-2 text-xs leading-5 text-muted-foreground">{t('timeline.readDay.compare')}</p>
        {page.before.map(renderMoment)}
        {renderMoment(page.anchor)}
        {page.after.map(renderMoment)}
      </> : page.coverage === 'complete' && <p className="mt-2 text-xs text-muted-foreground">{t('timeline.readDay.none')}</p>}
      <button type="button" onClick={() => onAround(center)}
        className="mt-2 inline-flex items-center gap-1 rounded-sm py-1 text-[13px] text-primary hover:underline">
        {t('timeline.readDay.more')}<ArrowRight aria-hidden className="size-3.5"/>
      </button>
    </> : <p role="status" className="mt-2 text-sm text-muted-foreground">{t('common.loading')}</p>}
  </section>;
}
