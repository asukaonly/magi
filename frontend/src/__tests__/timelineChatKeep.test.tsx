import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { toast } from 'sonner';
import { chatKeep } from '@/api/modules/timelineKeeps';
import { ChatMessageContextMenuOverlay } from '@/components/chat/ChatMessageContextMenuOverlay';
import type { ChatTimelineMessage } from '@/domain/chat/state';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('sonner', () => ({toast: {success: vi.fn(), error: vi.fn()}}));
const post = vi.hoisted(() => vi.fn<(url: string, data: unknown) => Promise<unknown>>());
vi.mock('@/api/client', () => ({api: {post}, unwrapGatewayPayload: (value: unknown) => value}));

const close = vi.fn();
function menu(changes: Partial<ChatTimelineMessage> = {}, session: string | null = 's') {
  const message: ChatTimelineMessage = {
    id: 'render-key', messageId: 'm', role: 'user', kind: 'user', timestamp: 1, content: 'private', ...changes,
  };
  return <ChatMessageContextMenuOverlay sessionId={session} messageContextMenu={{
    message, anchor: {trigger: document.body, x: 1, y: 1, keyboard: false},
  }} onSetReplyTarget={vi.fn()} onCloseMessageContextMenu={close} onCopyMessage={vi.fn()} onDeleteMessage={vi.fn()}/>;
}

describe('keep one native chat message', () => {
  afterEach(() => vi.resetAllMocks());

  it.each([true, false])('reads the current mark and confirms a change from %s without sending text', async kept => {
    post.mockResolvedValueOnce({kept}).mockResolvedValueOnce({kept: !kept});
    render(menu());
    const label = kept ? 'chat.context.unkeep' : 'chat.context.keep';
    await waitFor(() => expect(screen.getByText(label)).not.toHaveAttribute('aria-disabled', 'true'));
    fireEvent.click(screen.getByText(label));
    await waitFor(() => expect(close).toHaveBeenCalledOnce());
    expect(post.mock.calls.map(args => args.slice(0, 2))).toEqual([
      ['/timeline/keeps/read', {session_id: 's', message_id: 'm'}],
      ['/timeline/keeps', {session_id: 's', message_id: 'm', keep: !kept}],
    ]);
    expect(toast.success).toHaveBeenCalledOnce();
  });

  it('never offers an assistant, pending or stale message', () => {
    const view = render(menu({role: 'assistant', kind: 'assistant'}));
    view.rerender(menu({messageId: undefined}));
    view.rerender(menu({}, null));
    expect(post).not.toHaveBeenCalled();
    expect(screen.queryByText('chat.context.keep')).toBeNull();
  });

  it('rejects malformed or conflicting receipts', async () => {
    post.mockResolvedValueOnce({kept: 1}).mockResolvedValueOnce({kept: false});
    await expect(chatKeep('s','m')).rejects.toThrow();
    await expect(chatKeep('s','m',true)).rejects.toThrow();
  });

  it('leaves a rejected change available for retry', async () => {
    post.mockResolvedValueOnce({kept: false}).mockRejectedValueOnce(new Error('withdrawn'));
    render(menu());
    await waitFor(() => expect(screen.getByText('chat.context.keep')).not.toHaveAttribute('aria-disabled', 'true'));
    fireEvent.click(screen.getByText('chat.context.keep'));
    await waitFor(() => expect(toast.error).toHaveBeenCalledOnce());
    expect(close).not.toHaveBeenCalled();
    expect(toast.success).not.toHaveBeenCalled();
  });
});
