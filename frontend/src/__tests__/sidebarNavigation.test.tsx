import { resetChatReadMemory } from '@/runtime/chat-read-cache';
import { centerStorageKey } from '@/runtime/center-storage';
import * as runtimeConfig from '@/runtime/config';
import { webcrypto } from 'node:crypto';
import { MemoryRouter, useLocation } from 'react-router';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, beforeEach, vi } from 'vitest';
import { toast } from 'sonner';
import { configApi, messagesApi } from '@/api';
import Sidebar from '@/components/layout/Sidebar';
import { APP_EVENTS, dispatchAppEvent } from '@/constants/events';
import { useChatShellStore, useConversationStore } from '@/stores';
import { useNotificationStore } from '@/stores/notifications';
import { usePendingMemoryCountStore } from '@/stores/pending-memory-count';
import {
  loadRetryableChatSends,
  loadRetryableInlineSkillOperations,
  saveRetryableChatSends,
  saveRetryableInlineSkillOperations,
  type RetryableChatSendOperation,
  type RetryableInlineSkillOperation,
} from '@/hooks/chatRetryableSendStorage';

vi.mock('sonner', () => ({
  toast: {
    error: vi.fn(),
    warning: vi.fn(),
  },
}));

vi.mock('@/api', () => ({
  configApi: {
    get: vi.fn().mockResolvedValue({
      data: {
        preferences: {
          developer_mode: true,
        },
      },
    }),
  },
  messagesApi: {
    listSessions: vi.fn().mockResolvedValue({
      sessions: [],
      user_id: 'local_user', revision: 'test:1', not_modified: false, has_more: false, next_before: null,
      count: 0,
    }),
    createNewSession: vi.fn().mockResolvedValue({
      success: true,
      user_id: 'local_user',
      session_id: null,
    }),
    getSession: vi.fn(),
    renameSession: vi.fn(),
    deleteSession: vi.fn(),
  },
}));

vi.mock('@/api/modules/personas', async () => {
  const actual = await vi.importActual<typeof import('@/api/modules/personas')>(
    '@/api/modules/personas',
  );
  // PersonaHeader (host of the new chat "+" button after the title-bar
  // refactor) only renders when there's an active persona — so the test
  // mock must surface one or every sidebar test loses access to the
  // create-chat button.
  return {
    ...actual,
    personasApi: {
      ...actual.personasApi,
      getActive: vi.fn().mockResolvedValue({ success: true, persona_id: 'p1' }),
      get: vi.fn().mockResolvedValue({
        success: true,
        data: {
          persona_id: 'p1',
          name: 'Test',
          slug: 'test',
          locale: 'en',
          config: { name: 'Test' },
          avatar_path: '',
          group_name: 'general',
          sort_order: 0,
          is_builtin: false,
          seed_slug: null,
          created_at: 0,
          updated_at: 0,
        },
      }),
    },
  };
});

