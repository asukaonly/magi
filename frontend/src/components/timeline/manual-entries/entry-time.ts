import { format, isValid, parseISO } from 'date-fns';

export type TimeShift =
  | { kind: 'now' }
  | { kind: 'minus-hour'; hours: number }
  | { kind: 'this-morning' }
  | { kind: 'last-night' }
  | { kind: 'custom'; eventAt: number };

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
