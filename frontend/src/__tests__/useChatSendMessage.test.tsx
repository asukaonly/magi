import { centerSessionStorage } from '@/runtime/center-storage';
import { reasoningDraftSignature } from '@/domain/chat/reasoning';
import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import {
  CHAT_RETRYABLE_SEND_STORAGE_KEY,
  loadRetryableChatSends,
  saveRetryableChatSends,
  type RetryableChatSendOperation,
} from '@/hooks/chatRetryableSendStorage';
import { useChatSendMessage, type UseChatSendMessageOptions } from '@/hooks/useChatSendMessage';
import { replyFeedbackSignature, type ReplyFeedbackDraft } from '@/domain/chat/reply-feedback';
import type { EndpointRef } from '@/api/modules/channelEndpoints';
import { useConversationStore } from '@/stores/conversation-store';

const {
  confirmSendMock,
  getAskStateMock,
  getHistoryMock,
  sendMessageMock,
  toastWarningMock,
} = vi.hoisted(() => ({
  confirmSendMock: vi.fn(),
  getAskStateMock: vi.fn(),
  getHistoryMock: vi.fn(),
  sendMessageMock: vi.fn(),
  toastWarningMock: vi.fn(),
}));

vi.mock('@/api', () => ({
  messagesApi: {
    confirmSend: confirmSendMock,
    getTurnSnapshot: vi.fn().mockResolvedValue({ terminal: false }),
    getHistory: getHistoryMock,
    sendMessage: sendMessageMock,
    uploadAttachment: vi.fn(),
  },
}));

vi.mock('@/api/modules/control', () => ({
  getAskState: getAskStateMock,
}));

vi.mock('sonner', () => ({
  toast: {
    error: vi.fn(),
    warning: toastWarningMock,
  },
}));

const SESSION_ID = 'session-1';
const OLD_REQUEST_ID = 'ask-old';
const OLD_TURN_ID = 'turn-old';

const oldAskOperation = (): RetryableChatSendOperation => ({
  sessionId: SESSION_ID,
  turnId: OLD_TURN_ID,
  createdAtMs: Date.now(),
  draftIdentity: 'old-identity',
  draftSignature: 'old-signature',
  draftKind: 'pending_ask',
  request: {
    user_id: 'local_user',
    session_id: SESSION_ID,
    message: 'Old answer',
    workspace_path: null,
    client_turn_id: OLD_TURN_ID,
    metadata: {
      ask_request_id: OLD_REQUEST_ID,
    },
  },
  confirmation: {
    kind: 'ask_response',
    sessionId: SESSION_ID,
    requestId: OLD_REQUEST_ID,
    answer: 'Old answer',
  },
  askAnswer: {
    requestId: OLD_REQUEST_ID,
    sessionId: SESSION_ID,
    messageId: 'ask-message-old',
    question: 'Old question',
    options: [],
    allowFreeText: true,
    expiresAtMs: Date.now() + 60_000,
    answer: 'Old answer',
    timestamp: Date.now(),
  },
});

const oldNormalOperation = (): RetryableChatSendOperation => ({
  sessionId: SESSION_ID,
  turnId: OLD_TURN_ID,
  createdAtMs: Date.now(),
  draftIdentity: 'old-normal-identity',
  draftSignature: 'old-normal-signature',
  draftKind: 'normal',
  request: {
    user_id: 'local_user',
    session_id: SESSION_ID,
    message: 'Message sent before refresh',
    workspace_path: null,
    client_turn_id: OLD_TURN_ID,
    attachments: [],
  },
  confirmation: {
    kind: 'turn',
    sessionId: SESSION_ID,
    turnId: OLD_TURN_ID,
  },
  pendingTurn: {
    sessionId: SESSION_ID,
    input: 'Message sent before refresh',
    turnId: OLD_TURN_ID,
    timestamp: Date.now(),
    attachments: [],
    replyTo: null,
  },
});

const pendingAskState = (requestId = OLD_REQUEST_ID) => ({
  request_id: requestId,
  question: 'Question',
  options: [],
  allow_free_text: true,
  status: 'pending' as const,
  answer: null,
  created_at_ms: Date.now(),
  timeout_seconds: 60,
  expires_at_ms: Date.now() + 60_000,
});

const createDeferred = <T,>() => {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((resolvePromise, rejectPromise) => {
    resolve = resolvePromise;
    reject = rejectPromise;
  });
  return { promise, reject, resolve };
};

