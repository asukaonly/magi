import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ReasoningOptions } from '@/api/modules/config';

import type {
  PendingAskSendContext,
  UseChatSendMessageOptions,
} from '@/hooks/useChatSendMessage';
import { useChatComposerController } from '@/hooks/useChatComposerController';
import { setCenterStorageScope } from '@/runtime/center-storage';
import { captureChatDraftOwner, clearAllChatDrafts, readChatDraft, writeChatDraft } from '@/runtime/chat-draft-storage';

const {
  clearDraftAttachmentsMock,
  useChatSendMessageMock,
} = vi.hoisted(() => ({
  clearDraftAttachmentsMock: vi.fn(),
  useChatSendMessageMock: vi.fn(),
}));

vi.mock('@/hooks/useChatDraftAttachments', () => ({
  useChatDraftAttachments: () => ({
    attachmentMenuOpen: false,
    draftAttachments: [],
    clearDraftAttachments: clearDraftAttachmentsMock,
    removeDraftAttachment: vi.fn(),
    addMcpResourceDraft: vi.fn(),
    handleAttachmentInputChange: vi.fn(),
    handleComposerPaste: vi.fn(),
    setAttachmentMenuOpen: vi.fn(),
  }),
}));

vi.mock('@/hooks/useChatSendMessage', async () => {
  const actual = await vi.importActual<
    typeof import('@/hooks/useChatSendMessage')
  >('@/hooks/useChatSendMessage');
  return {
    ...actual,
    useChatSendMessage: useChatSendMessageMock,
  };
});

const ask = (
  sessionId: string,
  requestId: string,
): PendingAskSendContext => ({
  sessionId,
  requestId,
  messageId: `ask:${requestId}`,
  question: 'Continue?',
  options: ['Yes', 'No'],
  allowFreeText: false,
  expiresAtMs: Date.now() + 60_000,
});

const renderController = (
  currentSessionId: string,
  pendingAsk: PendingAskSendContext | null,
  firstContextQuestion: UseChatSendMessageOptions['firstContextQuestion'] = null,
  coreReasoning: ReasoningOptions | null = null,
) => renderHook(
  ({ session, currentAsk, currentFirstContextQuestion }) => useChatComposerController({
    currentSessionId: session,
    currentWorkspacePath: null,
    allowInterjection: false,
    coreModelSupportsVision: true,
    coreReasoning,
    pendingAsk: currentAsk,
    firstContextQuestion: currentFirstContextQuestion,
    appendPendingTurn: vi.fn(),
    removePendingMessage: vi.fn(),
    setCurrentSessionId: vi.fn(),
    onAskAnswered: vi.fn(),
    requestRunCancel: vi.fn(async () => 'ignored' as const),
    markAdmissionPendingTurn: vi.fn(),
    clearAdmissionPendingTurn: vi.fn(),
    reconcileExternalTurnBeforeSend: vi.fn(async () => ({
      kind: 'ready' as const,
    })),
    runWithTurnAdmission: vi.fn(async (_sessionId, _kind, operation) => ({
      entered: true as const,
      value: await operation(),
    })),
    translate: (key) => key,
  }), {
    initialProps: {
      session: currentSessionId,
      currentAsk: pendingAsk,
      currentFirstContextQuestion: firstContextQuestion,
    },
  },
);

const latestSendOptions = (): UseChatSendMessageOptions => {
  const calls = useChatSendMessageMock.mock.calls;
  return calls[calls.length - 1]?.[0] as UseChatSendMessageOptions;
};

