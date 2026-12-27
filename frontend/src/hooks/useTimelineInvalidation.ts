import { useEffect, useRef } from 'react';
import { APP_EVENTS } from '@/constants/events';
import { subscribeRuntimeReset } from '@/runtime/config';
import { subscribeBrowserContentReset } from '@/lib/browserContentGeneration';

/** Drop private reads immediately, before the debounced center refresh. */
export function useTimelineInvalidation(
  clear: (reason: 'reset' | 'reauthorize') => void,
  { includePlugins = false }: { includePlugins?: boolean } = {},
) {
  const latest = useRef(clear);
  latest.current = clear;
  useEffect(() => {
    const invalidate = () => latest.current('reset');
    const onChange = (event: Event) => {
      const detail: unknown = event instanceof CustomEvent ? event.detail : null;
      if (event.type === APP_EVENTS.CENTER_STATE_CHANGED && detail && typeof detail === 'object'
        && 'resource' in detail && typeof detail.resource === 'string'
        && !(includePlugins && detail.resource === 'plugins') && !['memory', 'sources', 'chat'].includes(detail.resource)) return;
      if (event.type === APP_EVENTS.CENTER_STATE_CHANGED) latest.current('reauthorize');
      else invalidate();
    };
    const events = [APP_EVENTS.CENTER_STATE_CHANGED, APP_EVENTS.MEMORY_CLEAR_STARTED, APP_EVENTS.CENTER_MAINTENANCE];
    events.forEach(event => window.addEventListener(event, onChange));
    const reset = subscribeRuntimeReset(invalidate);
    const contentReset = subscribeBrowserContentReset(invalidate);
    return () => {
      events.forEach(event => window.removeEventListener(event, onChange));
      reset();
      contentReset();
    };
  }, [includePlugins]);
}
