import { expect, it } from 'vitest';
import { editTaskInstant, taskInstant, unresolvedInstant } from '@/pages/tasks-pages/utils/taskInstant';

it('keeps the original precision on reverting an edit and supports clearing', () => {
  const original = taskInstant(Date.parse('2030-11-03T09:30:35.125Z') / 1000);
  expect(editTaskInstant(original, original.local)).toBe(original);
  expect(editTaskInstant(original, '')).toEqual({local: '', seconds: null});
  expect(editTaskInstant(original, '2030-11-04T12:00').seconds).toBe(new Date(2030, 10, 4, 12).getTime() / 1000);
  expect(unresolvedInstant(editTaskInstant(original, '2030-02-30T12:00'))).toBe(true);
});

it('checks the resolution of a repeated or missing minute against the current device zone', () => {
  const original = taskInstant(null);
  const first = new Date(2030, 10, 3, 1, 30).getTime() / 1000;
  const later = first + 3600;
  const result = editTaskInstant(original, '2030-11-03T01:30');
  if (taskInstant(first).local === result.local && taskInstant(later).local === result.local) {
    expect(result.choices).toEqual([first, later]);
    expect(unresolvedInstant(result)).toBe(true);
    expect(unresolvedInstant({...result, seconds: later})).toBe(false);
  } else {
    expect(result.seconds).toBe(Date.parse(result.local) / 1000);
  }
  const missing = editTaskInstant(original, '2030-03-10T02:30');
  expect(unresolvedInstant(missing)).toBe(new Date(2030, 2, 10, 2, 30).getHours() !== 2);
});
