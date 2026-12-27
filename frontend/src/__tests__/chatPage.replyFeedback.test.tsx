import { defineChatPageSuite, toastErrorMock, toastWarningMock } from '@/test/chatPageHarness';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { ChatPage } from '@/pages/Chat';
import { useConversationStore } from '@/stores/conversation-store';
import { normalizeHistoryMessages } from '@/domain/chat/state';
import { replyFeedbackTarget } from '@/domain/chat/reply-feedback';
import { messagesApi } from '@/api';
import { centerSessionStorage } from '@/runtime/center-storage';
import { CHAT_RETRYABLE_SEND_STORAGE_KEY, loadRetryableChatSends } from '@/hooks/chatRetryableSendStorage';

const segments = normalizeHistoryMessages([
  {
    role: 'user', message_kind: 'user_text', content: 'A rough day at work', timestamp: 1000,
    message_id: 'user-original', persona_id: 'seven', turn_id: 'original',
  },
  ...['An excellent joke', 'Try making a list'].map((content, index) => ({
    message_id: 'segment-' + index, message_kind: 'assistant_rhythm_segment', persona_id: 'seven',
    role: 'assistant' as const, content, timestamp: 1001 + index, turn_id: 'original',
    payload: { rhythm: { segment_index: index, segment_count: 2 } },
    run_state: { state: 'completed' },
  })),
]);

async function openFeedback() {
  useConversationStore.getState().receiveHistory('session-1', segments);
  const user = userEvent.setup();
  render(<ChatPage />);
  fireEvent.change(screen.getByPlaceholderText('chat.inputPlaceholder'), { target: { value: 'Keep this draft' } });
  fireEvent.contextMenu(await screen.findByText('Try making a list'));
  await user.click(screen.getByRole('menuitem', { name: 'chat.replyFeedback.action' }));
  const field = screen.getByPlaceholderText('chat.replyFeedback.inputPlaceholder');
  await waitFor(() => expect(field).toHaveFocus());
  return { user, field, send: screen.getByRole('button', { name: 'chat.replyFeedback.send' }) };
}

const scope = (key: string) => screen.getByRole('radio', { name: 'chat.replyFeedback.scopes.' + key });

