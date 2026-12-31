import { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Bookmark, BookOpen, Check, ChevronLeft, Settings2 } from 'lucide-react';
import { closedMonth, type ReviewView, type ReviewWindow } from '@/api/modules/timelineReview';
import { Button } from '@/components/ui/button';
import { LoadingSpinner } from '@/components/ui/loading-spinner';
import { getCurrentPeriodStart, monthKeyForDate } from '@/domain/timeline/calendarWindow';
import { MonthCalendar, type MonthWindow } from './MonthCalendar';
import { ReviewPassages, type PassageActions } from './ReviewPassages';
import { ReviewSources } from './ReviewSources';
import { useReviewReading, type ReviewBookmark } from './useReviewReading';

export interface ReviewNavigation {
  bookmark?: ReviewBookmark;
  onDay: (timestamp:number, bookmark?: ReviewBookmark) => void;
  onWeek: (timestamp:number, bookmark?: ReviewBookmark) => void;
  onMoment: (timestamp:number, id:string, bookmark?: ReviewBookmark) => void;
}

interface Props extends MonthWindow, Omit<PassageActions, 'onMoment'>, ReviewNavigation {
  recentThrough?: string;
  onClose: () => void;
  onFind: () => void;
}

function Coverage({view}: {view: ReviewView}) {
  const {t} = useTranslation('app');
  return <details className="mt-5 text-xs leading-6 text-muted-foreground">
    <summary className="w-fit cursor-pointer hover:text-foreground">{t('timeline.book.coverage')}</summary>
    <ul className="mt-1">
      {view.coverage.map(row => <li key={row.family}>
        {t('timeline.book.counts',{source:t('timeline.book.family.'+row.family),all:row.readable,n:row.shareable})}
        {!!row.missing_metadata && <> · {t('timeline.book.gaps',{n:row.missing_metadata})}</>}
        {row.partial && <> · {t('timeline.find.partial')}</>}
      </li>)}
    </ul>
  </details>;
}

function ConfirmButton({action, onConfirm, disabled}: {
  action:'replace' | 'remove'; onConfirm: () => void; disabled: boolean;
}) {
  const {t} = useTranslation('app');
  const [confirm, setConfirm] = useState(false);
  return confirm ? <div className="flex flex-wrap items-center gap-2 text-sm" role="group">
    <span>{t('timeline.book.confirm.'+action)}</span>
    <Button variant="outline" size="sm" disabled={disabled} onClick={() => setConfirm(false)}>{t('timeline.seal.cancel')}</Button>
    <Button size="sm" variant={action === 'remove' ? 'destructive' : 'default'} disabled={disabled}
      onClick={() => {setConfirm(false); onConfirm();}}>{t('timeline.book.'+action)}</Button>
  </div> : <button type="button" className="py-1.5 text-sm text-muted-foreground hover:text-foreground hover:underline"
    disabled={disabled} onClick={() => setConfirm(true)}>{t('timeline.book.'+action)}</button>;
}

