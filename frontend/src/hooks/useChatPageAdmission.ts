import React, { useLayoutEffect, useRef } from 'react';
import { useChatSessionLifecycle } from '@/hooks/useChatSessionLifecycle';
import {
  ChatTurnAdmissionCoordinator,
  type ExistingTurnAdmissionCheck,
  type RunWithChatTurnAdmission,
} from '@/hooks/chatTurnAdmission';
import {
  findLatestPendingResponseTurn,
  resolvePendingTurnFromHistory,
} from '@/domain/chat/turn-completion';

type AdmissionOptions = Pick<ReturnType<typeof useChatSessionLifecycle>,
  'ensureSessionHistoryReady' | 'interjectionSettingLoaded' | 'allowInterjection'
>;

export function useChatPageAdmission({
  ensureSessionHistoryReady, interjectionSettingLoaded, allowInterjection,
}: AdmissionOptions) {
  const inlineSkillReconciliationRef = useRef<(
    sessionId: string,
    excludedRetryKey?: string,
  ) => Promise<ExistingTurnAdmissionCheck>>(async () => ({
    kind: 'unconfirmed',
  }));
  const reconcileInlineSkillBeforeComposerTurn = React.useCallback((
    sessionId: string,
    excludedRetryKey?: string,
  ) => inlineSkillReconciliationRef.current(
    sessionId,
    excludedRetryKey,
  ), []);
  const turnAdmissionCoordinatorRef = useRef<ChatTurnAdmissionCoordinator | null>(
    null,
  );
  if (!turnAdmissionCoordinatorRef.current) {
    turnAdmissionCoordinatorRef.current = new ChatTurnAdmissionCoordinator();
  }
  const ensureAdmissionHistoryReady = React.useCallback(async (
    sessionId: string,
  ): Promise<boolean> => {
    const historyState = await ensureSessionHistoryReady(sessionId);
    if (!historyState.loaded) {
      return false;
    }
    const pendingTurnId = findLatestPendingResponseTurn(
      historyState.messages,
      Date.now(),
    );
    if (pendingTurnId) {
      turnAdmissionCoordinatorRef.current!.markPendingTurn(
        sessionId,
        pendingTurnId,
      );
      return true;
    }
    const trackedTurnId = turnAdmissionCoordinatorRef.current!
      .getPendingTurnId(sessionId);
    if (
      trackedTurnId
      && resolvePendingTurnFromHistory(
        historyState.messages,
        trackedTurnId,
        Date.now(),
        { resolveMissing: false },
      ).resolved
    ) {
      turnAdmissionCoordinatorRef.current!.clearPendingTurn(
        sessionId,
        trackedTurnId,
      );
    }
    return true;
  }, [ensureSessionHistoryReady]);
  const runWithTurnAdmission = React.useCallback<RunWithChatTurnAdmission>(
    (sessionId, kind, operation) => (
      turnAdmissionCoordinatorRef.current!.run(
        sessionId,
        kind,
        ensureAdmissionHistoryReady,
        operation,
      )
    ),
    [ensureAdmissionHistoryReady],
  );
  const markAdmissionPendingTurn = React.useCallback((
    sessionId: string,
    turnId: string,
  ) => {
    turnAdmissionCoordinatorRef.current!.markPendingTurn(
      sessionId,
      turnId,
    );
  }, []);
  const clearAdmissionPendingTurn = React.useCallback((
    sessionId: string,
    turnId?: string,
  ) => {
    turnAdmissionCoordinatorRef.current!.clearPendingTurn(
      sessionId,
      turnId,
    );
  }, []);
  useLayoutEffect(() => {
    turnAdmissionCoordinatorRef.current!.setInterjectionPolicy({
      loaded: interjectionSettingLoaded,
      allow: allowInterjection,
    });
  }, [allowInterjection, interjectionSettingLoaded]);
  const clearAllAdmissionPendingTurns = React.useCallback(() => {
    turnAdmissionCoordinatorRef.current!.clearAllPendingTurns();
  }, []);
  return {
    turnAdmissionCoordinatorRef, reconcileInlineSkillBeforeComposerTurn, inlineSkillReconciliationRef,
    markAdmissionPendingTurn, clearAdmissionPendingTurn, clearAllAdmissionPendingTurns, runWithTurnAdmission,
  };
}
