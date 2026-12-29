import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { messagesApi } from '@/api';
import type { TraceResponse } from '@/api/trace-contract';
import { useChatTraceDrawer } from '@/hooks/useChatTraceDrawer';
import type { EventConnectionStatus } from '@/realtime/sse-client';
import type { RealtimeMessage } from '@/realtime/provider';
import { useChatTraceStore } from '@/stores/chat-trace';
import { chatTrace } from '@/test/trace';

const stream = vi.hoisted(() => ({
  status: [] as Array<(status: EventConnectionStatus) => void>,
  listeners: [] as Array<(message: RealtimeMessage) => void>,
  connect: vi.fn().mockResolvedValue(undefined),
  disconnect: vi.fn(),
  unsubscribe: vi.fn(),
}));
vi.mock('@/api', () => ({ messagesApi: { getTrace: vi.fn() } }));
vi.mock('@/realtime/desktop-client', () => ({
  createDesktopEventClient: (scope: string) => ({
    ...stream,
    subscribeStatus(listener: (status: EventConnectionStatus) => void) {
      stream.status.push(listener);
      return vi.fn();
    },
    subscribe(listener: (message: RealtimeMessage) => void) {
      expect(scope).toBe('diagnostics');
      stream.listeners.push(listener);
      return stream.unsubscribe;
    },
  }),
}));

function deferred() {
  let resolve!: (value: TraceResponse) => void;
  let reject!: (reason: Error) => void;
  const promise = new Promise<TraceResponse>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { resolve, reject, promise };
}

const get = vi.mocked(messagesApi.getTrace);
const page = () => renderHook((currentSessionId: string | null) =>
  useChatTraceDrawer({ currentSessionId }), { initialProps: 'session' as string | null });
const result = chatTrace();
const absent = { ...result, success: false, trace: null, task_usage: null };
const refresh = {
  event: 'execution_trace_update',
  data: { user_id: result.user_id, session_id: 'session', turn_id: 'view', refresh_trace: true },
};

beforeEach(() => {
  stream.listeners.length = 0;
  stream.status.length = 0;
  get.mockReset();
  vi.clearAllMocks();
});
afterEach(() => { useChatTraceStore.getState().reset(); });

