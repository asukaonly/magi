import { type TurnRead, useChatTurnProgress } from './useChatTurnProgress';
import type { ExecutionControlPayload } from '@/api/event-contract';
import { useCallback, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { toast } from 'sonner';
import { messagesApi } from '@/api';
import { DEFAULT_USER_ID } from '@/constants';
import type { TurnExecutionControlState } from '@/domain/chat/presentation';
import { isTerminalRunState } from '@/domain/chat/turn-completion';

const EMPTY_EXECUTION_CONTROLS: Record<string, TurnExecutionControlState> = {};
const USER_ID = DEFAULT_USER_ID;

type RunControlIdentity = {
  sessionId: string;
  turnId: string;
};

export type RunCancelOutcome = 'pending' | 'settled' | 'failed' | 'ignored';

type UseChatExecutionControlsOptions = {
  currentSessionId: string | null;
};

const runControlKey = ({ sessionId, turnId }: RunControlIdentity): string => (
  `${sessionId}\u0000${turnId}`
);

function usePendingTurns(sessionId: string | null) {
  const pending = useRef(new Map<string, RunControlIdentity>());
  const [turns, setTurns] = useState<RunControlIdentity[]>([]);
  const ids = useMemo(() => turns
    .filter((item) => item.sessionId === sessionId)
    .map((item) => item.turnId), [turns, sessionId]);

  const begin = useCallback((identity: RunControlIdentity) => {
    const key = runControlKey(identity);
    if (pending.current.has(key)) return false;
    pending.current.set(key, identity);
    setTurns([...pending.current.values()]);
    return true;
  }, []);

  const release = useCallback((identity: RunControlIdentity) => {
    if (!pending.current.delete(runControlKey(identity))) return false;
    setTurns([...pending.current.values()]);
    return true;
  }, []);

  return { ids, begin, release };
}

export function useChatExecutionControls({
  currentSessionId,
}: UseChatExecutionControlsOptions) {
  const { t } = useTranslation('app');
  const refreshProgress = useChatTurnProgress(currentSessionId);
  const { ids: cancellingTurnIds, begin: beginCancelling, release: releaseCancelling } = usePendingTurns(currentSessionId);
  const { ids: detachingTurnIds, begin: beginDetaching, release: releaseDetaching } = usePendingTurns(currentSessionId);
  const [executionControlBySession, setExecutionControlBySession] = useState<
    Record<string, Record<string, TurnExecutionControlState>>
  >({});
  const executionControlByTurnId = currentSessionId
    ? executionControlBySession[currentSessionId] ?? EMPTY_EXECUTION_CONTROLS
    : EMPTY_EXECUTION_CONTROLS;

  const settleTurnFromHistory = useCallback((
    sessionId: string,
    turnId: string,
    terminalRunState: string,
  ) => {
    const normalizedSessionId = String(sessionId || '').trim();
    const normalizedTurnId = String(turnId || '').trim();
    const normalizedState = String(terminalRunState || '').trim().toLowerCase();
    if (
      !normalizedSessionId
      || !normalizedTurnId
      || !isTerminalRunState(normalizedState)
    ) {
      return;
    }
    const identity = {
      sessionId: normalizedSessionId,
      turnId: normalizedTurnId,
    };
    setExecutionControlBySession((current) => ({
      ...current,
      [normalizedSessionId]: {
        ...(current[normalizedSessionId] || {}),
        [normalizedTurnId]: {
          state: normalizedState, canCancel: false, runId: null,
          label: null,
        },
      },
    }));
    releaseCancelling(identity);
    releaseDetaching(identity);
  }, [releaseCancelling, releaseDetaching]);

  const requestRunCancel = useCallback(async (turnId: string): Promise<RunCancelOutcome> => {
    const sessionId = String(currentSessionId || '').trim();
    const normalizedTurnId = String(turnId || '').trim();
    if (!sessionId || !normalizedTurnId) return 'ignored';
    const identity = { sessionId, turnId: normalizedTurnId };
    if (!beginCancelling(identity)) return 'ignored';
    try {
      const response = await messagesApi.cancelRun(USER_ID, sessionId, {
        reason: 'user_cancel',
        turnId: normalizedTurnId,
      });
      if (response.success === false) {
        releaseCancelling(identity);
        return 'settled';
      }
      const state = String(response.data?.status || '').trim().toLowerCase();
      if (isTerminalRunState(state)) {
        settleTurnFromHistory(sessionId, normalizedTurnId, state);
        return 'settled';
      }
      return 'pending';
    } catch (error) {
      console.error(error);
      toast.error(t('chat.trace.cancelFailed'));
      releaseCancelling(identity);
      return 'failed';
    }
  }, [beginCancelling, currentSessionId, releaseCancelling, settleTurnFromHistory, t]);

  const requestRunDetach = useCallback(async (turnId: string) => {
    const sessionId = String(currentSessionId || '').trim();
    const normalizedTurnId = String(turnId || '').trim();
    if (!sessionId || !normalizedTurnId) return;
    const identity = { sessionId, turnId: normalizedTurnId };
    if (!beginDetaching(identity)) return;
    try {
      const response = await messagesApi.detachRun(USER_ID, sessionId, {
        reason: 'user_detach',
        turnId: normalizedTurnId,
      });
      if (response.success && response.data?.status === 'detaching'
        && response.data.session_id === sessionId && response.data.detach_anchor_turn_id === normalizedTurnId) {
        return;
      }
    } catch (error) {
      console.error(error);
    }
    if (releaseDetaching(identity)) toast.error(t('chat.trace.detachFailed'));
  }, [beginDetaching, currentSessionId, releaseDetaching, t]);

  const handleTurnExecutionControlEvent = useCallback((payload: ExecutionControlPayload, mode: TurnRead) => {
    const { session_id: sessionId, turn_id: turnId } = payload;
    const state = payload.state.trim().toLowerCase();
    refreshProgress(payload, mode);
    const identity = { sessionId, turnId };

    setExecutionControlBySession((current) => ({
      ...current,
      [sessionId]: {
        ...(current[sessionId] || {}),
        [turnId]: {
          state,
          canCancel: payload.can_cancel,
          runId: payload.run_id ?? null,
          label: payload.label?.trim() || null,
        },
      },
    }));

    if (state === 'cancelling') {
      releaseDetaching(identity);
      beginCancelling(identity);
    } else if (state === 'detaching') {
      beginDetaching(identity);
    } else if (isTerminalRunState(state)) {
      releaseCancelling(identity);
      releaseDetaching(identity);
    }
  }, [beginCancelling, beginDetaching, refreshProgress, releaseCancelling, releaseDetaching]);

  return {
    cancellingTurnIds,
    detachingTurnIds,
    executionControlByTurnId,
    requestRunCancel,
    requestRunDetach,
    handleTurnExecutionControlEvent,
    settleTurnFromHistory,
  };
}