const renderSendHook = ({
  inputValue,
  pendingAsk = null,
  deliveryTargets = null,
}: {
  inputValue: string;
  deliveryTargets?: EndpointRef[] | null;
  pendingAsk?: {
    requestId: string;
    sessionId: string;
    messageId: string | null;
    question: string;
    options: string[];
    allowFreeText: boolean;
    expiresAtMs: number | null;
  } | null;
}, initialProps: Partial<UseChatSendMessageOptions> = {}) => {
  const appendPendingTurn = vi.fn();
  const clearComposerDraftIfUnchanged = vi.fn();
  const onAskAnswered = vi.fn();
  const onPendingResponseFailure = vi.fn();
  const onPendingResponseTurn = vi.fn();
  const onTurnSubmitted = vi.fn();
  const removePendingMessage = vi.fn();
  const result = renderHook((overrides: Partial<UseChatSendMessageOptions>) => useChatSendMessage({
    deliveryTargets,
    currentSessionId: SESSION_ID,
    currentWorkspacePath: null,
    inputValue,
    draftAttachments: [],
    replyTarget: null,
    allowInterjection: true,
    pendingAsk,
    feedbackDraft: null,
    appendPendingTurn,
    removePendingMessage,
    setCurrentSessionId: vi.fn(),
    getCurrentSessionId: () => SESSION_ID,
    composerDraftIdentity: 'current-identity',
    composerDraftSignature: 'current-signature',
    clearComposerDraftIfUnchanged,
    onPendingResponseTurn,
    onTurnSubmitted,
    onPendingResponseFailure,
    onAskAnswered,
    reconcileExternalTurnBeforeSend: async () => ({ kind: 'ready' }),
    runWithTurnAdmission: async (_sessionId, _kind, operation) => ({
      entered: true,
      value: await operation(),
    }),
    translate: (key) => key,
    ...overrides,
  }), { initialProps });
  return {
    ...result,
    appendPendingTurn,
    clearComposerDraftIfUnchanged,
    onAskAnswered,
    onPendingResponseFailure,
    onPendingResponseTurn,
    onTurnSubmitted,
    removePendingMessage,
  };
};

const feedback: ReplyFeedbackDraft = {
  kind: 'reply_feedback', scope: 'user', targetMessageId: 'assistant-1',
  targetMessageExcerpt: 'How about a plan?', customText: 'Please wait until I finish.',
};
const feedbackOptions = {
  feedbackDraft: feedback,
  composerDraftSignature: replyFeedbackSignature(feedback.customText, feedback.targetMessageId, feedback.scope),
};

