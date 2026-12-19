import { format } from 'date-fns';

/** Keep the original instant until a user actually chooses a different local minute. */
export interface TaskInstant {
  local: string;
  seconds: number | null;
  choices?: readonly number[];
}

function localMinute(date: Date) {
  return format(date, "yyyy-MM-dd'T'HH:mm");
}

export function taskInstant(seconds: number | null): TaskInstant {
  return { local: seconds === null ? '' : localMinute(new Date(seconds * 1000)), seconds };
}

export function editTaskInstant(original: TaskInstant, local: string): TaskInstant {
  if (local === original.local) return original;
  if (!local) return taskInstant(null);

  const first = new Date(local);
  if (!Number.isFinite(first.getTime()) || localMinute(first) !== local) return {local, seconds: null};

  // A clock rollback can repeat a minute, including in zones with non-hour transitions.
  const nextDay = new Date(first);
  nextDay.setDate(nextDay.getDate() + 1);
  const repeatedMinutes = nextDay.getTimezoneOffset() - first.getTimezoneOffset();
  if (repeatedMinutes > 0) {
    const later = new Date(first.getTime() + repeatedMinutes * 60_000);
    if (localMinute(later) === local) {
      return { local, seconds: null, choices: [first.getTime() / 1000, later.getTime() / 1000] };
    }
  }
  return { local, seconds: first.getTime() / 1000 };
}

export const unresolvedInstant = ({local, seconds}: TaskInstant) => Boolean(local) && seconds === null;
