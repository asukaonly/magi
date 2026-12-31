import { useEffect, useReducer } from 'react';
import { recentAlbumWindow } from '@/domain/timeline/calendarWindow';

/** Roll at the next local midnight and on waking a suspended desktop window. */
export function useRecentWindow(active: boolean) {
  const [, refresh] = useReducer((value: number) => value + 1, 0);
  const range = active ? recentAlbumWindow() : undefined;
  const midnight = range?.end;
  useEffect(() => {
    if (!midnight) return;
    const update = () => {
      if (recentAlbumWindow().end !== midnight) refresh();
    };
    const timer = window.setTimeout(update, Math.max(0, midnight * 1000 - Date.now()) + 100);
    window.addEventListener('focus', update);
    document.addEventListener('visibilitychange', update);
    return () => {
      clearTimeout(timer);
      window.removeEventListener('focus', update);
      document.removeEventListener('visibilitychange', update);
    };
  }, [midnight]);
  return range;
}