describe('useChatSendMessage', () => {
  beforeEach(() => {
    window.sessionStorage.clear();
    useConversationStore.getState().reset();
    useConversationStore.getState().setCurrentSessionId(SESSION_ID);
    getHistoryMock.mockReset().mockResolvedValue({
      user_id: 'local_user',
      session_id: SESSION_ID,
      messages: [],
      count: 0,
    });
    getAskStateMock.mockReset().mockResolvedValue(null);
    confirmSendMock.mockReset().mockResolvedValue({ status: 'concluded', safe_to_retry: false });
    sendMessageMock.mockReset().mockResolvedValue({
      success: true,
      message: 'ok',
      data: { session_id: SESSION_ID },
    });
    toastWarningMock.mockReset();
  });

  it.each(['scope', 'cancel', 'session', 'ask', 'unmount'])(
    'drops a delayed feedback click on %s before posting', async (change) => {
      const gate = createDeferred<{ kind: 'ready' }>();
      const check = vi.fn(() => gate.promise);
      const options = { ...feedbackOptions, reconcileExternalTurnBeforeSend: check };
      const hook = renderSendHook({ inputValue: feedback.customText }, options);
      const send = hook.result.current.handleSendMessage();
      await waitFor(() => expect(check).toHaveBeenCalledOnce());
      if (change === 'scope') hook.rerender({ ...options, feedbackDraft: { ...feedback, scope: 'turn' } });
      if (change === 'cancel') hook.rerender({ ...options, feedbackDraft: null });
      if (change === 'session') hook.rerender({ ...options, currentSessionId: 'session-2' });
      if (change === 'ask') {
        hook.rerender({ ...options, feedbackDraft: null, pendingAsk: {
          sessionId: SESSION_ID, requestId: 'ask', messageId: null,
          question: 'Continue?', options: [], allowFreeText: true, expiresAtMs: null,
        } });
        hook.rerender(options);
      }
      if (change === 'unmount') hook.unmount();
      await act(async () => { gate.resolve({ kind: 'ready' }); await send; });
      expect(sendMessageMock).not.toHaveBeenCalled();
      expect(hook.appendPendingTurn).not.toHaveBeenCalled();
      expect(hook.clearComposerDraftIfUnchanged).not.toHaveBeenCalled();
      expect(loadRetryableChatSends().size).toBe(0);
    },
  );

  it.each(['manual', 'automatic'])('rechecks the visible scope before a %s retry', async (retry) => {
    const check = createDeferred<{ status: 'absent'; safe_to_retry: true }>();
    sendMessageMock.mockRejectedValueOnce(new Error('response lost'));
    const hook = renderSendHook({ inputValue: feedback.customText }, feedbackOptions);
    if (retry === 'manual') {
      confirmSendMock.mockRejectedValueOnce(new Error('offline'));
      await act(async () => { await hook.result.current.handleSendMessage(); });
      expect(loadRetryableChatSends().size).toBe(1);
      confirmSendMock.mockClear();
    }
    confirmSendMock.mockReturnValueOnce(check.promise);
    let send!: Promise<void>;
    await act(async () => { send = hook.result.current.handleSendMessage(); });
    await waitFor(() => expect(confirmSendMock).toHaveBeenCalledOnce());
    hook.rerender({ ...feedbackOptions, feedbackDraft: { ...feedback, scope: 'turn' } });
    await act(async () => { check.resolve({ status: 'absent', safe_to_retry: true }); await send; });
    expect(sendMessageMock).toHaveBeenCalledOnce();
    expect(hook.clearComposerDraftIfUnchanged).not.toHaveBeenCalled();
    expect(loadRetryableChatSends().size).toBe(0);
    expect(toastWarningMock).not.toHaveBeenCalledWith('chat.askNoLongerPending');
  });

  it.each([null, [], [{ connection_id: 'home', contribution_id: 'message', target_id: 'kitchen', thread_id: null, device_id: null }]])('sends the selected destinations without replacing explicit emptiness: %j', async (deliveryTargets) => {
    const hook = renderSendHook({ inputValue: 'Switch off the lights', deliveryTargets });
    await act(async () => { await hook.result.current.handleSendMessage(); });
    expect(sendMessageMock).toHaveBeenCalledOnce();
    const request = sendMessageMock.mock.calls[0][0];
    if (deliveryTargets === null) expect(request).not.toHaveProperty('delivery_targets');
    else expect(request.delivery_targets).toEqual(deliveryTargets);
  });

  it('sends selected records only with a private ordinary message', async () => {
    const recordSelection = { include_chat: true, sources: [], start: 100 };
    const hook = renderSendHook({ inputValue: 'Check my notes' }, { recordSelection });
    await act(async () => { await hook.result.current.handleSendMessage(); });
    expect(sendMessageMock.mock.calls[0][0]).toMatchObject({ record_selection: recordSelection, delivery_targets: [] });
  });

  it('never silently replaces explicit destinations when records are selected', async () => {
    const hook = renderSendHook({ inputValue: 'Check my notes', deliveryTargets: [{
      connection_id: 'phone', contribution_id: 'chat', target_id: 'public', thread_id: null, device_id: null,
    }] }, { recordSelection: { include_chat: true, sources: [] } });
    await act(async () => { await hook.result.current.handleSendMessage(); });
    expect(sendMessageMock).not.toHaveBeenCalled();
    expect(toastWarningMock).toHaveBeenCalledWith('chat.records.privateOnly');
  });

  it('concludes a replaced old ask and sends the current ordinary draft', async () => {
    const oldOperation = oldAskOperation();
    saveRetryableChatSends(new Map([[SESSION_ID, oldOperation]]));
    getAskStateMock.mockResolvedValue(pendingAskState('ask-new'));
    const hook = renderSendHook({ inputValue: 'Current message' });

    await act(async () => {
      await hook.result.current.handleSendMessage();
    });

    expect(sendMessageMock).toHaveBeenCalledTimes(1);
    expect(hook.onTurnSubmitted).toHaveBeenCalledOnce();
    expect(hook.onPendingResponseTurn).not.toHaveBeenCalled();
    expect(sendMessageMock).toHaveBeenCalledWith(expect.objectContaining({
      message: 'Current message',
      session_id: SESSION_ID,
    }));
    expect(sendMessageMock).not.toHaveBeenCalledWith(expect.objectContaining({
      client_turn_id: OLD_TURN_ID,
    }));
    expect(hook.clearComposerDraftIfUnchanged).toHaveBeenCalledWith(
      'current-identity',
      'normal',
    );
    expect(centerSessionStorage().getItem(
      CHAT_RETRYABLE_SEND_STORAGE_KEY,
    )).toBeNull();
  });

  it('moves a visible reasoning modifier into the current turn request', async () => {
    const hook = renderSendHook({
      inputValue: '/fast Answer briefly',
    });

    await act(async () => {
      await hook.result.current.handleSendMessage();
    });

    expect(sendMessageMock).toHaveBeenCalledWith(expect.objectContaining({
      message: 'Answer briefly',
      reasoning_preference: 'fast',
    }));
    expect(hook.appendPendingTurn).toHaveBeenCalledWith(expect.objectContaining({
      input: 'Answer briefly',
      payload: { reasoning_preference: 'fast' },
    }));
    expect(hook.clearComposerDraftIfUnchanged).toHaveBeenCalledWith(
      'current-identity',
      'normal',
    );
  });

  it('sends a bound level as metadata and puts only its label in the pending transcript', async () => {
    const fixed = { model_key: 'b'.repeat(64), effort: 'off' as const };
    const hook = renderSendHook({ inputValue: 'Quick check' }, {
      fixedReasoning: fixed,
      composerDraftSignature: reasoningDraftSignature(fixed, 'current-signature'),
    });
    await act(async () => { await hook.result.current.handleSendMessage(); });
    const request = sendMessageMock.mock.calls[0]?.[0];
    expect(request).toMatchObject({ message: 'Quick check', fixed_reasoning: fixed });
    expect(request).not.toHaveProperty('reasoning_preference');
    expect(hook.appendPendingTurn.mock.calls[0]?.[0].payload).toEqual({ reasoning_effort: 'off' });
    expect(hook.clearComposerDraftIfUnchanged).toHaveBeenCalledWith('current-identity', 'normal');
  });

  it('retries an unchanged level with its original turn id and model binding', async () => {
    const old = oldNormalOperation();
    const fixed = { model_key: 'a'.repeat(64), effort: 'xhigh' as const };
    old.request.fixed_reasoning = fixed;
    old.pendingTurn!.payload = { reasoning_effort: fixed.effort };
    old.draftSignature = reasoningDraftSignature(fixed, old.draftSignature);
    saveRetryableChatSends(new Map([[SESSION_ID, old]]));
    confirmSendMock.mockResolvedValue({ status: 'absent', safe_to_retry: true });
    const hook = renderSendHook({ inputValue: old.request.message }, {
      fixedReasoning: fixed, composerDraftSignature: old.draftSignature,
    });
    await act(async () => { await hook.result.current.handleSendMessage(); });
    expect(sendMessageMock).toHaveBeenCalledExactlyOnceWith(old.request);
  });

  it.each(['absent', 'confirmed'])('checks an %s receipt before sending a changed level', async (status) => {
    const old = oldNormalOperation();
    const fixed = { model_key: 'a'.repeat(64), effort: 'xhigh' as const };
    old.request.fixed_reasoning = fixed;
    old.pendingTurn!.payload = { reasoning_effort: fixed.effort };
    old.draftSignature = reasoningDraftSignature(fixed, old.draftSignature);
    saveRetryableChatSends(new Map([[SESSION_ID, old]]));
    confirmSendMock.mockResolvedValue({ status, safe_to_retry: status === 'absent' });
    const next = { ...fixed, effort: 'low' as const };
    const hook = renderSendHook({ inputValue: old.request.message }, {
      fixedReasoning: next, composerDraftSignature: reasoningDraftSignature(next, 'old-normal-signature'),
    });
    await act(async () => { await hook.result.current.handleSendMessage(); });
    expect(confirmSendMock).toHaveBeenCalledOnce();
    if (status === 'confirmed') {
      expect(toastWarningMock).toHaveBeenCalledWith('chat.reasoning.alreadySent');
      expect(sendMessageMock).not.toHaveBeenCalled();
      return;
    }
    expect(sendMessageMock).toHaveBeenCalledOnce();
    expect(sendMessageMock.mock.calls[0][0]).toMatchObject({ fixed_reasoning: next });
    expect(sendMessageMock.mock.calls[0][0].client_turn_id).not.toBe(OLD_TURN_ID);
  });

  it('keeps an unknown slash prefix as ordinary auto-mode message text', async () => {
    const hook = renderSendHook({ inputValue: '/fastest route' });

    await act(async () => {
      await hook.result.current.handleSendMessage();
    });

    const request = sendMessageMock.mock.calls[0]?.[0];
    expect(request).toEqual(expect.objectContaining({
      message: '/fastest route',
    }));
    expect(request).not.toHaveProperty('reasoning_preference');
  });

  it('preserves an explicitly typed auto modifier for the current transcript turn', async () => {
    const hook = renderSendHook({ inputValue: '/auto Answer normally' });

    await act(async () => {
      await hook.result.current.handleSendMessage();
    });

    expect(sendMessageMock).toHaveBeenCalledWith(expect.objectContaining({
      message: 'Answer normally',
      reasoning_preference: 'auto',
    }));
    expect(hook.appendPendingTurn).toHaveBeenCalledWith(expect.objectContaining({
      input: 'Answer normally',
      payload: { reasoning_preference: 'auto' },
    }));
  });

  it('concludes a cancelled old ask and sends the current new ask answer', async () => {
    const oldOperation = oldAskOperation();
    saveRetryableChatSends(new Map([[SESSION_ID, oldOperation]]));
    getAskStateMock.mockResolvedValue({
      ...pendingAskState(),
      status: 'cancelled',
    });
    const hook = renderSendHook({
      inputValue: 'New answer',
      pendingAsk: {
        requestId: 'ask-new',
        sessionId: SESSION_ID,
        messageId: 'ask-message-new',
        question: 'New question',
        options: [],
        allowFreeText: true,
        expiresAtMs: Date.now() + 60_000,
      },
    });

    await act(async () => {
      await hook.result.current.handleSendMessage();
    });

    expect(sendMessageMock).toHaveBeenCalledTimes(1);
    expect(sendMessageMock).toHaveBeenCalledWith(expect.objectContaining({
      message: 'New answer',
      metadata: { ask_request_id: 'ask-new' },
    }));
    expect(hook.onAskAnswered).toHaveBeenCalledWith(expect.objectContaining({
      requestId: 'ask-new',
      answer: 'New answer',
    }));
    expect(centerSessionStorage().getItem(
      CHAT_RETRYABLE_SEND_STORAGE_KEY,
    )).toBeNull();
  });

  it('keeps the current draft blocked when the old ask endpoint is unavailable', async () => {
    const oldOperation = oldAskOperation();
    saveRetryableChatSends(new Map([[SESSION_ID, oldOperation]]));
    getAskStateMock.mockRejectedValue(new Error('offline'));
    confirmSendMock.mockRejectedValue(new Error('offline'));
    const hook = renderSendHook({ inputValue: 'Do not send yet' });

    await act(async () => {
      await hook.result.current.handleSendMessage();
    });

    expect(sendMessageMock).not.toHaveBeenCalled();
    expect(hook.onTurnSubmitted).not.toHaveBeenCalled();
    expect(hook.clearComposerDraftIfUnchanged).not.toHaveBeenCalled();
    expect(toastWarningMock).toHaveBeenCalledWith(
      'chat.previousSendUnconfirmed',
    );
    expect(centerSessionStorage().getItem(
      CHAT_RETRYABLE_SEND_STORAGE_KEY,
    )).not.toBeNull();
  });

  it('retries the old stable ask while it is still pending and preserves the new draft', async () => {
    confirmSendMock.mockResolvedValue({ status: 'absent', safe_to_retry: true });
    const oldOperation = oldAskOperation();
    saveRetryableChatSends(new Map([[SESSION_ID, oldOperation]]));
    getAskStateMock.mockResolvedValue(pendingAskState());
    const hook = renderSendHook({ inputValue: 'Keep this new draft' });

    await act(async () => {
      await hook.result.current.handleSendMessage();
    });

    expect(sendMessageMock).toHaveBeenCalledTimes(1);
    expect(sendMessageMock).toHaveBeenCalledWith(oldOperation.request);
    expect(hook.clearComposerDraftIfUnchanged).not.toHaveBeenCalled();
    expect(hook.onAskAnswered).toHaveBeenCalledWith(oldOperation.askAnswer);
  });

  it('reconciles a restored ordinary send before rejecting an empty draft', async () => {
    confirmSendMock.mockResolvedValue({ status: 'confirmed', safe_to_retry: false });
    const oldOperation = oldNormalOperation();
    saveRetryableChatSends(new Map([[SESSION_ID, oldOperation]]));
    getHistoryMock.mockResolvedValue({
      user_id: 'local_user',
      session_id: SESSION_ID,
      messages: [{
        message_id: 'old-user-message',
        message_kind: 'user_text',
        role: 'user',
        content: oldOperation.request.message,
        timestamp: Date.now() / 1000,
        turn_id: OLD_TURN_ID,
        kind: 'user',
      }],
      count: 1,
    });
    const hook = renderSendHook({ inputValue: '' });

    await act(async () => {
      await hook.result.current.handleSendMessage();
    });

    expect(confirmSendMock).toHaveBeenCalledWith({ kind: 'turn', session_id: SESSION_ID, turn_id: oldOperation.turnId });
    expect(sendMessageMock).not.toHaveBeenCalled();
    expect(hook.onTurnSubmitted).not.toHaveBeenCalled();
    expect(centerSessionStorage().getItem(
      CHAT_RETRYABLE_SEND_STORAGE_KEY,
    )).toBeNull();
    expect(toastWarningMock).toHaveBeenCalledWith(
      'chat.restoredSendResolved',
    );
    expect(toastWarningMock).not.toHaveBeenCalledWith('chat.emptyInput');
  });

  it('clears only a matching exact retry turn', () => {
    const oldOperation = oldAskOperation();
    saveRetryableChatSends(new Map([[SESSION_ID, oldOperation]]));
    const hook = renderSendHook({ inputValue: 'Draft' });

    act(() => {
      hook.result.current.clearRetryableSendForTurn(
        SESSION_ID,
        'different-turn',
      );
    });
    expect(centerSessionStorage().getItem(
      CHAT_RETRYABLE_SEND_STORAGE_KEY,
    )).not.toBeNull();

    act(() => {
      hook.result.current.clearRetryableSendForTurn(
        SESSION_ID,
        OLD_TURN_ID,
      );
    });
    expect(centerSessionStorage().getItem(
      CHAT_RETRYABLE_SEND_STORAGE_KEY,
    )).toBeNull();
  });

  it.each([
    {
      name: 'an exact message deletion',
      clear: (hook: ReturnType<typeof renderSendHook>, turnId: string) => {
        hook.result.current.clearRetryableSendForTurn(SESSION_ID, turnId);
      },
    },
    {
      name: 'a session or history deletion',
      clear: (hook: ReturnType<typeof renderSendHook>) => {
        hook.result.current.clearRetryableSendsForSession(SESSION_ID);
      },
    },
    {
      name: 'a full memory clear',
      clear: (hook: ReturnType<typeof renderSendHook>) => {
        hook.result.current.clearAllRetryableSends();
      },
    },
  ])('does not restore a retry after $name while its request is still in flight', async ({ clear }) => {
    const firstAttempt = createDeferred<never>();
    sendMessageMock
      .mockImplementationOnce(() => firstAttempt.promise)
      .mockRejectedValue(new Error('offline'));
    const hook = renderSendHook({ inputValue: 'Delete while sending' });
    let sendPromise!: Promise<void>;

    act(() => {
      sendPromise = hook.result.current.handleSendMessage();
    });

    await waitFor(() => {
      expect(centerSessionStorage().getItem(
        CHAT_RETRYABLE_SEND_STORAGE_KEY,
      )).not.toBeNull();
    });
    const operation = loadRetryableChatSends().get(SESSION_ID);
    expect(operation).toBeDefined();

    act(() => {
      clear(hook, operation!.turnId);
    });
    expect(centerSessionStorage().getItem(
      CHAT_RETRYABLE_SEND_STORAGE_KEY,
    )).toBeNull();

    await act(async () => {
      firstAttempt.reject(new Error('late network failure'));
      await sendPromise;
    });

    expect(centerSessionStorage().getItem(
      CHAT_RETRYABLE_SEND_STORAGE_KEY,
    )).toBeNull();
    expect(toastWarningMock).not.toHaveBeenCalledWith(
      'chat.sendUnconfirmed',
    );
  });
});