export function ReviewReader(props: Props) {
  const {start,end,timezone,recentThrough,onClose,onDay,onWeek,onFind} = props;
  const {t} = useTranslation('app');
  const period = useMemo<ReviewWindow>(() => ({
    start, end, timezone, ...(recentThrough ? {recent_through:recentThrough} : {month:monthKeyForDate(start)}),
  }), [start,end,timezone,recentThrough]);
  const {reading,pending,error,scope,setScope,run,choose,edition,statusFailed,retry} = useReviewReading(period,props.bookmark);
  const bookmark = reading?.bookmark;
  const view = reading?.view;
  const writing = pending === 'save' || pending === 'remove';
  const days = new Set(view?.passages.flat().map(row => getCurrentPeriodStart('day',new Date(row.timestamp*1000))));
  const savedNames = (edition?.share.length ? edition.share : edition?.read)
    ?.map(key => t('timeline.book.family.'+key)).join(' · ');

  return <>
    <div className="mb-6 flex flex-wrap items-center justify-between gap-2 border-b border-border/70 pb-3 text-[13px]">
      <button type="button" disabled={writing} onClick={onClose} className="inline-flex items-center gap-1 text-muted-foreground hover:text-foreground">
        <ChevronLeft className="size-4"/>{t('timeline.book.back')}
      </button>
      {reading && <button type="button" className="inline-flex items-center gap-1.5 text-primary hover:underline" disabled={writing} onClick={choose}>
        <Settings2 className="size-3.5"/>{t('timeline.book.change')}
      </button>}
    </div>
    {error && <p role="alert" className="mb-5 text-sm leading-6 text-destructive">{t('timeline.book.failure.'+error)}</p>}
    {statusFailed && <p role="alert" className="mb-5 text-sm leading-6">
      {t('timeline.book.statusFailed')}{' '}
      <button type="button" className="text-primary hover:underline" onClick={retry}>{t('timeline.review.retry')}</button>
    </p>}
    {pending && !writing ? <div className="flex flex-wrap items-center gap-3 py-8 text-sm">
      <LoadingSpinner className="size-4 shrink-0"/>
      <p role="status" className="min-w-40 flex-1 leading-6">{t(pending === 'select' ? 'timeline.book.wait' : 'timeline.loading')}</p>
      <Button size="sm" variant="outline" onClick={choose}>{t('timeline.book.stop')}</Button>
    </div> : reading && view ? <>
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <h2 className="inline-flex items-center gap-2 text-sm font-medium text-muted-foreground">
          {reading.mode === 'open' && <Check className="size-4 text-primary"/>}
          {t('timeline.book.version.'+reading.mode)}
        </h2>
        {view.receipt && closedMonth(period) && edition !== undefined && (edition
          ? <ConfirmButton action="replace" disabled={writing} onConfirm={() => run('save')}/>
          : <Button size="sm" variant="outline" busy={writing} onClick={() => run('save')}>
            <Bookmark className="size-4"/>{t('timeline.book.save')}
          </Button>)}
      </div>
      {view.coverage.some(row => row.partial) && <p role="status" className="mt-4 text-xs text-muted-foreground">{t('timeline.find.partial')}</p>}
      {view.passages.length
        ? <ReviewPassages {...props} disabled={writing || props.disabled} passages={view.passages}
            focus={bookmark?.focus} onMoment={(stamp,id) => props.onMoment(stamp,id,bookmark && {...bookmark,focus:id})}/>
        : <div className="max-w-prose py-6 text-sm leading-7 text-muted-foreground">
          <p>{t('timeline.book.empty')}</p>
          {reading.mode === 'select' && <Button variant="outline" className="mt-3" size="sm" onClick={() => run('read')}>
            {t('timeline.book.ruleRead')}
          </Button>}
        </div>}
      <Coverage view={view}/>
    </> : <>
      {edition && <section className="mb-7 rounded-xl border border-border/70 bg-muted/30 px-4 py-4 sm:px-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="inline-flex items-center gap-2 font-medium"><Bookmark className="size-4 text-primary"/>{t('timeline.book.saved')}</h2>
          <ConfirmButton action="remove" disabled={writing} onConfirm={() => run('remove')}/>
        </div>
        <p className="my-2 text-[13px] leading-6 text-muted-foreground">{t('timeline.book.savedScope',{names:savedNames})}</p>
        <Button size="sm" disabled={writing} onClick={() => run('open')}><BookOpen className="size-4"/>{t('timeline.book.open')}</Button>
      </section>}
      {!writing && <ReviewSources period={period} scope={scope} setScope={setScope}
        onRead={() => run('read')} onSelect={token => run('select',token)}/>}
    </>}
    {!pending && <button type="button" className="mt-4 text-sm text-primary hover:underline" onClick={onFind}>
      {t(recentThrough ? 'timeline.album.recentFind' : 'timeline.album.find')}
    </button>}
    <MonthCalendar start={start} end={end} moments={days}
      onWeek={stamp => onWeek(stamp,bookmark)} onDay={stamp => onDay(stamp,bookmark)}/>
  </>;
}
