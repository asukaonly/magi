import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { defineChatPageSuite } from '@/test/chatPageHarness';
import { ChatPage } from '@/pages/Chat';
import { useConversationStore } from '@/stores/conversation-store';
import type { ChatTimelineMessage } from '@/domain/chat/state';

const renders = vi.hoisted(() => vi.fn<(id: string) => void>());
vi.mock('@/components/chat/TranscriptTimelineMessage', () => ({
  TranscriptTimelineMessage: ({ message }: { message: ChatTimelineMessage }) => {
    renders(message.id);
    return <p>{message.content}</p>;
  },
}));

defineChatPageSuite('Transcript render isolation', () => {
  it('skips historical rows during typing and while another message streams', async () => {
    const user = userEvent.setup();
    render(<ChatPage />);
    const input = await screen.findByRole('textbox');
    const add = (id: string, content: string, streaming: boolean) => {
      useConversationStore.getState().upsertMessage('session-1', {
        id, messageId: id, role: 'assistant', kind: 'assistant', turnId: id,
        content, timestamp: id === 'first' ? 1000 : 2000, streaming,
      });
    };
    act(() => { add('first', 'Historical answer', false); add('last', 'Streaming answer', true); });
    await screen.findByText('Streaming answer');
    renders.mockClear();
    await user.type(input, 'draft');
    expect(renders.mock.calls).toEqual([]);
    act(() => add('last', 'Streaming answer updated', true));
    await screen.findByText('Streaming answer updated');
    expect(renders.mock.calls.length).toBeGreaterThan(0);
    expect(new Set(renders.mock.calls.flat())).toEqual(new Set(['last']));
  });
});