describe('trace drawer read ownership', () => {
  it('ignores a stale success across sessions even when the turn key is reused', async () => {
    const original = deferred();
    const second = deferred();
    get.mockReturnValueOnce(original.promise).mockReturnValueOnce(second.promise);
    const tab = page();
    act(() => tab.result.current.openTraceDrawer('view'));
    await waitFor(() => expect(get).toHaveBeenCalledTimes(1));
    tab.rerender('other');
    expect(tab.result.current.drawerOpen).toBe(false);
    act(() => tab.result.current.openTraceDrawer('view'));
    expect(tab.result.current.loadingTrace).toBe(true);
    await act(async () => original.resolve(result));
    expect(tab.result.current.traceSnapshot).toBeNull();
    expect(tab.result.current.loadingTrace).toBe(true);
    await act(async () => second.resolve(chatTrace('view', 'other')));
    expect(tab.result.current.traceSnapshot?.sessionId).toBe('other');
    expect(tab.result.current.traceSnapshot?.taskUsage).toEqual(result.task_usage);
    expect(get.mock.calls[0][3]?.aborted).toBe(true);
    tab.rerender('session');
    expect(tab.result.current.drawerOpen).toBe(false);
    expect(tab.result.current.traceSnapshot).toBeNull();
  });

  it('isolates a rejected read and queued refreshes after a turn change', async () => {
    const original = deferred();
    get.mockReturnValueOnce(original.promise).mockResolvedValueOnce(chatTrace('new'));
    const tab = page();
    act(() => tab.result.current.openTraceDrawer('view'));
    await waitFor(() => expect(stream.listeners.length).toBe(1));
    const listener = stream.listeners[0];
    act(() => {
      listener(refresh);
      tab.result.current.openTraceDrawer('new');
    });
    await waitFor(() => expect(tab.result.current.traceSnapshot?.turnId).toBe('new'));
    await act(async () => original.reject(new Error('old read')));
    act(() => listener({ event: 'resync_required' }));
    expect(get).toHaveBeenCalledTimes(2);
    expect(tab.result.current.traceSnapshot?.turnId).toBe('new');
    expect(tab.result.current.traceFailed).toBe(false);
    expect(stream.unsubscribe).toHaveBeenCalledTimes(1);
    expect(stream.disconnect).toHaveBeenCalledTimes(1);
  });

  it('coalesces invalidations and applies only responses for the active selection', async () => {
    const first = deferred();
    const last = deferred();
    get.mockReturnValueOnce(first.promise).mockReturnValueOnce(last.promise);
    const tab = page();
    act(() => tab.result.current.openTraceDrawer('view'));
    await waitFor(() => expect(get).toHaveBeenCalledTimes(1));
    const listener = stream.listeners[0];
    act(() => {
      listener(refresh);
      listener(refresh);
      listener({ event: 'resync_required' });
      tab.result.current.refreshVisibleTrace({ sessionId: 'session', turnId: 'view' });
    });
    expect(get).toHaveBeenCalledTimes(1);
    await act(async () => first.resolve(result));
    expect(get).toHaveBeenCalledTimes(2);
    await act(async () => last.resolve(absent));
    expect(tab.result.current.traceSnapshot).toBeNull();
    expect(tab.result.current.loadingTrace).toBe(false);
    expect(tab.result.current.traceFailed).toBe(false);
    act(() => {
      for (const wrong of [{ session_id: 'other' }, { turn_id: 'other' }, { user_id: 'other' }]) {
        listener({ ...refresh, data: { ...refresh.data, ...wrong } });
      }
      tab.result.current.refreshVisibleTrace({ sessionId: 'other', turnId: 'view' });
      tab.result.current.refreshVisibleTrace({ sessionId: 'session', turnId: 'other' });
    });
    expect(get).toHaveBeenCalledTimes(2);
  });

  it('drops sensitive data on closure, same-turn reopen and late response', async () => {
    const late = deferred();
    get.mockResolvedValueOnce(result).mockReturnValueOnce(late.promise).mockResolvedValueOnce(absent);
    const tab = page();
    act(() => tab.result.current.openTraceDrawer('view'));
    await waitFor(() => expect(tab.result.current.traceSnapshot?.sessionId).toBe('session'));
    const listener = stream.listeners[0];
    act(() => listener(refresh));
    expect(tab.result.current.traceSnapshot?.turnId).toBe('view');
    expect(tab.result.current.loadingTrace).toBe(false);
    act(() => tab.result.current.closeTraceDrawer());
    expect(tab.result.current.traceSnapshot).toBeNull();
    expect(stream.disconnect).toHaveBeenCalledTimes(1);
    act(() => tab.result.current.openTraceDrawer('view'));
    expect(tab.result.current.traceSnapshot).toBeNull();
    await act(async () => late.resolve(result));
    act(() => listener(refresh));
    expect(get).toHaveBeenCalledTimes(3);
    expect(tab.result.current.traceSnapshot).toBeNull();
    expect(useChatTraceStore.getState()).not.toHaveProperty('snapshots');
  });

  it('clears a formerly readable snapshot on failure or loss of access', async () => {
    get.mockResolvedValueOnce(result).mockRejectedValueOnce(new Error('denied')).mockResolvedValueOnce(result)
      .mockResolvedValueOnce(absent);
    const tab = page();
    act(() => tab.result.current.openTraceDrawer('view'));
    await waitFor(() => expect(tab.result.current.traceSnapshot?.turnId).toBe('view'));
    const event = () => stream.listeners[0](refresh);
    await act(async () => event());
    expect(tab.result.current.traceSnapshot).toBeNull();
    expect(tab.result.current.traceFailed).toBe(true);
    await act(async () => event());
    expect(tab.result.current.traceSnapshot?.turnId).toBe('view');
    await act(async () => event());
    expect(tab.result.current.traceSnapshot).toBeNull();
    expect(tab.result.current.traceFailed).toBe(false);
    act(() => useChatTraceStore.getState().reset());
    expect(tab.result.current.drawerOpen).toBe(false);
    act(() => event());
    expect(get).toHaveBeenCalledTimes(4);
  });

  it('drops attempts to reopen or close a new view with handlers from a retired selection', async () => {
    get.mockResolvedValueOnce(result).mockResolvedValueOnce(chatTrace('view', 'other'));
    const tab = page();
    act(() => tab.result.current.openTraceDrawer('view'));
    await waitFor(() => expect(tab.result.current.traceSnapshot?.sessionId).toBe('session'));
    const { openTraceDrawer, closeTraceDrawer } = tab.result.current;
    tab.rerender('other');
    act(() => tab.result.current.openTraceDrawer('view'));
    await waitFor(() => expect(tab.result.current.traceSnapshot?.sessionId).toBe('other'));
    act(() => {
      openTraceDrawer('other-turn');
      closeTraceDrawer();
    });
    expect(tab.result.current.traceSnapshot?.sessionId).toBe('other');
    expect(get).toHaveBeenCalledTimes(2);
  });

  it('refreshes on reconnection and cancels the active read when diagnostics access is revoked', async () => {
    const late = deferred();
    get.mockResolvedValueOnce(result).mockReturnValueOnce(late.promise);
    const tab = page();
    act(() => tab.result.current.openTraceDrawer('view'));
    await waitFor(() => expect(tab.result.current.traceSnapshot?.turnId).toBe('view'));
    const dispatch = (connected: boolean, accessDenied = false) => stream.status[0]({
      connected, accessDenied, lastError: null, reconnectAttempts: 0,
    });
    act(() => {
      dispatch(true);
      dispatch(false);
      dispatch(true);
    });
    expect(get).toHaveBeenCalledTimes(2);
    act(() => dispatch(false, true));
    expect(tab.result.current.drawerOpen).toBe(false);
    expect(get.mock.calls[1][3]?.aborted).toBe(true);
    await act(async () => late.resolve(result));
    expect(tab.result.current.traceSnapshot).toBeNull();
  });

  it('never reopens a retired view after a pending click or remount', async () => {
    get.mockResolvedValue(result);
    const tab = page();
    act(() => {
      tab.result.current.openTraceDrawer('view');
      tab.result.current.closeTraceDrawer();
    });
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
    expect(get).not.toHaveBeenCalled();
    act(() => tab.result.current.openTraceDrawer('view'));
    await waitFor(() => expect(get).toHaveBeenCalledTimes(1));
    tab.unmount();
    expect(get.mock.calls[0][3]?.aborted).toBe(true);
    expect(page().result.current.drawerOpen).toBe(false);
  });
});
