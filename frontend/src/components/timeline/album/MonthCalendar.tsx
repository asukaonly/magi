import { useTranslation } from 'react-i18next';
import { ChevronRight } from 'lucide-react';
import { cn } from '@/lib/utils';
import { getCurrentPeriodStart, shiftPeriodStart } from '@/domain/timeline/calendarWindow';

export interface MonthWindow {
  start: number;
  end: number;
  timezone: string;
}

interface Props {
  start: number;
  end: number;
  moments: Set<number>;
  onDay: (timestamp: number) => void;
  onWeek: (timestamp: number) => void;
}

export function MonthCalendar({start, end, moments, onDay, onWeek}: Props) {
  const {t, i18n} = useTranslation('app');
  const locale = i18n.resolvedLanguage ?? i18n.language;
  const cutoff = Math.min(end, Date.now() / 1000);
  const first = getCurrentPeriodStart('week', new Date(start * 1000));
  const weeks = [];
  for (let cursor = first; cursor < cutoff; cursor = shiftPeriodStart('week', cursor, 1)) {
    weeks.push(cursor);
  }
  const asDate = (time: number) => new Date(time*1000);
  const crossesMonth = asDate(start).getMonth() !== asDate(cutoff - 1).getMonth();
  const name = (day: number) => asDate(day).toLocaleDateString(locale, {dateStyle:'full'});
  const days = Array.from({length:7}, (_, index) => index);
  return <section aria-label={t('timeline.period.weeks')} className="mt-10 border-t border-border/65 pt-5">
    <div className="grid grid-cols-[repeat(7,minmax(0,1fr))_4.5rem] items-center gap-y-2 text-center text-sm tabular-nums">
      {days.map(index => <div key={index} className="text-xs text-muted-foreground">
        {asDate(shiftPeriodStart('day',first,index)).toLocaleDateString(locale,{weekday:'short'})}
      </div>)}
      <div/>
      {weeks.map((week, index) => <div key={week} className="contents">
        {days.map(index => {
          const day = shiftPeriodStart('day',week,index);
          return day < start || day >= cutoff ? <span key={index}/> :
            <button id={'review-album-day-'+day} key={day} type="button" aria-label={name(day)}
              onClick={() => onDay(day)} className={cn('mx-auto grid aspect-square w-full max-w-10 place-items-center rounded-full hover:bg-muted focus-visible:ring-2 focus-visible:ring-ring',
                moments.has(day) && 'bg-primary/10 font-semibold text-primary')}>
              {crossesMonth && (day === start || asDate(day).getDate() === 1)
                ? <span className="text-xs font-semibold">{asDate(day).getMonth()+1}/{asDate(day).getDate()}</span>
                : asDate(day).getDate()}
            </button>;
        })}
        <button id={'review-album-week-'+week} type="button"
          onClick={() => onWeek(Math.max(week, start))}
          className="inline-flex items-center justify-end gap-0.5 rounded py-2 text-xs text-muted-foreground hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring">
          {t('timeline.album.week',{number:index+1})}<ChevronRight aria-hidden="true" className="size-3"/>
        </button>
      </div>)}
    </div>
  </section>;
}
