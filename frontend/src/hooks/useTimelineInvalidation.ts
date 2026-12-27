import { useEffect, useRef } from 'react';
import { APP_EVENTS } from '@/constants/events';
import { subscribeRuntimeReset } from '@/runtime/config';
import { subscribeBrowserContentReset } from '@/lib/browserContentGeneration';

/** Drop private reads immediately, before the debounced center refresh. */
export function useTimelineInvalidation(
  clear: (reason: 'reset' | 'reauthorize', resource?: string) => void,
  { includePlugins = false, includeChat = true }: { includePlugins?: boolean; includeChat?: boolean } = {},
) {
  const latest = useRef(clear);
  latest.current = clear;
  useEffect(() => {
    const invalidate = () => latest.current('reset');
    const onChange = (event: Event) => {
      const detail: unknown = event instanceof CustomEvent ? event.detail : null;
      if (event.type !== APP_EVENTS.CENTER_STATE_CHANGED) {
        invalidate();
        return;
      }
      const resource = detail && typeof detail === 'object' && 'resource' in detail
        && typeof detail.resource === 'string' ? detail.resource : undefined;
      if (resource !== undefined && !(includePlugins && resource === 'plugins')
        && !(includeChat && resource === 'chat') && !['memory', 'sources'].includes(resource)) return;
      latest.current('reauthorize', resource);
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
  }, [includeChat, includePlugins]);
}
