export const timelineScales = ['month', 'week', 'day', 'hour'] as const;
export type TimelineScale = (typeof timelineScales)[number];

const padNumber = (value: number): string => String(value).padStart(2, "0");
const toUnixSeconds = (date: Date): number => Math.floor(date.getTime() / 1000);

const startOfLocalHour = (date: Date): Date =>
  new Date(date.getFullYear(), date.getMonth(), date.getDate(), date.getHours());
const startOfLocalDay = (date: Date): Date =>
  new Date(date.getFullYear(), date.getMonth(), date.getDate());
const startOfLocalMonth = (date: Date): Date => new Date(date.getFullYear(), date.getMonth(), 1);
const startOfLocalWeek = (date: Date): Date => {
  const day = startOfLocalDay(date);
  const mondayOffset = (day.getDay() + 6) % 7;
  day.setDate(day.getDate() - mondayOffset);
  return day;
};

const shiftPeriodDate = (scale: TimelineScale, start: Date, amount: number): Date => {
  const next = new Date(start);
  if (scale === "month") next.setMonth(next.getMonth() + amount);
  if (scale === "week") next.setDate(next.getDate() + amount * 7);
  if (scale === "day") next.setDate(next.getDate() + amount);
  if (scale === "hour") next.setHours(next.getHours() + amount);
  return next;
};

export const getCurrentPeriodStart = (scale: TimelineScale, now = new Date()): number => {
  if (scale === "month") return toUnixSeconds(startOfLocalMonth(now));
  if (scale === "week") return toUnixSeconds(startOfLocalWeek(now));
  if (scale === "day") return toUnixSeconds(startOfLocalDay(now));
  return toUnixSeconds(startOfLocalHour(now));
};
export const getPeriodEnd = (scale: TimelineScale, start: number): number =>
  toUnixSeconds(shiftPeriodDate(scale, new Date(start * 1000), 1));
export const shiftPeriodStart = (scale: TimelineScale, start: number, amount: number): number =>
  toUnixSeconds(shiftPeriodDate(scale, new Date(start * 1000), amount));
export const clampToCurrentPeriod = (scale: TimelineScale, start: number): number =>
  Math.min(start, getCurrentPeriodStart(scale));

export function recentAlbumWindow(now = new Date()) {
  const today = getCurrentPeriodStart('day', now);
  return {
    start: shiftPeriodStart('day', today, -29),
    end: shiftPeriodStart('day', today, 1),
    through: isoDateForTimestamp(today),
  };
}

export function formatWindowLabel(scale: TimelineScale, start: number, end: number, locale: string): string {
  const s = new Date(start * 1000);
  if (scale === "month")
    return s.toLocaleDateString(locale, { year: "numeric", month: "long" });
  if (scale === "day")
    return `${s.toLocaleDateString(locale, { year: "numeric", month: "short", day: "numeric" })} · ${s.toLocaleDateString(locale, { weekday: "short" })}`;
  if (scale === "hour") {
    const e = new Date(end * 1000);
    const day = s.toLocaleDateString(locale, { month: "short", day: "numeric" });
    const startTime = s.toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit", hour12: false });
    const endTime = e.toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit", hour12: false });
    return `${day} ${startTime}–${endTime}`;
  }
  return formatDateRange(start, end, locale);
}

export function formatDateRange(start: number, end: number, locale: string): string {
  const s = new Date(start * 1000);
  const e = new Date(Math.max(start, end - 1) * 1000);
  const opts: Intl.DateTimeFormatOptions = { month: "short", day: "numeric" };
  if (s.getFullYear() !== e.getFullYear()) opts.year = 'numeric';
  const sf = s.toLocaleDateString(locale, opts);
  const ef = e.toLocaleDateString(locale, opts);
  return sf === ef ? sf : `${sf} – ${ef}`;
}

const isoWeekStart = (isoYear: number, isoWeek: number): Date => {
  const januaryFourth = new Date(isoYear, 0, 4);
  const firstWeekStart = startOfLocalWeek(januaryFourth);
  firstWeekStart.setDate(firstWeekStart.getDate() + (isoWeek - 1) * 7);
  return firstWeekStart;
};

export const parsePeriodInputValue = (scale: TimelineScale, value: string): number | null => {
  if (!value) return null;
  if (scale === "month") {
    const match = /^(\d{4})-(\d{2})$/.exec(value);
    if (!match) return null;
    return toUnixSeconds(new Date(Number(match[1]), Number(match[2]) - 1, 1));
  }
  if (scale === "week") {
    const match = /^(\d{4})-W(\d{2})$/.exec(value);
    if (!match) return null;
    return toUnixSeconds(isoWeekStart(Number(match[1]), Number(match[2])));
  }
  const dateMatch = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  const parsed = dateMatch
    ? new Date(Number(dateMatch[1]), Number(dateMatch[2]) - 1, Number(dateMatch[3]))
    : new Date(value);
  if (Number.isNaN(parsed.getTime())) return null;
  if (scale === "day") return toUnixSeconds(startOfLocalDay(parsed));
  return toUnixSeconds(startOfLocalHour(parsed));
};

export function monthKeyForDate(timestampSec: number): string {
  const d = new Date(timestampSec * 1000);
  return `${d.getFullYear()}-${padNumber(d.getMonth() + 1)}`;
}

export function isoDateForTimestamp(timestampSec: number): string {
  const d = new Date(timestampSec * 1000);
  return `${d.getFullYear()}-${padNumber(d.getMonth() + 1)}-${padNumber(d.getDate())}`;
}

/** Carry a local day and clock into another window, without overflowing shorter months. */
export function alignMoment(scale: TimelineScale, start: number, previous: number): number {
  const source = new Date(previous * 1000);
  const next = new Date(start * 1000);
  if (scale === 'month') {
    const last = new Date(next.getFullYear(), next.getMonth() + 1, 0).getDate();
    next.setDate(Math.min(last, source.getDate()));
  } else if (scale === 'week') {
    next.setDate(next.getDate() + (source.getDay() + 6) % 7);
  }
  if (scale !== 'hour') next.setHours(source.getHours(), source.getMinutes(), source.getSeconds(), 0);
  return Math.min(toUnixSeconds(next), Math.floor(Date.now() / 1000));
}
