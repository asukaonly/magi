import { useEffect, useReducer } from 'react';

/** Refresh local day and minute limits in an open editor, including after sleep. */
export function useEntryClock(open: boolean) {
  const [revision, refresh] = useReducer((n: number) => n + 1, 0);
  useEffect(() => {
    if (!open) return;
    // Realign the next tick after a manual clock adjustment or wake.
    const timer = window.setTimeout(refresh, 60_000 - Date.now() % 60_000);
    window.addEventListener('focus', refresh);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener('focus', refresh);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [open, revision]);
  return { now: new Date(), refresh };
}
