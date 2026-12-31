import { useState } from 'react';
import { BookOpen, Feather, SlidersHorizontal } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { AlbumItem } from '@/api/modules/timelineAlbum';
import { Button } from '@/components/ui/button';
import { getCurrentPeriodStart } from '@/domain/timeline/calendarWindow';
import { useTimelineInvalidation } from '@/hooks/useTimelineInvalidation';
import { ReviewDatePicker } from '../immersive/ReviewDatePicker';
import { AlbumClips, type ReadingActions } from './AlbumClips';
import { AlbumOptions } from './AlbumOptions';
import { BlindReading } from './BlindReading';
import { MonthCalendar } from './MonthCalendar';
import { ReviewReader, type ReviewNavigation } from './ReviewReader';
import { useMonthlyReading, type AlbumSession } from './useMonthlyReading';

interface Props extends AlbumSession, Omit<ReadingActions, 'onMoment'>, ReviewNavigation {
  heading: string;
  onRecent: () => void;
  onCalendar: () => void;
  onOrganize: (ids:string[]) => void;
  onAddNote: () => void;
  onFind: () => void;
  onTrial: (month:string) => void;
  onAll: () => void;
}

export function MonthReader(props: Props) {
  const {start, end, heading, onAddNote, onDay, onWeek} = props;
  const importsOnly = !!props.importJobId;
  const {t} = useTranslation('app');
  const [detailed, setDetailed] = useState<boolean | ReviewNavigation['bookmark']>(() => {
    const original = props.bookmark?.period;
    return !importsOnly && original && original.start === start && original.end === end &&
      original.timezone === props.timezone && original.recent_through === props.recentThrough
      ? props.bookmark : false;
  });
  useTimelineInvalidation(() => setDetailed(false), {includePlugins:true});
  const {
    arranging, arrange, pending, problem, initial, accounts, photos, confirm, local, reading, omitting, less,
  } = useMonthlyReading(props);
  const busy = !!pending;
  const view = reading?.view;
  const items = view?.items ?? [];
  const comparing = reading?.kind === 'compare';
  const selectedDays = new Set((comparing || arranging ? [] : items)
    .flatMap(item => item.cue ? [item.timestamp,item.cue.link.last.timestamp] : [item.timestamp])
    .map(stamp => getCurrentPeriodStart('day',new Date(stamp * 1000))));
  const show = (rows:AlbumItem[], bridge:boolean) => <AlbumClips {...props}
    photos={photos} items={rows} less={less} disabled={omitting} allowBridge={bridge}/>;
  const onlyWork = items.length && items.every(row => /^(git|git_activity|github_activity|browser|.*_history|calendar|apple_calendar)$/.test(row.source));
  const title = importsOnly ? 'timeline.album.imported' : props.recentThrough ? 'timeline.album.recentMoments' : items.length < 3 ? 'timeline.album.few' :
    onlyWork ? 'timeline.album.activity' : 'timeline.album.moments';

  return <article className="mx-auto w-full max-w-[840px] px-5 pb-16 pt-7 text-foreground sm:px-10" aria-busy={busy}>
    {!importsOnly && <div className="mb-4 inline-flex gap-0.5 rounded-lg bg-muted/70 p-0.5 text-xs text-muted-foreground">
      <button type="button" aria-pressed={!!props.recentThrough}
        onClick={props.onRecent} className="rounded-md px-3 py-1.5 hover:text-foreground aria-pressed:bg-background aria-pressed:text-foreground aria-pressed:shadow-sm">
        {t('timeline.album.recentDays')}
      </button>
      <button type="button" aria-pressed={!props.recentThrough}
        onClick={props.onCalendar} className="rounded-md px-3 py-1.5 hover:text-foreground aria-pressed:bg-background aria-pressed:text-foreground aria-pressed:shadow-sm">
        {t('timeline.album.calendarMonth')}
      </button>
    </div>}
    <header className="mb-6 flex flex-wrap items-center justify-between gap-3">
      <ReviewDatePicker dateLabel={heading}/>
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" size="sm" variant="ghost" onClick={onAddNote}>
          <Feather className="size-4"/>{t('timeline.review.addNote')}
        </Button>
        {!detailed && !arranging && <Button type="button" variant="outline" size="sm" disabled={busy} onClick={arrange}
          title={t('timeline.book.quickSettings')}
          aria-label={t(props.recentThrough ? 'timeline.album.recentArrange' : 'timeline.album.arrange')}>
          <SlidersHorizontal className="size-4"/>{importsOnly && t('timeline.album.arrange')}
        </Button>}
        {!importsOnly && !arranging && !detailed && !comparing && <Button type="button" size="sm" disabled={pending === 'model'}
          onClick={() => setDetailed(true)}>
          <BookOpen className="size-4"/>{t('timeline.book.start')}
        </Button>}
      </div>
    </header>

    {detailed && !importsOnly ? <ReviewReader {...props} disabled={omitting}
      bookmark={typeof detailed === 'object' ? detailed : undefined}
      onClose={() => setDetailed(false)} onLess={id => {setDetailed(false); less(id);}}/> : <>
    {importsOnly && <p className="mb-4 text-sm text-muted-foreground">
      {t('timeline.album.importScope')}{' '}
      <button type="button" onClick={props.onAll} className="text-primary hover:underline">{t('timeline.album.allMonth')}</button>
    </p>}
    {arranging ? <AlbumOptions {...props} initial={initial} accounts={accounts} photos={photos} onCancel={local} onConfirm={confirm}/> :
      busy ? <div className="flex flex-wrap items-center gap-3 py-6 text-sm text-muted-foreground">
        <p role="status">{t(pending === 'model' ? 'timeline.album.selecting' : 'timeline.loading')}</p>
        {pending === 'model' && <Button type="button" variant="outline" size="sm" onClick={local}>
          {t('timeline.album.stop')}
        </Button>}
      </div> :
      problem ? <div role="alert" className="flex flex-wrap items-center gap-3 py-6 text-sm">
        {t(problem === 'model' ? 'timeline.album.modelFailed' : 'timeline.period.loadError')}
        <Button size="sm" variant="outline" onClick={local}>{t(problem === 'model' ? 'timeline.album.local' : 'timeline.review.retry')}</Button>
      </div> :
      view && <>
        {view.partial && <p className="mb-4 text-[13px] text-muted-foreground" role="status">{t('timeline.find.partial')}</p>}
        {reading.order && view.comparison ?
          <BlindReading model={items} rules={view.comparison} order={reading.order}>{show}</BlindReading> :
          <>
            <div className="flex flex-wrap items-center gap-3 text-[13px] text-muted-foreground">
              {!!items.length && <h2>{t(title)}</h2>}
              {reading.kind === 'select' && <span>{t('timeline.album.modelPick')}</span>}
              {reading.kind === 'select' && <button type="button" className="underline" onClick={local}>{t('timeline.album.local')}</button>}
            </div>
            {items.length ? show(items,false) : <p className="max-w-prose py-5 leading-7 text-muted-foreground">
              {t(reading.kind === 'read' ? 'timeline.album.empty' : 'timeline.album.noPick')}
            </p>}
          </>}
      </>}
    {!arranging && !importsOnly && <button type="button" className="mt-3 text-sm text-primary hover:underline" onClick={props.onFind}>
      {t(props.recentThrough ? 'timeline.album.recentFind' : 'timeline.album.find')}
    </button>}
    <MonthCalendar start={start} end={end} moments={selectedDays} onWeek={onWeek} onDay={onDay}/>
    </>}
  </article>;
}
