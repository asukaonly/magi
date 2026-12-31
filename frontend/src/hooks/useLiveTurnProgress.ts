import { useEffect } from 'react';
import { messagesApi } from '@/api';
import { DEFAULT_USER_ID } from '@/constants';
import { normalizeHistoryMessages } from '@/domain/chat/state';
import { canApplyRealtimeChatProjection } from '@/realtime/chat-projection-retirement';
import { createDesktopEventClient } from '@/realtime/desktop-client';
import { useConversationStore } from '@/stores/conversation-store';
import { isRecord } from '@/utils/value-guards';
import { captureChatHistoryGuard, isChatHistoryGuardCurrent } from './chatRetryInvalidation';

type UseLiveTurnProgressOptions = {
  enabled: boolean;
  sessionId: string | null;
  turnId: string | null;
  runId?: string | null;
};

/**
 * Subscribe to the diagnostics stream only while a running turn's progress
 * disclosure is expanded, coalescing invalidations into scoped turn reads.
 */
export function useLiveTurnProgress({
  enabled,
  sessionId,
  turnId,
  runId = null,
}: UseLiveTurnProgressOptions): void {
  useEffect(() => {
    const normalizedSessionId = String(sessionId || '').trim();
    const normalizedTurnId = String(turnId || '').trim();
    if (!enabled || !normalizedSessionId || !normalizedTurnId) {
      return undefined;
    }

    let stream: ReturnType<typeof createDesktopEventClient>;
    try {
      stream = createDesktopEventClient('diagnostics');
    } catch {
      return undefined;
    }

    let cancelled = false;
    let pending = false;
    let dirty = false;

    const reload = async () => {
      if (cancelled) return;
      if (pending) {
        dirty = true;
        return;
      }
      pending = true;
      try {
        do {
          dirty = false;
          const guard = captureChatHistoryGuard(normalizedSessionId);
          const page = await messagesApi.getHistory(
            DEFAULT_USER_ID,
            normalizedSessionId,
            { turn_id: normalizedTurnId, limit: 1 },
          ).catch(() => null);
          if (cancelled || !page || !isChatHistoryGuardCurrent(guard)) continue;
          if (
            page.user_id !== DEFAULT_USER_ID
            || page.session_id !== normalizedSessionId
            || !canApplyRealtimeChatProjection('turn_execution_control', {
              session_id: normalizedSessionId,
              turn_id: normalizedTurnId,
            })
          ) {
            continue;
          }
          const anchor = page.messages.find((item) => item.role === 'user');
          if (runId && anchor?.run_state?.run_id !== runId) continue;
          useConversationStore.getState().receiveTurnProgress(
            normalizedSessionId,
            normalizedTurnId,
            normalizeHistoryMessages(page.messages),
            page.history_version,
          );
        } while (dirty && !cancelled);
      } finally {
        pending = false;
      }
    };

    const unsubscribe = stream.subscribe(({ event, data }) => {
      if (
        event === 'resync_required'
        || (
          event === 'execution_trace_update'
          && isRecord(data)
          && data.user_id === DEFAULT_USER_ID
          && data.session_id === normalizedSessionId
          && data.turn_id === normalizedTurnId
        )
      ) {
        void reload();
      }
    });

    let hasConnected = false;
    const unsubscribeStatus = stream.subscribeStatus((status) => {
      if (cancelled) return;
      if (status.accessDenied) {
        cancelled = true;
        stream.disconnect();
        return;
      }
      if (status.connected) {
        if (hasConnected) void reload();
        hasConnected = true;
      }
    });

    void stream.connect().catch(() => undefined);
    void reload();

    return () => {
      cancelled = true;
      unsubscribe();
      unsubscribeStatus();
      stream.disconnect();
    };
  }, [enabled, runId, sessionId, turnId]);
}
