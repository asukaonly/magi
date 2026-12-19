import { format, isValid, parseISO } from 'date-fns';

export type TimeShift =
  | { kind: 'now' }
  | { kind: 'minus-hour'; hours: number }
  | { kind: 'this-morning' }
  | { kind: 'last-night' }
  | { kind: 'custom'; eventAt: number };

export interface LocalClock {
  day: Date;
  hour: number;
  minute: number;
}

// A skipped local time is editable, but cannot become a timestamp or a retry key.
export type EntryTimeDraft = TimeShift | (LocalClock & { kind: 'invalid' });

export function selectedClock(value: EntryTimeDraft): LocalClock | undefined {
  if (value.kind === 'invalid') return value;
  if (value.kind !== 'custom') return undefined;
  const day = new Date(value.eventAt * 1000);
  return { day, hour: day.getHours(), minute: day.getMinutes() };
}

export function clockTime({ hour, minute }: LocalClock): string {
  return [hour, minute].map(part => String(part).padStart(2, '0')).join(':');
}

export function customEntryTime(clock: LocalClock): EntryTimeDraft {
  const eventAt = backfillTimestamp({ date: format(clock.day, 'yyyy-MM-dd'), time: clockTime(clock) });
  return eventAt === null ? { ...clock, kind: 'invalid' } : { kind: 'custom', eventAt };
}

export function shiftToEventAt(shift: TimeShift, anchor: Date = new Date()): number {
  switch (shift.kind) {
    case 'now':
      return Math.floor(anchor.getTime() / 1000);
    case 'minus-hour':
      return Math.floor(anchor.getTime() / 1000) - shift.hours * 3600;
    case 'this-morning': {
      const d = new Date(anchor);
      d.setHours(9, 0, 0, 0);
      return Math.floor(d.getTime() / 1000);
    }
    case 'last-night': {
      const d = new Date(anchor);
      d.setDate(d.getDate() - 1);
      d.setHours(22, 0, 0, 0);
      return Math.floor(d.getTime() / 1000);
    }
    case 'custom':
      return shift.eventAt;
  }
}

/** Round-trip the local fields to reject missing dates and skipped local times. */
export function backfillTimestamp({ date, time }: { date: string; time: string }): number | null {
  if (!date || !time) return null;
  const value = `${date}T${time}`;
  const local = parseISO(value);
  if (!isValid(local) || format(local, "yyyy-MM-dd'T'HH:mm") !== value) return null;
  return local.getTime() / 1000;
}

export function isFutureEntry(eventAt: number, now: Date): boolean {
  return eventAt * 1000 > now.getTime();
}
