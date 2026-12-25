import { useCallback, useEffect, useState } from 'react';
import { useLocation } from 'react-router';
import { memoryApi } from '@/api/modules/memory';
import { APP_EVENTS } from '@/constants/events';

function readEventId(state: unknown) {
  if (!state || typeof state !== 'object' || !('recallEventId' in state)) return null;
  const id = state.recallEventId;
  return typeof id === 'string' && id.trim() && id.length <= 512 ? id : null;
}

/** Only an ID crosses navigation. Recheck visibility, then offer editable words without running a search. */
export function useRecallFromRecord(setQuery: (value: string) => void) {
  const eventId = readEventId(useLocation().state);
  const [status, setStatus] = useState<'loading' | 'ready' | 'unavailable' | null>(eventId ? 'loading' : null);
  const release = useCallback(() => setStatus(null), []);

  useEffect(() => {
    if (!eventId || !status) return;
    let active = true;
    const invalidate = () => {
      active = false;
      if (status === 'ready') setQuery('');
      release();
    };
    const onChange = (event: Event) => {
      const detail: unknown = event instanceof CustomEvent ? event.detail : null;
      if (detail && typeof detail === 'object' && 'resource' in detail && detail.resource !== 'memory') return;
      invalidate();
    };
    if (status === 'loading') {
      void memoryApi.getL1Events({ event_id: eventId, limit: 1 }).then(({ items }) => {
        if (!active) return;
        const record = items.find(row => row.event_id === eventId && row.source !== 'chat');
        const line = record?.content.trim().split(/\r?\n/, 1)[0].replace(/^#+\s*/, '').trim();
        if (!line) {
          setStatus('unavailable');
          return;
        }
        setQuery(Array.from(line).slice(0, 28).join(''));
        setStatus('ready');
      }).catch(() => { if (active) setStatus('unavailable'); });
    }
    window.addEventListener(APP_EVENTS.MEMORY_CLEAR_STARTED, invalidate);
    window.addEventListener(APP_EVENTS.CENTER_MAINTENANCE, invalidate);
    window.addEventListener(APP_EVENTS.CENTER_STATE_CHANGED, onChange);
    return () => {
      active = false;
      window.removeEventListener(APP_EVENTS.MEMORY_CLEAR_STARTED, invalidate);
      window.removeEventListener(APP_EVENTS.CENTER_MAINTENANCE, invalidate);
      window.removeEventListener(APP_EVENTS.CENTER_STATE_CHANGED, onChange);
    };
  }, [eventId, status, release, setQuery]);
  return { status, release };
}
