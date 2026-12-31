import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

vi.mock('@/runtime/desktop', () => ({
  openExternalUrl: vi.fn(),
}));

import { TranscriptTimelineMessage } from '@/components/chat/TranscriptTimelineMessage';
import { MarkdownBlock } from '@/components/ui/markdown-block';
import type { ChatTimelineMessage } from '@/domain/chat/state';

describe('TranscriptTimelineMessage', () => {
  it.each(['user', 'assistant'] as const)('preserves selected %s text without losing whole-message actions', (role) => {
    const onOpen = vi.fn();
    const content = 'Select this fragment and leave the rest.';
    render(
      <TranscriptTimelineMessage
        message={{ id: role, role, kind: role, content, timestamp: 1 }}
        assistantName="Magi"
        userNameLabel="You"
        timestampLabel="16:20"
        shouldReduceMotion
        avatar={null}
        onOpenContextMenu={onOpen}
      />,
    );
    const trigger = screen.getByTestId('transcript-message-body');
    const paragraph = screen.getByText(content);
    const text = paragraph.firstChild!;
    const selection = document.getSelection()!;
    const range = document.createRange();
    range.setStart(text, 0);
    range.setEnd(text, 20);
    Object.defineProperty(range, 'getClientRects', {
      value: () => [new DOMRect(10, 10, 120, 20), new DOMRect(10, 30, 40, 20)],
    });
    const inside = { button: 2, clientX: 20, clientY: 20 };
    const besideLastLine = { button: 2, clientX: 90, clientY: 40 };
    selection.removeAllRanges();
    try {
      selection.addRange(range);
      fireEvent.mouseDown(paragraph, inside);
      expect(fireEvent.contextMenu(paragraph, inside)).toBe(true);
      expect(selection.toString()).toBe('Select this fragment');
      expect(onOpen).not.toHaveBeenCalled();

      fireEvent.mouseDown(paragraph, besideLastLine);
      expect(fireEvent.contextMenu(paragraph, besideLastLine)).toBe(false);
      expect(onOpen).toHaveBeenCalledWith({ trigger, x: 90, y: 40, keyboard: false });

      // WebKit can select the word under the pointer after a plain mouse press.
      selection.removeAllRanges();
      fireEvent.mouseDown(paragraph, inside);
      selection.addRange(range);
      expect(fireEvent.contextMenu(paragraph, inside)).toBe(false);
      expect(onOpen).toHaveBeenCalledWith({ trigger, x: 20, y: 20, keyboard: false });

      fireEvent.keyDown(trigger, { key: 'F10', shiftKey: true });
      expect(onOpen).toHaveBeenLastCalledWith(expect.objectContaining({ keyboard: true }));
    } finally {
      selection.removeAllRanges();
    }
  });

  it('does not render a standalone streaming caret after markdown content', () => {
    const message: ChatTimelineMessage = {
      id: 'msg-streaming-content',
      role: 'assistant',
      kind: 'assistant',
      content: '第一段\n\n第二段',
      timestamp: 1,
      streaming: true,
    };

    const { container } = render(
      <TranscriptTimelineMessage
        message={message}
        assistantName="Magi"
        userNameLabel="You"
        timestampLabel="16:20"
        shouldReduceMotion
        avatar={null}
      />,
    );

    expect(screen.getByText('第一段')).toBeInTheDocument();
    expect(screen.getByText('第二段')).toBeInTheDocument();
    expect(container.querySelector('span.inline-block.h-4.w-1\\.5')).toBeNull();
  });

  it.each(['md', 'markdown'])('preserves fenced %s source in chat and compact panels', (language) => {
    const content = ['```' + language, '# Report', '- Source', '```', '', '# Preview'].join('\n');
    const { container } = render(
      <>
        <TranscriptTimelineMessage
          message={{ id: 'fence', role: 'assistant', kind: 'assistant', content, timestamp: 1 }}
          assistantName="Magi"
          userNameLabel="You"
          timestampLabel="16:20"
          shouldReduceMotion
          avatar={null}
        />
        <MarkdownBlock>{content}</MarkdownBlock>
      </>,
    );

    const sources = container.querySelectorAll('pre code');
    expect(sources).toHaveLength(2);
    sources.forEach((source) => expect(source.textContent?.trim()).toBe('# Report\n- Source'));
    expect(screen.getAllByRole('heading', { name: 'Preview' })).toHaveLength(2);
  });

  it('preserves ordered list start numbers from markdown', () => {
    const message: ChatTimelineMessage = {
      id: 'msg-ordered-list',
      role: 'assistant',
      kind: 'assistant',
      content: '2. 第二部分\n3. 第三部分',
      timestamp: 1,
      messageKind: 'assistant_rhythm_segment',
    };

    const { container } = render(
      <TranscriptTimelineMessage
        message={message}
        assistantName="Magi"
        userNameLabel="You"
        timestampLabel="16:20"
        shouldReduceMotion
        avatar={null}
      />,
    );

    expect(screen.getByText('第二部分')).toBeInTheDocument();
    const orderedList = container.querySelector('ol');
    expect(orderedList).not.toBeNull();
    expect(orderedList).toHaveAttribute('start', '2');
  });

  it('orders user message header actions before time and name', () => {
    const message: ChatTimelineMessage = {
      id: 'msg-user-header-order',
      role: 'user',
      kind: 'user',
      content: 'hello',
      timestamp: 1,
    };

    render(
      <TranscriptTimelineMessage
        message={message}
        assistantName="Magi"
        userNameLabel="You"
        timestampLabel="16:20"
        shouldReduceMotion
        avatar={null}
        headerExtras={<button type="button">Reply</button>}
      />,
    );

    const header = screen.getByRole('button', { name: 'Reply' }).closest('div');
    expect(header).not.toBeNull();
    expect(Array.from(header!.children).map((child) => child.textContent)).toEqual([
      'Reply',
      '16:20',
      'You',
    ]);
  });

  it('renders an explicit reasoning modifier without changing the message body', () => {
    const message: ChatTimelineMessage = {
      id: 'msg-user-fast',
      role: 'user',
      kind: 'user',
      content: '杭州一日游怎么安排比较好',
      timestamp: 1,
      payload: { reasoning_preference: 'fast' },
    };

    render(
      <TranscriptTimelineMessage
        message={message}
        assistantName="Magi"
        userNameLabel="You"
        timestampLabel="16:45"
        shouldReduceMotion
        avatar={null}
      />,
    );

    expect(screen.getByText('/fast')).toHaveClass('text-primary');
    expect(screen.getByText('杭州一日游怎么安排比较好')).toBeInTheDocument();
  });

  it('suppresses repeated visible avatar and name on grouped assistant continuations while preserving alignment', () => {
    const message: ChatTimelineMessage = {
      id: 'msg-rhythm-2',
      role: 'assistant',
      kind: 'assistant',
      content: '顺便再补充一句。',
      timestamp: 2,
      messageKind: 'assistant_rhythm_segment',
    };

    render(
      <TranscriptTimelineMessage
        message={message}
        assistantName="七号"
        userNameLabel="你"
        timestampLabel="21:12"
        shouldReduceMotion
        isGroupedContinuation
        isGroupedWithNext
        avatar={<div data-testid="assistant-avatar" />}
      />,
    );

    expect(screen.queryByTestId('assistant-avatar')).not.toBeInTheDocument();
    expect(screen.getByText('七号')).toHaveClass('sr-only');
    expect(screen.getByTestId('transcript-continuation-header')).toHaveClass('absolute');
    expect(screen.getByText('顺便再补充一句。')).toBeInTheDocument();
  });

  it('renders user attachments above and outside the text bubble, and skips the text bubble for attachment-only messages', () => {
    const { rerender } = render(
      <TranscriptTimelineMessage
        message={{
          id: 'msg-user-with-image',
          role: 'user',
          kind: 'user',
          content: '帮我看看这张图',
          timestamp: 1,
        }}
        assistantName="Magi"
        userNameLabel="You"
        timestampLabel="16:20"
        shouldReduceMotion
        avatar={null}
        aboveBubble={<button type="button">Thumbnail</button>}
      />,
    );

    const body = screen.getByTestId('transcript-message-body');
    const attachments = screen.getByTestId('transcript-user-attachments');
    expect(attachments).toContainElement(screen.getByRole('button', { name: 'Thumbnail' }));
    expect(body).not.toContainElement(screen.getByRole('button', { name: 'Thumbnail' }));
    expect(body).toContainElement(screen.getByText('帮我看看这张图'));

    rerender(
      <TranscriptTimelineMessage
        message={{
          id: 'msg-user-image-only',
          role: 'user',
          kind: 'user',
          content: '',
          timestamp: 2,
        }}
        assistantName="Magi"
        userNameLabel="You"
        timestampLabel="16:21"
        shouldReduceMotion
        avatar={null}
        aboveBubble={<button type="button">Thumbnail</button>}
      />,
    );

    const imageOnlyBody = screen.getByTestId('transcript-message-body');
    expect(imageOnlyBody).toContainElement(screen.getByRole('button', { name: 'Thumbnail' }));
    expect(imageOnlyBody.className).not.toContain('chat-user-background');
  });
});
