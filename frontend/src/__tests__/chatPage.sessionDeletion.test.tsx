import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { expect, it, vi } from 'vitest';
import { defineChatPageSuite } from '@/test/chatPageHarness';
import { messagesApi } from '@/api';
import Sidebar from '@/components/layout/Sidebar';
import { CHAT_SESSION_KEY, DEFAULT_USER_ID } from '@/constants';
import { ChatPage } from '@/pages/Chat';
import { captureChatDraftOwner, readChatDraft, writeChatDraft } from '@/runtime/chat-draft-storage';
import { usePendingMemoryCountStore } from '@/stores/pending-memory-count';

function sessionPage(ids: string[]) {
  return {
    user_id: DEFAULT_USER_ID, revision: 'sessions:' + ids.length, not_modified: false,
    count: ids.length, has_more: false, next_before: null,
    sessions: ids.map((id, index) => ({
      session_id: id, title: id, last_message_preview: id, last_timestamp: 10 - index, message_count: 1,
    })),
  };
}

async function deleteActiveSession(ids: string[]) {
  const user = userEvent.setup();
  let finishRefresh!: (response: ReturnType<typeof sessionPage>) => void;
  const refresh = new Promise<ReturnType<typeof sessionPage>>((resolve) => { finishRefresh = resolve; });
  vi.mocked(messagesApi.listSessions).mockReset().mockResolvedValueOnce(sessionPage(ids)).mockReturnValueOnce(refresh);
  vi.mocked(messagesApi.deleteSession).mockResolvedValueOnce({
    success: true, user_id: DEFAULT_USER_ID, deleted_session_id: 'session-1', cleanup_pending: false,
  });
  usePendingMemoryCountStore.setState({ refresh: vi.fn().mockResolvedValue(undefined) });
  render(<MemoryRouter initialEntries={['/chat']}><Sidebar /><ChatPage /></MemoryRouter>);

  const active = await screen.findByRole('button', { name: 'session-1' });
  expect(active).toHaveAttribute('aria-current', 'page');
  await user.type(screen.getByPlaceholderText('chat.inputPlaceholder'), 'discarded');
  await user.pointer([{ target: active, keys: '[MouseRight]' }]);
  await user.click(await screen.findByRole('menuitem', { name: 'shell.deleteSession' }));
  await user.click(await screen.findByRole('button', { name: 'shell.confirmDeleteSession' }));
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
  expect(messagesApi.listSessions).toHaveBeenCalledTimes(2);
  expect(readChatDraft(captureChatDraftOwner('session-1'))).toEqual({ ok: true, draft: null });
  return { user, finishRefresh };
}

defineChatPageSuite('Session deletion in the chat workspace', () => {
  it('edits the adjacent draft immediately and keeps a later selection through a slow refresh', async () => {
    writeChatDraft(captureChatDraftOwner('next'), 'existing ', null);
    const { user, finishRefresh } = await deleteActiveSession(['previous', 'session-1', 'next']);
    const editor = () => screen.getByPlaceholderText('chat.inputPlaceholder');
    const next = screen.getByRole('button', { name: 'next' });
    await waitFor(() => expect(next).toHaveFocus());
    expect(next).toHaveAttribute('aria-current', 'page');
    expect(window.localStorage.getItem(CHAT_SESSION_KEY(DEFAULT_USER_ID))).toBe('next');
    expect(editor()).toHaveValue('existing ');
    await user.type(editor(), 'edit');
    expect(screen.queryByText('offline.draftUnavailable')).toBeNull();

    await user.click(screen.getByRole('button', { name: 'previous' }));
    expect(editor()).toHaveValue('');
    await user.type(editor(), 'another draft');
    await act(async () => finishRefresh(sessionPage(['next', 'previous'])));
    expect(editor()).toHaveValue('another draft');
    expect(window.localStorage.getItem(CHAT_SESSION_KEY(DEFAULT_USER_ID))).toBe('previous');
    await user.click(screen.getByRole('button', { name: 'next' }));
    expect(editor()).toHaveValue('existing edit');
    expect(messagesApi.sendMessage).not.toHaveBeenCalled();
  });

  it('prevents orphan edits after deleting the only conversation until a session is selected', async () => {
    const { finishRefresh } = await deleteActiveSession(['session-1']);
    expect(screen.getByPlaceholderText('chat.sessionRequired')).toBeDisabled();
    expect(screen.getByRole('button', { name: 'chat.send' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'chat.attachments.add' })).toBeDisabled();
    await waitFor(() => expect(screen.getByRole('button', { name: 'shell.newChat' })).toHaveFocus());
    await act(async () => finishRefresh(sessionPage(['new-session'])));
    expect(screen.getByPlaceholderText('chat.inputPlaceholder')).toBeEnabled();
  });
});
