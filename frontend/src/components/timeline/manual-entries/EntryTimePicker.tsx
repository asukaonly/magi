import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Check, ChevronDown, Clock3 } from 'lucide-react';
import { Calendar } from '@/components/ui/calendar';
import { pickerMenu, pickerOption, pickerTrigger } from '@/components/ui/picker-styles';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import { cn } from '@/lib/utils';
import {
  clockTime, customEntryTime, isFutureEntry, selectedClock, shiftToEventAt,
  type EntryTimeDraft, type LocalClock,
} from './entry-time';

const PRESETS = [
  { value: { kind: 'now' }, labelKey: 'timeline.manualEntry.timeShift.now', defaultLabel: '刚才' },
  { value: { kind: 'minus-hour', hours: 1 }, labelKey: 'timeline.manualEntry.timeShift.hourAgo', defaultLabel: '1 小时前' },
  { value: { kind: 'this-morning' }, labelKey: 'timeline.manualEntry.timeShift.thisMorning', defaultLabel: '今早' },
  { value: { kind: 'last-night' }, labelKey: 'timeline.manualEntry.timeShift.lastNight', defaultLabel: '昨晚' },
] as const;

const HOURS = Array.from({ length: 24 }, (_, hour) => hour);
const MINUTES = [0, 15, 30, 45];
const timeOption = cn(
  pickerOption, 'w-auto justify-between gap-2 px-2 text-xs disabled:opacity-50',
  'aria-pressed:bg-accent aria-pressed:text-accent-foreground',
);

interface EntryTimePickerProps {
  now: Date;
  onOpen: () => void;
  value: EntryTimeDraft;
  onChange: (value: EntryTimeDraft) => void;
}

export function EntryTimePicker({ now, onOpen, value, onChange }: EntryTimePickerProps) {
  const { t, i18n } = useTranslation('app');
  const [open, setOpen] = useState(false);
  const selected = selectedClock(value);
  const preset = PRESETS.find(item => item.value.kind === value.kind);
  const invalid = value.kind === 'invalid';
  const label = invalid ? `${value.day.toLocaleDateString(i18n.language)} ${clockTime(value)}`
    : preset ? t(preset.labelKey, { defaultValue: preset.defaultLabel })
    : selected?.day.toLocaleString(i18n?.language, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  const warning = invalid && (
    <span role="alert" className="px-2 text-xs text-destructive">{t('timeline.readDay.invalidTime')}</span>
  );

  return (
    <Popover modal open={open} onOpenChange={next => {
      if (next) onOpen();
      setOpen(next);
    }}>
      <PopoverTrigger asChild>
        <button type="button" aria-invalid={invalid} className={cn(pickerTrigger, 'h-8 w-auto gap-1.5 rounded-md px-3 text-xs')}>
          <Clock3 className="size-3.5" aria-hidden />
          <span>{label}</span>
          <ChevronDown className="size-3.5" aria-hidden />
        </button>
      </PopoverTrigger>
      {!open && warning}
      <PopoverContent
        align="start"
        sideOffset={6}
        constrainHeight
        aria-label={t('timeline.readDay.noteTime')}
        className={cn(pickerMenu, 'max-w-[calc(100vw-1rem)] p-0')}
      >
        <div className={cn('flex p-1', selected ? 'flex-wrap gap-1' : 'flex-col')}>
          {PRESETS.map(item => (
            <button
              key={item.value.kind}
              type="button"
              aria-pressed={item === preset}
              disabled={isFutureEntry(shiftToEventAt(item.value, now), now)}
              onClick={() => {
                onChange(item.value);
                setOpen(false);
              }}
              className={timeOption}
            >
              {t(item.labelKey, { defaultValue: item.defaultLabel })}
              {item === preset && <Check className="size-3.5 shrink-0" aria-hidden />}
            </button>
          ))}
          <button
            type="button"
            aria-pressed={!!selected}
            onClick={() => {
              if (!invalid) onChange({ kind: 'custom', eventAt: shiftToEventAt(value) });
            }}
            className={timeOption}
          >
            {t('timeline.manualEntry.timeShift.custom', { defaultValue: '自定义…' })}
            {selected && <Check className="size-3.5 shrink-0" aria-hidden />}
          </button>
        </div>
        {warning}
        {selected && (
          <div className="flex flex-col border-t sm:flex-row">
            <Calendar
              mode="single"
              selected={selected.day}
              defaultMonth={selected.day}
              disabled={{ after: now }}
              toMonth={now}
              onSelect={day => { if (day) onChange(customEntryTime({ ...selected, day })); }}
              initialFocus
            />
            <div className="space-y-4 border-t p-3 sm:border-t-0 sm:border-l">
              <ClockOptions
                label={t('timeline.manualEntry.hour')}
                unit="hour"
                selected={selected}
                now={now}
                onSelect={hour => onChange(customEntryTime({ ...selected, hour }))}
              />
              <ClockOptions
                label={t('timeline.manualEntry.minute')}
                unit="minute"
                selected={selected}
                now={now}
                onSelect={minute => onChange(customEntryTime({ ...selected, minute }))}
              />
            </div>
          </div>
        )}
      </PopoverContent>
    </Popover>
  );
}

interface ClockOptionsProps {
  label: string;
  unit: 'hour' | 'minute';
  selected: LocalClock;
  now: Date;
  onSelect: (value: number) => void;
}

function ClockOptions({ label, unit, selected, now, onSelect }: ClockOptionsProps) {
  const isHour = unit === 'hour';
  const values = isHour ? HOURS : MINUTES;
  const active = isHour ? selected.hour : selected.minute;
  function unavailable(value: number) {
    const candidate = new Date(selected.day);
    const hour = isHour ? value : selected.hour;
    candidate.setHours(hour, isHour ? 0 : value, 0, 0);
    return candidate > now || candidate.getHours() !== hour || (!isHour && candidate.getMinutes() !== value);
  }
  return (
    <fieldset>
      <legend className="mb-1.5 text-xs text-muted-foreground">{label}</legend>
      <div className={cn('grid w-56 gap-1', isHour ? 'grid-cols-6' : 'grid-cols-4')}>
        {values.map(value => (
          <button
            key={value}
            type="button"
            aria-pressed={value === active}
            disabled={unavailable(value)}
            onClick={() => onSelect(value)}
            className={cn(
              'h-8 rounded-md text-xs tabular-nums focus-visible:ring-2 focus-visible:ring-ring disabled:opacity-50',
              value === active ? 'bg-primary text-primary-foreground' : 'enabled:hover:bg-muted',
            )}
          >
            {isHour ? '' : ':'}{String(value).padStart(2, '0')}
          </button>
        ))}
      </div>
    </fieldset>
  );
}
