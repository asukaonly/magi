import { useContext, useEffect } from 'react';

import type { components } from '@/api/generated/product-events-types';
import { useCenterRefresh } from '@/hooks/useCenterRefresh';
import { isRecord } from '@/utils/value-guards';
import { RealtimeContext } from './provider';

type ControlEventName = components['schemas']['InteractionEvent']['event_type'];
const events: Record<'ask' | 'permission', ReadonlySet<string>> = {
  ask: new Set<ControlEventName>(['control.ask.requested', 'control.ask.answered']),
  permission: new Set<ControlEventName>(['control.permission.requested', 'control.permission.resolved']),
};

/** Wake the owning session reader. Only its snapshot can populate an interaction. */
export function useControlRefresh(
  kind: keyof typeof events,
  sessionId: string,
  refresh: () => Promise<void>,
): void {
  const context = useContext(RealtimeContext);
  useCenterRefresh(refresh, ['control'], Boolean(sessionId));
  useEffect(() => {
    if (!context || !sessionId) return;
    return context.subscribe(({ event, data }) => {
      if (event && events[kind].has(event) && isRecord(data) && data.session_id === sessionId) {
        void refresh();
      }
    });
  }, [context, kind, sessionId, refresh]);
}
