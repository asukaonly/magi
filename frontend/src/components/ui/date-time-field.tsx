import { useState, type AriaAttributes } from 'react';
import { format, isValid, parseISO } from 'date-fns';
import { enUS, zhCN } from 'date-fns/locale';
import { CalendarDays, Clock } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/utils';
import { Button } from './button';
import { Calendar } from './calendar';
import { Input } from './input';
import { pickerMenu, pickerTrigger } from './picker-styles';
import { Popover, PopoverContent, PopoverTrigger } from './popover';

interface DateTimeFieldProps extends Pick<AriaAttributes, 'aria-invalid' | 'aria-errormessage'> {
  id?: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  mode?: 'date' | 'datetime-local' | 'time';
  min?: string;
  max?: string;
  disabled?: boolean;
  allowClear?: boolean;
  required?: boolean;
  className?: string;
}

function localDay(value: string) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return undefined;
  const date = parseISO(value);
  return isValid(date) && date.getFullYear() > 0 ? date : undefined;
}

// Keep calendar days as local strings. Only the owning form converts an
// actual instant (such as a reminder) to a timezone-aware wire value.
export function DateTimeField({
  id, label, value, onChange, mode = 'date', min, max, disabled, allowClear = true, required, className, ...validation
}: DateTimeFieldProps) {
  const { t, i18n } = useTranslation('app');
  const [open, setOpen] = useState(false);
  const [day, setDay] = useState('');
  const [time, setTime] = useState('');
  const [month, setMonth] = useState(new Date());
  const withDay = mode !== 'time';
  const withTime = mode !== 'date';
  const selected = localDay(day);
  const candidate = [withDay && day, withTime && time].filter(Boolean).join('T');
  const dayInRange = (iso: string) => (!min || iso >= min.slice(0, 10)) && (!max || iso <= max.slice(0, 10));
  const valid = (!withDay || !!selected) && (!withTime || /^([01]\d|2[0-3]):[0-5]\d$/.test(time))
    && (!min || candidate >= min) && (!max || candidate <= max)
    && (mode !== 'datetime-local' || format(parseISO(candidate), "yyyy-MM-dd'T'HH:mm") === candidate);
  const zh = i18n?.language?.startsWith('zh');
  const Icon = withDay ? CalendarDays : Clock;

  function changeOpen(next: boolean) {
    if (next) {
      const date = value.slice(0, 10);
      setDay(withDay ? date : '');
      setMonth(localDay(date) ?? localDay(min?.slice(0, 10) ?? '') ?? new Date());
      setTime(mode === 'time' ? value : value.slice(11, 16) || '09:00');
    }
    setOpen(next);
  }

  function commit(next: string) {
    onChange(next);
    setOpen(false);
  }

  return (
    <Popover open={open && !disabled} onOpenChange={changeOpen}>
      <PopoverTrigger asChild>
        <button type="button" id={id} disabled={disabled} aria-label={label} {...validation}
          className={cn(pickerTrigger, 'tabular-nums', !value && 'text-muted-foreground', className)}>
          <span>{value ? value.replace('T', ' ') : t('controls.empty')}</span>
          <Icon className="size-4 shrink-0 text-muted-foreground" aria-hidden />
        </button>
      </PopoverTrigger>
      <PopoverContent align="end" aria-label={label} collisionPadding={8}
        className={cn(pickerMenu, 'max-h-(--radix-popover-content-available-height) w-72 max-w-[calc(100vw-1rem)] overflow-y-auto p-3')}
        onKeyDown={event => {
          if (event.key !== 'Enter' || !(event.target instanceof HTMLInputElement)) return;
          event.preventDefault();
          if (valid && !event.nativeEvent.isComposing) commit(candidate);
        }}>
        <div className="flex items-end gap-2">
          {withDay && <label className="min-w-0 flex-1 space-y-1 text-xs text-muted-foreground">
            <span>{t('controls.date')}</span>
            <Input value={day} placeholder="YYYY-MM-DD" maxLength={10} aria-required={required}
              className="h-9 tabular-nums text-foreground" onChange={event => {
                const next = event.target.value;
                setDay(next);
                const parsed = localDay(next);
                if (parsed) setMonth(parsed);
              }} />
          </label>}
          {withTime && <label className={cn('space-y-1 text-xs text-muted-foreground', withDay ? 'w-24' : 'w-full')}>
            <span>{t('controls.time')}</span>
            <Input value={time} placeholder="HH:mm" maxLength={5} aria-required={required}
              className="h-9 tabular-nums text-foreground" onChange={event => setTime(event.target.value)} />
          </label>}
        </div>
        {withDay && <Calendar
          mode="single" month={month} onMonthChange={setMonth} selected={selected}
          disabled={date => !dayInRange(format(date, 'yyyy-MM-dd'))}
          locale={zh ? zhCN : enUS}
          labels={{ labelPrevious: () => t('controls.previousMonth'), labelNext: () => t('controls.nextMonth') }}
          className="px-0 pb-0"
          onSelect={date => {
            if (!date) return;
            const iso = format(date, 'yyyy-MM-dd');
            if (mode === 'date') commit(iso);
            else setDay(iso);
          }}
        />}
        {!valid && (day || !withDay) && <p className="mt-2 text-xs text-destructive">{t('controls.invalid')}</p>}
        <div className="mt-3 flex items-center justify-end gap-2">
          {allowClear && !required && value && (
            <Button type="button" variant="ghost" size="sm" onClick={() => commit('')}>{t('controls.clear')}</Button>
          )}
          <Button type="button" size="sm" disabled={!valid} onClick={() => commit(candidate)}>{t('controls.apply')}</Button>
        </div>
      </PopoverContent>
    </Popover>
  );
}
