import { useEffect, useLayoutEffect, useMemo } from 'react';
import { useChatComposerController } from '@/hooks/useChatComposerController';
import type { ChatTimelineMessage } from '@/domain/chat/state';
import {
  findLatestPendingResponseTurn,
  resolvePendingTurnFromHistory,
} from '@/domain/chat/turn-completion';

type RecoveryOptions = Pick<ReturnType<typeof useChatComposerController>,
  'trackPendingResponseTurn' | 'pendingResponseTurnId' | 'clearPendingResponseTurn'
> & {
  allowInterjection: boolean;
  currentSessionId: string | null;
  storedMessages: ChatTimelineMessage[];
  presentationNowMs: number;
};

export function useChatPendingTurnRecovery({
  allowInterjection, currentSessionId, storedMessages, presentationNowMs, trackPendingResponseTurn,
  pendingResponseTurnId, clearPendingResponseTurn,
}: RecoveryOptions) {
  const recoveredPendingResponseTurnId = useMemo(() => (
    allowInterjection
      ? null
      : findLatestPendingResponseTurn(storedMessages, presentationNowMs)
  ), [allowInterjection, presentationNowMs, storedMessages]);

  useLayoutEffect(() => {
    if (!currentSessionId || !recoveredPendingResponseTurnId) {
      return;
    }
    trackPendingResponseTurn(currentSessionId, recoveredPendingResponseTurnId);
  }, [
    currentSessionId,
    recoveredPendingResponseTurnId,
    trackPendingResponseTurn,
  ]);

  const pendingTurnHistoryResolution = useMemo(() => (
    currentSessionId && pendingResponseTurnId
      ? resolvePendingTurnFromHistory(
        storedMessages,
        pendingResponseTurnId,
        presentationNowMs,
        { resolveMissing: false },
      )
      : null
  ), [
    currentSessionId,
    pendingResponseTurnId,
    presentationNowMs,
    storedMessages,
  ]);

  useEffect(() => {
    if (
      !currentSessionId
      || !pendingResponseTurnId
      || !pendingTurnHistoryResolution?.resolved
    ) {
      return;
    }
    clearPendingResponseTurn({
      sessionId: currentSessionId,
      turnId: pendingResponseTurnId,
    });
  }, [
    clearPendingResponseTurn,
    currentSessionId,
    pendingResponseTurnId,
    pendingTurnHistoryResolution,
  ]);
  return pendingTurnHistoryResolution;
}
