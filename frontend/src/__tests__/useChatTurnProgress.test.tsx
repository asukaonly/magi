import { applyRealtimeStoreProjection } from '@/realtime/store-projection';
import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { messagesApi } from '@/api';
import type { ConversationHistory } from '@/api/modules/messages';
import type { ExecutionControlPayload } from '@/api/event-contract';
import { invalidateChatHistorySession } from '@/hooks/chatRetryInvalidation';
import { useChatTurnProgress } from '@/hooks/useChatTurnProgress';
import { useConversationStore } from '@/stores/conversation-store';
import { turnProgress } from '@/test/trace';

vi.mock('@/api', () => ({ messagesApi: { getHistory: vi.fn() } }));

const hint: ExecutionControlPayload = {
  user_id: 'local_user', session_id: 'session-1', turn_id: 'turn', state: 'running',
  can_cancel: true, timestamp: 1, run_id: 'run-1',
};
const history = vi.mocked(messagesApi.getHistory);
const chat = () => useConversationStore.getState();
const messages = (id = 'session-1') => chat().messagesBySession[id];
const start = (sessionId: string) => {
  chat().setCurrentSessionId(sessionId);
  chat().appendPendingTurn({ sessionId, turnId: 'turn', timestamp: 1, input: 'Own input' });
};

function pending() {
  let resolve!: (data: ConversationHistory) => void;
  let reject!: (reason: Error) => void;
  history.mockReturnValueOnce(new Promise<ConversationHistory>((yes, no) => { resolve = yes; reject = no; }));
  return { resolve, reject };
}

beforeEach(() => {
  start('session-1');
  history.mockReset();
});

afterEach(() => chat().reset());

describe('scoped turn reads', () => {
  it.each(['success', 'failure'])('reads once more for later hints after %s', async outcome => {
    const first = pending();
    const last = pending();
    const { result } = renderHook(() => useChatTurnProgress('session-1'));
    result.current(hint, 'progress');
    result.current({ ...hint, state: 'cancelling' }, 'progress');
    result.current({ ...hint, state: 'cancelled', can_cancel: false }, 'progress');
    expect(history).toHaveBeenCalledTimes(1);
    await act(async () => {
      if (outcome === 'success') first.resolve(turnProgress('turn'));
      else first.reject(new Error('Temporary failure'));
    });
    expect(messages()).toHaveLength(1);
    expect(history).toHaveBeenCalledTimes(2);
    expect(history).toHaveBeenLastCalledWith('local_user', 'session-1', { turn_id: 'turn', limit: 1 });
    await act(async () => last.resolve(turnProgress('turn', { state: 'cancelled' })));
    expect(messages()).toMatchObject([
      { content: 'Own input', runState: { can_cancel: false } },
      { kind: 'status', runState: { state: 'cancelled' } },
    ]);
  });

  it('isolates equal turn ids and rejects a response after leaving its session', async () => {
    const first = pending();
    const { result, rerender } = renderHook(useChatTurnProgress, { initialProps: 'session-1' });
    result.current(hint, 'progress');
    start('other');
    rerender('other');
    history.mockResolvedValueOnce(turnProgress('turn', { sessionId: 'other', headline: 'Other' }));
    await act(async () => result.current({ ...hint, session_id: 'other' }, 'progress'));
    chat().setCurrentSessionId('session-1');
    rerender('session-1');
    await act(async () => first.resolve(turnProgress('turn')));
    expect(messages('other')[1].content).toBe('Other');
    expect(messages()).toHaveLength(1);
  });

  it.each(['unmount', 'reconcile', 'delete', 'final', 'newer', 'list'] as const)(
    'does not activate a stale read after %s', async boundary => {
      const first = pending();
      const { result, unmount } = renderHook(() => useChatTurnProgress('session-1'));
      result.current(hint, 'progress');
      if (boundary === 'unmount') unmount();
      if (boundary === 'reconcile') result.current({ ...hint, state: 'completed' }, 'reconcile');
      if (boundary === 'delete') invalidateChatHistorySession('session-1');
      if (boundary === 'final') applyRealtimeStoreProjection({ event: 'agent_response', data: {
        user_id: 'local_user', is_final: true, message_kind: 'assistant_final',
        session_id: 'session-1', turn_id: 'turn', message_id: 'receipt', content: 'Kept', timestamp: 2,
      } });
      if (boundary === 'newer') chat().receiveHistory('session-1', messages(), 11);
      if (boundary === 'list') chat().upsertSession({ ...chat().sessionsById['session-1'], history_version: 11 });
      const previous = messages();
      await act(async () => first.resolve(turnProgress('turn')));
      expect(messages()).toBe(previous);
      expect(history).toHaveBeenCalledTimes(1);
    },
  );

  it('requires the same user, session, run and turn', async () => {
    const { result } = renderHook(() => useChatTurnProgress('session-1'));
    result.current({ ...hint, user_id: 'other' }, 'progress');
    result.current({ ...hint, session_id: 'other' }, 'progress');
    expect(history).not.toHaveBeenCalled();
    for (const page of [
      { ...turnProgress('turn'), user_id: 'other' },
      turnProgress('turn', { sessionId: 'other' }),
      turnProgress('turn', { runId: 'other' }),
      turnProgress('other'),
    ]) {
      history.mockResolvedValueOnce(page);
      await act(async () => result.current(hint, 'progress'));
      expect(messages()).toHaveLength(1);
    }
  });
});
