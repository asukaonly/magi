import { act, render, renderHook, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { messagesApi } from '@/api';
import type { ConversationHistory } from '@/api/modules/messages';
import { TimelineExecutionPanel } from '@/components/chat/TimelineExecutionPanel';
import { projectExecutionProgressPresentation } from '@/domain/chat/presentation';
import { normalizeHistoryMessages } from '@/domain/chat/state';
import { invalidateChatHistorySession } from '@/hooks/chatRetryInvalidation';
import { useLiveTurnProgress } from '@/hooks/useLiveTurnProgress';
import type { RealtimeMessage } from '@/realtime/provider';
import type { EventConnectionStatus } from '@/realtime/sse-client';
import { useConversationStore } from '@/stores/conversation-store';
import { turnProgress } from '@/test/trace';

const stream = vi.hoisted(() => ({
  status: [] as Array<(status: EventConnectionStatus) => void>,
  listeners: [] as Array<(message: RealtimeMessage) => void>,
  connect: vi.fn().mockResolvedValue(undefined),
  disconnect: vi.fn(),
  unsubscribe: vi.fn(),
  unsubscribeStatus: vi.fn(),
  throwOnCreate: false,
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, values?: Record<string, unknown>) => (
      values && 'count' in values ? `${key}:${String(values.count)}` : key
    ),
  }),
}));

vi.mock('@/api', () => ({ messagesApi: { getHistory: vi.fn() } }));
vi.mock('@/realtime/desktop-client', () => ({
  createDesktopEventClient: (scope: string) => {
    if (stream.throwOnCreate) {
      throw new Error('Service identity is unavailable');
    }
    expect(scope).toBe('diagnostics');
    return {
      connect: stream.connect,
      disconnect: stream.disconnect,
      subscribeStatus(listener: (status: EventConnectionStatus) => void) {
        stream.status.push(listener);
        return stream.unsubscribeStatus;
      },
      subscribe(listener: (message: RealtimeMessage) => void) {
        stream.listeners.push(listener);
        return stream.unsubscribe;
      },
    };
  },
}));

const getHistory = vi.mocked(messagesApi.getHistory);
const chat = () => useConversationStore.getState();

function seedRunningTurn(sessionId = 'session-1', turnId = 'turn-1') {
  chat().setCurrentSessionId(sessionId);
  const initial = turnProgress(turnId, {
    sessionId,
    summary: { active_steps: 0, completed_steps: 0, failed_steps: 0, trace_available: false },
  });
  chat().receiveHistory(sessionId, normalizeHistoryMessages(initial.messages), initial.history_version);
}

function deferredHistory() {
  let resolve!: (data: ConversationHistory) => void;
  const promise = new Promise<ConversationHistory>((yes) => { resolve = yes; });
  getHistory.mockReturnValueOnce(promise);
  return { resolve };
}

beforeEach(() => {
  stream.listeners.length = 0;
  stream.status.length = 0;
  stream.throwOnCreate = false;
  getHistory.mockReset();
  vi.clearAllMocks();
  seedRunningTurn();
});

afterEach(() => {
  chat().reset();
});