describe('useChatComposerController pending ask drafts', () => {
  beforeEach(() => {
    localStorage.clear();
    setCenterStorageScope('composer-tests', 'epoch');
    clearAllChatDrafts();
    clearDraftAttachmentsMock.mockReset();
    useChatSendMessageMock.mockReset().mockReturnValue({
      clearAllRetryableSends: vi.fn(),
      clearRetryableSendForTurn: vi.fn(),
      clearRetryableSendsForSession: vi.fn(),
      sendingMessage: false,
      handleSendMessage: vi.fn(),
      reconcilePendingSendBeforeExternalTurn: vi.fn(async () => true),
    });
  });
  afterEach(() => vi.restoreAllMocks());

  const model: ReasoningOptions = { model_key: 'a'.repeat(64), efforts: ['low', 'xhigh'] };

  it('keeps a fixed choice out of text and lets the most recent explicit mode win', () => {
    const { result } = renderController('session-a', null, null, model);
    act(() => result.current.setInputValue('/deep review this'));
    act(() => { result.current.selectReasoning('xhigh'); });
    expect(result.current.inputValue).toBe('review this');
    expect(latestSendOptions().fixedReasoning).toEqual({ model_key: model.model_key, effort: 'xhigh' });
    act(() => { result.current.selectReasoning('medium'); });
    expect(result.current.fixedReasoning?.effort).toBe('xhigh');
    act(() => { result.current.selectReasoning('fast'); });
    expect(result.current.inputValue).toBe('/fast review this');
    expect(result.current.fixedReasoning).toBeNull();
    act(() => { result.current.selectReasoning('low'); });
    act(() => result.current.setInputValue('/auto review this'));
    act(() => result.current.setInputValue('review this'));
    expect(result.current.fixedReasoning).toBeNull();
  });

  it('consumes only the submitted choice even if the next draft changed during send', () => {
    const { result } = renderController('session-a', null, null, model);
    act(() => result.current.setInputValue('first'));
    act(() => { result.current.selectReasoning('xhigh'); });
    const first = latestSendOptions();
    act(() => result.current.setInputValue('second'));
    act(() => first.clearComposerDraftIfUnchanged(first.composerDraftIdentity, 'normal'));
    expect(result.current.inputValue).toBe('second');
    expect(result.current.fixedReasoning).toBeNull();
    act(() => { result.current.selectReasoning('low'); });
    const second = latestSendOptions();
    act(() => result.current.setInputValue('third'));
    act(() => { result.current.selectReasoning('xhigh'); });
    act(() => second.clearComposerDraftIfUnchanged(second.composerDraftIdentity, 'normal'));
    expect(result.current.inputValue).toBe('third');
    expect(result.current.fixedReasoning?.effort).toBe('xhigh');
  });

  it('does not apply the choice to an ask or persist it across sessions', () => {
    const { result, rerender } = renderController('session-a', null, null, model);
    act(() => result.current.setInputValue('question'));
    act(() => { result.current.selectReasoning('low'); });
    const base = { session: 'session-a', currentAsk: null, currentFirstContextQuestion: null };
    rerender({ ...base, currentAsk: ask('session-a', 'ask') });
    expect(latestSendOptions().fixedReasoning).toBeNull();
    rerender(base);
    expect(result.current.fixedReasoning?.effort).toBe('low');
    rerender({ ...base, session: 'session-b' });
    expect(result.current.fixedReasoning).toBeNull();
    rerender(base);
    expect(result.current.inputValue).toBe('question');
    expect(result.current.fixedReasoning).toBeNull();
  });

  it('retires accepted feedback behind an ask without dropping the answer or ordinary text', () => {
    const hook = renderController('session-a', null);
    act(() => hook.result.current.setInputValue('Normal draft'));
    act(() => { hook.result.current.startReplyFeedback({ messageId: 'm', contentExcerpt: 'Original', role: 'assistant' }); });
    act(() => hook.result.current.setInputValue('Feedback'));
    const submitted = latestSendOptions();
    hook.rerender({ session: 'session-a', currentAsk: ask('session-a', 'ask'), currentFirstContextQuestion: null });
    act(() => hook.result.current.setInputValue('Yes'));
    act(() => submitted.clearComposerDraftIfUnchanged(submitted.composerDraftIdentity, 'reply_feedback'));
    expect(hook.result.current.inputValue).toBe('Yes');
    hook.rerender({ session: 'session-a', currentAsk: null, currentFirstContextQuestion: null });
    expect(hook.result.current.feedbackDraft).toBeNull();
    expect(hook.result.current.inputValue).toBe('Normal draft');
  });

  it('retains an identical feedback draft reopened before an earlier send completed', () => {
    const hook = renderController('session-a', null);
    const start = () => {
      act(() => { hook.result.current.startReplyFeedback({ messageId: 'm', contentExcerpt: 'Original', role: 'assistant' }); });
      act(() => hook.result.current.setInputValue('Feedback'));
    };
    start();
    const submitted = latestSendOptions();
    act(() => hook.result.current.cancelFeedback());
    start();
    act(() => submitted.clearComposerDraftIfUnchanged(submitted.composerDraftIdentity, 'reply_feedback'));
    expect(hook.result.current.inputValue).toBe('Feedback');
  });

  it('keeps changed destinations when an earlier draft completes and resets after its own send', () => {
    const hook = renderController('session-a', null);
    const previous = latestSendOptions();
    act(() => hook.result.current.setDeliveryTargets([]));
    expect(latestSendOptions().deliveryTargets).toEqual([]);
    expect(latestSendOptions().composerDraftSignature).not.toEqual(previous.composerDraftSignature);
    act(() => previous.clearComposerDraftIfUnchanged(previous.composerDraftIdentity, 'normal'));
    expect(hook.result.current.deliveryTargets).toEqual([]);
    const current = latestSendOptions();
    act(() => current.clearComposerDraftIfUnchanged(current.composerDraftIdentity, 'normal'));
    expect(hook.result.current.deliveryTargets).toBeNull();
    act(() => hook.result.current.setDeliveryTargets([]));
    act(() => hook.result.current.clearHistoryBoundDraftState());
    expect(hook.result.current.deliveryTargets).toBeNull();
  });

  it('binds saved records to the current ordinary draft only and clears the submitted selection', () => {
    const hook = renderController('session-a', null);
    const plain = latestSendOptions();
    const records = { include_chat: true, sources: [], end: 100 };
    act(() => hook.result.current.setRecordSelection(records));
    const submitted = latestSendOptions();
    expect(submitted.recordSelection).toEqual(records);
    expect(submitted.composerDraftSignature).not.toEqual(plain.composerDraftSignature);
    hook.rerender({ session: 'session-a', currentAsk: ask('session-a', 'ask'), currentFirstContextQuestion: null });
    expect(latestSendOptions().recordSelection).toBeNull();
    hook.rerender({ session: 'session-a', currentAsk: null, currentFirstContextQuestion: null });
    expect(latestSendOptions().recordSelection).toEqual(records);
    act(() => hook.result.current.setRecordSelection({ ...records, end: 120 }));
    act(() => submitted.clearComposerDraftIfUnchanged(submitted.composerDraftIdentity, 'normal'));
    expect(hook.result.current.recordSelection?.end).toBe(120);
    const current = latestSendOptions();
    act(() => current.clearComposerDraftIfUnchanged(current.composerDraftIdentity, 'normal'));
    expect(hook.result.current.recordSelection).toBeNull();
    act(() => hook.result.current.setRecordSelection(records));
    hook.rerender({ session: 'session-b', currentAsk: null, currentFirstContextQuestion: null });
    expect(hook.result.current.recordSelection).toBeNull();
  });

  it('consumes the permission even when newer unsent text survives acceptance', () => {
    const hook = renderController('session-a', null);
    act(() => hook.result.current.setRecordSelection({ include_chat: true, sources: [] }));
    const submitted = latestSendOptions();
    act(() => hook.result.current.setInputValue('Another question'));
    act(() => submitted.clearComposerDraftIfUnchanged(submitted.composerDraftIdentity, 'normal'));
    expect(hook.result.current.inputValue).toBe('Another question');
    expect(hook.result.current.recordSelection).toBeNull();
  });

  it('distinguishes local submissions from recovered pending turns for automatic speech', () => {
    const hook = renderController('session-a', null);
    act(() => hook.result.current.trackPendingResponseTurn('session-a', 'recovered'));
    expect(hook.result.current.pendingResponseTurnsBySession).toEqual({ 'session-a': 'recovered' });
    expect(hook.result.current.submittedResponseTurnsBySession).toEqual({});
    act(() => latestSendOptions().onPendingResponseTurn('session-a', 'recovered-send'));
    expect(hook.result.current.submittedResponseTurnsBySession).toEqual({});
    act(() => latestSendOptions().onTurnSubmitted?.('session-a', 'local'));
    expect(hook.result.current.submittedResponseTurnsBySession).toEqual({ 'session-a': 'local' });
    act(() => hook.result.current.trackSubmittedResponseTurn('session-a', 'inline-skill'));
    expect(hook.result.current.submittedResponseTurnsBySession).toEqual({ 'session-a': 'inline-skill' });
    act(() => hook.result.current.clearAllPendingResponseTurns());
    expect(hook.result.current.submittedResponseTurnsBySession).toEqual({});
  });

  it('does not carry an ask answer across sessions or back to the original ask', () => {
    const firstAsk = ask('session-a', 'ask-a');
    const hook = renderController('session-a', firstAsk);

    act(() => {
      hook.result.current.setInputValue('Yes');
    });
    expect(hook.result.current.inputValue).toBe('Yes');

    hook.rerender({
      session: 'session-b',
      currentAsk: null,
      currentFirstContextQuestion: null,
    });
    expect(hook.result.current.inputValue).toBe('');

    hook.rerender({
      session: 'session-a',
      currentAsk: firstAsk,
      currentFirstContextQuestion: null,
    });
    expect(hook.result.current.inputValue).toBe('');
  });

  it('restores an offline draft without invoking send and keeps ask answers transient', () => {
    writeChatDraft(captureChatDraftOwner('session-a'), 'Offline ordinary text', null);
    const hook = renderController('session-a', null);
    expect(hook.result.current.inputValue).toBe('Offline ordinary text');
    expect(useChatSendMessageMock.mock.results.at(-1)?.value.handleSendMessage).not.toHaveBeenCalled();
    hook.rerender({ session: 'session-a', currentAsk: ask('session-a', 'ask-a'), currentFirstContextQuestion: null });
    act(() => hook.result.current.setInputValue('Temporary answer'));
    expect(readChatDraft(captureChatDraftOwner('session-a'))).toMatchObject({ ok: true, draft: { text: 'Offline ordinary text' } });
    hook.unmount();
    const restored = renderController('session-a', null);
    expect(restored.result.current.inputValue).toBe('Offline ordinary text');
  });

  it('does not clear a newer saved revision even if its text matches the submitted draft', () => {
    const hook = renderController('session-a', null);
    act(() => hook.result.current.setInputValue('Repeated text'));
    const submitted = latestSendOptions();
    act(() => hook.result.current.setInputValue('Another thought'));
    act(() => hook.result.current.setInputValue('Repeated text'));
    act(() => latestSendOptions().clearComposerDraftIfUnchanged(submitted.composerDraftIdentity, 'normal'));
    expect(hook.result.current.inputValue).toBe('Repeated text');
    expect(readChatDraft(captureChatDraftOwner('session-a'))).toMatchObject({ ok: true, draft: { text: 'Repeated text' } });
  });

  it('keeps an offline unsaved draft warning online and clears accepted text if storage remains unavailable', () => {
    const offline = renderController('session-a', null);
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('Quota'); });
    act(() => offline.result.current.setInputValue('Offline unsaved draft'));
    offline.unmount();
    const online = renderController('session-a', null);
    expect(online.result.current.inputValue).toBe('Offline unsaved draft');
    expect(online.result.current.draftSaveWarning).toBe('unsaved');
    const submitted = latestSendOptions();
    act(() => submitted.clearComposerDraftIfUnchanged(submitted.composerDraftIdentity, 'normal'));
    expect(online.result.current.inputValue).toBe('');
    expect(online.result.current.draftSaveWarning).toBe('clear_failed');
  });

  it('does not clear a later unsaved edit even if it returns to the submitted text', () => {
    const hook = renderController('session-a', null);
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('Quota'); });
    act(() => hook.result.current.setInputValue('Same text'));
    const submitted = latestSendOptions();
    act(() => hook.result.current.setInputValue('Another thought'));
    act(() => hook.result.current.setInputValue('Same text'));
    act(() => latestSendOptions().clearComposerDraftIfUnchanged(submitted.composerDraftIdentity, 'normal'));
    expect(hook.result.current.inputValue).toBe('Same text');
    expect(hook.result.current.draftSaveWarning).toBe('unsaved');
  });

  it('reports normal draft read failures without attaching that warning to an ask answer', () => {
    writeChatDraft(captureChatDraftOwner('session-a'), '', null);
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('Unavailable'); });
    const hook = renderController('session-a', null);
    expect(hook.result.current.draftSaveWarning).toBe('unavailable');
    hook.rerender({ session: 'session-a', currentAsk: ask('session-a', 'ask-a'), currentFirstContextQuestion: null });
    expect(hook.result.current.draftSaveWarning).toBe(null);
  });

  it('restores the ordinary draft after an ask is answered or expires', () => {
    const hook = renderController('session-a', null);
    act(() => {
      hook.result.current.setInputValue('Keep this ordinary draft');
    });

    hook.rerender({
      session: 'session-a',
      currentAsk: ask('session-a', 'ask-a'),
      currentFirstContextQuestion: null,
    });
    expect(hook.result.current.inputValue).toBe('');

    act(() => {
      hook.result.current.setInputValue('Yes');
    });
    expect(hook.result.current.inputValue).toBe('Yes');

    hook.rerender({
      session: 'session-a',
      currentAsk: null,
      currentFirstContextQuestion: null,
    });
    expect(hook.result.current.inputValue).toBe('Keep this ordinary draft');
  });

  it('clears only the ask-bound draft when chat history is cleared', () => {
    const hook = renderController(
      'session-a',
      ask('session-a', 'ask-a'),
    );
    act(() => {
      hook.result.current.setInputValue('Yes');
    });
    expect(hook.result.current.inputValue).toBe('Yes');

    act(() => {
      hook.result.current.clearHistoryBoundDraftState();
    });
    expect(hook.result.current.inputValue).toBe('');
  });

  it('clears the ordinary draft and attachments for destructive deletion', () => {
    const hook = renderController('session-a', null);
    act(() => {
      hook.result.current.setInputValue('private unsent draft');
    });

    act(() => {
      hook.result.current.clearDeletedSessionDraftState();
    });

    expect(hook.result.current.inputValue).toBe('');
    expect(clearDraftAttachmentsMock).toHaveBeenCalledTimes(1);
  });

  it('derives reasoning from the visible draft and clears it with the draft', () => {
    const hook = renderController('session-a', null);

    act(() => {
      hook.result.current.setInputValue('/fast Answer briefly');
    });
    const submittedOptions = latestSendOptions();

    expect(hook.result.current.reasoningPreference).toBe('fast');

    act(() => {
      submittedOptions.clearComposerDraftIfUnchanged(
        submittedOptions.composerDraftIdentity,
        'normal',
      );
    });

    expect(hook.result.current.reasoningPreference).toBe('auto');
    expect(hook.result.current.inputValue).toBe('');
  });

  it('clears an accepted first-context answer after the prompt advances', () => {
    const firstContextQuestion = {
      questionId: 'repeating_content' as const,
      questionText: 'What have you been listening to repeatedly?',
    };
    const hook = renderController(
      'session-a',
      null,
      firstContextQuestion,
    );

    act(() => {
      hook.result.current.setInputValue('DIIV');
    });
    const submittedOptions = latestSendOptions();
    const submittedIdentity = submittedOptions.composerDraftIdentity;
    const submittedSignature = submittedOptions.composerDraftSignature;

    hook.rerender({
      session: 'session-a',
      currentAsk: null,
      currentFirstContextQuestion: null,
    });
    const acceptedOptions = latestSendOptions();

    expect(acceptedOptions.composerDraftSignature).not.toBe(
      submittedSignature,
    );
    expect(acceptedOptions.composerDraftIdentity).toBe(submittedIdentity);

    act(() => {
      acceptedOptions.clearComposerDraftIfUnchanged(
        submittedIdentity,
        'first_context',
      );
    });

    expect(hook.result.current.inputValue).toBe('');
  });

  it('preserves new text typed after a first-context answer was submitted', () => {
    const firstContextQuestion = {
      questionId: 'repeating_content' as const,
      questionText: 'What have you been listening to repeatedly?',
    };
    const hook = renderController(
      'session-a',
      null,
      firstContextQuestion,
    );

    act(() => {
      hook.result.current.setInputValue('DIIV');
    });
    const submittedOptions = latestSendOptions();

    hook.rerender({
      session: 'session-a',
      currentAsk: null,
      currentFirstContextQuestion: null,
    });
    act(() => {
      hook.result.current.setInputValue('A new message');
    });
    const acceptedOptions = latestSendOptions();

    act(() => {
      acceptedOptions.clearComposerDraftIfUnchanged(
        submittedOptions.composerDraftIdentity,
        'first_context',
      );
    });

    expect(hook.result.current.inputValue).toBe('A new message');
  });
});
