import { resetChatReadMemory } from '@/runtime/chat-read-cache';
import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { clearPersistedChatRetriesForTurn } from '@/hooks/chatRetryLifecycle';
import { APP_EVENTS, dispatchAppEvent } from '@/constants/events';
import { personasApi } from '@/api/modules/personas';
import { useChatSessionLifecycle } from '@/hooks/useChatSessionLifecycle';
import { useConversationStore } from '@/stores/conversation-store';

const {
  getHistoryMock,
  configGetMock,
  listPersonasMock,
  getGreetingMock,
} = vi.hoisted(() => ({
  getHistoryMock: vi.fn(),
  configGetMock: vi.fn(),
  listPersonasMock: vi.fn(),
  getGreetingMock: vi.fn(),
}));

vi.mock('@/api', () => ({
  messagesApi: {
    getHistory: getHistoryMock,
  },
}));

vi.mock('@/api/modules/config', () => ({
  configApi: {
    get: configGetMock,
  },
}));

vi.mock('@/api/modules/personas', () => ({
  personasApi: {
    list: listPersonasMock,
    getGreeting: getGreetingMock,
    getAvatarUrl: (path: string) => path,
    bootstrapInit: vi.fn(),
  },
}));

vi.mock('sonner', () => ({
  toast: {
    error: vi.fn(),
  },
}));

const createDeferred = <T,>() => {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((resolvePromise) => {
    resolve = resolvePromise;
  });
  return { promise, resolve };
};

