import { useCallback, useEffect, useRef, useState } from 'react';
import type React from 'react';
import { toast } from 'sonner';
import type { ReasoningOptions } from '@/api/modules/config';
import { scopedDraftSignature } from '@/domain/chat/record-selection';
import { useChatTurnOptions } from './useChatTurnOptions';
import {
  buildRecallFeedbackDraftText,
  type RecallFeedbackDraft,
} from '@/domain/chat/recall-feedback';
import {
  type ChatFeedbackDraft, type ReplyFeedbackScope, replyFeedbackSignature,
} from '@/domain/chat/reply-feedback';
import { shouldSubmitOnEnter } from '@/utils/keyboard';
import type { ChatTimelineReplyPreview } from '@/domain/chat/state';
import type { FirstContextQuestionContext } from '@/domain/chat/first-context';
import type { PendingResponseTurnIdentity } from '@/domain/chat/turn-completion';
import {
  applyReasoningModifier, parseReasoningMessage, reasoningDraftSignature, type ReasoningChoice,
} from '@/domain/chat/reasoning';
import { useChatDraftAttachments } from './useChatDraftAttachments';
import { useChatTextDraft } from './useChatTextDraft';
import type { RunCancelOutcome } from './useChatExecutionControls';
import {
  useChatSendMessage,
  type ComposerSendDraftKind,
  type PendingAskAnswerPayload,
  type PendingAskSendContext,
  type UseChatSendMessageOptions,
} from './useChatSendMessage';

type UseChatComposerControllerOptions = Pick<
  UseChatSendMessageOptions,
  'currentSessionId'
  | 'currentWorkspacePath'
  | 'allowInterjection'
  | 'appendPendingTurn'
  | 'removePendingMessage'
  | 'setCurrentSessionId'
  | 'reconcileExternalTurnBeforeSend'
  | 'runWithTurnAdmission'
  | 'translate'
> & {
  coreModelSupportsVision: boolean;
  coreReasoning?: ReasoningOptions | null;
  pendingAsk: PendingAskSendContext | null;
  firstContextQuestion?: FirstContextQuestionContext | null;
  onAskAnswered: (answer: PendingAskAnswerPayload) => void;
  requestRunCancel: (turnId: string) => Promise<RunCancelOutcome>;
  markAdmissionPendingTurn: (sessionId: string, turnId: string) => void;
  clearAdmissionPendingTurn: (sessionId: string, turnId?: string) => void;
};

type PendingAskDraft = {
  sessionId: string;
  requestId: string;
  value: string;
};

