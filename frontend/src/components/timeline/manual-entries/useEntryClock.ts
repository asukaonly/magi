import { useEffect, useReducer } from 'react';

/** Refresh local day and minute limits in an open editor, including after sleep. */
export function useEntryClock(open: boolean): Date {
  const [, tick] = useReducer(n => n + 1, 0);
  useEffect(() => {
    if (!open) return;
    let timer: number;
    function schedule() {
      timer = window.setTimeout(refresh, 60_000 - Date.now() % 60_000);
    }
    function refresh() {
      window.clearTimeout(timer);
      tick();
      schedule();
    }
    schedule();
    window.addEventListener('focus', refresh);
    document.addEventListener('visibilitychange', refresh);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener('focus', refresh);
      document.removeEventListener('visibilitychange', refresh);
    };
  }, [open]);
  return new Date();
}
