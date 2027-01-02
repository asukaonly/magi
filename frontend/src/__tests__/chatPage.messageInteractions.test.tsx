import { centerSessionStorage } from '@/runtime/center-storage';
import { CHAT_DRAFT_STORAGE_KEY } from '@/runtime/chat-draft-storage';
import eventExamples from '../../../contracts/api/frontend-events-examples.json';
import {
  defineChatPageSuite,
  realtimeListener,
  openExternalUrlMock,
  convertFileSrcMock,
  toastErrorMock,
  toastWarningMock,
  setMockFileSize,
  buildConfigWithVision,
  historyWithMessages,
  emptyHistory,
  seedRetryableOperations,
} from '@/test/chatPageHarness';
import React from 'react';
import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it, vi } from 'vitest';
import { ChatPage } from '@/pages/Chat';
import { useContextUsageStore } from '@/stores/context-usage';
import { useConversationStore } from '@/stores/conversation-store';
import { normalizeHistoryMessages } from '@/domain/chat/state';
import { messagesApi } from '@/api';
import { configApi } from '@/api/modules/config';
import {
  CHAT_RETRYABLE_SEND_STORAGE_KEY,
  INLINE_SKILL_RETRY_STORAGE_KEY,
} from '@/hooks/chatRetryableSendStorage';