export function useChatComposerController({
  currentSessionId,
  currentWorkspacePath,
  allowInterjection,
  coreModelSupportsVision,
  coreReasoning = null,
  pendingAsk,
  firstContextQuestion = null,
  appendPendingTurn,
  removePendingMessage,
  setCurrentSessionId,
  onAskAnswered,
  requestRunCancel,
  markAdmissionPendingTurn,
  clearAdmissionPendingTurn,
  reconcileExternalTurnBeforeSend,
  runWithTurnAdmission,
  translate,
}: UseChatComposerControllerOptions) {
  const normalDraft = useChatTextDraft(currentSessionId);
  const { text: normalInputValue, setText: setNormalInputValue, clear: clearNormalDraft } = normalDraft;
  const [pendingAskDraft, setPendingAskDraft] = useState<PendingAskDraft | null>(null);
  const [stagedFeedback, setStagedFeedback] = useState<ChatFeedbackDraft | null>(null);
  const feedbackDraft = stagedFeedback?.kind === 'reply_feedback' && (pendingAsk || firstContextQuestion)
    ? null : stagedFeedback;
  const [replyTarget, setReplyTarget] = useState<ChatTimelineReplyPreview | null>(null);
  const { deliveryTargets, selectedRecords, setDeliveryTargets, setRecordSelection,
    selectedReasoning, setFixedReasoning, consumeFixedReasoning,
    consumeSelection, clearTurnOptions } = useChatTurnOptions(normalDraft.owner);
  const recordSelection = pendingAsk || feedbackDraft || firstContextQuestion ? null : selectedRecords;
  const [pendingResponseTurnsBySession, setPendingResponseTurnsBySession] = useState<Record<string, string>>({});
  const [submittedResponseTurnsBySession, setSubmittedResponseTurnsBySession] = useState<Record<string, string>>({});
  const pendingResponseTurnsRef = useRef<Record<string, string>>({});
  const currentSessionIdRef = useRef(currentSessionId);
  currentSessionIdRef.current = currentSessionId;
  const previousComposerSessionIdRef = useRef(currentSessionId);
  const composerSessionRevisionRef = useRef(0);
  if (previousComposerSessionIdRef.current !== currentSessionId) {
    previousComposerSessionIdRef.current = currentSessionId;
    composerSessionRevisionRef.current += 1;
  }
  const composerRef = useRef<HTMLDivElement>(null);
  const imageInputRef = useRef<HTMLInputElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const isComposingRef = useRef(false);
  const getCurrentSessionId = useCallback(() => currentSessionIdRef.current, []);

  const clearSessionTransientState = useCallback(() => {
    setReplyTarget(null);
    clearTurnOptions();
    setStagedFeedback(null);
  }, [clearTurnOptions]);

  const {
    attachmentMenuOpen,
    draftAttachments,
    clearDraftAttachments,
    removeDraftAttachment,
    addMcpResourceDraft,
    handleAttachmentInputChange,
    handleComposerPaste,
    setAttachmentMenuOpen,
  } = useChatDraftAttachments({
    currentSessionId,
    coreModelSupportsVision,
    onSessionReset: clearSessionTransientState,
    translate,
  });

  const activePendingAskDraft = (
    pendingAskDraft
    && pendingAsk
    && pendingAskDraft.sessionId === pendingAsk.sessionId
    && pendingAskDraft.requestId === pendingAsk.requestId
  )
    ? pendingAskDraft
    : null;
  const inputValue = feedbackDraft
    ? feedbackDraft.kind === 'reply_feedback'
      ? feedbackDraft.customText
      : buildRecallFeedbackDraftText(feedbackDraft, translate)
    : pendingAsk
      ? activePendingAskDraft?.value ?? ''
      : normalInputValue;
  const modifier = parseReasoningMessage(inputValue);
  const reasoningPreference = modifier.preference;
  const staleReasoning = selectedReasoning && (coreReasoning?.model_key !== selectedReasoning.model_key
    || !coreReasoning.efforts.includes(selectedReasoning.effort));
  const fixedReasoning = pendingAsk || feedbackDraft || staleReasoning || modifier.explicit
    ? null : selectedReasoning;
  useEffect(() => {
    if (selectedReasoning && staleReasoning) {
      consumeFixedReasoning(selectedReasoning);
      toast.warning(translate('chat.reasoning.modelChanged'));
    }
  }, [consumeFixedReasoning, selectedReasoning, staleReasoning, translate]);
  const feedbackSignature = feedbackDraft?.kind === 'reply_feedback'
    ? replyFeedbackSignature(inputValue, feedbackDraft.targetMessageId, feedbackDraft.scope, currentWorkspacePath)
    : feedbackDraft && JSON.stringify([
      'recall_feedback', inputValue, feedbackDraft.kind, feedbackDraft.targetMessageId,
      feedbackDraft.findingRef || null, currentWorkspacePath || null,
    ]);
  const baseDraftSignature = feedbackSignature ?? JSON.stringify(
    pendingAsk
      ? ['pending_ask', inputValue, pendingAsk.requestId, currentWorkspacePath || null]
      : [
        firstContextQuestion ? 'first_context' : 'normal',
        inputValue,
        draftAttachments.map((attachment) => [attachment.kind, attachment.id]),
        replyTarget?.messageId || null,
        firstContextQuestion?.questionId || null,
        deliveryTargets,
        currentWorkspacePath || null,
      ],
  );
  const composerDraftSignature = reasoningDraftSignature(
    fixedReasoning, scopedDraftSignature(recordSelection, baseDraftSignature),
  );
  const composerClearSignature = pendingAsk || feedbackDraft ? composerDraftSignature : JSON.stringify([
    'message', inputValue, deliveryTargets, recordSelection, fixedReasoning,
    draftAttachments.map((attachment) => [attachment.kind, attachment.id]),
    replyTarget?.messageId || null, currentWorkspacePath || null,
  ]);
  const composerDraftIdentity = JSON.stringify([
    composerSessionRevisionRef.current,
    composerClearSignature,
    !pendingAsk && !feedbackDraft ? normalDraft.revision : null,
    // Failed persistence must still distinguish later edits from a submitted draft.
    !pendingAsk && !feedbackDraft ? normalDraft.editRevision : null,
  ]);
  const composerDraftIdentityRef = useRef(composerDraftIdentity);
  composerDraftIdentityRef.current = composerDraftIdentity;

  const setInputValue = useCallback((value: string) => {
    if (feedbackDraft) {
      setStagedFeedback((current) => (
        current ? { ...current, customText: value } : current
      ));
      return;
    }
    if (pendingAsk) {
      setPendingAskDraft({
        sessionId: pendingAsk.sessionId,
        requestId: pendingAsk.requestId,
        value,
      });
      return;
    }
    if (parseReasoningMessage(value).explicit) setFixedReasoning(null);
    setNormalInputValue(value);
  }, [pendingAsk, feedbackDraft, setNormalInputValue, setFixedReasoning]);

  const selectReasoning = useCallback((choice: ReasoningChoice) => {
    if (pendingAsk || feedbackDraft) return inputValue;
    let nextValue: string;
    if (choice === 'auto' || choice === 'fast' || choice === 'deep') {
      setFixedReasoning(null);
      nextValue = applyReasoningModifier(inputValue, choice);
    } else {
      if (!coreReasoning?.efforts.includes(choice)) return inputValue;
      setFixedReasoning({ model_key: coreReasoning.model_key, effort: choice });
      nextValue = parseReasoningMessage(inputValue).message;
    }
    if (nextValue !== inputValue) setNormalInputValue(nextValue);
    return nextValue;
  }, [pendingAsk, feedbackDraft, inputValue, coreReasoning, setFixedReasoning, setNormalInputValue]);

  const pendingAskRequestId = pendingAsk?.requestId;
  const pendingAskSessionId = pendingAsk?.sessionId;
  useEffect(() => {
    setPendingAskDraft((current) => {
      if (!current) {
        return current;
      }
      if (
        pendingAskRequestId
        && current.sessionId === pendingAskSessionId
        && current.requestId === pendingAskRequestId
      ) {
        return current;
      }
      return null;
    });
  }, [pendingAskRequestId, pendingAskSessionId]);

  const cancelFeedback = useCallback(() => {
    setStagedFeedback(null);
  }, []);

  const clearComposerReferenceToMessage = useCallback((messageId: string) => {
    const normalizedMessageId = String(messageId || '').trim();
    if (!normalizedMessageId) {
      return;
    }
    setReplyTarget((current) => (
      current?.messageId === normalizedMessageId ? null : current
    ));
    setStagedFeedback((current) => (
      current?.targetMessageId === normalizedMessageId ? null : current
    ));
  }, []);

  const clearConversationBoundDraftState = useCallback(() => {
    clearDraftAttachments();
    setAttachmentMenuOpen(false);
    setPendingAskDraft(null);
    clearSessionTransientState();
  }, [
    clearDraftAttachments,
    clearSessionTransientState,
    setAttachmentMenuOpen,
  ]);

  const clearHistoryBoundDraftState = useCallback(() => {
    setPendingAskDraft(null);
    clearSessionTransientState();
  }, [clearSessionTransientState]);

  const clearDeletedSessionDraftState = useCallback(() => {
    clearConversationBoundDraftState();
    setNormalInputValue('');
  }, [clearConversationBoundDraftState, setNormalInputValue]);

  const clearComposerDraftIfUnchanged = useCallback((
    expectedIdentity: string,
    kind: ComposerSendDraftKind,
  ) => {
    if (kind === 'reply_feedback') {
      // An ask may temporarily own the input when an accepted send returns.
      // Clear only the submitted object, even if a newer draft looks identical.
      if (feedbackDraft?.kind === 'reply_feedback' && expectedIdentity === composerDraftIdentity) {
        setStagedFeedback(current => current === feedbackDraft ? null : current);
      }
      return;
    }
    if (fixedReasoning && expectedIdentity === composerDraftIdentity) {
      consumeFixedReasoning(fixedReasoning);
    }
    if (kind === 'normal' && recordSelection && expectedIdentity === composerDraftIdentity) {
      // A submitted permission expires even if the user has typed more text.
      consumeSelection(recordSelection);
    }
    if (
      composerDraftIdentityRef.current !== expectedIdentity
    ) {
      return;
    }
    if (kind === 'recall_feedback') {
      setStagedFeedback(null);
      return;
    }
    if (kind === 'pending_ask') {
      setPendingAskDraft(null);
      return;
    }
    clearNormalDraft();
    clearDraftAttachments();
    setReplyTarget(null);
    clearTurnOptions();
  }, [clearDraftAttachments, clearNormalDraft, clearTurnOptions, composerDraftIdentity,
    consumeSelection, feedbackDraft, recordSelection, fixedReasoning, consumeFixedReasoning]);

  const startFeedback = useCallback((draft: ChatFeedbackDraft) => {
    if (pendingAsk || stagedFeedback?.kind === 'reply_feedback'
      || (draft.kind === 'reply_feedback' && (firstContextQuestion || stagedFeedback))) return false;
    setAttachmentMenuOpen(false);
    setStagedFeedback(draft);
    window.requestAnimationFrame(() => {
      composerRef.current?.querySelector('textarea')?.focus();
    });
    return true;
  }, [firstContextQuestion, pendingAsk, setAttachmentMenuOpen, stagedFeedback]);

  const startRecallFeedback = useCallback((draft: Omit<RecallFeedbackDraft, 'customText'>) => (
    startFeedback({ ...draft, customText: null })
  ), [startFeedback]);

  const startReplyFeedback = useCallback((target: ChatTimelineReplyPreview) => (
    startFeedback({
      kind: 'reply_feedback', targetMessageId: target.messageId,
      targetMessageExcerpt: target.contentExcerpt, scope: 'turn', customText: '',
    })
  ), [startFeedback]);

  const setReplyFeedbackScope = useCallback((scope: ReplyFeedbackScope) => {
    setStagedFeedback(current => current?.kind === 'reply_feedback' ? { ...current, scope } : current);
  }, []);

  const convertRecallFeedbackToNormal = useCallback(() => {
    if (!feedbackDraft || feedbackDraft.kind === 'reply_feedback') return;
    setNormalInputValue(buildRecallFeedbackDraftText(feedbackDraft, translate));
    setStagedFeedback(null);
  }, [feedbackDraft, setNormalInputValue, translate]);

  const handlePendingResponseTurn = useCallback((sessionId: string, turnId: string) => {
    const normalizedSessionId = String(sessionId || '').trim();
    const normalizedTurnId = String(turnId || '').trim();
    if (!normalizedSessionId || !normalizedTurnId) {
      return;
    }
    markAdmissionPendingTurn(normalizedSessionId, normalizedTurnId);
    pendingResponseTurnsRef.current = {
      ...pendingResponseTurnsRef.current,
      [normalizedSessionId]: normalizedTurnId,
    };
    setPendingResponseTurnsBySession((current) => (
      current[normalizedSessionId] === normalizedTurnId
        ? current
        : {
          ...current,
          [normalizedSessionId]: normalizedTurnId,
        }
    ));
  }, [markAdmissionPendingTurn]);

  const handleSubmittedResponseTurn = useCallback((sessionId: string, turnId: string) => {
    setSubmittedResponseTurnsBySession((current) => ({ ...current, [sessionId]: turnId }));
  }, []);

  const clearPendingResponseTurn = useCallback((
    expected?: Partial<PendingResponseTurnIdentity>,
  ) => {
    const expectedSessionId = String(
      expected?.sessionId || currentSessionId || '',
    ).trim();
    const expectedTurnId = String(expected?.turnId || '').trim();
    const trackedTurnId = expectedSessionId
      ? pendingResponseTurnsRef.current[expectedSessionId]
      : undefined;
    if (expectedSessionId) {
      clearAdmissionPendingTurn(
        expectedSessionId,
        expectedTurnId || trackedTurnId,
      );
    }
    if (
      expectedSessionId
      && trackedTurnId
      && (!expectedTurnId || trackedTurnId === expectedTurnId)
    ) {
      const next = { ...pendingResponseTurnsRef.current };
      delete next[expectedSessionId];
      pendingResponseTurnsRef.current = next;
    }
    setPendingResponseTurnsBySession((current) => {
      if (!expectedSessionId || !current[expectedSessionId]) {
        return current;
      }
      if (expectedTurnId && current[expectedSessionId] !== expectedTurnId) {
        return current;
      }
      const next = { ...current };
      delete next[expectedSessionId];
      return next;
    });
  }, [clearAdmissionPendingTurn, currentSessionId]);

  const clearAllPendingResponseTurns = useCallback(() => {
    setSubmittedResponseTurnsBySession({});
    for (const [sessionId, turnId] of Object.entries(
      pendingResponseTurnsRef.current,
    )) {
      clearAdmissionPendingTurn(sessionId, turnId);
    }
    pendingResponseTurnsRef.current = {};
    setPendingResponseTurnsBySession((current) => (
      Object.keys(current).length === 0 ? current : {}
    ));
  }, [clearAdmissionPendingTurn]);

  useEffect(() => {
    if (!allowInterjection) {
      return;
    }
    for (const [sessionId, turnId] of Object.entries(
      pendingResponseTurnsRef.current,
    )) {
      clearAdmissionPendingTurn(sessionId, turnId);
    }
    pendingResponseTurnsRef.current = {};
    setPendingResponseTurnsBySession((current) => (
      Object.keys(current).length === 0 ? current : {}
    ));
  }, [allowInterjection, clearAdmissionPendingTurn]);

  const normalizedCurrentSessionId = String(currentSessionId || '').trim();
  const pendingResponseTurnId = normalizedCurrentSessionId
    ? pendingResponseTurnsBySession[normalizedCurrentSessionId] || null
    : null;

  const handleAskAnswered = useCallback((answer: PendingAskAnswerPayload) => {
    if (
      pendingAskDraft
      && pendingAskDraft.sessionId === answer.sessionId
      && pendingAskDraft.requestId === answer.requestId
      && pendingAskDraft.value.trim()
      && pendingAskDraft.value.trim() !== answer.answer.trim()
    ) {
      setNormalInputValue(pendingAskDraft.value);
    }
    setPendingAskDraft(null);
    onAskAnswered(answer);
  }, [onAskAnswered, pendingAskDraft, setNormalInputValue]);

  const {
    clearAllRetryableSends,
    clearRetryableSendForTurn,
    clearRetryableSendsForSession,
    sendingMessage,
    handleSendMessage,
    reconcilePendingSendBeforeExternalTurn,
  } = useChatSendMessage({
    currentSessionId,
    fixedReasoning,
    deliveryTargets,
    recordSelection,
    currentWorkspacePath,
    inputValue,
    draftAttachments,
    replyTarget,
    allowInterjection,
    pendingAsk,
    firstContextQuestion,
    feedbackDraft,
    appendPendingTurn,
    removePendingMessage,
    setCurrentSessionId,
    getCurrentSessionId,
    composerDraftIdentity,
    composerDraftSignature,
    clearComposerDraftIfUnchanged,
    onPendingResponseTurn: handlePendingResponseTurn,
    onTurnSubmitted: handleSubmittedResponseTurn,
    onPendingResponseFailure: (sessionId, turnId) => {
      clearPendingResponseTurn({ sessionId, turnId });
    },
    onAskAnswered: handleAskAnswered,
    reconcileExternalTurnBeforeSend,
    runWithTurnAdmission,
    translate,
  });

  const handleComposerKeyDown = useCallback((event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (shouldSubmitOnEnter(event, isComposingRef.current)) {
      event.preventDefault();
      void handleSendMessage();
    }
  }, [handleSendMessage]);

  const handleComposerPrimaryAction = useCallback(async () => {
    if (!feedbackDraft && !pendingAsk && !allowInterjection && pendingResponseTurnId) {
      const outcome = await requestRunCancel(pendingResponseTurnId);
      if (outcome === 'settled') {
        clearPendingResponseTurn({
          sessionId: normalizedCurrentSessionId,
          turnId: pendingResponseTurnId,
        });
      }
      return;
    }
    await handleSendMessage();
  }, [
    allowInterjection,
    clearPendingResponseTurn,
    handleSendMessage,
    normalizedCurrentSessionId,
    pendingAsk,
    pendingResponseTurnId,
    feedbackDraft,
    requestRunCancel,
  ]);

  const handleCompositionStart = useCallback(() => {
    isComposingRef.current = true;
  }, []);

  const handleCompositionEnd = useCallback(() => {
    isComposingRef.current = false;
  }, []);

  return {
    attachmentMenuOpen,
    clearAllPendingResponseTurns,
    clearAllRetryableSends,
    clearConversationBoundDraftState,
    clearComposerReferenceToMessage,
    clearDeletedSessionDraftState,
    clearHistoryBoundDraftState,
    clearRetryableSendForTurn,
    clearRetryableSendsForSession,
    clearPendingResponseTurn,
    composerRef,
    draftAttachments,
    draftSaveWarning: !pendingAsk && !feedbackDraft && normalDraft.saveState !== 'saved'
      ? normalInputValue ? 'unsaved' as const
        : normalDraft.clearFailed ? 'clear_failed' as const
          : currentSessionId && normalDraft.saveState === 'unavailable' ? 'unavailable' as const : null
      : null,
    fileInputRef,
    addMcpResourceDraft,
    handleAttachmentInputChange,
    handleComposerKeyDown,
    handleComposerPaste,
    handleComposerPrimaryAction,
    handleCompositionEnd,
    handleCompositionStart,
    imageInputRef,
    inputValue,
    pendingResponseTurnId,
    pendingResponseTurnsBySession,
    submittedResponseTurnsBySession,
    reconcilePendingSendBeforeExternalTurn,
    trackPendingResponseTurn: handlePendingResponseTurn,
    trackSubmittedResponseTurn: handleSubmittedResponseTurn,
    feedbackDraft,
    removeDraftAttachment,
    replyTarget,
    reasoningPreference,
    fixedReasoning,
    selectReasoning,
    deliveryTargets,
    setDeliveryTargets,
    recordSelection,
    setRecordSelection,
    sendingMessage,
    setAttachmentMenuOpen,
    setInputValue,
    setReplyTarget,
    startRecallFeedback,
    startReplyFeedback,
    setReplyFeedbackScope,
    cancelFeedback,
    convertRecallFeedbackToNormal,
    waitingForReply: (
      !pendingAsk
      && !allowInterjection
      && Boolean(pendingResponseTurnId)
    ),
  };
}
