import { useCallback, useLayoutEffect, useRef } from 'react';
import { messagesApi } from '@/api';
import type { ExecutionControlPayload } from '@/api/event-contract';
import { DEFAULT_USER_ID } from '@/constants';
import { normalizeHistoryMessages } from '@/domain/chat/state';
import { canApplyRealtimeChatProjection } from '@/realtime/chat-projection-retirement';
import { useConversationStore } from '@/stores/conversation-store';
import { captureChatHistoryGuard, isChatHistoryGuardCurrent } from './chatRetryInvalidation';

export type TurnRead = 'progress' | 'reconcile';

type PendingRead = { hint: ExecutionControlPayload };

/** A later hint invalidates an in-flight snapshot and requires one fresh read. */
export function useChatTurnProgress(currentSessionId: string | null) {
  const requests = useRef(new Map<string, PendingRead>());
  useLayoutEffect(() => {
    const pending = requests.current;
    return () => pending.clear();
  }, [currentSessionId]);

  return useCallback((hint: ExecutionControlPayload, mode: TurnRead) => {
    const { session_id: sessionId, turn_id: turnId } = hint;
    if (hint.user_id !== DEFAULT_USER_ID || sessionId !== currentSessionId) return;
    const pending = requests.current;
    if (mode === 'reconcile') {
      pending.delete(turnId);
      return;
    }
    const reading = pending.get(turnId);
    if (reading) {
      reading.hint = hint;
      return;
    }
    const request = { hint };
    pending.set(turnId, request);
    const refresh = async () => {
      try {
        while (pending.get(turnId) === request) {
          const current = request.hint;
          const guard = captureChatHistoryGuard(sessionId);
          // The turn query returns the input anchor with the latest visible row.
          const page = await messagesApi.getHistory(
            DEFAULT_USER_ID, sessionId, { turn_id: turnId, limit: 1 },
          ).catch(() => null);
          if (pending.get(turnId) !== request) return;
          if (current !== request.hint) continue;
          if (!page || !isChatHistoryGuardCurrent(guard)) return;
          if (page.user_id !== DEFAULT_USER_ID || page.session_id !== sessionId
            || !canApplyRealtimeChatProjection('turn_execution_control', current)) return;
          const anchor = page.messages.find(item => item.role === 'user');
          if (current.run_id && anchor?.run_state?.run_id !== current.run_id) return;
          useConversationStore.getState().receiveTurnProgress(
            sessionId, turnId, normalizeHistoryMessages(page.messages), page.history_version,
          );
          return;
        }
      } finally {
        if (pending.get(turnId) === request) pending.delete(turnId);
      }
    };
    void refresh();
  }, [currentSessionId]);
}
