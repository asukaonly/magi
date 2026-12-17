import { useCallback, useContext } from 'react';
import type { ChatMemorySource } from '@/api/modules/memory/chatChanges';
import { DEFAULT_USER_ID } from '@/constants';
import { isRecord } from '@/utils/value-guards';
import { RealtimeContext } from './provider';

/** Wake the current receipt only. The authenticated read still owns its contents. */
export function useChatProjectionSubscription({ sessionId, messageId }: ChatMemorySource) {
  const context = useContext(RealtimeContext);
  return useCallback((refresh: () => void) => {
    if (!context) return;
    const whenVisible = () => {
      if (document.visibilityState === 'hidden') return;
      document.removeEventListener('visibilitychange', whenVisible);
      refresh();
    };
    const unsubscribe = context.subscribe(({ event, data }) => {
      if (event !== 'chat_memory_projected' || !isRecord(data)
        || data.user_id !== DEFAULT_USER_ID || data.session_id !== sessionId || data.message_id !== messageId) return;
      if (document.visibilityState === 'hidden') document.addEventListener('visibilitychange', whenVisible);
      else whenVisible();
    });
    return () => {
      document.removeEventListener('visibilitychange', whenVisible);
      unsubscribe();
    };
  }, [context, sessionId, messageId]);
}