defineChatPageSuite('Reply feedback', () => {
  it('only offers feedback on persisted final bubbles with a known author', () => {
    const message = segments[1];
    expect(replyFeedbackTarget({ ...message, messageKind: 'assistant_final' })?.messageId).toBe('segment-0');
    for (const candidate of [
      segments[0], { ...message, messageKind: 'assistant_interim' },
      { ...message, messageId: undefined }, { ...message, turnId: undefined },
      { ...message, personaId: null }, { ...message, streaming: true },
      { ...message, runState: { state: 'failed' } },
    ]) expect(replyFeedbackTarget(candidate)).toBeNull();
  });

  it('targets the selected bubble, defaults to one turn and preserves the ordinary draft', async () => {
    const { user, field, send } = await openFeedback();
    expect(screen.getByRole('blockquote')).toHaveTextContent('Try making a list');
    expect(scope('turn')).toBeChecked();
    expect(send).toBeDisabled();
    expect(field).toHaveValue('');
    expect(screen.getByRole('button', { name: 'chat.attachments.add' })).toBeDisabled();
    fireEvent.change(field, { target: { value: '/deep I liked the joke, just let me vent.' } });
    await user.click(send);
    await waitFor(() => expect(messagesApi.sendMessage).toHaveBeenCalledOnce());
    expect(vi.mocked(messagesApi.sendMessage).mock.calls[0][0]).toEqual({
      session_id: 'session-1', user_id: 'local_user', message: '/deep I liked the joke, just let me vent.',
      reply_to_message_id: 'segment-1', reply_feedback_scope: 'turn', delivery_targets: [],
      client_turn_id: expect.any(String), workspace_path: null,
    });
    expect(screen.getByRole('textbox')).toHaveValue('Keep this draft');
    expect(useConversationStore.getState().messagesBySession['session-1'].at(-1)).toMatchObject({
      replyTo: { messageId: 'segment-1' }, payload: { reply_feedback_scope: 'turn' },
    });
  });

  it('cancels without sending and never carries the previous scope into a new draft', async () => {
    const { user, field } = await openFeedback();
    await user.click(scope('user'));
    fireEvent.change(field, { target: { value: 'Across all conversations, use brief answers.' } });
    await user.click(screen.getByRole('button', { name: 'chat.replyFeedback.cancel' }));
    expect(screen.getByRole('textbox')).toHaveValue('Keep this draft');
    fireEvent.contextMenu(screen.getByText('An excellent joke'));
    await user.click(screen.getByRole('menuitem', { name: 'chat.replyFeedback.action' }));
    expect(scope('turn')).toBeChecked();
    expect(screen.getByRole('textbox')).toHaveValue('');
    expect(messagesApi.sendMessage).not.toHaveBeenCalled();
  });

  it('restores the normal draft after deleting a target or leaving a conversation', async () => {
    vi.mocked(messagesApi.deleteMessage).mockResolvedValue({
      success: true, user_id: 'local_user', session_id: 'session-1',
      deleted_message_id: 'segment-1', cleanup_pending: false,
    });
    const { user, field } = await openFeedback();
    fireEvent.change(field, { target: { value: 'Ignore just that part' } });
    fireEvent.contextMenu(screen.getAllByText('Try making a list')[0]);
    await user.click(screen.getByRole('menuitem', { name: 'chat.context.delete' }));
    await waitFor(() => expect(screen.getByRole('textbox')).toHaveValue('Keep this draft'));
    fireEvent.contextMenu(screen.getByText('An excellent joke'));
    await user.click(screen.getByRole('menuitem', { name: 'chat.replyFeedback.action' }));
    await user.click(scope('relationship'));
    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'A scoped convention' } });
    act(() => useConversationStore.getState().setCurrentSessionId('session-2'));
    await waitFor(() => expect(screen.queryByRole('radio')).not.toBeInTheDocument());
    expect(screen.getByRole('textbox')).toHaveValue('');
    expect(messagesApi.sendMessage).not.toHaveBeenCalled();
  });

  it('keeps an oversize or rejected draft intact without falling back to an ordinary send', async () => {
    vi.mocked(messagesApi.sendMessage).mockRejectedValueOnce({ kind: 'http', status: 409, message: 'Stale target' });
    const { user, field, send } = await openFeedback();
    fireEvent.change(field, { target: { value: 'x'.repeat(1601) } });
    await user.click(send);
    await waitFor(() => expect(toastWarningMock).toHaveBeenCalledWith('chat.replyFeedback.tooLong'));
    expect(messagesApi.sendMessage).not.toHaveBeenCalled();
    fireEvent.change(field, { target: { value: 'I was only venting.' } });
    await user.click(send);
    await waitFor(() => expect(toastErrorMock).toHaveBeenCalledWith('Stale target'));
    expect(field).toHaveValue('I was only venting.');
    expect(scope('turn')).toBeChecked();
    expect(messagesApi.sendMessage).toHaveBeenCalledOnce();
  });

  it.each(['relationship', 'user'])('only sends %s on explicit choice and retries with identical identity', async (key) => {
    vi.mocked(messagesApi.sendMessage).mockRejectedValueOnce(new Error('response lost'));
    const { user, field, send } = await openFeedback();
    await user.click(scope(key));
    fireEvent.change(field, { target: { value: 'In future, let me finish.' } });
    await user.click(send);
    await waitFor(() => expect(messagesApi.sendMessage).toHaveBeenCalledTimes(2));
    const [[first], [second]] = vi.mocked(messagesApi.sendMessage).mock.calls;
    expect(first.reply_feedback_scope).toBe(key);
    expect(first).toEqual(second);
    expect(first.client_turn_id).toBeTruthy();
    expect(first.recall_feedback).toBeUndefined();
  });

  it('checks uncertain sends without replaying an older, wider scope after the draft changes', async () => {
    vi.mocked(messagesApi.sendMessage).mockRejectedValueOnce(new Error('response lost'));
    vi.mocked(messagesApi.confirmSend).mockRejectedValueOnce(new Error('offline'));
    const { user, field, send } = await openFeedback();
    await user.click(scope('user'));
    fireEvent.change(field, { target: { value: 'Let me finish.' } });
    await user.click(send);
    await waitFor(() => expect(toastWarningMock).toHaveBeenCalledWith('chat.sendUnconfirmed'));
    const stored = loadRetryableChatSends().get('session-1');
    expect(stored?.request.reply_feedback_scope).toBe('user');
    expect(stored?.request.reply_to_message_id).toBe('segment-1');
    expect(centerSessionStorage().getItem(CHAT_RETRYABLE_SEND_STORAGE_KEY)).not.toContain('Try making a list');
    await user.click(scope('turn'));
    await user.click(send);
    await waitFor(() => expect(messagesApi.sendMessage).toHaveBeenCalledTimes(2));
    const [[first], [second]] = vi.mocked(messagesApi.sendMessage).mock.calls;
    expect(second.reply_feedback_scope).toBe('turn');
    expect(second.client_turn_id).not.toBe(first.client_turn_id);
  });
});
