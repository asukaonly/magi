import { applyRealtimeStoreProjection } from '@/realtime/store-projection';
import { useEffect } from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { RealtimeProvider, useRealtime, type RealtimeMessage } from '@/realtime/provider';
import { useChatTraceStore } from '@/stores';
import { useConversationStore } from '@/stores/conversation-store';
import { useNotificationStore } from '@/stores/notifications';
import * as notificationsApi from '@/api/modules/notifications';
import * as desktopNotifications from '@/runtime/desktop-notifications';
import { APP_EVENTS } from '@/constants/events';
import type { EventConnectionStatus } from '@/realtime/sse-client';
import { requestRuntimeReconnect } from '@/runtime/config';

vi.mock('@/runtime/config', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/runtime/config')>(),
  getRuntimeConfig: () => ({ apiBaseUrl: 'https://center.example/api', serverId: 'cde1b1d1-7f23-4b95-a5d4-04e84d209af0' }),
  requestRuntimeReconnect: vi.fn(),
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string) => key,
  }),
}));

const { connectMock } = vi.hoisted(() => ({ connectMock: vi.fn<() => Promise<void>>() }));

let bridgeListener: ((message: Record<string, unknown>) => void) | null = null;
let statusListener: ((status: EventConnectionStatus) => void) | null = null;

vi.mock('@/realtime/sse-client', () => ({
  SseClient: class {
    subscribe(listener: (message: Record<string, unknown>) => void) {
      bridgeListener = listener;
      return () => {
        if (bridgeListener === listener) {
          bridgeListener = null;
        }
      };
    }

    connect() { return connectMock(); }

    subscribeStatus(listener: (status: EventConnectionStatus) => void) {
      statusListener = listener;
      return () => { statusListener = null; };
    }

    disconnect() {
      bridgeListener = null;
    }
  },
}));

function RealtimeProbe({ onMessage }: { onMessage: (message: RealtimeMessage) => void }) {
  const { subscribe } = useRealtime();

  useEffect(() => subscribe(onMessage), [onMessage, subscribe]);

  return null;
}

