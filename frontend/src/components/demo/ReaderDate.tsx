import { useState } from 'react';
import { addDays, endOfMonth, endOfWeek, format, parseISO, startOfMonth, startOfWeek } from 'date-fns';
import { CalendarDays, ChevronLeft, ChevronRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { Button } from '@/components/ui/button';
import { Calendar } from '@/components/ui/calendar';
import { IconActionButton } from '@/components/ui/icon-action-button';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { SegmentedControl } from '@/components/ui/segmented-control';
import type { DemoScale, DemoState } from '@/runtime/demo/contracts';

export interface ReadingPeriod {
  day: string;
  scale: DemoScale;
}

interface ReaderDateProps extends ReadingPeriod {
  edition: DemoState['edition'];
  onChange: (period: ReadingPeriod) => void;
}

function calendarDay(date: Date) {
  return format(date, 'yyyy-MM-dd');
}

export function periodLabel(first: Date, last: Date, language: string) {
  const formatter = new Intl.DateTimeFormat(language, { month: 'short', day: 'numeric' });
  if (calendarDay(first) === calendarDay(last)) return formatter.format(first);
  const endLabel = first.getMonth() === last.getMonth()
    ? last.toLocaleDateString(language, { day: 'numeric' })
    : formatter.format(last);
  return `${formatter.format(first)} – ${endLabel}`;
}

export function ReaderDate({ day, scale, edition, onChange }: ReaderDateProps) {
  const { t, i18n } = useTranslation('demoReader');
  const [open, setOpen] = useState(false);
  const date = parseISO(day);
  const first = parseISO(edition.begins);
  const last = parseISO(edition.as_of.slice(0, 10));
  const start = scale === 'week' ? startOfWeek(date, { weekStartsOn: 1 })
    : scale === 'month' ? startOfMonth(date) : date;
  const end = scale === 'week' ? endOfWeek(date, { weekStartsOn: 1 })
    : scale === 'month' ? endOfMonth(date) : date;
  const label = scale === 'week'
    ? periodLabel(start < first ? first : start, end > last ? last : end, i18n.language)
    : date.toLocaleDateString(i18n.language, scale === 'month'
      ? { year: 'numeric', month: 'long' }
      : { year: 'numeric', month: 'short', day: 'numeric', weekday: 'short' });

  return (
    <header className="flex flex-col flex-wrap items-start justify-between gap-2 border-b border-border/60 py-2 sm:flex-row sm:items-center">
      <div className="flex flex-wrap items-center gap-1">
        <Popover open={open} onOpenChange={setOpen}>
          <PopoverTrigger asChild>
            <Button variant="ghost" className="-ml-2 h-auto px-2 font-editorial text-xl text-foreground" title={t('chooseDate')}>
              {label}
              <CalendarDays className="h-4 w-4 text-muted-foreground" aria-hidden />
            </Button>
          </PopoverTrigger>
          <PopoverContent align="start" constrainHeight className="p-0">
            <Calendar
              mode="single"
              weekStartsOn={1}
              selected={date}
              fromDate={first}
              toDate={last}
              today={last}
              disabled={[{ before: first }, { after: last }]}
              onSelect={chosen => {
                if (chosen) onChange({ day: calendarDay(chosen), scale: 'day' });
                setOpen(false);
              }}
            />
          </PopoverContent>
        </Popover>
        <IconActionButton
          variant="ghost"
          label={t(`previous.${scale}`)}
          icon={<ChevronLeft className="h-4 w-4" aria-hidden />}
          disabled={start <= first}
          onClick={() => onChange({ day: calendarDay(addDays(start, -1)), scale })}
        />
        <IconActionButton
          variant="ghost"
          label={t(`next.${scale}`)}
          icon={<ChevronRight className="h-4 w-4" aria-hidden />}
          disabled={end >= last}
          onClick={() => onChange({ day: calendarDay(addDays(end, 1)), scale })}
        />
      </div>
      <SegmentedControl<DemoScale>
        label={t('scale.label')}
        value={scale}
        options={(['day', 'week', 'month'] as const).map(value => ({ value, label: t(`scale.${value}`) }))}
        size="sm"
        onChange={next => onChange({ day, scale: next })}
      />
    </header>
  );
}
