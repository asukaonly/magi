import { expect, it } from 'vitest';
import { pulseDay, pulseMarks } from '@/pages/memory-pages/sources/sourcePulse';

it('excludes next midnight, counts identical samples and preserves long spans', () => {
  const day = pulseDay('2026-07-03');
  const { start, end } = day;
  const long = Array.from({ length: 9 }, (_, i) => start + (i + 4) * 1800);
  expect(pulseMarks([start - 1, start, start, end, ...long].reverse(), day)).toEqual([
    { center: 0, width: 0, count: 2 },
    { center: 100 * 4 / 24, width: 100 * 4 / 24, count: 9 },
  ]);
  expect(pulseMarks([end], day, end)).toEqual([]);
  expect(pulseMarks([end], day, start)).toEqual([{ center: 0, width: 0, count: 1 }]);
});

it.each([23, 24, 25])('keeps the last minute on a %i-hour day and excludes the following one', hours => {
  const end = hours * 3600;
  const marks = pulseMarks([end, end - 60], { start: 0, end });
  expect(marks).toEqual([{ center: 100 * (end - 60) / end, width: 0, count: 1 }]);
});

it.each(['2026-03-08', '2026-11-01'])('positions ticks at local wall times on %s', date => {
  const { start, end, ticks } = pulseDay(date);
  const next = new Date(date + 'T00:00:00');
  next.setDate(next.getDate() + 1);
  expect(end).toBe(next.getTime() / 1000);
  expect(ticks.find(tick => tick.label === '12:00')?.position)
    .toBeCloseTo(100 * (new Date(date + 'T12:00:00').getTime() / 1000 - start) / (end - start));
});