describe('useLiveTurnProgress', () => {
  it('stays idle until enabled, then fetches immediately and coalesces diagnostics updates', async () => {
    const first = deferredHistory();
    const second = deferredHistory();
    const { rerender, unmount } = renderHook(
      ({ enabled }) => useLiveTurnProgress({
        enabled,
        sessionId: 'session-1',
        turnId: 'turn-1',
        runId: 'run-1',
      }),
      { initialProps: { enabled: false } },
    );

    expect(stream.connect).not.toHaveBeenCalled();
    expect(getHistory).not.toHaveBeenCalled();

    rerender({ enabled: true });
    expect(stream.connect).toHaveBeenCalledTimes(1);
    expect(getHistory).toHaveBeenCalledTimes(1);
    expect(getHistory).toHaveBeenCalledWith('local_user', 'session-1', { turn_id: 'turn-1', limit: 1 });

    // Burst of updates for the active turn coalesces into one trailing fetch;
    // events for other turns/sessions/users are ignored.
    const listener = stream.listeners[0];
    act(() => {
      listener({
        event: 'execution_trace_update',
        data: { user_id: 'local_user', session_id: 'session-1', turn_id: 'turn-1', refresh_trace: true },
      });
      listener({
        event: 'execution_trace_update',
        data: { user_id: 'local_user', session_id: 'session-1', turn_id: 'turn-1', refresh_trace: true },
      });
      listener({
        event: 'execution_trace_update',
        data: { user_id: 'local_user', session_id: 'session-1', turn_id: 'other-turn', refresh_trace: true },
      });
    });
    expect(getHistory).toHaveBeenCalledTimes(1);

    await act(async () => {
      first.resolve(turnProgress('turn-1', {
        summary: { active_steps: 1, completed_steps: 2, failed_steps: 0, trace_available: true },
      }));
    });
    expect(getHistory).toHaveBeenCalledTimes(2);
    expect(chat().messagesBySession['session-1'][1].traceSummary).toMatchObject({
      activeSteps: 1,
      completedSteps: 2,
      failedSteps: 0,
      traceAvailable: true,
    });

    await act(async () => {
      second.resolve(turnProgress('turn-1', {
        summary: { active_steps: 0, completed_steps: 3, failed_steps: 1, trace_available: true },
      }));
    });
    expect(chat().messagesBySession['session-1'][1].traceSummary).toMatchObject({
      activeSteps: 0,
      completedSteps: 3,
      failedSteps: 1,
      traceAvailable: true,
    });

    // Unrelated updates after settling do not trigger extra fetches.
    act(() => {
      listener({
        event: 'execution_trace_update',
        data: { user_id: 'other', session_id: 'session-1', turn_id: 'turn-1' },
      });
      listener({
        event: 'execution_trace_update',
        data: { user_id: 'local_user', session_id: 'other', turn_id: 'turn-1' },
      });
    });
    expect(getHistory).toHaveBeenCalledTimes(2);

    unmount();
    expect(stream.disconnect).toHaveBeenCalledTimes(1);
    expect(stream.unsubscribe).toHaveBeenCalledTimes(1);
  });

  it('refreshes on diagnostics reconnect and stops on access revocation or invalidated history', async () => {
    const inFlight = deferredHistory();
    renderHook(() => useLiveTurnProgress({
      enabled: true,
      sessionId: 'session-1',
      turnId: 'turn-1',
      runId: 'run-1',
    }));

    invalidateChatHistorySession('session-1');
    await act(async () => {
      inFlight.resolve(turnProgress('turn-1', {
        summary: { active_steps: 2, completed_steps: 5, failed_steps: 1, trace_available: true },
      }));
    });
    // Invalidated read must not overwrite store state.
    expect(chat().messagesBySession['session-1'][1].traceSummary?.completedSteps).toBe(0);

    getHistory.mockResolvedValueOnce(turnProgress('turn-1', {
      summary: { active_steps: 1, completed_steps: 1, failed_steps: 0, trace_available: true },
    }));
    const emitStatus = (connected: boolean, accessDenied = false) => stream.status[0]({
      connected, accessDenied, lastError: null, reconnectAttempts: 0,
    });
    await act(async () => {
      emitStatus(true);
      emitStatus(false);
      emitStatus(true);
    });
    expect(getHistory).toHaveBeenCalledTimes(2);
    expect(chat().messagesBySession['session-1'][1].traceSummary?.completedSteps).toBe(1);

    act(() => emitStatus(false, true));
    expect(stream.disconnect).toHaveBeenCalledTimes(1);
  });

  it('does not throw when runtime server identity is unavailable', () => {
    stream.throwOnCreate = true;
    expect(() => {
      renderHook(() => useLiveTurnProgress({
        enabled: true,
        sessionId: 'session-1',
        turnId: 'turn-1',
        runId: 'run-1',
      }));
    }).not.toThrow();
    expect(getHistory).not.toHaveBeenCalled();
  });
});

describe('TimelineExecutionPanel live expansion refresh', () => {
  it('subscribes only while expanded and updates step counts and trace entry live', async () => {
    getHistory
      .mockResolvedValueOnce(turnProgress('turn-1', {
        summary: { active_steps: 1, completed_steps: 2, failed_steps: 0, trace_available: true },
      }))
      .mockResolvedValueOnce(turnProgress('turn-1', {
        summary: { active_steps: 0, completed_steps: 3, failed_steps: 1, trace_available: true },
      }));

    const Harness = () => {
      const message = useConversationStore((state) => state.messagesBySession['session-1']?.[1]);
      if (!message) return null;
      const executionProgress = projectExecutionProgressPresentation(message, {
        executionControlByTurnId: {},
        cancellingTurnIds: [],
        detachingTurnIds: [],
        variant: 'card',
      });
      return (
        <TimelineExecutionPanel
          message={message}
          executionProgress={executionProgress}
          variant="card"
          shouldReduceMotion
          execution={{
            sessionId: 'session-1',
            onOpenTraceDrawer: vi.fn(),
            onRequestRunCancel: vi.fn(),
            onRequestRunDetach: vi.fn(),
          }}
        />
      );
    };

    render(<Harness />);
    expect(stream.connect).not.toHaveBeenCalled();

    await userEvent.click(screen.getByRole('button', { name: 'chat.runtime.expand' }));

    await waitFor(() => {
      expect(screen.getByText('chat.trace.active:1')).toBeInTheDocument();
      expect(screen.getByText('chat.trace.done:2')).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'chat.trace.view' })).toBeInTheDocument();
    });

    await act(async () => {
      stream.listeners[0]({
        event: 'execution_trace_update',
        data: { user_id: 'local_user', session_id: 'session-1', turn_id: 'turn-1', refresh_trace: true },
      });
    });

    await waitFor(() => {
      expect(screen.getByText('chat.trace.done:3')).toBeInTheDocument();
      expect(screen.getByText('chat.trace.failedCount:1')).toBeInTheDocument();
    });

    await userEvent.click(screen.getByRole('button', { name: 'chat.runtime.collapse' }));
    expect(stream.disconnect).toHaveBeenCalledTimes(1);
  });
});