describe('useChatSessionLifecycle destructive invalidation', () => {
  beforeEach(() => {
    resetChatReadMemory();
    window.sessionStorage.clear();
    useConversationStore.getState().reset();
    configGetMock.mockReset().mockResolvedValue({ data: {} });
    listPersonasMock.mockReset().mockResolvedValue({ success: true, data: [] });
    getGreetingMock.mockReset().mockResolvedValue({
      success: true,
      data: { name: 'AI', greeting: '', needs_bootstrap: false },
    });
    getHistoryMock.mockReset();
  });

  it('loads the active identity while the historical persona registry is still pending', async () => {
    const registry = createDeferred<{ success: boolean; data: [] }>();
    listPersonasMock.mockReturnValue(registry.promise);
    getHistoryMock.mockResolvedValue({ messages: [], count: 0 });
    getGreetingMock.mockResolvedValue({
      success: true,
      data: { name: 'Saved Persona', avatar: '/static/avatars/saved.png', needs_bootstrap: false },
    });
    const hook = renderHook(() => useChatSessionLifecycle({
      currentSessionId: 'session-1',
      upsertMessage: useConversationStore.getState().upsertMessage,
      removeMessage: useConversationStore.getState().removeMessage,
      translate: (key) => key,
    }));
    await waitFor(() => expect(hook.result.current.aiName).toBe('Saved Persona'));
    expect(hook.result.current.aiAvatar).toBe('/static/avatars/saved.png');
    await act(async () => { registry.resolve({ success: true, data: [] }); });
    hook.unmount();
  });

  it('loads historical identities while the active identity is still pending', async () => {
    const greeting = createDeferred<{ success: boolean; data: { name: string } }>();
    getGreetingMock.mockReturnValue(greeting.promise);
    getHistoryMock.mockResolvedValue({ messages: [], count: 0 });
    listPersonasMock.mockResolvedValue({
      success: true,
      data: [{ persona_id: 'previous-persona', name: 'Previous Persona', avatar_path: '/static/avatars/previous.png' }],
    });
    const hook = renderHook(() => useChatSessionLifecycle({
      currentSessionId: 'session-1',
      upsertMessage: useConversationStore.getState().upsertMessage,
      removeMessage: useConversationStore.getState().removeMessage,
      translate: (key) => key,
    }));
    await waitFor(() => expect(hook.result.current.assistantPersonas['previous-persona']).toEqual({
      name: 'Previous Persona', avatar: '/static/avatars/previous.png',
    }));
    hook.unmount();
    await act(async () => { greeting.resolve({ success: true, data: { name: 'Stale Persona' } }); });
    expect(hook.result.current.aiName).toBe('AI');
  });

  it('does not restore a deleted turn from a history request that started earlier', async () => {
    const historyRequest = createDeferred<{
      user_id: string;
      session_id: string;
      messages: Array<Record<string, unknown>>;
      count: number;
    }>();
    getHistoryMock.mockReturnValue(historyRequest.promise);
    const hook = renderHook(() => useChatSessionLifecycle({
      currentSessionId: 'session-1',
      upsertMessage: useConversationStore.getState().upsertMessage,
      removeMessage: useConversationStore.getState().removeMessage,
      translate: (key) => key,
    }));
    const pending = hook.result.current.ensureSessionHistoryReady('session-1');

    clearPersistedChatRetriesForTurn('session-1', 'turn-old');
    await act(async () => {
      historyRequest.resolve({
        user_id: 'local_user',
        session_id: 'session-1',
        messages: [{
          message_id: 'message-old',
          role: 'user',
          content: 'Deleted content',
          timestamp: 1,
          turn_id: 'turn-old',
          kind: 'user',
        }],
        count: 1,
      });
      expect(await pending).toMatchObject({ loaded: false });
    });

    expect(useConversationStore.getState().messagesBySession['session-1']).toBeUndefined();
  });

  it('refreshes names after a language change without replaying a session or showing late startup names', async () => {
    const staleGreeting = createDeferred<{ data: { name: string; needs_bootstrap: boolean } }>();
    const staleRegistry = createDeferred<{ data: { persona_id: string; name: string }[] }>();
    getHistoryMock.mockResolvedValue({ messages: [], count: 0 });
    listPersonasMock.mockReturnValueOnce(staleRegistry.promise)
      .mockResolvedValue({ data: [{ persona_id: 'p1', name: 'Seven', avatar_path: 'seven.svg' }] });
    getGreetingMock.mockReturnValueOnce(staleGreeting.promise)
      .mockResolvedValue({ data: { name: 'Seven', avatar: 'seven.svg', needs_bootstrap: true } });
    const hook = renderHook(() => useChatSessionLifecycle({
      currentSessionId: 'session-1',
      upsertMessage: useConversationStore.getState().upsertMessage,
      removeMessage: useConversationStore.getState().removeMessage,
      translate: (key) => key,
    }));
    await waitFor(() => expect(getGreetingMock).toHaveBeenCalledTimes(1));
    act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: { resource: 'config' } })));
    await waitFor(() => expect(hook.result.current.aiName).toBe('Seven'), { timeout: 3000 });
    await act(async () => {
      staleGreeting.resolve({ data: { name: '七号', needs_bootstrap: false } });
      staleRegistry.resolve({ data: [{ persona_id: 'p1', name: '七号' }] });
    });
    expect(hook.result.current.aiName).toBe('Seven');
    expect(hook.result.current.assistantPersonas.p1).toEqual({ name: 'Seven', avatar: 'seven.svg' });
    expect(getHistoryMock).toHaveBeenCalledTimes(1);
    expect(personasApi.bootstrapInit).not.toHaveBeenCalled();
    hook.unmount();
  });

  it('reconciles another device history without replaying persona bootstrap', async () => {
    const history = (version: number, content: string) => ({
      user_id: 'local_user', session_id: 'session-1', history_version: version,
      messages: [{ message_id: 'message-1', role: 'user', content, timestamp: 1, kind: 'user' }], count: 1,
    });
    getHistoryMock.mockResolvedValueOnce(history(1, 'Before')).mockResolvedValue(history(2, 'After'));
    const hook = renderHook(() => useChatSessionLifecycle({
      currentSessionId: 'session-1',
      upsertMessage: useConversationStore.getState().upsertMessage,
      removeMessage: useConversationStore.getState().removeMessage,
      translate: (key) => key,
    }));
    await waitFor(() => expect(useConversationStore.getState().historyVersionBySession['session-1']).toBe(1));
    act(() => window.dispatchEvent(new Event(APP_EVENTS.CENTER_STATE_CHANGED)));
    await waitFor(() => expect(useConversationStore.getState().historyVersionBySession['session-1']).toBe(2), { timeout: 3000 });
    expect(useConversationStore.getState().messagesBySession['session-1'][0].content).toBe('After');
    expect(personasApi.bootstrapInit).not.toHaveBeenCalled();
    hook.unmount();
  });

  it('does not restore history whose response arrives after a full clear starts', async () => {
    const historyRequest = createDeferred<{
      user_id: string;
      session_id: string;
      messages: Array<Record<string, unknown>>;
      count: number;
    }>();
    getHistoryMock.mockReturnValue(historyRequest.promise);
    const hook = renderHook(() => useChatSessionLifecycle({
      currentSessionId: 'session-1',
      upsertMessage: useConversationStore.getState().upsertMessage,
      removeMessage: useConversationStore.getState().removeMessage,
      translate: (key) => key,
    }));
    const pending = hook.result.current.ensureSessionHistoryReady('session-1');

    act(() => {
      dispatchAppEvent.memoryClearStarted();
    });
    await act(async () => {
      historyRequest.resolve({
        user_id: 'local_user',
        session_id: 'session-1',
        messages: [{
          message_id: 'message-old',
          role: 'user',
          content: 'Content from before the clear',
          timestamp: 1,
          turn_id: 'turn-old',
          kind: 'user',
        }],
        count: 1,
      });
      expect(await pending).toMatchObject({ loaded: false });
    });

    expect(useConversationStore.getState().messagesBySession['session-1']).toBeUndefined();
  });
});