describe('sidebar navigation', () => {
  const storage = new Map<string, string>();

  const buildComposerRetry = (
    sessionId: string,
    turnId: string,
  ): RetryableChatSendOperation => ({
    sessionId,
    turnId,
    createdAtMs: Date.now(),
    draftIdentity: `identity:${turnId}`,
    draftSignature: `signature:${turnId}`,
    draftKind: 'normal',
    request: {
      user_id: 'local_user',
      session_id: sessionId,
      message: `message:${turnId}`,
      client_turn_id: turnId,
    },
    confirmation: { kind: 'turn', sessionId, turnId },
    pendingTurn: {
      sessionId,
      input: `message:${turnId}`,
      turnId,
      timestamp: Date.now(),
    },
  });

  const buildInlineRetry = (
    sessionId: string,
    turnId: string,
  ): RetryableInlineSkillOperation => ({
    retryKey: JSON.stringify([sessionId, null, 'summarize', [turnId]]),
    createdAtMs: Date.now(),
    request: {
      user_id: 'local_user',
      session_id: sessionId,
      message: `/summarize ${turnId}\n\nExpanded prompt`,
      workspace_path: null,
      client_turn_id: turnId,
    },
    confirmation: { kind: 'turn', sessionId, turnId },
  });

  const seedSessionRetries = () => {
    const composerA = buildComposerRetry('session-a', 'turn-a');
    const composerB = buildComposerRetry('session-b', 'turn-b');
    const inlineA = buildInlineRetry('session-a', 'skill-turn-a');
    const inlineB = buildInlineRetry('session-b', 'skill-turn-b');
    saveRetryableChatSends(new Map([
      [composerA.sessionId, composerA],
      [composerB.sessionId, composerB],
    ]));
    saveRetryableInlineSkillOperations(new Map([
      [inlineA.retryKey, inlineA],
      [inlineB.retryKey, inlineB],
    ]));
  };

  const LocationProbe = () => {
    const location = useLocation();
    return <div data-testid="location">{location.pathname}</div>;
  };

  beforeEach(() => {
    resetChatReadMemory();
    vi.clearAllMocks();
    storage.clear();
    window.sessionStorage.clear();
    Object.defineProperty(window, 'localStorage', {
      value: {
        getItem: (key: string) => storage.get(key) ?? null,
        setItem: (key: string, value: string) => {
          storage.set(key, value);
        },
        removeItem: (key: string) => {
          storage.delete(key);
        },
      },
      configurable: true,
    });
    useChatShellStore.setState({
      currentSessionId: null,
      activePanel: 'none',
      timelinePanel: {
        ...useChatShellStore.getState().timelinePanel,
        monthForCalendar: '2026-06',
        selectedDate: '2026-06-20',
        selectedRangeStart: '2026-06-20',
        selectedRangeEnd: '2026-06-20',
      },
    });
    useConversationStore.getState().reset();
    useNotificationStore.setState({
      items: [],
      unreadCount: 0,
      loading: false,
    });
    usePendingMemoryCountStore.setState({
      totals: {},
      failedSections: [],
      loaded: true,
      loading: false,
      totalCount: null,
      refresh: vi.fn().mockResolvedValue(undefined),
    });
    vi.mocked(configApi.get).mockResolvedValue({
      data: {
        preferences: {
          developer_mode: true,
        },
      },
    } as any);
  });

  it('switches the lower sidebar rail by active module and highlights only the active conversation row', async () => {
    const user = userEvent.setup();
    const sessions = ['recent', 'selected'].map((id) => ({
      session_id: id, title: id, last_message_preview: '', last_timestamp: 10, message_count: 1,
    }));
    const page = { sessions, count: 2, user_id: 'local_user', revision: 'test:1',
      not_modified: false, has_more: false, next_before: null };
    vi.mocked(messagesApi.listSessions).mockResolvedValueOnce(page).mockResolvedValueOnce(page);
    storage.set(centerStorageKey('chat_session_local_user'), 'selected');

    render(<MemoryRouter initialEntries={['/timeline']}><Sidebar /><LocationProbe /></MemoryRouter>);
    await waitFor(() => expect(messagesApi.listSessions).toHaveBeenCalled());
    const navs = screen.getAllByRole('navigation');
    const primary = navs[0];
    const conversation = within(primary).getByRole('button', { name: 'shell.conversation' });
    expect(conversation).not.toHaveAttribute('aria-current');
    expect(within(primary).getByRole('button', { name: 'shell.timeline' })).toHaveAttribute('aria-current', 'page');
    expect(within(primary).getByRole('button', { name: 'shell.memory' })).toBeInTheDocument();
    expect(within(primary).getByRole('button', { name: 'shell.tasks.label' })).toBeInTheDocument();
    expect(screen.getByTestId('sidebar-timeline-rail')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'shell.timeline' })).toHaveClass('sr-only');
    expect(screen.getByRole('link', { name: 'timeline.curate.calendar' })).toHaveAttribute('aria-current', 'page');
    expect(screen.queryByRole('heading', { name: 'shell.recentChats' })).not.toBeInTheDocument();

    await user.click(conversation);
    expect(screen.getByTestId('location')).toHaveTextContent('/chat');
    expect(conversation).toHaveAttribute('aria-current', 'page');
    expect(conversation.className).not.toContain('bg-[hsl(var(--sidebar-active)');
    expect(screen.getByRole('heading', { name: 'shell.recentChats' })).toHaveClass('sr-only');
    const selected = await screen.findByRole('button', { name: 'selected' });
    expect(selected).toHaveAttribute('aria-current', 'page');
    expect(selected.parentElement?.className).toContain('bg-[hsl(var(--sidebar-active)/0.78)]');
    expect(useConversationStore.getState().currentSessionId).toBe('selected');
    expect(messagesApi.createNewSession).not.toHaveBeenCalled();
  });

  it('reads recent sessions on a direct timeline visit without creating a conversation', async () => {
    render(
      <MemoryRouter initialEntries={['/timeline']}>
        <Sidebar />
      </MemoryRouter>
    );

    expect(await screen.findByRole('button', { name: 'shell.settings' })).toBeInTheDocument();
    await waitFor(() => expect(messagesApi.listSessions).toHaveBeenCalled());
    expect(messagesApi.createNewSession).not.toHaveBeenCalled();
  });

  it('opens settings without replacing the current activity side panel', async () => {
    const user = userEvent.setup();

    render(
      <MemoryRouter initialEntries={['/chat']}>
        <Sidebar />
      </MemoryRouter>
    );

    await user.click(await screen.findByRole('button', { name: 'shell.conversation' }));
    expect(screen.getByTestId('sidebar-conversation-rail')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'shell.settings' }));

    expect(useChatShellStore.getState().activePanel).toBe('settings');
    expect(screen.getByTestId('sidebar-conversation-rail')).toBeInTheDocument();
    expect(screen.queryByTestId('sidebar-settings-panel')).not.toBeInTheDocument();
  });

  it('restores an older selected conversation outside the first page with an exact read', async () => {
    const user = userEvent.setup();
    storage.set(centerStorageKey('chat_session_local_user'), 'older-selected');
    vi.mocked(messagesApi.listSessions).mockReset().mockResolvedValue({
      user_id: 'local_user', sessions: [{ session_id: 'recent', title: 'Recent conversation',
        last_message_preview: '', last_timestamp: 10, message_count: 1 }], count: 1,
      revision: 'page:1', not_modified: false, has_more: true, next_before: 'next',
    });
    vi.mocked(messagesApi.getSession).mockResolvedValue({ session_id: 'older-selected', title: 'Selected older conversation',
      last_message_preview: '', last_timestamp: 1, message_count: 1 });
    render(<MemoryRouter initialEntries={['/chat']}><Sidebar /></MemoryRouter>);
    await user.click(await screen.findByRole('button', { name: 'shell.conversation' }));
    expect(await screen.findByRole('button', { name: 'Selected older conversation' })).toBeInTheDocument();
    expect(messagesApi.getSession).toHaveBeenCalledWith('local_user', 'older-selected');
    expect(useConversationStore.getState().currentSessionId).toBe('older-selected');
    expect(messagesApi.listSessions).toHaveBeenCalledTimes(1);
  });

  it('loads another session page without replacing the selected conversation', async () => {
    const user = userEvent.setup();
    const session = (sessionId: string, title: string) => ({
      session_id: sessionId, title, last_message_preview: title,
      last_timestamp: 10, message_count: 1,
    });
    vi.mocked(messagesApi.listSessions).mockReset()
      .mockResolvedValueOnce({
        user_id: 'local_user', sessions: [session('recent', 'Recent conversation')], count: 1,
        revision: 'page:1', not_modified: false, has_more: true, next_before: 'older-page',
      })
      .mockResolvedValueOnce({
        user_id: 'local_user', sessions: [session('older', 'Earlier conversation')], count: 1,
        revision: 'page:1', not_modified: false, has_more: false, next_before: null,
      });
    render(<MemoryRouter initialEntries={['/chat']}><Sidebar /></MemoryRouter>);
    await user.click(await screen.findByRole('button', { name: 'shell.conversation' }));
    await user.click(await screen.findByRole('button', { name: 'shell.loadMoreSessions' }));
    expect(await screen.findByRole('button', { name: 'Earlier conversation' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Recent conversation' })).toBeInTheDocument();
    expect(messagesApi.listSessions).toHaveBeenLastCalledWith('local_user', 50, { before: 'older-page' });
    expect(useConversationStore.getState().currentSessionId).toBe('recent');
    expect(screen.queryByRole('button', { name: 'shell.loadMoreSessions' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Earlier conversation' }));
    expect(useConversationStore.getState().currentSessionId).toBe('older');
  });

  it('retains sessions and permits retry when an additional page fails', async () => {
    const user = userEvent.setup();
    vi.mocked(messagesApi.listSessions).mockReset()
      .mockResolvedValueOnce({
        user_id: 'local_user', sessions: [{ session_id: 'recent', title: 'Saved conversation',
          last_message_preview: '', last_timestamp: 10, message_count: 1 }], count: 1,
        revision: 'page:1', not_modified: false, has_more: true, next_before: 'older-page',
      }).mockRejectedValueOnce(new Error('offline'));
    render(<MemoryRouter initialEntries={['/chat']}><Sidebar /></MemoryRouter>);
    await user.click(await screen.findByRole('button', { name: 'shell.conversation' }));
    await user.click(await screen.findByRole('button', { name: 'shell.loadMoreSessions' }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('shell.loadSessionsFailed'));
    expect(screen.getByRole('button', { name: 'Saved conversation' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'shell.loadMoreSessions' })).toBeEnabled();
    expect(useConversationStore.getState().currentSessionId).toBe('recent');
  });

  it('renders conversation sessions without search controls', async () => {
    const user = userEvent.setup();
    vi.mocked(messagesApi.listSessions).mockResolvedValueOnce({
      sessions: [
        {
          session_id: 'session-a',
          title: '杭州天气',
          last_message_preview: '今天有点冷',
          last_timestamp: 10,
          message_count: 1,
        },
        {
          session_id: 'session-b',
          title: '西湖路线',
          last_message_preview: '沿湖散步',
          last_timestamp: 11,
          message_count: 2,
        },
      ],
      user_id: 'local_user', revision: 'test:1', not_modified: false, has_more: false, next_before: null,
      count: 2,
    });

    useConversationStore.setState({
      currentSessionId: 'session-a',
      orderedSessionIds: ['session-a', 'session-b'],
      sessionsById: {
        'session-a': {
          session_id: 'session-a',
          title: '杭州天气',
          last_message_preview: '今天有点冷',
          last_timestamp: 10,
          message_count: 1,
        },
        'session-b': {
          session_id: 'session-b',
          title: '西湖路线',
          last_message_preview: '沿湖散步',
          last_timestamp: 11,
          message_count: 2,
        },
      },
      messagesBySession: {},
      unreadBySession: {},
    });

    render(
      <MemoryRouter initialEntries={['/chat']}>
        <Sidebar />
      </MemoryRouter>
    );

    await user.click(await screen.findByRole('button', { name: 'shell.conversation' }));
    expect(screen.getByRole('button', { name: 'shell.newChat' })).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'shell.sessionActions' })).toHaveLength(2);
    expect(screen.queryByRole('searchbox')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: '杭州天气' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '西湖路线' })).toBeInTheDocument();
  });

  it('creates a new session from the persona header action', async () => {
    const user = userEvent.setup();
    vi.mocked(messagesApi.listSessions)
      .mockResolvedValueOnce({
        sessions: [
          {
            session_id: 'session-a',
            title: '杭州天气',
            last_message_preview: '今天有点冷',
            last_timestamp: 10,
            message_count: 1,
          },
        ],
        user_id: 'local_user', revision: 'test:1', not_modified: false, has_more: false, next_before: null,
        count: 1,
      })
      .mockResolvedValue({
        sessions: [
          {
            session_id: 'session-new',
            title: 'New Session',
            last_message_preview: '',
            last_timestamp: 12,
            message_count: 0,
          },
          {
            session_id: 'session-a',
            title: '杭州天气',
            last_message_preview: '今天有点冷',
            last_timestamp: 10,
            message_count: 1,
          },
        ],
        user_id: 'local_user', revision: 'test:1', not_modified: false, has_more: false, next_before: null,
        count: 2,
      });
    vi.mocked(messagesApi.createNewSession).mockResolvedValueOnce({
      success: true,
      user_id: 'local_user',
      session_id: 'session-new',
    });

    render(
      <MemoryRouter initialEntries={['/chat']}>
        <Sidebar />
      </MemoryRouter>
    );

    await user.click(await screen.findByRole('button', { name: 'shell.conversation' }));
    await user.click(await screen.findByRole('button', { name: 'shell.newChat' }));

    await waitFor(() => {
      expect(messagesApi.createNewSession).toHaveBeenCalledWith('local_user');
    });
    await waitFor(() => {
      expect(useConversationStore.getState().currentSessionId).toBe('session-new');
    });
    expect(storage.get(centerStorageKey('chat_session_local_user'))).toBe('session-new');
  });

  it('uses the same initial creation receipt when two clients open an empty center', async () => {
    vi.stubGlobal('crypto', webcrypto);
    const config = vi.spyOn(runtimeConfig, 'getRuntimeConfig').mockReturnValue({
      isDesktop: true, apiBaseUrl: 'http://127.0.0.1:8000/api', contentEpoch: 'shared-center-epoch',
    });
    vi.mocked(messagesApi.listSessions).mockResolvedValue({ sessions: [], user_id: 'local_user', revision: 'test:1', not_modified: false, has_more: false, next_before: null, count: 0 });
    vi.mocked(messagesApi.createNewSession).mockResolvedValue({ success: true, user_id: 'local_user', session_id: null });
    try {
      const first = render(<MemoryRouter initialEntries={['/chat']}><Sidebar /></MemoryRouter>);
      await waitFor(() => expect(messagesApi.createNewSession).toHaveBeenCalledTimes(1));
      first.unmount();
      const second = render(<MemoryRouter initialEntries={['/chat']}><Sidebar /></MemoryRouter>);
      await waitFor(() => expect(messagesApi.createNewSession).toHaveBeenCalledTimes(2));
      expect(vi.mocked(messagesApi.createNewSession).mock.calls[1]).toEqual(vi.mocked(messagesApi.createNewSession).mock.calls[0]);
      expect(vi.mocked(messagesApi.createNewSession).mock.calls[0][1]).toMatch(/^initial_[a-f0-9]{64}$/);
      second.unmount();
    } finally { config.mockRestore(); vi.unstubAllGlobals(); }
  });

  it('keeps background center refresh read-only when the session list is empty', async () => {
    vi.mocked(messagesApi.listSessions).mockResolvedValue({ sessions: [], user_id: 'local_user', revision: 'test:1', not_modified: false, has_more: false, next_before: null, count: 0 });
    render(<MemoryRouter initialEntries={['/chat']}><Sidebar /></MemoryRouter>);
    await waitFor(() => expect(messagesApi.listSessions).toHaveBeenCalledTimes(1));
    vi.mocked(messagesApi.createNewSession).mockClear();
    act(() => { window.dispatchEvent(new Event(APP_EVENTS.CENTER_STATE_CHANGED)); });
    await waitFor(() => expect(messagesApi.listSessions).toHaveBeenCalledTimes(2), { timeout: 3000 });
    expect(messagesApi.createNewSession).not.toHaveBeenCalled();
  });

  it('does not restore a session whose create response arrives after a full clear starts', async () => {
    const user = userEvent.setup();
    let resolveCreate!: (
      value: Awaited<ReturnType<typeof messagesApi.createNewSession>>,
    ) => void;
    vi.mocked(messagesApi.listSessions).mockResolvedValue({
      sessions: [
        {
          session_id: 'session-a',
          title: 'Existing Session',
          last_message_preview: '',
          last_timestamp: 10,
          message_count: 0,
        },
      ],
      user_id: 'local_user', revision: 'test:1', not_modified: false, has_more: false, next_before: null,
      count: 1,
    });
    vi.mocked(messagesApi.createNewSession).mockReturnValueOnce(
      new Promise((resolve) => {
        resolveCreate = resolve;
      }),
    );

    render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar />
        <LocationProbe />
      </MemoryRouter>
    );

    await user.click(await screen.findByRole('button', { name: 'shell.conversation' }));
    await user.click(await screen.findByRole('button', { name: 'shell.newChat' }));
    await waitFor(() => {
      expect(messagesApi.createNewSession).toHaveBeenCalledTimes(1);
    });

    act(() => {
      dispatchAppEvent.memoryClearStarted();
    });
    await act(async () => {
      resolveCreate({
        success: true,
        user_id: 'local_user',
        session_id: 'session-before-clear',
      });
      await Promise.resolve();
    });

    expect(useConversationStore.getState().currentSessionId).not.toBe('session-before-clear');
    expect(storage.get(centerStorageKey('chat_session_local_user'))).not.toBe('session-before-clear');
    expect(messagesApi.listSessions).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId('location')).toHaveTextContent('/');
  });


  it('keeps the currently selected session when it still exists in the refreshed list', async () => {
    vi.mocked(messagesApi.listSessions).mockResolvedValueOnce({
      sessions: [
        {
          session_id: 'session-a',
          title: '杭州天气',
          last_message_preview: '今天有点冷',
          last_timestamp: 10,
          message_count: 1,
        },
        {
          session_id: 'session-b',
          title: '西湖路线',
          last_message_preview: '沿湖散步',
          last_timestamp: 11,
          message_count: 2,
        },
      ],
      user_id: 'local_user', revision: 'test:1', not_modified: false, has_more: false, next_before: null,
      count: 2,
    });
    useConversationStore.getState().setCurrentSessionId('session-b');

    render(
      <MemoryRouter initialEntries={['/chat']}>
        <Sidebar />
      </MemoryRouter>
    );

    await userEvent.click(await screen.findByRole('button', { name: 'shell.conversation' }));
    await screen.findByRole('button', { name: '西湖路线' });
    await waitFor(() => {
      expect(useConversationStore.getState().currentSessionId).toBe('session-b');
    });
  });

  it('supports pointer and keyboard session actions and restores focus on cancellation', async () => {
    const user = userEvent.setup();
    vi.mocked(messagesApi.listSessions).mockResolvedValueOnce({
      sessions: [
        {
          session_id: 'session-a',
          title: '杭州天气',
          last_message_preview: '今天有点冷',
          last_timestamp: 10,
          message_count: 1,
        },
      ],
      user_id: 'local_user', revision: 'test:1', not_modified: false, has_more: false, next_before: null,
      count: 1,
    });
    useConversationStore.setState({
      currentSessionId: 'session-a',
      orderedSessionIds: ['session-a'],
      sessionsById: {
        'session-a': {
          session_id: 'session-a',
          title: '杭州天气',
          last_message_preview: '今天有点冷',
          last_timestamp: 10,
          message_count: 1,
        },
      },
      messagesBySession: {},
      unreadBySession: {},
    });

    render(
      <MemoryRouter initialEntries={['/chat']}>
        <Sidebar />
      </MemoryRouter>
    );

    await user.click(await screen.findByRole('button', { name: 'shell.conversation' }));
    const actionButton = screen.getByRole('button', { name: 'shell.sessionActions' });
    await user.click(actionButton);
    expect(await screen.findByRole('menuitem', { name: 'shell.renameSession' })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: 'shell.deleteSession' })).toBeInTheDocument();
    await user.keyboard('{Escape}');

    await user.pointer([
      {
        target: screen.getByRole('button', { name: '杭州天气' }),
        keys: '[MouseRight]',
      },
    ]);

    expect(await screen.findByRole('menuitem', { name: 'shell.renameSession' })).toBeInTheDocument();
    expect(screen.getByRole('menuitem', { name: 'shell.deleteSession' })).toBeInTheDocument();

    const trigger = screen.getByRole('button', { name: '杭州天气' });
    await user.keyboard('{Escape}');
    await waitFor(() => expect(trigger).toHaveFocus());
    await user.keyboard('{Shift>}{F10}{/Shift}');
    await waitFor(() => expect(screen.getByRole('menuitem', { name: 'shell.renameSession' })).toHaveFocus());
    await user.keyboard('{ArrowDown}{Enter}');
    expect(await screen.findByRole('dialog', { name: 'shell.deleteSessionTitle' })).toBeVisible();
    await user.keyboard('{Escape}');
    await waitFor(() => expect(trigger).toHaveFocus());
    expect(messagesApi.deleteSession).not.toHaveBeenCalled();
  });

  it('renames a session through the sidebar menu and keeps the updated label', async () => {
    const user = userEvent.setup();
    vi.mocked(messagesApi.listSessions)
      .mockResolvedValueOnce({
        sessions: [
          {
            session_id: 'session-a',
            title: '杭州天气',
            last_user_message_preview: '杭州天气',
            last_message_preview: '今天有点冷',
            last_timestamp: 10,
            message_count: 1,
          },
        ],
        user_id: 'local_user', revision: 'test:1', not_modified: false, has_more: false, next_before: null,
        count: 1,
      })
      .mockResolvedValue({
        sessions: [
          {
            session_id: 'session-a',
            title: '天气追踪',
            title_overridden: true,
            last_user_message_preview: '杭州天气',
            last_message_preview: '今天有点冷',
            last_timestamp: 10,
            message_count: 1,
          },
        ],
        user_id: 'local_user', revision: 'test:1', not_modified: false, has_more: false, next_before: null,
        count: 1,
      });
    vi.mocked(messagesApi.renameSession).mockResolvedValue({
      success: true,
      user_id: 'local_user',
      session: {
        session_id: 'session-a',
        title: '天气追踪',
      },
    });

    useConversationStore.setState({
      currentSessionId: 'session-a',
      orderedSessionIds: ['session-a'],
      sessionsById: {
        'session-a': {
          session_id: 'session-a',
          title: '杭州天气',
          last_user_message_preview: '杭州天气',
          last_message_preview: '今天有点冷',
          last_timestamp: 10,
          message_count: 1,
        },
      },
      messagesBySession: {},
      unreadBySession: {},
    });

    render(
      <MemoryRouter initialEntries={['/chat']}>
        <Sidebar />
      </MemoryRouter>
    );

    await user.click(await screen.findByRole('button', { name: 'shell.conversation' }));
    await user.pointer([
      {
        target: await screen.findByRole('button', { name: '杭州天气' }),
        keys: '[MouseRight]',
      },
    ]);
    await user.click(await screen.findByRole('menuitem', { name: 'shell.renameSession' }));
    await user.clear(screen.getByPlaceholderText('shell.renameSessionPlaceholder'));
    await user.type(screen.getByPlaceholderText('shell.renameSessionPlaceholder'), '天气追踪');
    await user.click(screen.getByRole('button', { name: 'shell.saveRename' }));

    await waitFor(() =>
      expect(messagesApi.renameSession).toHaveBeenCalledWith('local_user', 'session-a', '天气追踪')
    );
    expect(await screen.findByRole('button', { name: '天气追踪' })).toBeInTheDocument();
  });

  it('deletes a session through the sidebar menu', async () => {
    const user = userEvent.setup();
    vi.mocked(messagesApi.listSessions)
      .mockResolvedValueOnce({
        sessions: [
          {
            session_id: 'session-a',
            title: '杭州天气',
            last_user_message_preview: '杭州天气',
            last_message_preview: '今天有点冷',
            last_timestamp: 10,
            message_count: 1,
          },
          {
            session_id: 'session-b',
            title: '西湖路线',
            last_user_message_preview: '西湖路线',
            last_message_preview: '沿湖散步',
            last_timestamp: 9,
            message_count: 1,
          },
        ],
        user_id: 'local_user', revision: 'test:1', not_modified: false, has_more: false, next_before: null,
        count: 2,
      })
      .mockResolvedValue({
        sessions: [
          {
            session_id: 'session-b',
            title: '西湖路线',
            last_user_message_preview: '西湖路线',
            last_message_preview: '沿湖散步',
            last_timestamp: 9,
            message_count: 1,
          },
        ],
        user_id: 'local_user', revision: 'test:1', not_modified: false, has_more: false, next_before: null,
        count: 1,
      });
    vi.mocked(messagesApi.deleteSession).mockResolvedValue({
      success: true,
      user_id: 'local_user',
      deleted_session_id: 'session-a',
      cleanup_pending: true,
    });
    seedSessionRetries();

    useConversationStore.setState({
      currentSessionId: 'session-a',
      orderedSessionIds: ['session-a', 'session-b'],
      sessionsById: {
        'session-a': {
          session_id: 'session-a',
          title: '杭州天气',
          last_user_message_preview: '杭州天气',
          last_message_preview: '今天有点冷',
          last_timestamp: 10,
          message_count: 1,
        },
        'session-b': {
          session_id: 'session-b',
          title: '西湖路线',
          last_user_message_preview: '西湖路线',
          last_message_preview: '沿湖散步',
          last_timestamp: 9,
          message_count: 1,
        },
      },
      messagesBySession: {},
      unreadBySession: {},
    });

    render(
      <MemoryRouter initialEntries={['/chat']}>
        <Sidebar />
      </MemoryRouter>
    );

    await user.click(await screen.findByRole('button', { name: 'shell.conversation' }));
    await user.pointer([
      {
        target: await screen.findByRole('button', { name: '杭州天气' }),
        keys: '[MouseRight]',
      },
    ]);
    await user.click(await screen.findByRole('menuitem', { name: 'shell.deleteSession' }));
    await user.click(await screen.findByRole('button', { name: 'shell.confirmDeleteSession' }));

    await waitFor(() =>
      expect(messagesApi.deleteSession).toHaveBeenCalledWith('local_user', 'session-a')
    );
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: '杭州天气' })).not.toBeInTheDocument()
    );
    await waitFor(() => expect(screen.getByRole('button', { name: '西湖路线' })).toHaveFocus());
    expect(loadRetryableChatSends().has('session-a')).toBe(false);
    expect(loadRetryableChatSends().has('session-b')).toBe(true);
    expect([...loadRetryableInlineSkillOperations().values()].some(
      (operation) => operation.request.session_id === 'session-a',
    )).toBe(false);
    expect([...loadRetryableInlineSkillOperations().values()].some(
      (operation) => operation.request.session_id === 'session-b',
    )).toBe(true);
    expect(useConversationStore.getState().currentSessionId).toBe('session-b');
    expect(window.localStorage.getItem(centerStorageKey('chat_session_local_user'))).toBe('session-b');
    expect(toast.warning).toHaveBeenCalledWith(
      'shell.deleteSessionCleanupPending',
    );
  });

  it('does not commit a session deletion that resolves after a full clear starts', async () => {
    const user = userEvent.setup();
    const sessionA = {
      session_id: 'session-a',
      title: '杭州天气',
      last_user_message_preview: '杭州天气',
      last_message_preview: '今天有点冷',
      last_timestamp: 10,
      message_count: 1,
    };
    let resolveDelete!: (
      value: Awaited<ReturnType<typeof messagesApi.deleteSession>>,
    ) => void;
    vi.mocked(messagesApi.listSessions).mockResolvedValue({
      sessions: [sessionA],
      user_id: 'local_user', revision: 'test:1', not_modified: false, has_more: false, next_before: null,
      count: 1,
    });
    vi.mocked(messagesApi.deleteSession).mockReturnValueOnce(
      new Promise((resolve) => {
        resolveDelete = resolve;
      }),
    );
    useConversationStore.setState({
      currentSessionId: 'session-a',
      orderedSessionIds: ['session-a'],
      sessionsById: { 'session-a': sessionA },
      messagesBySession: {},
      unreadBySession: {},
    });

    render(
      <MemoryRouter initialEntries={['/']}>
        <Sidebar />
        <LocationProbe />
      </MemoryRouter>
    );

    await user.click(await screen.findByRole('button', { name: 'shell.conversation' }));
    await user.pointer([{
      target: await screen.findByRole('button', { name: '杭州天气' }),
      keys: '[MouseRight]',
    }]);
    await user.click(await screen.findByRole('menuitem', { name: 'shell.deleteSession' }));
    await user.click(await screen.findByRole('button', { name: 'shell.confirmDeleteSession' }));
    await waitFor(() => {
      expect(messagesApi.deleteSession).toHaveBeenCalledWith('local_user', 'session-a');
    });

    act(() => {
      dispatchAppEvent.memoryClearStarted();
    });
    await act(async () => {
      resolveDelete({
        success: true,
        user_id: 'local_user',
        deleted_session_id: 'session-a',
        cleanup_pending: true,
      });
      await Promise.resolve();
    });

    expect(useConversationStore.getState().currentSessionId).toBe('session-a');
    expect(storage.get(centerStorageKey('chat_session_local_user'))).toBe('session-a');
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'shell.confirmDeleteSession' })).toBeEnabled();
    expect(screen.getByTestId('location')).toHaveTextContent('/');
    expect(toast.error).not.toHaveBeenCalled();
    expect(toast.warning).not.toHaveBeenCalled();
    expect(messagesApi.listSessions).toHaveBeenCalledTimes(1);
  });

  it('keeps the current session and retries when session deletion fails', async () => {
    const user = userEvent.setup();
    const sessions = [
      {
        session_id: 'session-a',
        title: '杭州天气',
        last_user_message_preview: '杭州天气',
        last_message_preview: '今天有点冷',
        last_timestamp: 10,
        message_count: 1,
      },
      {
        session_id: 'session-b',
        title: '西湖路线',
        last_user_message_preview: '西湖路线',
        last_message_preview: '沿湖散步',
        last_timestamp: 9,
        message_count: 1,
      },
    ];
    vi.mocked(messagesApi.listSessions).mockResolvedValue({
      sessions,
      user_id: 'local_user', revision: 'test:1', not_modified: false, has_more: false, next_before: null,
      count: sessions.length,
    });
    vi.mocked(messagesApi.deleteSession).mockRejectedValue(new Error('offline'));
    seedSessionRetries();
    useConversationStore.setState({
      currentSessionId: 'session-a',
      orderedSessionIds: ['session-a', 'session-b'],
      sessionsById: Object.fromEntries(
        sessions.map((session) => [session.session_id, session]),
      ),
      messagesBySession: {},
      unreadBySession: {},
    });

    render(
      <MemoryRouter initialEntries={['/chat']}>
        <Sidebar />
      </MemoryRouter>
    );

    await user.click(await screen.findByRole('button', { name: 'shell.conversation' }));
    await user.pointer([{
      target: await screen.findByRole('button', { name: '杭州天气' }),
      keys: '[MouseRight]',
    }]);
    await user.click(await screen.findByRole('menuitem', { name: 'shell.deleteSession' }));
    await user.click(await screen.findByRole('button', { name: 'shell.confirmDeleteSession' }));

    await waitFor(() => {
      expect(toast.error).toHaveBeenCalledWith('shell.deleteSessionFailed');
    });
    expect(loadRetryableChatSends().has('session-a')).toBe(true);
    expect([...loadRetryableInlineSkillOperations().values()].some(
      (operation) => operation.request.session_id === 'session-a',
    )).toBe(true);
    expect(useConversationStore.getState().currentSessionId).toBe('session-a');
    expect(screen.getByRole('dialog')).toBeInTheDocument();
  });

  it('focuses the preceding row after keyboard deletion of the last row and keeps the active chat', async () => {
    const user = userEvent.setup();
    const sessions = ['First', 'Second', 'Third'].map((title, index) => ({
      session_id: title, title, last_message_preview: title, last_timestamp: 10 - index, message_count: 1,
    }));
    vi.mocked(messagesApi.listSessions)
      .mockResolvedValueOnce({
        sessions, user_id: 'local_user', revision: 'test:1', not_modified: false, has_more: false,
        next_before: null, count: sessions.length,
      })
      .mockRejectedValueOnce(new Error('refresh failed'));
    vi.mocked(messagesApi.deleteSession).mockResolvedValue({
      success: true, user_id: 'local_user', deleted_session_id: 'Third', cleanup_pending: false,
    });
    useConversationStore.getState().hydrateSessions(sessions, 'First');
    render(<MemoryRouter initialEntries={['/chat']}><Sidebar /></MemoryRouter>);

    const trigger = await screen.findByRole('button', { name: 'Third' });
    trigger.focus();
    await user.keyboard('{Shift>}{F10}{/Shift}{ArrowDown}{Enter}');
    await screen.findByRole('button', { name: 'shell.confirmDeleteSession' });
    await user.keyboard('{Tab}{Enter}');

    await waitFor(() => expect(screen.getByRole('button', { name: 'Second' })).toHaveFocus());
    expect(screen.queryByRole('button', { name: 'Third' })).not.toBeInTheDocument();
    const store = useConversationStore.getState();
    expect(store.currentSessionId).toBe('First');
    expect(store.orderedSessionIds).toEqual(['First', 'Second']);
    expect(store.sessionsById.Third).toBeUndefined();
    expect(store.unreadBySession.Third).toBeUndefined();
  });

  it('keeps a confirmed deletion committed when the session list refresh fails', async () => {
    const user = userEvent.setup();
    const sessionA = {
      session_id: 'session-a',
      title: '杭州天气',
      last_user_message_preview: '杭州天气',
      last_message_preview: '今天有点冷',
      last_timestamp: 10,
      message_count: 1,
    };
    vi.mocked(messagesApi.listSessions)
      .mockResolvedValueOnce({
        sessions: [sessionA],
        user_id: 'local_user', revision: 'test:1', not_modified: false, has_more: false, next_before: null,
        count: 1,
      })
      .mockRejectedValueOnce(new Error('refresh failed'));
    vi.mocked(messagesApi.deleteSession).mockResolvedValue({
      success: true,
      user_id: 'local_user',
      deleted_session_id: 'session-a',
      cleanup_pending: false,
    });
    seedSessionRetries();
    useConversationStore.setState({
      currentSessionId: 'session-a',
      orderedSessionIds: ['session-a'],
      sessionsById: { 'session-a': sessionA },
      messagesBySession: {},
      unreadBySession: {},
    });

    render(
      <MemoryRouter initialEntries={['/chat']}>
        <Sidebar />
      </MemoryRouter>
    );

    await user.click(await screen.findByRole('button', { name: 'shell.conversation' }));
    await user.pointer([{
      target: await screen.findByRole('button', { name: '杭州天气' }),
      keys: '[MouseRight]',
    }]);
    await user.click(await screen.findByRole('menuitem', { name: 'shell.deleteSession' }));
    await user.click(await screen.findByRole('button', { name: 'shell.confirmDeleteSession' }));

    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
    expect(toast.error).not.toHaveBeenCalledWith('shell.deleteSessionFailed');
    await waitFor(() => expect(screen.getByRole('button', { name: 'shell.newChat' })).toHaveFocus());
    expect(screen.queryByRole('button', { name: '杭州天气' })).not.toBeInTheDocument();
    expect(loadRetryableChatSends().has('session-a')).toBe(false);
    expect([...loadRetryableInlineSkillOperations().values()].some(
      (operation) => operation.request.session_id === 'session-a',
    )).toBe(false);
    expect(useConversationStore.getState().currentSessionId).toBeNull();
  });

  it('refreshes sessions on sync events', async () => {
    render(
      <MemoryRouter initialEntries={['/chat']}>
        <Sidebar />
      </MemoryRouter>
    );

    await waitFor(() => expect(messagesApi.listSessions).toHaveBeenCalled());
    const initialCalls = vi.mocked(messagesApi.listSessions).mock.calls.length;

    await act(async () => {
      window.dispatchEvent(new Event('magi-session-sync'));
    });

    await waitFor(() =>
      expect(vi.mocked(messagesApi.listSessions).mock.calls.length).toBeGreaterThan(initialCalls)
    );
  });

  it('navigates to the timeline route before timeline shell state is hydrated', async () => {
    const user = userEvent.setup();
    useChatShellStore.setState({
      timelinePanel: {
        ...useChatShellStore.getState().timelinePanel,
        monthForCalendar: '',
        selectedDate: '',
        selectedRangeStart: '',
        selectedRangeEnd: '',
      },
    });

    render(
      <MemoryRouter initialEntries={['/chat']}>
        <Sidebar />
        <LocationProbe />
      </MemoryRouter>
    );

    await user.click(await screen.findByRole('button', { name: 'shell.timeline' }));

    expect(screen.getByTestId('location')).toHaveTextContent('/timeline');
    expect(useChatShellStore.getState().activePanel).toBe('timeline');
    expect(screen.queryByTestId('sidebar-timeline-panel')).not.toBeInTheDocument();
  });

  it('renders memory destinations and routes to the selected memory page', async () => {
    const user = userEvent.setup();

    render(
      <MemoryRouter initialEntries={['/chat']}>
        <Sidebar />
        <LocationProbe />
      </MemoryRouter>
    );

    await user.click(await screen.findByRole('button', { name: 'shell.memory' }));

    expect(screen.getByTestId('location')).toHaveTextContent('/memory/overview');
    expect(screen.getByRole('link', { name: 'memory.nav.overview' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'memory.nav.sources' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'memory.nav.overview' })).toHaveAttribute('aria-current', 'page');

    const sidebarRoot = document.querySelector('aside');
    expect(sidebarRoot).toHaveClass('w-[232px]');

    await user.click(screen.getByRole('link', { name: 'memory.nav.memories' }));

    expect(screen.getByRole('navigation', { name: 'shell.memory' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'memory.nav.overview' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'memory.nav.portrait' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'memory.nav.memories' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'memory.nav.recall' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'memory.nav.sources' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'memory.nav.pending' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'memory.nav.stories' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'memory.nav.episodes' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'memory.nav.knowledge' })).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'memory.nav.governance' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'memory.nav.memories' })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByTestId('location')).toHaveTextContent('/memory/stories');
    expect(useChatShellStore.getState().activePanel).toBe('memory');

    await user.click(screen.getByRole('link', { name: 'memory.nav.sources' }));

    expect(screen.getByTestId('location')).toHaveTextContent('/memory/sources');
    expect(screen.getByRole('link', { name: 'memory.nav.sources' })).toHaveAttribute('aria-current', 'page');
  });

  it('hides developer tools in standard mode for memory and tasks and updates after a mode change', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      data: {
        preferences: {
          developer_mode: false,
        },
      },
    } as any);

    render(
      <MemoryRouter initialEntries={['/chat']}>
        <Sidebar />
        <LocationProbe />
      </MemoryRouter>
    );

    await user.click(await screen.findByRole('button', { name: 'shell.memory' }));

    expect(configApi.get).toHaveBeenCalled();
    expect(screen.getByRole('navigation', { name: 'shell.memory' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'memory.nav.overview' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'memory.nav.portrait' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'memory.nav.memories' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'memory.nav.recall' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'memory.nav.sources' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'memory.nav.pending' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'memory.nav.stories' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'memory.nav.episodes' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'memory.nav.knowledge' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'memory.nav.governance' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'shell.tasks.label' }));
    expect(screen.getByRole('navigation', { name: 'shell.tasks.label' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'shell.tasks.personal' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'shell.tasks.watches' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'shell.tasks.background' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'shell.tasks.schedules' })).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'shell.tasks.activity' })).not.toBeInTheDocument();

    vi.mocked(configApi.get).mockResolvedValue({ data: { preferences: { developer_mode: true } } } as any);
    act(() => { dispatchAppEvent.settingsSaved(); });
    expect(await screen.findByRole('link', { name: 'shell.tasks.background' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'shell.tasks.schedules' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'shell.tasks.activity' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'shell.memory' }));
    expect(await screen.findByRole('link', { name: 'memory.nav.governance' })).toBeInTheDocument();

    vi.mocked(configApi.get).mockResolvedValue({ data: { preferences: { developer_mode: false } } } as any);
    act(() => { dispatchAppEvent.settingsSaved(); });
    await waitFor(() => expect(screen.queryByRole('link', { name: 'memory.nav.governance' })).not.toBeInTheDocument());
  });

  it('shows the unified pending memory badge on Pending and updates live across categories', async () => {
    const user = userEvent.setup();
    usePendingMemoryCountStore.getState().syncFromPendingPage(
      { reviews: 2, assertions: 1, stories: 0, conflicts: 1 },
      [],
    );

    render(
      <MemoryRouter initialEntries={['/chat']}>
        <Sidebar />
        <LocationProbe />
      </MemoryRouter>
    );

    await user.click(await screen.findByRole('button', { name: 'shell.memory' }));

    const portraitButton = screen.getByRole('link', { name: 'memory.nav.portrait' });
    expect(within(portraitButton).queryByText(/\d/)).not.toBeInTheDocument();
    const pendingButton = screen.getByRole('link', { name: 'memory.nav.pending' });
    await user.click(pendingButton);
    expect(pendingButton).toHaveAttribute('aria-current', 'page');
    expect(portraitButton).not.toHaveAttribute('aria-current');
    expect(within(pendingButton).getByText('2')).toBeInTheDocument();

    act(() => {
      usePendingMemoryCountStore.getState().syncFromPendingPage(
        { reviews: 1, assertions: 1, stories: 0, conflicts: 0 },
        [],
      );
    });
    expect(within(pendingButton).getByText('1')).toBeInTheDocument();

    act(() => {
      usePendingMemoryCountStore.getState().syncFromPendingPage({}, ['reviews']);
    });
    expect(within(pendingButton).queryByText(/\d/)).not.toBeInTheDocument();
  });

  it('renders unread badges for inactive chat sessions', async () => {
    vi.mocked(messagesApi.listSessions).mockResolvedValueOnce({
      sessions: [
        {
          session_id: 'session-a',
          title: 'Session A',
          last_message_preview: 'hello',
          last_timestamp: 10,
          message_count: 1,
        },
        {
          session_id: 'session-b',
          title: 'Session B',
          last_message_preview: 'new message',
          last_timestamp: 11,
          message_count: 2,
        },
      ],
      user_id: 'local_user', revision: 'test:1', not_modified: false, has_more: false, next_before: null,
      count: 2,
    });
    useConversationStore.setState({
      currentSessionId: 'session-a',
      orderedSessionIds: ['session-a', 'session-b'],
      sessionsById: {
        'session-a': {
          session_id: 'session-a',
          title: 'Session A',
          last_message_preview: 'hello',
          last_timestamp: 10,
          message_count: 1,
        },
        'session-b': {
          session_id: 'session-b',
          title: 'Session B',
          last_message_preview: 'new message',
          last_timestamp: 11,
          message_count: 2,
        },
      },
      messagesBySession: {},
      unreadBySession: {
        'session-b': 3,
      },
    });

    render(
      <MemoryRouter initialEntries={['/chat']}>
        <Sidebar />
      </MemoryRouter>
    );

    await userEvent.click(await screen.findByRole('button', { name: 'shell.conversation' }));
    act(() => {
      useConversationStore.setState({
        unreadBySession: {
          'session-b': 3,
        },
      });
    });
    expect(within(screen.getByRole('button', { name: 'shell.conversation' })).getByText('3')).toBeInTheDocument();
    expect(screen.getAllByText('3')).toHaveLength(2);
  });

});