defineChatPageSuite('ChatPage message interactions', () => {
  it('warns when an unsaved draft returns online and when an accepted draft cannot be cleared on disk', async () => {
    const user = userEvent.setup();
    const originalSetItem = Storage.prototype.setItem;
    const storage = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function (this: Storage, key, value) {
      if (key.endsWith(CHAT_DRAFT_STORAGE_KEY)) throw new Error('Quota');
      originalSetItem.call(this, key, value);
    });
    try {
      const first = render(<ChatPage />);
      fireEvent.change(screen.getByPlaceholderText('chat.inputPlaceholder'), { target: { value: 'Keep this draft' } });
      expect(screen.getByText('offline.draftUnsaved')).toHaveAttribute('role', 'status');
      first.unmount();
      render(<ChatPage />);
      const input = screen.getByPlaceholderText('chat.inputPlaceholder');
      expect(input).toHaveValue('Keep this draft');
      expect(screen.getByText('offline.draftUnsaved')).toBeInTheDocument();
      expect(messagesApi.sendMessage).not.toHaveBeenCalled();

      await waitFor(() => expect(configApi.get).toHaveBeenCalled());
      await user.click(screen.getByRole('button', { name: 'chat.send' }));
      await waitFor(() => expect(input).toHaveValue(''));
      expect(screen.getByText('offline.draftClearUnsaved')).toHaveAttribute('role', 'status');
      expect(screen.queryByText('offline.draftUnsaved')).not.toBeInTheDocument();
      expect(messagesApi.sendMessage).toHaveBeenCalledTimes(1);
    } finally {
      storage.mockRestore();
    }
  });

  it('shows draft attachment chips for supported image and file selections', async () => {
    const user = userEvent.setup();
    render(<ChatPage />);

    await waitFor(() => expect(configApi.get).toHaveBeenCalled());

    await user.click(screen.getByRole('button', { name: 'chat.attachments.add' }));

    const imageInput = screen.getByTestId('chat-attachments-image-input') as HTMLInputElement;
    const fileInput = screen.getByTestId('chat-attachments-file-input') as HTMLInputElement;

    await user.upload(imageInput, new File(['image-bytes'], 'diagram.png', { type: 'image/png' }));
    await user.upload(fileInput, new File(['notes'], 'notes.md', { type: 'text/markdown' }));

    expect(screen.getByTestId('chat-composer-attachments')).toBeInTheDocument();
    expect(screen.getByTestId('chat-composer-input')).toContainElement(screen.getByPlaceholderText('chat.inputPlaceholder'));
    expect(screen.getByTestId('chat-composer-toolbar')).toContainElement(screen.getByRole('button', { name: 'chat.attachments.add' }));
    expect(screen.getByText('diagram.png')).toBeInTheDocument();
    expect(screen.getByText('notes.md')).toBeInTheDocument();
  });

  it('renders a theme-aware editor-style composer shell', async () => {
    const user = userEvent.setup();
    render(<ChatPage />);

    const composerInput = await screen.findByTestId('chat-composer-input');
    const composerRoot = composerInput.parentElement;
    const toolbar = screen.getByTestId('chat-composer-toolbar');
    const options = screen.getByTestId('chat-composer-options');
    const primaryAction = screen.getByTestId('chat-composer-primary-action');
    const contextUsage = screen.getByTestId('chat-composer-context-usage');
    const sendButton = screen.getByRole('button', { name: 'chat.send' });
    const textarea = screen.getByPlaceholderText('chat.inputPlaceholder') as HTMLTextAreaElement;

    expect(composerRoot).toHaveClass('rounded-xl', 'bg-[hsl(var(--composer-background))]');
    expect(composerRoot?.className).toContain('inset_0_0_0_1px_hsl(var(--composer-border)/0.72)');
    expect(composerRoot?.className).toContain('var(--shadow-color)');
    expect(textarea).toHaveClass('placeholder:text-muted-foreground');
    expect(composerRoot).not.toHaveClass('rounded-[28px]');
    expect(toolbar).not.toHaveClass('border-t');
    expect(toolbar).toHaveClass('items-end', 'px-2.5', 'pb-2.5');
    expect(options).not.toContainElement(contextUsage);
    expect(primaryAction).toContainElement(contextUsage);
    const voiceButton = screen.getByRole('button', { name: 'asr.record' });
    expect(options).not.toContainElement(voiceButton);
    expect(primaryAction).toContainElement(voiceButton);
    expect(voiceButton.compareDocumentPosition(sendButton) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(contextUsage).toBeEmptyDOMElement();
    expect(contextUsage.compareDocumentPosition(sendButton) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(primaryAction).not.toHaveClass('pb-2');
    expect(sendButton).toHaveClass(
      'h-8',
      'w-8',
      'bg-[hsl(var(--secondary))]',
      'text-muted-foreground',
    );
    expect(textarea.style.height).toBe('48px');

    await user.type(textarea, 'Hello');
    expect(sendButton).toHaveClass(
      'bg-primary',
      'text-primary-foreground',
    );
  });

  it('shows the context usage ring only once usage reaches the visibility threshold', async () => {
    try {
      useContextUsageStore.getState().update('session-1', {
        used_tokens: 4_000,
        window_size: 200_000,
        threshold: 200_000,
      });

      render(<ChatPage />);

      const contextUsage = await screen.findByTestId('chat-composer-context-usage');
      expect(contextUsage).toBeEmptyDOMElement();

      act(() => {
        useContextUsageStore.getState().update('session-1', {
          used_tokens: 80_000,
          window_size: 200_000,
          threshold: 200_000,
        });
      });

      expect(within(contextUsage).getByRole('meter')).toBeInTheDocument();
    } finally {
      useContextUsageStore.getState().reset();
    }
  });

  it('opens an opaque reasoning menu from a lightbulb icon trigger', async () => {
    const user = userEvent.setup();
    render(<ChatPage />);

    const reasoningTrigger = await screen.findByRole('button', { name: 'chat.reasoning.controlLabel' });
    expect(reasoningTrigger.querySelector('.lucide-lightbulb')).toBeInTheDocument();

    await user.click(reasoningTrigger);

    const reasoningMenu = await screen.findByTestId('composer-reasoning-menu');
    expect(reasoningMenu).toHaveClass('bg-card', 'text-card-foreground');
    expect(reasoningMenu).not.toHaveClass('backdrop-blur-sm');
    expect(within(reasoningMenu).getByText('chat.reasoning.auto.label')).toBeInTheDocument();
    expect(within(reasoningMenu).getByText('chat.reasoning.fast.label')).toBeInTheDocument();
    expect(within(reasoningMenu).getByText('chat.reasoning.deep.label')).toBeInTheDocument();
  });

  it('disables image attachments when the core model does not support vision', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue(buildConfigWithVision(false) as any);

    render(<ChatPage />);

    await waitFor(() => expect(configApi.get).toHaveBeenCalled());
    const trigger = screen.getByRole('button', { name: 'chat.attachments.add' });
    trigger.focus();
    await user.keyboard('{Enter}');
    expect(screen.getByRole('menuitem', { name: 'chat.attachments.addImage' })).toHaveAttribute('aria-disabled', 'true');
    expect(screen.getByRole('menuitem', { name: 'chat.attachments.addFile' })).toHaveFocus();
    await user.keyboard('{Escape}');
    await waitFor(() => expect(trigger).toHaveFocus());

    const picker = vi.spyOn(screen.getByTestId('chat-attachments-file-input'), 'click');
    await user.click(trigger);
    await user.click(screen.getByRole('menuitem', { name: 'chat.attachments.addFile' }));
    expect(picker).toHaveBeenCalledOnce();
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
    picker.mockRestore();

    await user.click(trigger);
    const composer = screen.getByPlaceholderText('chat.inputPlaceholder');
    await user.click(composer);
    expect(trigger).toHaveAttribute('aria-expanded', 'false');
    expect(composer).toHaveFocus();
  });

  it('adds pasted supported attachments and ignores unsupported files', async () => {
    render(<ChatPage />);

    await waitFor(() => expect(configApi.get).toHaveBeenCalled());

    const textarea = screen.getByPlaceholderText('chat.inputPlaceholder');
    const pastedImage = new File(['image'], 'clipboard.png', { type: 'image/png' });
    const pastedPdf = new File(['pdf'], 'report.pdf', { type: 'application/pdf' });
    const pastedZip = new File(['zip'], 'archive.zip', { type: 'application/zip' });

    fireEvent.paste(textarea, {
      clipboardData: {
        items: [
          { kind: 'file', type: pastedImage.type, getAsFile: () => pastedImage },
          { kind: 'file', type: pastedPdf.type, getAsFile: () => pastedPdf },
          { kind: 'file', type: pastedZip.type, getAsFile: () => pastedZip },
        ],
        getData: () => '',
      },
    });

    expect(screen.getByText('clipboard.png')).toBeInTheDocument();
    expect(screen.getByText('report.pdf')).toBeInTheDocument();
    expect(screen.queryByText('archive.zip')).not.toBeInTheDocument();
    expect(toastWarningMock).toHaveBeenCalledWith('chat.attachments.unsupportedFiles');
  });

  it('warns when unsupported files are selected from the file picker', async () => {
    const user = userEvent.setup();
    render(<ChatPage />);

    await waitFor(() => expect(configApi.get).toHaveBeenCalled());

    await user.click(screen.getByRole('button', { name: 'chat.attachments.add' }));

    const fileInput = screen.getByTestId('chat-attachments-file-input') as HTMLInputElement;
    fireEvent.change(fileInput, {
      target: {
        files: [
          new File(['notes'], 'notes.md', { type: 'text/markdown' }),
          new File(['zip'], 'archive.zip', { type: 'application/zip' }),
        ],
      },
    });

    expect(screen.getByText('notes.md')).toBeInTheDocument();
    expect(screen.queryByText('archive.zip')).not.toBeInTheDocument();
    expect(toastWarningMock).toHaveBeenCalledWith('chat.attachments.unsupportedFiles');
  });

  it('shows the unsupported-file warning only once in strict mode', async () => {
    const user = userEvent.setup();
    render(
      <React.StrictMode>
        <ChatPage />
      </React.StrictMode>
    );

    await waitFor(() => expect(configApi.get).toHaveBeenCalled());

    await user.click(screen.getByRole('button', { name: 'chat.attachments.add' }));

    const fileInput = screen.getByTestId('chat-attachments-file-input') as HTMLInputElement;
    fireEvent.change(fileInput, {
      target: {
        files: [new File(['zip'], 'archive.zip', { type: 'application/zip' })],
      },
    });

    expect(toastWarningMock).toHaveBeenCalledTimes(1);
    expect(toastWarningMock).toHaveBeenCalledWith('chat.attachments.unsupportedFiles');
  });

  it('rejects oversized image attachments before they enter the draft list', async () => {
    const user = userEvent.setup();
    render(<ChatPage />);

    await waitFor(() => expect(configApi.get).toHaveBeenCalled());
    await user.click(screen.getByRole('button', { name: 'chat.attachments.add' }));

    const imageInput = screen.getByTestId('chat-attachments-image-input') as HTMLInputElement;
    const hugeImage = setMockFileSize(new File(['image'], 'huge.png', { type: 'image/png' }), 20 * 1024 * 1024 + 1);

    await user.upload(imageInput, hugeImage);

    expect(screen.queryByText('huge.png')).not.toBeInTheDocument();
    expect(toastWarningMock).toHaveBeenCalledWith('chat.attachments.imageTooLarge');
  });

  it('rejects oversized file attachments before they enter the draft list', async () => {
    const user = userEvent.setup();
    render(<ChatPage />);

    await waitFor(() => expect(configApi.get).toHaveBeenCalled());
    await user.click(screen.getByRole('button', { name: 'chat.attachments.add' }));

    const fileInput = screen.getByTestId('chat-attachments-file-input') as HTMLInputElement;
    const hugeFile = setMockFileSize(new File(['notes'], 'huge.pdf', { type: 'application/pdf' }), 50 * 1024 * 1024 + 1);

    await user.upload(fileInput, hugeFile);

    expect(screen.queryByText('huge.pdf')).not.toBeInTheDocument();
    expect(toastWarningMock).toHaveBeenCalledWith('chat.attachments.fileTooLarge');
  });

  it('uploads draft attachments before sending the websocket turn payload', async () => {
    const user = userEvent.setup();
    vi.mocked(messagesApi.uploadAttachment).mockResolvedValue({
      attachment_id: 'att-1',
      kind: 'text_file',
      original_name: 'notes.md',
      mime_type: 'text/markdown',
      size_bytes: 5,
      storage_path: '/tmp/notes.md',
      sha256: 'abc',
      parse_status: 'parsed',
    } as any);

    useConversationStore.getState().hydrateSessions([
      {
        session_id: 'session-1',
        title: 'New Chat',
        last_message_preview: '',
        last_user_message_preview: '',
        title_overridden: false,
        last_timestamp: 0,
        message_count: 0,
        workspace_path: '/tmp/magi-workspace',
      },
    ], 'session-1');

    render(<ChatPage />);

    await waitFor(() => expect(configApi.get).toHaveBeenCalled());

    await user.click(screen.getByRole('button', { name: 'chat.attachments.add' }));
    const fileInput = screen.getByTestId('chat-attachments-file-input') as HTMLInputElement;
    await user.upload(fileInput, new File(['notes'], 'notes.md', { type: 'text/markdown' }));
    await user.type(screen.getByPlaceholderText('chat.inputPlaceholder'), 'Please inspect this file');
    await user.click(screen.getByRole('button', { name: 'chat.send' }));

    await waitFor(() => expect(messagesApi.uploadAttachment).toHaveBeenCalledTimes(1));
    const uploadedTurnId = vi.mocked(messagesApi.uploadAttachment).mock.calls[0]?.[2];
    expect(messagesApi.uploadAttachment).toHaveBeenCalledWith(
      'local_user',
      'session-1',
      uploadedTurnId,
      expect.any(File),
    );
    expect(messagesApi.sendMessage).toHaveBeenCalledWith({
      user_id: 'local_user',
      session_id: 'session-1',
      message: 'Please inspect this file',
      reply_to_message_id: undefined,
      attachments: [
        expect.objectContaining({
          attachment_id: 'att-1',
          original_name: 'notes.md',
          kind: 'text_file',
        }),
      ],
      workspace_path: '/tmp/magi-workspace',
      client_turn_id: uploadedTurnId,
    });
    await waitFor(() => {
      const pendingTurn = useConversationStore.getState().messagesBySession['session-1']
        ?.find((message) => message.turnId === uploadedTurnId && message.role === 'user');
      expect(pendingTurn?.attachments).toEqual([
        expect.objectContaining({
          attachment_id: 'att-1',
          original_name: 'notes.md',
        }),
      ]);
    });
    expect(screen.queryAllByText('notes.md')).not.toHaveLength(0);
  });

  it('keeps attachment and reply drafts when the send is explicitly rejected', async () => {
    const user = userEvent.setup();
    vi.mocked(messagesApi.uploadAttachment).mockResolvedValue({
      attachment_id: 'att-rejected',
      kind: 'image',
      original_name: 'keep.png',
      mime_type: 'image/png',
      size_bytes: 5,
      storage_path: '/tmp/keep.png',
      sha256: 'abc',
      parse_status: 'not_applicable',
    } as any);
    vi.mocked(messagesApi.sendMessage).mockResolvedValueOnce({
      success: false,
      message: 'blocked',
      data: null,
    } as any);
    vi.mocked(messagesApi.getHistory).mockResolvedValue(historyWithMessages([{
      message_id: 'reply-anchor',
      message_kind: 'assistant_final',
      role: 'assistant',
      kind: 'assistant',
      content: 'Reply anchor',
      timestamp: 1000,
      turn_id: 'reply-anchor-turn',
    }]));
    useConversationStore.getState().receiveHistory(
      'session-1',
      normalizeHistoryMessages([{
        message_id: 'reply-anchor',
        message_kind: 'assistant_final',
        role: 'assistant',
        kind: 'assistant',
        content: 'Reply anchor',
        timestamp: 1000,
        turn_id: 'reply-anchor-turn',
      }]),
    );

    render(<ChatPage />);
    await waitFor(() => expect(configApi.get).toHaveBeenCalled());
    await user.click(screen.getByRole('button', { name: 'chat.reply.action' }));
    await user.click(screen.getByRole('button', { name: 'chat.attachments.add' }));
    const imageInput = screen.getByTestId('chat-attachments-image-input') as HTMLInputElement;
    await user.upload(imageInput, new File(['image'], 'keep.png', { type: 'image/png' }));
    await user.type(screen.getByPlaceholderText('chat.inputPlaceholder'), 'Keep the whole draft');
    await user.click(screen.getByRole('button', { name: 'chat.send' }));

    await waitFor(() => {
      expect(toastErrorMock).toHaveBeenCalledWith('blocked');
      expect(screen.getByRole('button', { name: 'chat.send' })).toBeInTheDocument();
    });
    expect(screen.getByPlaceholderText('chat.inputPlaceholder')).toHaveValue('Keep the whole draft');
    expect(screen.getByTestId('chat-composer-reply-preview')).toHaveTextContent('Reply anchor');
    expect(screen.getByTestId('chat-composer-attachments')).toHaveTextContent('keep.png');
    expect(URL.revokeObjectURL).not.toHaveBeenCalled();
    expect(messagesApi.sendMessage).toHaveBeenCalledWith(expect.objectContaining({
      reply_to_message_id: 'reply-anchor',
      attachments: [expect.objectContaining({ attachment_id: 'att-rejected' })],
    }));
  });

  it('recovers an unconfirmed attachment send after a page remount', async () => {
    const user = userEvent.setup();
    const config = buildConfigWithVision(true) as any;
    config.data.preferences = {
      ...(config.data.preferences || {}),
      allow_interjection: true,
    };
    vi.mocked(configApi.get).mockResolvedValue(config);
    const uploadedAttachment = {
      attachment_id: 'att-refresh',
      kind: 'text_file',
      original_name: 'refresh.txt',
      mime_type: 'text/plain',
      size_bytes: 15,
      storage_path: '/tmp/refresh.txt',
      sha256: 'refresh-sha',
      parse_status: 'parsed',
      session_id: 'session-1',
      turn_id: 'server-bound-turn',
      character_count: 15,
      truncated: false,
      encoding: 'utf-8',
      page_count: 0,
      extraction_succeeded: true,
      parse_error: null,
    };
    vi.mocked(messagesApi.uploadAttachment).mockResolvedValue(
      uploadedAttachment as any,
    );
    vi.mocked(messagesApi.getHistory).mockResolvedValue({
      user_id: 'local_user',
      session_id: 'session-1',
      messages: [],
      count: 0,
    } as any);
    vi.mocked(messagesApi.sendMessage)
      .mockRejectedValueOnce(new Error('offline'))
      .mockRejectedValueOnce(new Error('offline'));

    const firstPage = render(<ChatPage />);
    await user.click(screen.getByRole('button', { name: 'chat.attachments.add' }));
    await user.upload(
      screen.getByTestId('chat-attachments-file-input'),
      new File(['refresh payload'], 'refresh.txt', { type: 'text/plain' }),
    );
    await user.type(
      screen.getByPlaceholderText('chat.inputPlaceholder'),
      'Before refresh',
    );
    await user.click(screen.getByRole('button', { name: 'chat.send' }));
    await waitFor(() => {
      expect(toastWarningMock).toHaveBeenCalledWith('chat.sendUnconfirmed');
      expect(centerSessionStorage().getItem(
        CHAT_RETRYABLE_SEND_STORAGE_KEY,
      )).not.toBeNull();
    });
    const oldRequest = vi.mocked(messagesApi.sendMessage).mock.calls[0]?.[0];
    expect(oldRequest?.attachments).toEqual([uploadedAttachment]);
    const storedEnvelope = JSON.parse(
      centerSessionStorage().getItem(CHAT_RETRYABLE_SEND_STORAGE_KEY) || '{}',
    );
    expect(storedEnvelope.operations?.[0]?.request?.attachments).toEqual([
      uploadedAttachment,
    ]);
    expect(storedEnvelope.operations?.[0]?.request).not.toHaveProperty('file');

    firstPage.unmount();
    vi.mocked(messagesApi.sendMessage).mockReset().mockResolvedValue({
      success: true,
      message: 'ok',
      data: {
        user_id: 'local_user',
        session_id: 'session-1',
        message_length: 0,
        timestamp: Date.now() / 1000,
      },
    });
    vi.mocked(messagesApi.uploadAttachment).mockClear();
    toastWarningMock.mockClear();

    render(<ChatPage />);
    expect(screen.getByPlaceholderText('chat.inputPlaceholder')).toHaveValue('Before refresh');
    await user.clear(screen.getByPlaceholderText('chat.inputPlaceholder'));
    await user.type(
      screen.getByPlaceholderText('chat.inputPlaceholder'),
      'After refresh',
    );
    await user.click(screen.getByRole('button', { name: 'chat.send' }));

    await waitFor(() => {
      expect(messagesApi.sendMessage).toHaveBeenCalledTimes(1);
      expect(toastWarningMock).toHaveBeenCalledWith(
        'chat.restoredSendResolved',
      );
    });
    const recoveredRequest = vi.mocked(messagesApi.sendMessage).mock.calls[0]?.[0];
    expect(recoveredRequest?.client_turn_id).toBe(oldRequest?.client_turn_id);
    expect(recoveredRequest?.message).toBe('Before refresh');
    expect(recoveredRequest?.attachments).toEqual(oldRequest?.attachments);
    expect(messagesApi.uploadAttachment).not.toHaveBeenCalled();
    expect(screen.getByRole('textbox')).toHaveValue('After refresh');
    expect(centerSessionStorage().getItem(
      CHAT_RETRYABLE_SEND_STORAGE_KEY,
    )).toBeNull();

    await user.click(screen.getByRole('button', { name: 'chat.send' }));
    await waitFor(() => {
      expect(messagesApi.sendMessage).toHaveBeenCalledTimes(2);
      expect(screen.getByRole('textbox')).toHaveValue('');
    });
    const currentRequest = vi.mocked(messagesApi.sendMessage).mock.calls[1]?.[0];
    expect(currentRequest?.message).toBe('After refresh');
    expect(currentRequest?.client_turn_id).not.toBe(oldRequest?.client_turn_id);
    expect(currentRequest?.attachments).toEqual([]);
  });

  it('keeps an async upload bound to its origin session after navigation', async () => {
    const user = userEvent.setup();
    let resolveUpload: ((value: any) => void) | null = null;
    vi.mocked(messagesApi.uploadAttachment).mockReturnValue(new Promise((resolve) => {
      resolveUpload = resolve;
    }) as ReturnType<typeof messagesApi.uploadAttachment>);
    useConversationStore.getState().hydrateSessions([
      {
        session_id: 'session-1',
        title: 'Session 1',
        last_message_preview: '',
        last_user_message_preview: '',
        title_overridden: false,
        last_timestamp: 0,
        message_count: 0,
        workspace_path: null,
      },
      {
        session_id: 'session-2',
        title: 'Session 2',
        last_message_preview: '',
        last_user_message_preview: '',
        title_overridden: false,
        last_timestamp: 0,
        message_count: 0,
        workspace_path: null,
      },
    ], 'session-1');

    render(<ChatPage />);
    await waitFor(() => expect(configApi.get).toHaveBeenCalled());

    await user.click(screen.getByRole('button', { name: 'chat.attachments.add' }));
    const fileInput = screen.getByTestId('chat-attachments-file-input') as HTMLInputElement;
    await user.upload(fileInput, new File(['notes'], 'origin.md', { type: 'text/markdown' }));
    await user.type(screen.getByPlaceholderText('chat.inputPlaceholder'), 'Send from session one');
    await user.click(screen.getByRole('button', { name: 'chat.send' }));
    await waitFor(() => expect(messagesApi.uploadAttachment).toHaveBeenCalledTimes(1));

    act(() => {
      useConversationStore.getState().setCurrentSessionId('session-2');
    });
    const currentComposer = screen.getByPlaceholderText('chat.inputPlaceholder');
    await user.clear(currentComposer);
    await user.type(currentComposer, 'Keep this session two draft');

    await act(async () => {
      resolveUpload?.({
        attachment_id: 'att-origin',
        kind: 'text_file',
        original_name: 'origin.md',
        mime_type: 'text/markdown',
        size_bytes: 5,
        storage_path: '/tmp/origin.md',
        sha256: 'abc',
        parse_status: 'parsed',
      });
    });

    await waitFor(() => {
      expect(messagesApi.sendMessage).toHaveBeenCalledWith(expect.objectContaining({
        session_id: 'session-1',
        message: 'Send from session one',
        attachments: [
          expect.objectContaining({ attachment_id: 'att-origin' }),
        ],
      }));
    });
    expect(useConversationStore.getState().currentSessionId).toBe('session-2');
    expect(screen.getByPlaceholderText('chat.inputPlaceholder')).toHaveValue(
      'Keep this session two draft',
    );
    expect(
      useConversationStore.getState().messagesBySession['session-1']
        ?.some((message) => message.content === 'Send from session one'),
    ).toBe(true);
  });

  it('does not clear a same-text draft recreated after switching sessions', async () => {
    const user = userEvent.setup();
    let resolveSend: ((
      value: Awaited<ReturnType<typeof messagesApi.sendMessage>>,
    ) => void) | null = null;
    const config = buildConfigWithVision(true) as any;
    config.data.preferences = {
      ...(config.data.preferences || {}),
      allow_interjection: true,
    };
    vi.mocked(configApi.get).mockResolvedValue(config);
    vi.mocked(messagesApi.sendMessage).mockReturnValue(new Promise((resolve) => {
      resolveSend = resolve;
    }) as ReturnType<typeof messagesApi.sendMessage>);
    useConversationStore.getState().hydrateSessions([
      {
        session_id: 'session-1',
        title: 'Session 1',
        last_message_preview: '',
        last_user_message_preview: '',
        title_overridden: false,
        last_timestamp: 0,
        message_count: 0,
        workspace_path: null,
      },
      {
        session_id: 'session-2',
        title: 'Session 2',
        last_message_preview: '',
        last_user_message_preview: '',
        title_overridden: false,
        last_timestamp: 0,
        message_count: 0,
        workspace_path: null,
      },
    ], 'session-1');

    render(<ChatPage />);
    await waitFor(() => expect(configApi.get).toHaveBeenCalled());

    const composer = screen.getByPlaceholderText('chat.inputPlaceholder');
    await user.type(composer, 'Same visible text');
    await user.click(screen.getByRole('button', { name: 'chat.send' }));
    await waitFor(() => expect(messagesApi.sendMessage).toHaveBeenCalledTimes(1));

    act(() => {
      useConversationStore.getState().setCurrentSessionId('session-2');
    });
    await user.clear(screen.getByPlaceholderText('chat.inputPlaceholder'));
    await user.type(
      screen.getByPlaceholderText('chat.inputPlaceholder'),
      'Temporary different draft',
    );
    await user.clear(screen.getByPlaceholderText('chat.inputPlaceholder'));
    await user.type(
      screen.getByPlaceholderText('chat.inputPlaceholder'),
      'Same visible text',
    );
    act(() => {
      useConversationStore.getState().setCurrentSessionId('session-1');
    });

    await act(async () => {
      resolveSend?.({
        success: true,
        message: 'ok',
        data: {
          user_id: 'local_user',
          session_id: 'session-1',
          message_length: 17,
          timestamp: Date.now() / 1000,
        },
      });
    });

    expect(screen.getByPlaceholderText('chat.inputPlaceholder')).toHaveValue(
      'Same visible text',
    );
  });

  it('sends the visible draft instead of a hidden retry after navigation', async () => {
    const user = userEvent.setup();
    let rejectFirstSend: ((reason?: unknown) => void) | null = null;
    const config = buildConfigWithVision(true) as any;
    config.data.preferences = {
      ...(config.data.preferences || {}),
      allow_interjection: true,
    };
    vi.mocked(configApi.get).mockResolvedValue(config);
    vi.mocked(messagesApi.uploadAttachment).mockResolvedValue({
      attachment_id: 'att-origin-retry',
      kind: 'text_file',
      original_name: 'origin-retry.md',
      mime_type: 'text/markdown',
      size_bytes: 5,
      storage_path: '/tmp/origin-retry.md',
      sha256: 'abc',
      parse_status: 'parsed',
    } as any);
    vi.mocked(messagesApi.sendMessage)
      .mockReturnValueOnce(new Promise((_resolve, reject) => {
        rejectFirstSend = reject;
      }))
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce({
        success: true,
        message: 'ok',
        data: {
          user_id: 'local_user',
          session_id: 'session-1',
          message_length: 0,
          timestamp: Date.now() / 1000,
        },
      });
    vi.mocked(messagesApi.getHistory).mockResolvedValue({
      user_id: 'local_user',
      session_id: 'session-1',
      messages: [],
      count: 0,
    } as any);
    useConversationStore.getState().hydrateSessions([
      {
        session_id: 'session-1',
        title: 'Session 1',
        last_message_preview: '',
        last_user_message_preview: '',
        title_overridden: false,
        last_timestamp: 0,
        message_count: 0,
        workspace_path: null,
      },
      {
        session_id: 'session-2',
        title: 'Session 2',
        last_message_preview: '',
        last_user_message_preview: '',
        title_overridden: false,
        last_timestamp: 0,
        message_count: 0,
        workspace_path: null,
      },
    ], 'session-1');

    render(<ChatPage />);
    await waitFor(() => expect(configApi.get).toHaveBeenCalled());
    await user.click(screen.getByRole('button', { name: 'chat.attachments.add' }));
    const fileInput = screen.getByTestId('chat-attachments-file-input') as HTMLInputElement;
    await user.upload(fileInput, new File(['notes'], 'origin-retry.md', { type: 'text/markdown' }));
    await user.type(screen.getByPlaceholderText('chat.inputPlaceholder'), 'Retry session one');
    await user.click(screen.getByRole('button', { name: 'chat.send' }));
    await waitFor(() => expect(messagesApi.sendMessage).toHaveBeenCalledTimes(1));

    act(() => {
      useConversationStore.getState().setCurrentSessionId('session-2');
    });
    await user.clear(screen.getByPlaceholderText('chat.inputPlaceholder'));
    await user.type(screen.getByPlaceholderText('chat.inputPlaceholder'), 'Keep session two draft');
    await act(async () => {
      rejectFirstSend?.(new Error('response lost'));
    });

    await waitFor(() => {
      expect(messagesApi.sendMessage).toHaveBeenCalledTimes(2);
      expect(toastWarningMock).toHaveBeenCalledWith('chat.sendUnconfirmed');
    });

    act(() => {
      useConversationStore.getState().setCurrentSessionId('session-1');
    });
    expect(screen.getByPlaceholderText('chat.inputPlaceholder')).toHaveValue('Retry session one');
    await user.clear(screen.getByPlaceholderText('chat.inputPlaceholder'));
    await user.type(screen.getByPlaceholderText('chat.inputPlaceholder'), 'New visible session one draft');
    await user.click(screen.getByRole('button', { name: 'chat.send' }));

    await waitFor(() => {
      expect(messagesApi.sendMessage).toHaveBeenCalledTimes(4);
      expect(screen.getByRole('textbox')).toHaveValue('');
    });
    const requests = vi.mocked(messagesApi.sendMessage).mock.calls.map(([request]) => request);
    expect(requests[1]?.client_turn_id).toBe(requests[0]?.client_turn_id);
    expect(requests[2]?.client_turn_id).toBe(requests[0]?.client_turn_id);
    expect(requests[2]?.message).toBe('Retry session one');
    expect(requests[3]?.client_turn_id).not.toBe(requests[0]?.client_turn_id);
    expect(requests[3]).toEqual(expect.objectContaining({
      session_id: 'session-1',
      message: 'New visible session one draft',
      attachments: [],
    }));
    act(() => {
      useConversationStore.getState().setCurrentSessionId('session-2');
    });
    expect(screen.getByPlaceholderText('chat.inputPlaceholder')).toHaveValue('Keep session two draft');
  });

  it('renders image thumbnails for persisted history attachments', async () => {
    useConversationStore.getState().receiveHistory(
      'session-1',
      normalizeHistoryMessages([
        {
          role: 'user',
          content: '看下这张图',
          timestamp: 1000,
          turn_id: 'turn-image-history',
          kind: 'user',
          attachments: [
            {
              attachment_id: 'att-image-history',
              kind: 'image',
              original_name: 'diagram.png',
              storage_path: '/tmp/history-diagram.png',
              size_bytes: 2048,
            },
          ],
        },
      ])
    );

    render(<ChatPage />);

    const preview = await screen.findByRole('img', { name: 'diagram.png' });
    expect(preview).toHaveAttribute(
      'src',
      'http://127.0.0.1:8000/api/messages/session/session-1/attachments/att-image-history/content?user_id=local_user',
    );
    expect(screen.queryByText('diagram.png')).not.toBeInTheDocument();
    expect(screen.queryByText('chat.attachments.addImage')).not.toBeInTheDocument();
    expect(screen.queryByText('2.0 KB')).not.toBeInTheDocument();
    expect(convertFileSrcMock).not.toHaveBeenCalled();
  });

  it('opens a larger preview dialog when a persisted history image thumbnail is clicked', async () => {
    const user = userEvent.setup();

    useConversationStore.getState().receiveHistory(
      'session-1',
      normalizeHistoryMessages([
        {
          role: 'user',
          content: '看下这张图',
          timestamp: 1000,
          turn_id: 'turn-image-preview',
          kind: 'user',
          attachments: [
            {
              attachment_id: 'att-image-preview',
              kind: 'image',
              original_name: 'diagram.png',
              storage_path: '/tmp/history-diagram.png',
              size_bytes: 2048,
            },
          ],
        },
      ])
    );

    render(<ChatPage />);

    const previewButtons = await screen.findAllByRole('button', { name: 'chat.attachments.openPreview' });
    await user.click(previewButtons[0]);

    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByRole('img', { name: 'diagram.png' })).toHaveAttribute(
      'src',
      'http://127.0.0.1:8000/api/messages/session/session-1/attachments/att-image-preview/content?user_id=local_user',
    );
    expect(within(dialog).getByText('diagram.png')).toHaveClass('sr-only');
    expect(within(dialog).queryByRole('button', { name: 'Close' })).not.toBeInTheDocument();
  });

  it('enters reply mode, shows quote strips, and sends reply target metadata', async () => {
    const user = userEvent.setup();

    useConversationStore.getState().receiveHistory(
      'session-1',
      normalizeHistoryMessages([
        {
          message_id: 'msg-assistant-root',
          message_kind: 'assistant_final',
          role: 'assistant',
          content: 'Root assistant answer',
          timestamp: 1000,
          turn_id: 'turn-root',
          kind: 'assistant',
        },
        {
          message_id: 'msg-user-reply',
          message_kind: 'user_text',
          role: 'user',
          content: 'Follow-up question',
          timestamp: 1100,
          turn_id: 'turn-reply',
          kind: 'user',
          reply_to: {
            message_id: 'msg-assistant-root',
            role: 'assistant',
            message_kind: 'assistant_final',
            content_excerpt: 'reply-source-excerpt',
          },
        },
      ])
    );

    render(<ChatPage />);

    expect(screen.getByText('reply-source-excerpt')).toBeInTheDocument();

    const assistantBubble = screen.getByText('Root assistant answer').closest('div');
    expect(assistantBubble).not.toBeNull();
    const replyButtons = screen.getAllByRole('button', { name: 'chat.reply.action' });
    await user.click(replyButtons[0]);

    expect(screen.getByTestId('chat-composer-reply-preview')).toHaveTextContent('Root assistant answer');
    expect(screen.getByPlaceholderText('chat.inputPlaceholder')).toHaveFocus();

    await user.type(screen.getByPlaceholderText('chat.inputPlaceholder'), 'Reply from composer');
    await user.click(screen.getByRole('button', { name: 'chat.send' }));

    await waitFor(() => {
      expect(messagesApi.sendMessage).toHaveBeenCalledWith(expect.objectContaining({
        message: 'Reply from composer',
        reply_to_message_id: 'msg-assistant-root',
      }));
    });

    const pendingReply = useConversationStore.getState().messagesBySession['session-1']
      ?.find((message) => message.turnId && message.content === 'Reply from composer');

    expect(pendingReply?.replyTo).toEqual({
      messageId: 'msg-assistant-root',
      role: 'assistant',
      messageKind: 'assistant_final',
      contentExcerpt: 'Root assistant answer',
    });
    expect(screen.queryByTestId('chat-composer-reply-preview')).not.toBeInTheDocument();
  });

  it('renders a neutral user bubble surface and keeps the layered reply card', async () => {
    useConversationStore.getState().receiveHistory(
      'session-1',
      normalizeHistoryMessages([
        {
          message_id: 'msg-user-reply-styled',
          message_kind: 'user_text',
          role: 'user',
          content: '你觉得喜欢什么天气',
          timestamp: 1100,
          turn_id: 'turn-user-reply-styled',
          kind: 'user',
          reply_to: {
            message_id: 'msg-assistant-root-style',
            role: 'assistant',
            message_kind: 'assistant_final',
            content_excerpt: '引用条预览',
          },
        },
      ])
    );

    render(<ChatPage />);

    const userBubble = screen.getByText('你觉得喜欢什么天气').parentElement;
    const replyStrip = screen.getByText('引用条预览').parentElement;

    expect(userBubble).toHaveClass(
      'bg-[hsl(var(--chat-user-background)/0.82)]',
      'text-[hsl(var(--chat-user-foreground))]',
      'rounded-2xl',
      'rounded-tr-md',
    );
    expect(userBubble?.className).toContain('inset_0_0_0_1px_hsl(var(--chat-user-border)/0.36)');
    expect(userBubble?.className).not.toContain('bg-[#f6e7de]');
    expect(replyStrip).toHaveClass('bg-background/80', 'border-border/45', 'text-foreground');
  });

  it('merges a durable user reply event and does not request history again on terminal trace updates', async () => {
    const user = userEvent.setup();

    useConversationStore.getState().receiveHistory(
      'session-1',
      normalizeHistoryMessages([
        {
          message_id: 'msg-assistant-root',
          message_kind: 'assistant_final',
          role: 'assistant',
          content: 'Root assistant answer',
          timestamp: 1000,
          turn_id: 'turn-root',
          kind: 'assistant',
        },
      ])
    );

    render(<ChatPage />);
    await waitFor(() => expect(messagesApi.getHistory).toHaveBeenCalled());
    vi.mocked(messagesApi.getHistory).mockClear();

    await user.click(screen.getByRole('button', { name: 'chat.reply.action' }));
    await user.type(screen.getByPlaceholderText('chat.inputPlaceholder'), 'Reply from composer');
    await user.click(screen.getByRole('button', { name: 'chat.send' }));

    const sendMessageCall = vi.mocked(messagesApi.sendMessage).mock.calls.find(
      ([payload]) => payload?.message === 'Reply from composer'
    );
    const replyTurnId = String(sendMessageCall?.[0]?.client_turn_id || '');
    expect(replyTurnId).not.toBe('');

    vi.mocked(messagesApi.sendMessage).mockClear();
    vi.mocked(messagesApi.getHistory).mockClear();

    act(() => {
      realtimeListener?.({
        event: 'chat_message_upserted',
        data: {
          user_id: 'local_user', message_id: 'msg-user-reply',
          session_id: 'session-1',
          message: {
            ...eventExamples.message,
            message_id: 'msg-user-reply',
            message_kind: 'user_text',
            role: 'user',
            kind: 'user',
            content: 'Reply from composer',
            timestamp: 1500,
            turn_id: replyTurnId,
            reply_to: {
              message_id: 'msg-assistant-root',
              role: 'assistant',
              message_kind: 'assistant_final',
              content_excerpt: 'Root assistant answer',
            },
          },
        },
      });
    });

    await waitFor(() => {
      const mergedReply = useConversationStore.getState().messagesBySession['session-1']
        ?.find((message) => message.turnId === replyTurnId && message.role === 'user');
      expect(mergedReply?.messageId).toBe('msg-user-reply');
      expect(mergedReply?.replyTo?.messageId).toBe('msg-assistant-root');
    });

    act(() => {
      realtimeListener?.({
        event: 'execution_trace_update',
        data: {
          session_id: 'session-1',
          turn_id: replyTurnId,
          trace_summary: {
            turn_id: replyTurnId,
            mode: 'agent_run',
            status: 'completed',
            headline: 'Completed',
            active_steps: 0,
            completed_steps: 1,
            failed_steps: 0,
            duration_seconds: 1,
            trace_available: false,
          },
        },
      });
    });

    expect(messagesApi.getHistory).not.toHaveBeenCalledWith('local_user', 'session-1', expect.any(Object));
    expect(useConversationStore.getState().messagesBySession['session-1']
      ?.find((message) => message.messageId === 'msg-user-reply')?.replyTo?.contentExcerpt).toBe('Root assistant answer');
  });

  it('wraps uninterrupted chat text without modifying copied messages or fenced code', async () => {
    const user = userEvent.setup();
    const prompt = 'longUnbrokenMessage'.repeat(50);
    const answer = 'longUnbrokenReply'.repeat(45);
    const code = 'identifier'.repeat(100);
    const markdown = [answer, '', '```js', code, '```'].join('\n');
    useConversationStore.getState().receiveHistory('session-1', normalizeHistoryMessages([
      {
        message_id: 'long-user', message_kind: 'user_text', role: 'user', kind: 'user',
        content: prompt, timestamp: 1000, turn_id: 'turn-long',
      },
      {
        message_id: 'long-assistant', message_kind: 'assistant_final', role: 'assistant', kind: 'assistant',
        content: markdown, timestamp: 1100, turn_id: 'turn-long',
      },
    ]));
    render(<ChatPage />);

    const [question, reply] = screen.getAllByTestId('transcript-message-body');
    expect(question.parentElement).toHaveClass('min-w-0');
    expect(within(question).getByText(prompt)).toHaveClass('wrap-anywhere');
    expect(within(reply).getByText(answer).closest('.wrap-anywhere')).toBeInTheDocument();
    expect(within(reply).getByText(code).closest('pre')).toHaveClass('overflow-x-auto');
    fireEvent.contextMenu(reply);
    await user.click(screen.getByRole('menuitem', { name: 'chat.context.copyMarkdown' }));
    expect(await navigator.clipboard.readText()).toBe(markdown);
  });

  it('keeps labels independent of message hover and restores focus only on ordinary dismissal', async () => {
    const user = userEvent.setup();
    useConversationStore.getState().receiveHistory('session-1', normalizeHistoryMessages([{
      message_id: 'label-portal', message_kind: 'assistant_final', role: 'assistant', kind: 'assistant',
      content: 'A message to label', timestamp: 1000, turn_id: 'label-portal',
    }]));
    render(<ChatPage />);
    const trigger = screen.getByRole('button', { name: 'chat.label.action' });
    const composer = screen.getByPlaceholderText('chat.inputPlaceholder');
    trigger.focus();
    await user.keyboard('{Enter}');
    const panel = screen.getByRole('dialog', { name: 'chat.label.action' });
    const input = within(panel).getByRole('textbox');
    expect(input).toHaveFocus();
    expect(input).toHaveClass('border-input', 'focus-visible:ring-ring');
    expect(panel.closest('[data-chat-history-row]')).toBeNull();
    await user.hover(composer);
    await user.type(input, '标记');
    await user.tab();
    expect(within(panel).getByRole('button', { name: 'chat.label.send' })).toHaveFocus();
    await user.keyboard('{Escape}');
    await waitFor(() => expect(trigger).toHaveFocus());
    expect(panel).not.toBeInTheDocument();

    await user.click(trigger);
    expect(screen.getByPlaceholderText('chat.label.customPlaceholder')).toHaveValue('');
    await user.click(composer);
    await waitFor(() => expect(screen.queryByTestId('chat-label-popover')).not.toBeInTheDocument());
    expect(composer).toHaveFocus();

    await user.click(trigger);
    fireEvent.scroll(screen.getByTestId('chat-label-popover'));
    expect(screen.getByTestId('chat-label-popover')).toBeInTheDocument();
    fireEvent.scroll(window);
    expect(screen.queryByTestId('chat-label-popover')).not.toBeInTheDocument();
  });

  it('keeps a keyboard label editable after a failed submit and respects dismissal during retry', async () => {
    const user = userEvent.setup();
    useConversationStore.getState().receiveHistory('session-1', normalizeHistoryMessages([{
      message_id: 'label-retry', message_kind: 'assistant_final', role: 'assistant', kind: 'assistant',
      content: 'Keyboard retry', timestamp: 1000, turn_id: 'label-retry',
    }]));
    let fail!: (reason: Error) => void;
    vi.mocked(messagesApi.labelMessage).mockImplementation(() => new Promise((_, reject) => { fail = reject; }));
    render(<ChatPage />);
    screen.getByRole('button', { name: 'chat.label.action' }).focus();
    await user.keyboard('{Enter}');
    const panel = screen.getByRole('dialog', { name: 'chat.label.action' });
    const input = within(panel).getByRole('textbox');
    const send = within(panel).getByRole('button', { name: 'chat.label.send' });
    await user.keyboard('重试{Tab}');
    expect(send).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(send).toBeDisabled();
    expect(input).toHaveFocus();
    expect(input).toHaveAttribute('readonly');
    await user.keyboard('{Enter}');
    expect(messagesApi.labelMessage).toHaveBeenCalledTimes(1);
    await act(async () => fail(new Error('offline')));
    expect(input).toHaveFocus();
    expect(input).toHaveValue('重试');
    expect(input).not.toHaveAttribute('readonly');
    await user.tab();
    expect(send).toHaveFocus();
    await user.keyboard('{Enter}');
    expect(messagesApi.labelMessage).toHaveBeenCalledTimes(2);
    const composer = screen.getByPlaceholderText('chat.inputPlaceholder');
    await user.click(composer);
    await act(async () => fail(new Error('offline')));
    expect(panel).not.toBeInTheDocument();
    expect(composer).toHaveFocus();
  });

  it('opens the label popover and applies an emoji label without adding a new bubble', async () => {
    const user = userEvent.setup();
    vi.mocked(messagesApi.labelMessage).mockResolvedValue({
      success: true,
      data: {
        message_id: 'msg-assistant-plain',
        label: {
          kind: 'emoji',
          text: '👍',
          applied_by: 'user',
          source: 'manual',
          created_at_ms: 1200,
        },
      },
    } as any);

    useConversationStore.getState().receiveHistory(
      'session-1',
      normalizeHistoryMessages([
        {
          message_id: 'msg-assistant-labeled',
          message_kind: 'assistant_final',
          role: 'assistant',
          content: 'Already labeled',
          timestamp: 1000,
          turn_id: 'turn-labeled',
          kind: 'assistant',
          label: {
            kind: 'emoji',
            text: '👌',
            applied_by: 'assistant',
            source: 'manual',
            created_at_ms: 1001,
          },
        } as any,
        {
          message_id: 'msg-assistant-plain',
          message_kind: 'assistant_final',
          role: 'assistant',
          content: 'Needs a label',
          timestamp: 1100,
          turn_id: 'turn-plain',
          kind: 'assistant',
        },
      ])
    );

    render(<ChatPage />);

    expect(screen.getByText('👌')).toBeInTheDocument();

    const beforeCount = useConversationStore.getState().messagesBySession['session-1']?.length;
    const labelButtons = screen.getAllByRole('button', { name: 'chat.label.action' });
    expect(labelButtons[1]).toHaveClass('text-muted-foreground', 'hover:text-foreground');
    await user.click(labelButtons[1]);
    expect(labelButtons[1]).toHaveAttribute('aria-expanded', 'true');
    expect(labelButtons[0]).toHaveAttribute('aria-expanded', 'false');

    await user.click(screen.getByRole('button', { name: '👍' }));

    await waitFor(() => {
      expect(messagesApi.labelMessage).toHaveBeenCalledWith('local_user', 'session-1', 'msg-assistant-plain', {
        kind: 'emoji',
        text: '👍',
        applied_by: 'user',
        source: 'manual',
      });
    });

    await waitFor(() => {
      expect(screen.getAllByText('👍').length).toBeGreaterThan(0);
    });

    const afterMessages = useConversationStore.getState().messagesBySession['session-1'] || [];
    const labeledMessage = afterMessages.find((message) => message.messageId === 'msg-assistant-plain');

    expect(afterMessages).toHaveLength(beforeCount || 0);
    expect(labeledMessage?.label).toEqual({
      kind: 'emoji',
      text: '👍',
      appliedBy: 'user',
      source: 'manual',
      createdAtMs: 1200,
    });
  });

  it('applies a custom text label from the popover and closes it afterwards', async () => {
    const user = userEvent.setup();
    vi.mocked(messagesApi.labelMessage).mockRejectedValueOnce(new Error('offline')).mockResolvedValue({
      success: true,
      data: {
        message_id: 'msg-assistant-custom-label',
        label: {
          kind: 'text',
          text: '记一下',
          applied_by: 'user',
          source: 'manual',
          created_at_ms: 2200,
        },
      },
    } as any);

    useConversationStore.getState().receiveHistory(
      'session-1',
      normalizeHistoryMessages([
        {
          message_id: 'msg-assistant-custom-label',
          message_kind: 'assistant_final',
          role: 'assistant',
          content: 'Custom label target',
          timestamp: 2100,
          turn_id: 'turn-custom',
          kind: 'assistant',
        } as any,
      ])
    );

    render(<ChatPage />);

    await user.click(screen.getByRole('button', { name: 'chat.label.action' }));
    await user.type(screen.getByPlaceholderText('chat.label.customPlaceholder'), '记一下');
    await user.keyboard('{Enter}');
    await waitFor(() => expect(toastErrorMock).toHaveBeenCalledWith('chat.label.applyFailed'));
    expect(screen.getByPlaceholderText('chat.label.customPlaceholder')).toHaveValue('记一下');
    await user.click(screen.getByRole('button', { name: 'chat.label.send' }));

    await waitFor(() => {
      expect(messagesApi.labelMessage).toHaveBeenCalledWith('local_user', 'session-1', 'msg-assistant-custom-label', {
        kind: 'text',
        text: '记一下',
        applied_by: 'user',
        source: 'manual',
      });
    });

    expect(screen.queryByTestId('chat-label-popover')).not.toBeInTheDocument();
    expect(screen.getByText('记一下')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('button', { name: 'chat.label.action' })).toHaveFocus());
  });

  it('does not truncate the custom label while IME composition is still active', async () => {
    const user = userEvent.setup();

    useConversationStore.getState().receiveHistory(
      'session-1',
      normalizeHistoryMessages([
        {
          message_id: 'msg-assistant-ime-label',
          message_kind: 'assistant_final',
          role: 'assistant',
          content: 'IME label target',
          timestamp: 2200,
          turn_id: 'turn-ime',
          kind: 'assistant',
        } as any,
      ])
    );

    render(<ChatPage />);

    await user.click(screen.getByRole('button', { name: 'chat.label.action' }));
    const input = screen.getByPlaceholderText('chat.label.customPlaceholder') as HTMLInputElement;

    fireEvent.compositionStart(input);
    fireEvent.change(input, { target: { value: 'nishabi' } });
    fireEvent.keyDown(input, { key: 'Enter', isComposing: true });
    expect(messagesApi.labelMessage).not.toHaveBeenCalled();
    expect(input.value).toBe('nishabi');

    fireEvent.compositionEnd(input, { data: '你好吗朋友' });
    fireEvent.change(input, { target: { value: '你好吗朋友' } });
    fireEvent.keyDown(input, { key: 'Enter', keyCode: 229, isComposing: false });
    expect(messagesApi.labelMessage).not.toHaveBeenCalled();
    expect(input.value).toBe('你好吗朋');
  });

  it('opens a message context menu with reply, copy, and delete actions', async () => {
    const user = userEvent.setup();
    const clipboardWriteText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(window.navigator, 'clipboard', {
      configurable: true,
      value: {
        writeText: clipboardWriteText,
      },
    });
    vi.mocked(messagesApi.deleteMessage).mockResolvedValue({
      success: true,
      user_id: 'local_user',
      session_id: 'session-1',
      deleted_message_id: 'msg-assistant-context',
      cleanup_pending: false,
    } as any);

    useConversationStore.getState().receiveHistory(
      'session-1',
      normalizeHistoryMessages([
        {
          message_id: 'msg-user-context',
          message_kind: 'user_text',
          role: 'user',
          content: 'User asks here',
          timestamp: 1000,
          turn_id: 'turn-user-context',
          kind: 'user',
        } as any,
        {
          message_id: 'msg-assistant-context',
          message_kind: 'assistant_final',
          role: 'assistant',
          content: '**Answer** from AI',
          timestamp: 1100,
          turn_id: 'turn-assistant-context',
          kind: 'assistant',
        } as any,
      ])
    );

    render(<ChatPage />);

    const body = screen.getAllByTestId('transcript-message-body')[1];
    expect(body).toHaveAttribute('aria-haspopup', 'menu');
    body.focus();
    await user.keyboard('{Shift>}{F10}{/Shift}');
    expect(screen.getByRole('menuitem', { name: 'chat.context.reply' })).toHaveFocus();
    await user.keyboard('{ArrowDown}');
    await waitFor(() => expect(screen.getByRole('menuitem', { name: 'chat.context.copyMarkdown' })).toHaveFocus());
    await user.keyboard('{Escape}');
    await waitFor(() => expect(body).toHaveFocus());
    expect(screen.queryByRole('menu', { name: 'chat.context.menu' })).not.toBeInTheDocument();

    await user.keyboard('{ContextMenu}');
    const composer = screen.getByPlaceholderText('chat.inputPlaceholder');
    await user.click(composer);
    expect(composer).toHaveFocus();
    expect(screen.queryByRole('menu', { name: 'chat.context.menu' })).not.toBeInTheDocument();

    fireEvent.contextMenu(screen.getByText('Answer'));
    fireEvent.scroll(window);
    expect(screen.queryByRole('menu', { name: 'chat.context.menu' })).not.toBeInTheDocument();

    fireEvent.contextMenu(screen.getByText('Answer'), { clientX: window.innerWidth, clientY: window.innerHeight });
    const menu = screen.getByRole('menu', { name: 'chat.context.menu' });
    fireEvent.scroll(menu);
    expect(within(menu).getByRole('menuitem', { name: 'chat.context.reply' })).toBeInTheDocument();
    expect(within(menu).getByRole('menuitem', { name: 'chat.context.copyMarkdown' })).toBeInTheDocument();
    expect(within(menu).getByRole('menuitem', { name: 'chat.context.copyPlain' })).toBeInTheDocument();
    expect(within(menu).getByRole('menuitem', { name: 'chat.context.delete' })).toBeInTheDocument();

    let resolveCopy!: () => void;
    const pendingCopy = new Promise<void>((resolve) => { resolveCopy = resolve; });
    clipboardWriteText.mockReturnValueOnce(pendingCopy);
    await user.click(within(menu).getByRole('menuitem', { name: 'chat.context.copyPlain' }));
    expect(menu).not.toBeInTheDocument();
    expect(clipboardWriteText).toHaveBeenCalledWith('Answer from AI');

    fireEvent.contextMenu(screen.getByText('Answer'));
    await act(async () => {
      resolveCopy();
      await pendingCopy;
    });
    await user.click(screen.getByRole('menuitem', { name: 'chat.context.reply' }));
    expect(screen.getByTestId('chat-composer-reply-preview')).toHaveTextContent('**Answer** from AI');
    await waitFor(() => expect(composer).toHaveFocus());

    body.focus();
    await user.keyboard('{Shift>}{F10}{/Shift}{Enter}');
    expect(screen.queryByRole('menu', { name: 'chat.context.menu' })).not.toBeInTheDocument();
    await user.keyboard('Ready');
    expect(composer).toHaveValue('Ready');

    fireEvent.contextMenu(screen.getByText('Answer'));
    await user.click(screen.getByRole('menuitem', { name: 'chat.context.delete' }));

    await waitFor(() => {
      expect(messagesApi.deleteMessage).toHaveBeenCalledWith('local_user', 'session-1', 'msg-assistant-context');
    });
    expect(screen.queryByText('Answer')).not.toBeInTheDocument();
  });

  it('unlocks the composer when the pending user message is deleted', async () => {
    const user = userEvent.setup();
    seedRetryableOperations({
      composerTurnId: 'turn-pending-delete',
      inlineTurnId: 'turn-pending-delete',
    });
    const config = buildConfigWithVision(true) as any;
    config.data.preferences = {
      ...(config.data.preferences || {}),
      allow_interjection: false,
    };
    vi.mocked(configApi.get).mockResolvedValue(config);
    vi.mocked(messagesApi.getHistory).mockResolvedValue({
      user_id: 'local_user',
      session_id: 'session-1',
      history_version: 8,
      messages: [{
        message_id: 'msg-pending-delete',
        message_kind: 'user_text',
        role: 'user',
        kind: 'user',
        content: 'Delete this pending turn',
        timestamp: Date.now() / 1000,
        turn_id: 'turn-pending-delete',
        run_state: { state: 'running' },
      }],
    } as any);
    vi.mocked(messagesApi.deleteMessage).mockResolvedValue({
      success: true,
      user_id: 'local_user',
      session_id: 'session-1',
      deleted_message_id: 'msg-pending-delete',
      cleanup_pending: false,
    } as any);

    render(<ChatPage />);

    const pendingMessage = await screen.findByText('Delete this pending turn');
    expect(await screen.findByRole('button', { name: 'chat.stop' })).toBeInTheDocument();

    fireEvent.contextMenu(pendingMessage);
    await user.click(screen.getByRole('menuitem', { name: 'chat.context.delete' }));

    await waitFor(() => {
      expect(messagesApi.deleteMessage).toHaveBeenCalledWith(
        'local_user',
        'session-1',
        'msg-pending-delete',
      );
      expect(screen.getByRole('button', { name: 'chat.send' })).toBeInTheDocument();
    });
    expect(centerSessionStorage().getItem(
      CHAT_RETRYABLE_SEND_STORAGE_KEY,
    )).toBeNull();
    expect(centerSessionStorage().getItem(
      INLINE_SKILL_RETRY_STORAGE_KEY,
    )).toBeNull();

    vi.mocked(messagesApi.getHistory).mockResolvedValue({ ...emptyHistory(), history_version: 9 });
    await user.type(
      screen.getByPlaceholderText('chat.inputPlaceholder'),
      'Message after exact delete',
    );
    await user.click(screen.getByRole('button', { name: 'chat.send' }));
    await waitFor(() => {
      expect(messagesApi.sendMessage).toHaveBeenCalledWith(
        expect.objectContaining({ message: 'Message after exact delete' }),
      );
    });
  });

  it('unlocks the exact pending turn when its assistant message is deleted', async () => {
    const user = userEvent.setup();
    seedRetryableOperations({
      composerTurnId: 'turn-other-retry',
      inlineTurnId: 'turn-other-retry',
    });
    const config = buildConfigWithVision(true) as any;
    config.data.preferences = {
      ...(config.data.preferences || {}),
      allow_interjection: false,
    };
    vi.mocked(configApi.get).mockResolvedValue(config);
    vi.mocked(messagesApi.getHistory).mockResolvedValue({
      user_id: 'local_user',
      session_id: 'session-1',
      history_version: 9,
      messages: [
        {
          message_id: 'msg-user-assistant-delete',
          message_kind: 'user_text',
          role: 'user',
          kind: 'user',
          content: 'Keep the user row',
          timestamp: Date.now() / 1000 - 1,
          turn_id: 'turn-assistant-delete',
        },
        {
          message_id: 'msg-assistant-pending-delete',
          message_kind: 'assistant_interim',
          role: 'assistant',
          kind: 'assistant',
          content: 'Delete this pending assistant row',
          timestamp: Date.now() / 1000,
          turn_id: 'turn-assistant-delete',
          run_state: { state: 'running' },
        },
      ],
    } as any);
    vi.mocked(messagesApi.deleteMessage).mockResolvedValue({
      success: true,
      user_id: 'local_user',
      session_id: 'session-1',
      deleted_message_id: 'msg-assistant-pending-delete',
      cleanup_pending: false,
    } as any);

    render(<ChatPage />);

    const pendingMessage = await screen.findByText(
      'Delete this pending assistant row',
    );
    expect(await screen.findByRole('button', { name: 'chat.stop' })).toBeInTheDocument();

    fireEvent.contextMenu(pendingMessage);
    await user.click(screen.getByRole('menuitem', { name: 'chat.context.delete' }));

    await waitFor(() => {
      expect(messagesApi.deleteMessage).toHaveBeenCalledWith(
        'local_user',
        'session-1',
        'msg-assistant-pending-delete',
      );
      expect(screen.getByRole('button', { name: 'chat.send' })).toBeInTheDocument();
    });
    expect(screen.getByText('Keep the user row')).toBeInTheDocument();
    expect(centerSessionStorage().getItem(
      CHAT_RETRYABLE_SEND_STORAGE_KEY,
    )).not.toBeNull();
    expect(centerSessionStorage().getItem(
      INLINE_SKILL_RETRY_STORAGE_KEY,
    )).not.toBeNull();
  });

  it('opens assistant markdown links through the desktop external link handler', async () => {
    const user = userEvent.setup();

    useConversationStore.getState().receiveHistory(
      'session-1',
      normalizeHistoryMessages([
        {
          message_id: 'msg-assistant-link',
          message_kind: 'assistant_final',
          role: 'assistant',
          content: '[点击查看实时K线图](https://example.com/aapl)',
          timestamp: 1200,
          turn_id: 'turn-link',
          kind: 'assistant',
        } as any,
      ])
    );

    render(<ChatPage />);

    await user.click(screen.getByRole('link', { name: '点击查看实时K线图' }));

    expect(openExternalUrlMock).toHaveBeenCalledWith('https://example.com/aapl');
  });

  it('opens reference scope from the plus menu, shows an active removable chip, and hides delivery when no endpoints exist', async () => {
    const user = userEvent.setup();
    render(<ChatPage />);

    await waitFor(() => expect(configApi.get).toHaveBeenCalled());
    expect(screen.queryByTestId('composer-record-chip')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'chat.delivery.controlLabel' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'chat.attachments.add' }));
    await user.click(screen.getByRole('menuitem', { name: 'chat.records.title' }));

    expect(await screen.findByRole('button', { name: 'chat.records.apply' })).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'chat.records.apply' }));

    expect(screen.getByTestId('composer-record-chip')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'chat.records.clear' }));
    expect(screen.queryByTestId('composer-record-chip')).not.toBeInTheDocument();
  });
});
