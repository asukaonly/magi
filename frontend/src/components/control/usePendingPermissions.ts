import { useCallback, useEffect, useRef, useState } from 'react';
import {
  listPendingPermissions,
  PendingPermissionDTO,
} from '@/api/modules/control';
import { APP_EVENTS, subscribeToAppEvent } from '@/constants/events';
import {
  captureChatHistoryGuard,
  isChatHistoryGuardCurrent,
} from '@/hooks/chatRetryInvalidation';
import { useControlRefresh } from '@/realtime/useControlRefresh';

interface UsePendingPermissionsOptions {
  sessionId?: string | null;
}

type PermissionSnapshot = {
  sessionId: string;
  items: PendingPermissionDTO[];
};

export function usePendingPermissions({
  sessionId,
}: UsePendingPermissionsOptions) {
  const normalizedSessionId = String(sessionId || '').trim();
  const [snapshot, setSnapshot] = useState<PermissionSnapshot | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const requestIdRef = useRef(0);
  const items = snapshot?.sessionId === normalizedSessionId
    ? snapshot.items
    : [];

  const refresh = useCallback(async () => {
    const requestedSessionId = normalizedSessionId;
    const requestId = requestIdRef.current + 1;
    requestIdRef.current = requestId;
    if (!requestedSessionId) {
      setSnapshot(null);
      setLoading(false);
      setError(null);
      return;
    }
    const historyGuard = captureChatHistoryGuard(requestedSessionId);
    const requestIsCurrent = () => (
      requestIdRef.current === requestId
      && isChatHistoryGuardCurrent(historyGuard)
    );
    setLoading(true);
    try {
      const next = await listPendingPermissions(requestedSessionId);
      if (!requestIsCurrent()) {
        return;
      }
      setSnapshot({
        sessionId: requestedSessionId,
        items: next.filter((item) => (
          !item.session_id || item.session_id === requestedSessionId
        )),
      });
      setError(null);
    } catch (err) {
      if (requestIsCurrent()) {
        setError(err instanceof Error ? err.message : String(err));
      }
    } finally {
      if (requestIsCurrent()) {
        setLoading(false);
      }
    }
  }, [normalizedSessionId]);

  useEffect(() => {
    requestIdRef.current += 1;
    setSnapshot(null);
    setLoading(false);
    setError(null);
    if (normalizedSessionId) void refresh();
    return () => {
      requestIdRef.current += 1;
    };
  }, [normalizedSessionId, refresh]);

  useEffect(() => {
    const clearCurrentSession = () => {
      requestIdRef.current += 1;
      setSnapshot((current) => (
        current?.sessionId === normalizedSessionId ? null : current
      ));
      setLoading(false);
      setError(null);
    };
    const clearMatchingSession = (event: Event) => {
      const clearedSessionId = String(
        (event as CustomEvent<{ sessionId?: unknown }>).detail?.sessionId
          || '',
      ).trim();
      if (clearedSessionId === normalizedSessionId) {
        clearCurrentSession();
      }
    };
    const unsubscribeHistoryCleared = subscribeToAppEvent(
      APP_EVENTS.CHAT_HISTORY_CLEARED,
      clearMatchingSession,
    );
    const unsubscribeSessionDeleted = subscribeToAppEvent(
      APP_EVENTS.CHAT_SESSION_DELETED,
      clearMatchingSession,
    );
    const unsubscribeMemoryCleared = subscribeToAppEvent(
      APP_EVENTS.MEMORY_CLEARED,
      () => {
        requestIdRef.current += 1;
        setSnapshot(null);
        setLoading(false);
        setError(null);
      },
    );
    return () => {
      unsubscribeHistoryCleared();
      unsubscribeSessionDeleted();
      unsubscribeMemoryCleared();
    };
  }, [normalizedSessionId]);

  useControlRefresh('permission', normalizedSessionId, refresh);

  return { items, loading, error, refresh };
}
