import { useCallback, useEffect, useRef, useState } from 'react';
import { messagesApi } from '@/api';
import { DEFAULT_USER_ID } from '@/constants';
import { normalizeTraceSnapshot, type NormalizedExecutionTraceSnapshot } from '@/domain/chat/state';
import { useChatTraceStore, type TraceSelection } from '@/stores/chat-trace';
import { createDesktopEventClient } from '@/realtime/desktop-client';
import { useRequestOwner } from '@/hooks/useRequestOwner';
import { isRecord } from '@/utils/value-guards';

type UseChatTraceDrawerOptions = {
  currentSessionId: string | null;
};

type TraceRead = {
  owner: TraceSelection;
  snapshot: NormalizedExecutionTraceSnapshot | null;
  failed: boolean;
};

export function useChatTraceDrawer({ currentSessionId }: UseChatTraceDrawerOptions) {
  const summaries = useChatTraceStore((state) => state.summaries);
  const selection = useChatTraceStore((state) => state.selection);
  const openDrawer = useChatTraceStore((state) => state.openDrawer);
  const closeDrawer = useChatTraceStore((state) => state.closeDrawer);
  const resetTraceDrawer = useChatTraceStore((state) => state.reset);
  const ownAction = useRequestOwner(currentSessionId ?? '');
  const [read, setRead] = useState<TraceRead | null>(null);
  const refresh = useRef<(target: TraceSelection) => void>();
  const owner = selection?.sessionId === currentSessionId ? selection : null;

  useEffect(() => {
    if (!owner) {
      if (selection) closeDrawer(selection);
      return;
    }
    const { sessionId, turnId } = owner;
    const controller = new AbortController();
    const active = () => !controller.signal.aborted && useChatTraceStore.getState().selection === owner;
    let pending = false;
    let dirty = false;

    const reload = async () => {
      if (!active()) return;
      if (pending) {
        dirty = true;
        return;
      }
      pending = true;
      do {
        dirty = false;
        try {
          const result = await messagesApi.getTrace(DEFAULT_USER_ID, sessionId, turnId, controller.signal);
          if (!active()) return;
          const snapshot = normalizeTraceSnapshot(result.trace);
          setRead({ owner, snapshot, failed: false });
        } catch {
          if (active()) setRead({ owner, snapshot: null, failed: true });
        }
      } while (dirty && active());
      pending = false;
    };
    refresh.current = (target) => {
      if (target.sessionId === sessionId && target.turnId === turnId) void reload();
    };
    const stream = createDesktopEventClient('diagnostics');
    const unsubscribe = stream.subscribe(({ event, data }) => {
      if (event === 'resync_required' || (event === 'execution_trace_update' && isRecord(data)
        && data.user_id === DEFAULT_USER_ID && data.session_id === sessionId && data.turn_id === turnId)) {
        void reload();
      }
    });
    let hasConnected = false;
    const unsubscribeStatus = stream.subscribeStatus((status) => {
      if (!active()) return;
      if (status.accessDenied) closeDrawer(owner);
      if (status.connected) {
        if (hasConnected) void reload();
        hasConnected = true;
      }
    });
    void stream.connect().catch(() => undefined);
    void reload();
    return () => {
      controller.abort();
      unsubscribe();
      unsubscribeStatus();
      stream.disconnect();
      refresh.current = undefined;
      setRead(null);
      closeDrawer(owner);
    };
  }, [owner, selection, closeDrawer]);

  const openTraceDrawer = useCallback((turnId: string) => {
    if (!currentSessionId || !turnId.trim() || !ownAction('drawer')()) return;
    openDrawer({ sessionId: currentSessionId, turnId: turnId.trim() });
  }, [currentSessionId, openDrawer, ownAction]);
  const closeTraceDrawer = useCallback(() => {
    if (ownAction('drawer')()) closeDrawer(owner ?? undefined);
  }, [closeDrawer, owner, ownAction]);
  const refreshVisibleTrace = useCallback((target: TraceSelection) => refresh.current?.(target), []);

  const current = read?.owner === owner ? read : null;
  return {
    loadingTrace: !!owner && !current,
    traceFailed: current?.failed ?? false,
    traceSnapshot: current?.snapshot ?? null,
    summaries,
    drawerOpen: !!owner,
    openTraceDrawer,
    closeTraceDrawer,
    refreshVisibleTrace,
    resetTraceDrawer,
  };
}
