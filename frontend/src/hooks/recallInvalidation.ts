import { APP_EVENTS } from '@/constants/events';
import { subscribeBrowserContentReset } from '@/lib/browserContentGeneration';
import { subscribeRuntimeReset } from '@/runtime/config';

/** Revoke the query, its navigation excerpt and both reads on the same boundary. */
export function subscribeRecallInvalidation(invalidate: (resetOwner: boolean) => void) {
  const onChange = (event: Event) => {
    const detail: unknown = event instanceof CustomEvent ? event.detail : null;
    if (event.type === APP_EVENTS.CENTER_STATE_CHANGED && detail && typeof detail === 'object'
      && 'resource' in detail && typeof detail.resource === 'string'
      && !['memory', 'sources', 'chat', 'plugins', 'config'].includes(detail.resource)) return;
    invalidate(event.type !== APP_EVENTS.CENTER_STATE_CHANGED);
  };
  const events = [APP_EVENTS.CENTER_STATE_CHANGED, APP_EVENTS.MEMORY_CLEAR_STARTED, APP_EVENTS.CENTER_MAINTENANCE];
  events.forEach(event => window.addEventListener(event, onChange));
  const reset = subscribeRuntimeReset(() => invalidate(true));
  const contentReset = subscribeBrowserContentReset(() => invalidate(true));
  return () => {
    events.forEach(event => window.removeEventListener(event, onChange));
    reset();
    contentReset();
  };
}