describe('RealtimeProvider', () => {
  it('dispatches scoped controls through the product stream without diagnostics', () => {
    const onMessage = vi.fn();
    render(<RealtimeProvider><RealtimeProbe onMessage={onMessage} /></RealtimeProvider>);
    const data = {
      user_id: 'local_user', session_id: 'sid-1', turn_id: 'turn', run_id: 'run',
      state: 'running', label: null, can_cancel: true, timestamp: 1,
    };
    const event = 'turn_execution_control';
    act(() => {
      bridgeListener?.({ event, data: { ...data, user_id: 'other' } });
      bridgeListener?.({ event, data: { ...data, state: '' } });
      bridgeListener?.({ event, data: { ...data, extra: true } });
      bridgeListener?.({ event, data });
    });
    expect(onMessage).toHaveBeenCalledExactlyOnceWith({ event, data });
  });
  it('retires old citations on a memory change while keeping independent chat text', () => {
    render(<RealtimeProvider><div /></RealtimeProvider>);
    applyRealtimeStoreProjection({ event: 'agent_response', data: {
      user_id: 'local_user', is_final: true, message_kind: 'assistant_final',
      session_id: 'work', turn_id: 'reply-1', content: 'independent answer', timestamp: 10, message_id: 'msg-1',
      message_payload: { recalled_memories: [{ text: 'private-marker' }], other: 'preserved' },
    } });
    expect(JSON.stringify(useConversationStore.getState().messagesBySession)).toContain('private-marker');
    act(() => bridgeListener?.({ event: 'state.changed', data: { resource: 'memory' } }));
    const messages = useConversationStore.getState().messagesBySession.work;
    expect(JSON.stringify(messages)).not.toContain('private-marker');
    expect(messages[0]).toMatchObject({ content: 'independent answer', payload: { other: 'preserved' } });
  });

  beforeEach(() => {
    connectMock.mockReset().mockResolvedValue();
    useConversationStore.getState().reset();
    useChatTraceStore.getState().reset();
    useConversationStore.getState().hydrateSessions([
      {
        session_id: 'sid-1',
        title: 'Chat',
        last_message_preview: '',
        last_user_message_preview: '',
        title_overridden: false,
        last_timestamp: 0,
        message_count: 0,
        workspace_path: null,
      },
    ], 'sid-1');
  });

  afterEach(() => {
    cleanup();
    bridgeListener = null;
    useConversationStore.getState().reset();
    useChatTraceStore.getState().reset();
    vi.clearAllMocks();
  });

  it('leaves the draft mounted without a global warning while the client retries', async () => {
    connectMock.mockRejectedValueOnce(new Error('Bridge failed'));
    render(<RealtimeProvider><input aria-label="draft" defaultValue="Current draft" /></RealtimeProvider>);
    await act(async () => {});
    act(() => statusListener?.({ connected: false, reconnectAttempts: 1, lastError: 'Offline', accessDenied: false }));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    const sync = vi.fn();
    window.addEventListener(APP_EVENTS.SESSION_SYNC, sync);
    act(() => statusListener?.({ connected: true, reconnectAttempts: 0, lastError: null, accessDenied: false }));
    expect(sync).toHaveBeenCalledOnce();
    expect(screen.getByRole('textbox', { name: 'draft' })).toHaveValue('Current draft');
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    expect(connectMock).toHaveBeenCalledOnce();
    window.removeEventListener(APP_EVENTS.SESSION_SYNC, sync);
  });

  it('keeps a repair entry for rejected authorization and clears it on recovery', async () => {
    render(<RealtimeProvider><div>Current page</div></RealtimeProvider>);
    act(() => statusListener?.({ connected: false, reconnectAttempts: 1, lastError: 'Denied', accessDenied: true }));
    expect(screen.getByRole('alert')).toHaveTextContent('shell.connectionAccessDenied');
    fireEvent.click(screen.getByRole('button', { name: 'shell.reconnect' }));
    expect(requestRuntimeReconnect).toHaveBeenCalledOnce();
    act(() => statusListener?.({ connected: true, reconnectAttempts: 0, lastError: null, accessDenied: false }));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(screen.getByText('Current page')).toBeInTheDocument();
  });

  it('ignores a private trace update on the product stream', async () => {
    render(
      <RealtimeProvider>
        <div />
      </RealtimeProvider>,
    );

    act(() => {
      bridgeListener?.({
        event: 'execution_trace_update',
        data: {
          session_id: 'sid-1',
          turn_id: 'turn-trace',
          trace_summary: {
            turn_id: 'turn-trace',
            mode: 'agent_run',
            status: 'running',
            headline: 'Tracing execution',
            active_steps: 1,
            completed_steps: 0,
            failed_steps: 0,
            duration_seconds: 0.2,
            trace_available: true,
          },
        },
      });
    });

    expect(useConversationStore.getState().messagesBySession['sid-1']).toBeUndefined();
    expect(useChatTraceStore.getState().selection).toBeNull();
  });

  it('projects a silent turn through the shared store path', async () => {
    useConversationStore.getState().upsertMessage('sid-1', {
      id: 'msg-user-only',
      role: 'user',
      kind: 'user',
      messageKind: 'user_text',
      content: 'Inspect the runtime path',
      timestamp: 1000,
      turnId: 'turn-no-bubble',
    });

    render(
      <RealtimeProvider>
        <div />
      </RealtimeProvider>,
    );

    act(() => {
      bridgeListener?.({
        event: 'turn_ux_plan',
        data: {
          user_id: 'local_user', timestamp: 1,
          session_id: 'sid-1',
          turn_id: 'turn-no-bubble',
          ux_plan: {
            assistant_surface_mode: 'none',
            trace_display_mode: 'none',
          },
        },
      });
    });

    await waitFor(() => {
      const turnMessages = (useConversationStore.getState().messagesBySession['sid-1'] || [])
        .filter((message) => message.turnId === 'turn-no-bubble');
      expect(turnMessages).toHaveLength(1);
      expect(turnMessages[0]).toMatchObject({
        role: 'user',
        traceDisplayMode: 'none',
      });
      expect(turnMessages[0].traceSummary).toBeFalsy();
    });
  });

  it('projects a reaction on its user input through the shared store path', async () => {
    render(<RealtimeProvider><div /></RealtimeProvider>);
    act(() => {
      useConversationStore.getState().appendPendingTurn({
        sessionId: 'sid-1', turnId: 'turn-react', timestamp: Date.now(), input: 'Thanks!',
      });
      bridgeListener?.({
        event: 'turn_ux_plan',
        data: {
          user_id: 'local_user', timestamp: 1, session_id: 'sid-1', turn_id: 'turn-react',
          ux_plan: { assistant_surface_mode: 'reaction_only', reaction_emoji: '👌' },
        },
      });
    });

    await waitFor(() => {
      const messages = useConversationStore.getState().messagesBySession['sid-1']
        ?.filter(message => message.turnId === 'turn-react');
      expect(messages).toEqual([expect.objectContaining({ role: 'user', presentation: { assistantSurfaceMode: 'reaction_only', reactionEmoji: '👌' } })]);
    });
  });

  const preview = {
    user_id: 'local_user', session_id: 'sid-1', turn_id: 'turn-stream', timestamp: 100, seq: 0, is_final: false,
  };

  it('rejects private model events and malformed previews before projection or fanout', () => {
    const onMessage = vi.fn();
    const sync = vi.fn();
    render(<RealtimeProvider><RealtimeProbe onMessage={onMessage} /></RealtimeProvider>);
    window.addEventListener(APP_EVENTS.SESSION_SYNC, sync);
    try {
      const before = useConversationStore.getState().messagesBySession;
      act(() => {
        for (const event of [
          { kind: 'tool_call_start', tool_name: 'web-search' },
          { kind: 'tool_call_args', tool_args_delta: 'private' },
          { kind: 'tool_call_end', tool_arguments: { query: 'private' } },
          { kind: 'reasoning_delta', text: 'private' },
          { kind: 'status_update', text: 'visible', tool_arguments: { query: 'private' } },
        ]) {
          bridgeListener?.({ event: 'agent_response_chunk', data: { ...preview, event } });
        }
        bridgeListener?.({
          event: 'agent_response_chunk',
          data: { ...preview, seq: undefined, event: { kind: 'text_delta', text: 'no sequence' } },
        });
      });
      expect(onMessage).not.toHaveBeenCalled();
      expect(sync).toHaveBeenCalledTimes(1);
      expect(useConversationStore.getState().messagesBySession).toBe(before);
    } finally {
      window.removeEventListener(APP_EVENTS.SESSION_SYNC, sync);
    }
  });

  it.each([
    { frames: [[0, 'base'], [0, 'base']], expected: 'base' },
    { frames: [[0, 'base'], [1, ' continued'], [0, 'injected']], expected: 'base continued' },
    { frames: [[0, 'base'], [2, 'after gap'], [3, 'suffix']], expected: '' },
    { frames: [[2, 'only suffix']], expected: '' },
    { frames: [[0, 'base'], [1, 'error'], [2, 'suffix']], expected: '' },
    { frames: [[0, 'base'], [2, 'suffix'], [3, 'text_reset'], [4, 'fresh'], [2, 'late']], expected: 'fresh' },
  ] as const)('reconciles preview order before projecting text %#', ({ frames, expected }) => {
    render(<RealtimeProvider><div /></RealtimeProvider>);
    act(() => {
      for (const [seq, text] of frames) {
        bridgeListener?.({
          event: 'agent_response_chunk',
          data: { ...preview, seq, event: text === 'text_reset' || text === 'error'
            ? { kind: text } : { kind: 'text_delta', text } },
        });
      }
    });
    const visible = useConversationStore.getState().messagesBySession['sid-1']?.map(item => item.content).join('') ?? '';
    expect(visible).toBe(expected);
  });

  it('delivers exactly the product narration and keeps it separate from reply text', () => {
    const onMessage = vi.fn();
    render(<RealtimeProvider><RealtimeProbe onMessage={onMessage} /></RealtimeProvider>);
    const event = { kind: 'status_update', text: 'Checking the sources', step_label: 'tool_call_narration' };
    const chunk = { event: 'agent_response_chunk', data: { ...preview, event } };
    act(() => { bridgeListener?.(chunk); });
    expect(onMessage).toHaveBeenCalledWith(chunk);
    expect(useConversationStore.getState().messagesBySession['sid-1']).toMatchObject([{
      content: '', streaming: true, turnId: preview.turn_id,
      runtimeStatuses: [{ source: 'assistant_tool_call', stepLabel: event.step_label, content: event.text }],
    }]);
  });

  it('projects structured text chunks and flushes on the final boundary', async () => {
    render(
      <RealtimeProvider>
        <div />
      </RealtimeProvider>,
    );

    act(() => {
      bridgeListener?.({
        event: 'agent_response_chunk',
        data: {
          ...preview,
          event: { kind: 'text_delta', text: 'Hello' },
          is_final: false,
        },
      });
      bridgeListener?.({
        event: 'agent_response_chunk',
        data: {
          ...preview,
          seq: 1,
          event: { kind: 'done' },
          is_final: true,
        },
      });
    });

    await waitFor(() => {
      const messages = useConversationStore.getState().messagesBySession['sid-1'] || [];
      expect(messages.some((message) => (
        message.turnId === preview.turn_id
        && message.content === 'Hello'
        && message.streaming === false
      ))).toBe(true);
    });
  });

  it('refreshes notifications and dispatches desktop alerts on user_notification_added', async () => {
    const now = Date.now();
    const listSpy = vi.spyOn(notificationsApi, 'listNotifications').mockResolvedValue({
      items: [
        {
          id: 42,
          kind: 'personal_task_reminder',
          dedupe_key: 'personal-task:drink:1',
          title: '喝水',
          body: '喝水',
          payload: { personal_item_id: 'drink', delivery: 'notify' },
          status: 'unread',
          created_at_ms: now - 1_000,
          read_at_ms: null,
        },
        {
          id: 41,
          kind: 'personal_task_reminder',
          dedupe_key: 'personal-task:old:1',
          title: 'Old reminder',
          body: 'Old reminder',
          payload: { personal_item_id: 'old', delivery: 'notify' },
          status: 'unread',
          created_at_ms: now - 600_000,
          read_at_ms: null,
        },
      ],
      total: 2,
      unread_count: 2,
    });
    const prefSpy = vi.spyOn(desktopNotifications, 'getDesktopNotificationPreferences').mockReturnValue({
      desktopNotificationsEnabled: true,
      desktopNotificationPreviewsEnabled: true,
    });
    const notifySpy = vi.spyOn(desktopNotifications, 'notifyForInboxNotification').mockResolvedValue(true);

    try {
      render(<RealtimeProvider><div /></RealtimeProvider>);
      act(() => {
        bridgeListener?.({ event: 'user_notification_added', data: { unread_count: 2 } });
      });

      await waitFor(() => {
        expect(listSpy).toHaveBeenCalledTimes(1);
        expect(useNotificationStore.getState().unreadCount).toBe(2);
        expect(notifySpy).toHaveBeenCalledTimes(1);
      });
      expect(notifySpy).toHaveBeenCalledWith({
        kind: 'personal_task_reminder',
        title: '喝水',
        body: '喝水',
        dedupeId: 'personal-task:drink:1',
        desktopNotificationsEnabled: true,
        desktopNotificationPreviewsEnabled: true,
      });
    } finally {
      listSpy.mockRestore();
      prefSpy.mockRestore();
      notifySpy.mockRestore();
      useNotificationStore.getState().clearForMemoryClear();
    }
  });
});
