/**
 * Chat page - desktop-focused conversation workspace
 */
import { useChatPresentationClock } from '@/hooks/useChatPresentationClock';
import { useChatPageCommands } from '@/hooks/useChatPageCommands';
import { useChatHistoryViewport } from '@/hooks/useChatHistoryViewport';
import { useChatPendingTurnRecovery } from '@/hooks/useChatPendingTurnRecovery';
import { useChatPageAdmission } from '@/hooks/useChatPageAdmission';
import { useChatFirstContext } from '@/hooks/useChatFirstContext';
import { useChatPendingAsk } from '@/hooks/useChatPendingAsk';
import { asEventHandler } from '@/utils/as-event-handler';
import { reportStartupMilestone } from '@/runtime/startup-diagnostics';
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useReducedMotion } from 'framer-motion';
import { useChatComposerController } from '@/hooks/useChatComposerController';
import { ComposerRecordControl } from '@/components/chat/ComposerRecordControl';
import { ComposerDeliveryControl } from '@/components/chat/ComposerDeliveryControl';
import { SuggestedChatDraft } from '@/components/chat/SuggestedChatDraft';
import { QuietThoughtSuggestion } from '@/components/chat/QuietThoughtSuggestion';
import { useChatMessageOverlays } from '@/hooks/useChatMessageOverlays';
import { useChatMessageMutations } from '@/hooks/useChatMessageMutations';
import { useChatRealtimeEffects } from '@/hooks/useChatRealtimeEffects';
import { useChatSessionLifecycle } from '@/hooks/useChatSessionLifecycle';
import { useChatTraceDrawer } from '@/hooks/useChatTraceDrawer';
import { getExecutionActionState } from '@/domain/chat/presentation';
import { useChatExecutionControls } from '@/hooks/useChatExecutionControls';
import { useChatInlineSkillSend } from '@/hooks/useChatInlineSkillSend';
import { useChatDestructiveCleanupEvents } from '@/hooks/useChatDestructiveCleanupEvents';
import { useConversationStore } from '@/stores';
import {
  ComposerVoiceRecorder,
  type ComposerVoiceRecorderHandle,
} from '@/components/chat/ComposerVoiceRecorder';
import { ChatComposerPane } from '@/components/chat/ChatComposerPane';
import { ChatClearHistoryDialog } from '@/components/chat/ChatClearHistoryDialog';
import { SystemSuggestionTopBar } from '@/components/chat/SystemSuggestionTopBar';
import { SystemSuggestionSideCard } from '@/components/chat/SystemSuggestionSideCard';
import { useSystemSuggestions } from '@/hooks/useSystemSuggestions';
import type { SuggestionProposal } from '@/api/modules/systemSuggestions';
import { ComposerAskQuickReplies } from '@/components/chat/ComposerAskQuickReplies';
import { ChatMemoryFeedback } from '@/components/chat/ChatMemoryFeedback';
import { FirstContextSourceOffer } from '@/components/chat/FirstContextSourceOffer';
import { FirstContextSourcePreview } from '@/components/chat/FirstContextSourcePreview';
import { FirstContextContinuationCard } from '@/components/chat/FirstContextContinuationCard';
import { ChatPageOverlays } from '@/components/chat/ChatPageOverlays';
import { ChatTimelinePane } from '@/components/chat/ChatTimelinePane';
import { TTSChatProvider } from '@/components/chat/TTSChatProvider';
import { ComposerMentionPicker } from '@/components/chat/ComposerMentionPicker';
import { ComposerSlashPicker } from '@/components/chat/ComposerSlashPicker';
import { SkillArgsDialog } from '@/components/chat/SkillArgsDialog';
import { ToolArgsDialog } from '@/components/chat/ToolArgsDialog';
import { useChatComposerMentions } from '@/hooks/useChatComposerMentions';
import { clearPersistedChatRetriesForTurn } from '@/hooks/chatRetryLifecycle';
import type { ChatTimelineMessage, ChatTimelineReplyPreview } from '@/domain/chat/state';
import type { ReasoningChoice } from '@/domain/chat/reasoning';
import {
  readFirstContextQuestionId,
  canOfferFirstContextContinuation,
} from '@/domain/chat/first-context';
import { isTerminalRunState, latestAnsweredExchange } from '@/domain/chat/turn-completion';

const EMPTY_CHAT_MESSAGES: ChatTimelineMessage[] = [];

const toPlainText = (content: string): string => String(content || '')
  .replace(/```[\s\S]*?```/g, (block) => block.replace(/```[\w-]*\n?/g, '').replace(/```/g, ''))
  .replace(/`([^`]+)`/g, '$1')
  .replace(/!\[([^\]]*)\]\([^)]+\)/g, '$1')
  .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
  .replace(/^\s{0,3}#{1,6}\s+/gm, '')
  .replace(/^\s*>\s?/gm, '')
  .replace(/^\s*[-*+]\s+/gm, '')
  .replace(/^\s*\d+\.\s+/gm, '')
  .replace(/\*\*([^*]+)\*\*/g, '$1')
  .replace(/\*([^*]+)\*/g, '$1')
  .replace(/__([^_]+)__/g, '$1')
  .replace(/_([^_]+)_/g, '$1')
  .replace(/\n{3,}/g, '\n\n')
  .trim();

interface HistoryImagePreview {
  name: string;
  url: string;
}

function useTimelineCallback<Args extends unknown[], Result>(handler: (...args: Args) => Result) {
  const current = useRef(handler);
  useLayoutEffect(() => { current.current = handler; }, [handler]);
  return React.useCallback((...args: Args) => current.current(...args), []);
}

function useTimelineEvent<Args extends unknown[]>(handler: (...args: Args) => unknown) {
  const callback = useTimelineCallback(handler);
  return useMemo(() => asEventHandler(callback), [callback]);
}

export const ChatPage: React.FC = () => {
  useEffect(() => { reportStartupMilestone('chat.mounted'); }, []);
  const voiceRecorderRef = useRef<ComposerVoiceRecorderHandle>(null);
  const { t, i18n } = useTranslation('app');
  const { t: tOnboarding } = useTranslation('onboarding');
  const shouldReduceMotion = useReducedMotion();
  const reduceTimelineMotion = Boolean(shouldReduceMotion);
  const currentSessionId = useConversationStore((state) => state.currentSessionId);
  const currentSession = useConversationStore((state) => (
    state.currentSessionId ? state.sessionsById[state.currentSessionId] || null : null
  ));
  const setCurrentSessionId = useConversationStore((state) => state.setCurrentSessionId);
  const storedMessages = useConversationStore((state) =>
    state.currentSessionId
      ? (state.messagesBySession[state.currentSessionId] || EMPTY_CHAT_MESSAGES)
      : EMPTY_CHAT_MESSAGES
  );
  const { messages, presentationNowMs } = useChatPresentationClock(storedMessages, currentSessionId);
  const composerTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const {
    activeFirstContextQuestion, firstContextSelection, firstChatSourceHandoff, userMessageCount,
    handleSourceConnected, handleDismissSourceHandoff, continueFirstContext, handleChangeFirstContextQuestion, handleDismissFirstContext,
  } = useChatFirstContext(currentSessionId, messages, composerTextareaRef);
  const appendPendingTurnToStore = useConversationStore((state) => state.appendPendingTurn);
  const upsertMessage = useConversationStore((state) => state.upsertMessage);
  const applyMessageLabel = useConversationStore((state) => state.applyMessageLabel);
  const removeMessage = useConversationStore((state) => state.removeMessage);
  const clearSessionHistory = useConversationStore((state) => state.clearSessionHistory);
  const resetConversation = useConversationStore((state) => state.reset);

  const [historyImagePreview, setHistoryImagePreview] = useState<HistoryImagePreview | null>(null);
  const [recordPopoverOpen, setRecordPopoverOpen] = useState(false);
  useEffect(() => {
    setRecordPopoverOpen(false);
  }, [currentSessionId]);
  const wasAtTimelineBottomRef = useRef(true);
  const historyScrollAnchorRef = useRef<{ sessionId: string | null; row: HTMLElement; offset: number } | null>(null);
  const appendPendingTurn = React.useCallback<typeof appendPendingTurnToStore>((payload) => {
    if (payload.sessionId === useConversationStore.getState().currentSessionId) {
      wasAtTimelineBottomRef.current = true;
      historyScrollAnchorRef.current = null;
    }
    appendPendingTurnToStore(payload);
  }, [appendPendingTurnToStore]);

  const {
    loadingTrace,
    traceSnapshot,
    traceFailed,
    drawerOpen,
    openTraceDrawer,
    closeTraceDrawer,
    refreshVisibleTrace,
    resetTraceDrawer,
  } = useChatTraceDrawer({ currentSessionId });

  const {
    cancellingTurnIds,
    detachingTurnIds,
    executionControlByTurnId,
    requestRunCancel,
    requestRunDetach,
    handleTurnExecutionControlEvent,
    settleTurnFromHistory,
  } = useChatExecutionControls({
    currentSessionId,
  });

  const {
    aiName,
    aiAvatar,
    assistantPersonas,
    coreModelSupportsVision,
    coreReasoning,
    coreModelContextWindow,
    allowInterjection,
    interjectionSettingLoaded,
    clearSessionLifecycleState,
    ensureSessionHistoryReady,
    reconcileTurnFromHistory,
    historyReadState,
    loadingOlderHistory,
    loadOlderHistory,
  } = useChatSessionLifecycle({
    currentSessionId,
    upsertMessage,
    removeMessage,
    translate: t,
  });
  const activeCancelableTurnId = React.useMemo(() => {
    const seen = new Set<string>();
    for (let index = messages.length - 1; index >= 0; index -= 1) {
      const message = messages[index];
      if (!message.turnId || seen.has(message.turnId)) continue;
      seen.add(message.turnId);
      const action = getExecutionActionState(message, { executionControlByTurnId, cancellingTurnIds, detachingTurnIds });
      if (action.showCancelButton && !action.isCancelling) return message.turnId;
    }
    return null;
  }, [cancellingTurnIds, detachingTurnIds, executionControlByTurnId, messages]);

  const { activePendingAsk, handleAskAnswerSent } = useChatPendingAsk(currentSessionId, messages);
  const {
    messageContextMenu,
    closeMessageContextMenu,
    openMessageContextMenu,
  } = useChatMessageOverlays(currentSessionId);

  const {
    turnAdmissionCoordinatorRef, reconcileInlineSkillBeforeComposerTurn, inlineSkillReconciliationRef,
    markAdmissionPendingTurn, clearAdmissionPendingTurn, clearAllAdmissionPendingTurns, runWithTurnAdmission,
  } = useChatPageAdmission({ ensureSessionHistoryReady, interjectionSettingLoaded, allowInterjection });
  const {
    attachmentMenuOpen,
    clearAllPendingResponseTurns,
    clearAllRetryableSends,
    clearComposerReferenceToMessage,
    clearDeletedSessionDraftState,
    clearHistoryBoundDraftState,
    clearRetryableSendForTurn,
    clearRetryableSendsForSession,
    clearPendingResponseTurn,
    composerRef,
    draftAttachments,
    draftSaveWarning,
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
    trackPendingResponseTurn,
    trackSubmittedResponseTurn,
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
    waitingForReply,
  } = useChatComposerController({
    currentSessionId,
    currentWorkspacePath: currentSession?.workspace_path,
    allowInterjection,
    coreModelSupportsVision,
    coreReasoning,
    pendingAsk: activePendingAsk,
    firstContextQuestion: activeFirstContextQuestion,
    appendPendingTurn,
    removePendingMessage: removeMessage,
    setCurrentSessionId,
    onAskAnswered: handleAskAnswerSent,
    requestRunCancel,
    markAdmissionPendingTurn,
    clearAdmissionPendingTurn,
    reconcileExternalTurnBeforeSend:
      reconcileInlineSkillBeforeComposerTurn,
    runWithTurnAdmission,
    translate: t,
  });

  const {
    clearAllRetries: clearAllInlineSkillRetries,
    clearRetryForTurn: clearInlineSkillRetryForTurn,
    clearRetriesForSession: clearInlineSkillRetriesForSession,
    reconcileBeforeComposerTurn:
      reconcileInlineSkillOperationsBeforeComposerTurn,
    runSkillExpansion,
  } = useChatInlineSkillSend({
    currentSessionId,
    workspacePath: currentSession?.workspace_path,
    allowInterjection,
    hasPendingAsk: Boolean(activePendingAsk),
    appendPendingTurn,
    removeMessage,
    trackPendingResponseTurn,
    onTurnSubmitted: trackSubmittedResponseTurn,
    clearPendingResponseTurn,
    reconcilePendingSendBeforeExternalTurn,
    runWithTurnAdmission,
    translate: t,
  });
  useLayoutEffect(() => {
    inlineSkillReconciliationRef.current =
      reconcileInlineSkillOperationsBeforeComposerTurn;
  }, [inlineSkillReconciliationRef, reconcileInlineSkillOperationsBeforeComposerTurn]);

  const getCurrentSessionId = React.useCallback(
    () => useConversationStore.getState().currentSessionId,
    [],
  );
  useChatDestructiveCleanupEvents({
    clearAdmissionPendingTurn,
    clearAllAdmissionPendingTurns,
    clearAllInlineSkillRetries,
    clearAllPendingResponseTurns,
    clearAllRetryableSends,
    clearDeletedSessionDraftState,
    clearInlineSkillRetriesForSession,
    clearPendingResponseTurn,
    clearRetryableSendsForSession,
    clearSessionLifecycleState,
    clearSessionHistory,
    getCurrentSessionId,
    resetTraceDrawer,
    resetConversation,
    setCurrentSessionId,
  });

  const pendingTurnHistoryResolution = useChatPendingTurnRecovery({
    allowInterjection, currentSessionId, storedMessages, presentationNowMs, trackPendingResponseTurn,
    pendingResponseTurnId, clearPendingResponseTurn,
  });

  const exchange = useMemo(() => latestAnsweredExchange(messages, waitingForReply), [messages, waitingForReply]);
  const suggestionLocale: 'zh' | 'en' = (i18n.language === 'zh-CN' || i18n.language === 'zh') ? 'zh' : 'en';
  const { proposals: systemSuggestions, dismiss: dismissSystemSuggestion } = useSystemSuggestions({
    triggerText: exchange?.transcript ?? '',
    locale: suggestionLocale,
    sessionId: currentSessionId ?? undefined,
  });
  const [sideCardProposal, setSideCardProposal] = useState<SuggestionProposal | null>(null);
  const topBarProposal = systemSuggestions.length > 0 ? systemSuggestions[0] : null;

  const mentions = useChatComposerMentions({
    inputValue,
    setInputValue,
    textareaRef: composerTextareaRef,
    addMcpResourceDraft,
  });

  const {
    handleInputChangeWithMentions, commands, toolDialogDescriptor, setToolDialogDescriptor,
    handleRunTool, skillDialogDescriptor, setSkillDialogDescriptor, clearHistorySessionId,
    clearHistoryLoading, clearHistoryError, setClearHistorySessionId, setClearHistoryError, handleConfirmClearHistory,
  } = useChatPageCommands({
  turnAdmissionCoordinatorRef, clearSessionHistory, clearSessionLifecycleState,
  clearRetryableSendsForSession, clearInlineSkillRetriesForSession, clearPendingResponseTurn,
  currentSessionId, clearHistoryBoundDraftState, resetTraceDrawer, setCurrentSessionId,
  allowInterjection, activeCancelableTurnId, requestRunCancel, runSkillExpansion,
  currentWorkspacePath: currentSession?.workspace_path, setInputValue, composerTextareaRef, activePendingAsk: Boolean(activePendingAsk), activeFirstContextQuestion: Boolean(activeFirstContextQuestion),
  feedbackDraft, mentions, recordSelection,
  });
  const handleReasoningPreferenceChange = React.useCallback((
    choice: ReasoningChoice,
  ) => {
    const nextValue = selectReasoning(choice);
    window.requestAnimationFrame(() => {
      const textarea = composerTextareaRef.current;
      textarea?.focus();
      textarea?.setSelectionRange(nextValue.length, nextValue.length);
    });
  }, [selectReasoning]);

  const handleAskQuickReplyPicked = React.useCallback(
    (value: string) => {
      const option = String(value || '').trim();
      if (!option) return;
      handleInputChangeWithMentions(option);
      window.requestAnimationFrame(() => {
        composerTextareaRef.current?.focus();
      });
    },
    [handleInputChangeWithMentions],
  );

  const handleContinueFirstContext = () => continueFirstContext(() => {
    setReplyTarget(null);
    setAttachmentMenuOpen(false);
  });
  const handleKeyDownWithMentions = React.useCallback(
    (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
      if (feedbackDraft) {
        handleComposerKeyDown(event);
        return;
      }
      if (mentions.onKeyDown(event)) return;
      if (commands.onKeyDown(event)) return;
      handleComposerKeyDown(event);
    },
    [commands, handleComposerKeyDown, mentions, feedbackDraft],
  );

  const feedbackTargetId = feedbackDraft?.kind === 'reply_feedback' ? feedbackDraft.targetMessageId : null;
  useEffect(() => {
    if (feedbackTargetId && !messages.some(message => message.messageId === feedbackTargetId)) {
      cancelFeedback();
    }
  }, [cancelFeedback, feedbackTargetId, messages]);

  const { timelineScrollRef, timelineContentRef, handleLoadOlderHistory } = useChatHistoryViewport({
    currentSessionId, messages, waitingForReply, inputValue,
    historyScrollAnchorRef, wasAtTimelineBottomRef, loadingOlderHistory, loadOlderHistory,
  });
  useChatRealtimeEffects({
    allowInterjection,
    pendingResponseTurnsBySession,
    refreshVisibleTrace,
    handleTurnExecutionControlEvent,
    reconcilePendingResponseTurn: reconcileTurnFromHistory,
    settleTurnFromHistory,
    clearPendingResponseTurn,
  });

  const clearRetryableTurn = React.useCallback((
    sessionId: string,
    turnId: string,
  ) => {
    clearPersistedChatRetriesForTurn(sessionId, turnId);
    clearRetryableSendForTurn(sessionId, turnId);
    clearInlineSkillRetryForTurn(sessionId, turnId);
  }, [clearInlineSkillRetryForTurn, clearRetryableSendForTurn]);

  const {
    applyLabelToMessage,
    handleDeleteMessage,
    isDeletingTurn,
    handleCopyMessage,
  } = useChatMessageMutations({
    currentSessionId,
    applyMessageLabel,
    removeMessage,
    clearRetryableTurn,
    clearPendingResponseTurn,
    clearComposerReferenceToMessage,
    normalizeCopyText: toPlainText,
    translate: t,
  });

  const answeredMessage = exchange?.user;
  const canShowReceipt = answeredMessage?.messageKind === 'user_text'
    && !!answeredMessage.turnId?.trim() && !isDeletingTurn(answeredMessage.turnId)
    && !historyReadState?.stale && !(clearHistoryLoading && clearHistorySessionId === currentSessionId);
  const stageReply = useTimelineEvent((reply: ChatTimelineReplyPreview | null) => {
    if (feedbackDraft?.kind === 'reply_feedback') return;
    setReplyTarget(reply);
    if (reply && !feedbackDraft && !activePendingAsk && !activeFirstContextQuestion) {
      composerTextareaRef.current?.focus({ preventScroll: true });
    }
  });
  const stageMemoryQuestion = useTimelineEvent((question: string) => {
    handleInputChangeWithMentions(inputValue.trim() ? `${inputValue}\n${question}` : question);
    composerTextareaRef.current?.focus();
  });
  const openTraceEvent = useTimelineEvent(openTraceDrawer);
  const handleLoadOlderHistoryEvent = useTimelineEvent(handleLoadOlderHistory);
  const requestRunCancelEvent = useTimelineEvent(requestRunCancel);
  const requestRunDetachEvent = useTimelineEvent(requestRunDetach);
  const handleCopyMessageEvent = useTimelineEvent(handleCopyMessage);
  const handleDeleteMessageEvent = useTimelineEvent(handleDeleteMessage);
  const applyTimelineLabel = useTimelineCallback(applyLabelToMessage);

  return (
    <TTSChatProvider sessionId={currentSessionId} messages={messages} submittedTurns={submittedResponseTurnsBySession}>
    <div
      className="relative flex h-full min-h-0 flex-col bg-[hsl(var(--chat-surface))] px-4 pb-3.5 pt-2"
    >
      <SystemSuggestionTopBar
        proposal={topBarProposal}
        onOpen={(p) => setSideCardProposal(p)}
        onDismiss={(dedupeKey, kind) => {
          // Persist the localized rationale the user saw so the bell's restore
          // list shows the same text (not a humanized English key).
          const title = topBarProposal
            ? topBarProposal.rationale[suggestionLocale] ?? topBarProposal.rationale.en
            : undefined;
          void dismissSystemSuggestion(dedupeKey, kind, title);
        }}
      />
      {sideCardProposal && (
        <SystemSuggestionSideCard
          proposal={sideCardProposal}
          onClose={() => setSideCardProposal(null)}
          onDecline={(dedupeKey) => {
            const title =
              sideCardProposal.rationale[suggestionLocale] ?? sideCardProposal.rationale.en;
            void dismissSystemSuggestion(dedupeKey, 'explicit', title);
            setSideCardProposal(null);
          }}
          onActivated={() => setSideCardProposal(null)}
        />
      )}
      <ChatTimelinePane
        replyFeedback={feedbackDraft?.kind !== 'reply_feedback' && currentSessionId && canShowReceipt && answeredMessage?.messageId?.trim() ? (
          <ChatMemoryFeedback
            key={answeredMessage.turnId}
            sessionId={currentSessionId}
            messageId={answeredMessage.messageId}
            questionId={readFirstContextQuestionId(answeredMessage)}
            onAsk={stageMemoryQuestion}
          />
        ) : null}
        messages={messages}
        assistantName={aiName}
        assistantAvatar={aiAvatar}
        assistantPersonas={assistantPersonas}
        currentSessionId={currentSessionId}
        shouldReduceMotion={reduceTimelineMotion}
        executionControlByTurnId={executionControlByTurnId}
        cancellingTurnIds={cancellingTurnIds}
        detachingTurnIds={detachingTurnIds}
        messageContextMenu={messageContextMenu}
        timelineRef={timelineScrollRef}
        timelineContentRef={timelineContentRef}
        waitingForReply={waitingForReply}
        historyReadState={historyReadState}
        loadingOlderHistory={loadingOlderHistory}
        onLoadOlderHistory={handleLoadOlderHistoryEvent}
        onSetReplyTarget={stageReply}
        onOpenImagePreview={setHistoryImagePreview}
        onOpenTraceDrawer={openTraceEvent}
        onRequestRunCancel={requestRunCancelEvent}
        onRequestRunDetach={requestRunDetachEvent}
        onCloseMessageContextMenu={closeMessageContextMenu}
        onOpenMessageContextMenu={openMessageContextMenu}
        onApplyLabelToMessage={applyTimelineLabel}
        onCopyMessage={handleCopyMessageEvent}
        onDeleteMessage={handleDeleteMessageEvent}
        onStartReplyFeedback={activePendingAsk || activeFirstContextQuestion || feedbackDraft || sendingMessage
          ? undefined : startReplyFeedback}
        recallFeedbackDisabled={Boolean(activePendingAsk || feedbackDraft?.kind === 'reply_feedback')}
        onStartRecallFeedback={startRecallFeedback}
      />

      <QuietThoughtSuggestion busy={!currentSessionId || sendingMessage || waitingForReply || Boolean(inputValue || activePendingAsk || feedbackDraft || activeFirstContextQuestion)} onDiscuss={setInputValue} />
      <SuggestedChatDraft disabled={!currentSessionId || sendingMessage || Boolean(activePendingAsk || feedbackDraft || activeFirstContextQuestion)}
        onInsert={(text) => setInputValue(inputValue ? `${inputValue}\n${text}` : text)} />
      <ChatComposerPane
        recordAction={{
          label: t('chat.records.title'),
          disabled: !currentSessionId || sendingMessage || Boolean(activePendingAsk || feedbackDraft || activeFirstContextQuestion || deliveryTargets?.length),
          title: deliveryTargets?.length ? t('chat.records.privateOnly') : undefined,
          onSelect: () => setRecordPopoverOpen(true),
        }}
        recordSlot={<ComposerRecordControl
          key={currentSessionId}
          value={recordSelection}
          onChange={setRecordSelection}
          open={recordPopoverOpen}
          onOpenChange={setRecordPopoverOpen}
          triggerMode="chip"
          hasExtraRecipients={Boolean(deliveryTargets?.length)}
          disabled={!currentSessionId || sendingMessage || Boolean(activePendingAsk || feedbackDraft || activeFirstContextQuestion)}
        />}
        deliverySlot={!recordSelection ? <ComposerDeliveryControl
          value={deliveryTargets}
          onChange={setDeliveryTargets}
          disabled={!currentSessionId || sendingMessage || Boolean(pendingResponseTurnId || activePendingAsk || feedbackDraft || activeFirstContextQuestion)}
        /> : null}
        voiceSlot={activePendingAsk && !activePendingAsk.allowFreeText ? null : <ComposerVoiceRecorder
          ref={voiceRecorderRef}
          scopeKey={`${currentSessionId ?? 'new'}:${activePendingAsk?.requestId ?? ''}:${feedbackDraft?.kind ?? 'message'}:${feedbackDraft?.targetMessageId ?? ''}:${activeFirstContextQuestion?.questionId ?? ''}`}
          draft={inputValue}
          textareaRef={composerTextareaRef}
          onInsert={handleInputChangeWithMentions}
          disabled={!currentSessionId || sendingMessage || waitingForReply || Boolean(activePendingAsk && !activePendingAsk.allowFreeText)}
        />}
        composerRef={composerRef}
        textareaRef={composerTextareaRef}
        replyTarget={
          feedbackDraft || activePendingAsk || activeFirstContextQuestion
            ? null
            : replyTarget
        }
        onCancelReply={() => setReplyTarget(null)}
        attachments={feedbackDraft ? [] : draftAttachments}
        onRemoveAttachment={removeDraftAttachment}
        inputValue={inputValue}
        draftSaveWarning={draftSaveWarning}
        onInputChange={handleInputChangeWithMentions}
        onCompositionStart={handleCompositionStart}
        onCompositionEnd={handleCompositionEnd}
        onKeyDown={handleKeyDownWithMentions}
        onPaste={handleComposerPaste}
        answeringAsk={Boolean(activePendingAsk)}
        choiceOnlyAsk={Boolean(activePendingAsk && !activePendingAsk.allowFreeText)}
        validChoiceSelected={Boolean(
          activePendingAsk
          && activePendingAsk.options.includes(inputValue.trim())
        )}
        inputPlaceholder={activeFirstContextQuestion
          ? tOnboarding(
            `firstContext.story.placeholders.${activeFirstContextQuestion.questionId}`,
          )
          : undefined}
        attachmentsDisabled={Boolean(activeFirstContextQuestion)}
        waitingForReply={waitingForReply}
        attachmentMenuOpen={attachmentMenuOpen}
        coreModelSupportsVision={coreModelSupportsVision}
        coreModelContextWindow={coreModelContextWindow}
        onAttachmentMenuOpenChange={setAttachmentMenuOpen}
        onPickImage={() => imageInputRef.current?.click()}
        onPickFile={() => fileInputRef.current?.click()}
        sessionId={currentSessionId}
        sendingMessage={sendingMessage}
        stoppingReply={Boolean(
          pendingResponseTurnId
          && (
            cancellingTurnIds.includes(pendingResponseTurnId)
            || pendingTurnHistoryResolution?.safeToCommitHistory
            || isTerminalRunState(
              executionControlByTurnId[pendingResponseTurnId]?.state,
            )
          )
        )}
        onPrimaryAction={asEventHandler(async () => { voiceRecorderRef.current?.cancel(); await handleComposerPrimaryAction(); })}
        feedbackDraft={feedbackDraft}
        onReplyFeedbackScopeChange={setReplyFeedbackScope}
        onCancelFeedback={cancelFeedback}
        onConvertRecallFeedbackToNormal={convertRecallFeedbackToNormal}
        reasoningPreference={reasoningPreference}
        reasoningOptions={coreReasoning}
        fixedEffort={fixedReasoning?.effort}
        onReasoningPreferenceChange={handleReasoningPreferenceChange}
        imageInputRef={imageInputRef}
        fileInputRef={fileInputRef}
        onAttachmentInputChange={handleAttachmentInputChange}
        askAnswerSlot={activePendingAsk ? (
          <ComposerAskQuickReplies
            options={activePendingAsk.options}
            allowFreeText={activePendingAsk.allowFreeText}
            expiresAtMs={activePendingAsk.expiresAtMs}
            onPick={handleAskQuickReplyPicked}
          />
        ) : !feedbackDraft
          && !waitingForReply
          && activeFirstContextQuestion ? (
          <FirstContextContinuationCard
            mode="question"
            question={activeFirstContextQuestion.questionText}
            onDismiss={handleDismissFirstContext}
            onChangeQuestion={handleChangeFirstContextQuestion}
          />
        ) : !feedbackDraft
          && !firstChatSourceHandoff
          && firstContextSelection?.mode !== 'dismissed'
          && canOfferFirstContextContinuation(messages, waitingForReply) ? (
          <FirstContextContinuationCard
            mode="offer"
            alternative={userMessageCount === 1 && currentSessionId ? (
              <FirstContextSourceOffer key={currentSessionId} onConnected={handleSourceConnected} />
            ) : null}
            onContinue={handleContinueFirstContext}
            onDismiss={handleDismissFirstContext}
          />
        ) : !feedbackDraft
          && !waitingForReply
          && firstChatSourceHandoff !== null
          && userMessageCount < 2 ? (
          <FirstContextSourcePreview
            handoff={firstChatSourceHandoff}
            onAsk={(question) => {
              handleInputChangeWithMentions(inputValue.trim() ? `${inputValue}\n${question}` : question);
              composerTextareaRef.current?.focus();
            }}
            onDismiss={handleDismissSourceHandoff}
          />
        ) : undefined}
        pickerSlot={
          feedbackDraft || activePendingAsk || activeFirstContextQuestion
            ? undefined
            : (
          <>
            <ComposerMentionPicker
              open={mentions.state.open}
              query={mentions.state.open ? mentions.state.query : ''}
              items={mentions.items}
              activeIndex={mentions.state.open ? mentions.state.activeIndex : 0}
              loading={mentions.loading}
              error={mentions.error}
              onSelect={mentions.select}
              onActiveIndexChange={mentions.setActiveIndex}
            />
            <ComposerSlashPicker
              open={commands.state.open}
              query={commands.state.open ? commands.state.query : ''}
              items={commands.items}
              activeIndex={commands.state.open ? commands.state.activeIndex : 0}
              loading={commands.loading}
              error={commands.error}
              onSelect={commands.select}
              onActiveIndexChange={commands.setActiveIndex}
            />
          </>
        )}
      />

      <ToolArgsDialog
        open={toolDialogDescriptor !== null}
        descriptor={toolDialogDescriptor}
        onClose={() => setToolDialogDescriptor(null)}
        onRun={handleRunTool}
      />

      <SkillArgsDialog
        open={skillDialogDescriptor !== null}
        descriptor={skillDialogDescriptor}
        onClose={() => setSkillDialogDescriptor(null)}
        onSubmit={runSkillExpansion}
      />

      <ChatClearHistoryDialog
        open={clearHistorySessionId !== null}
        loading={clearHistoryLoading}
        error={clearHistoryError}
        onOpenChange={(open) => {
          if (!open) {
            setClearHistorySessionId(null);
            setClearHistoryError(null);
          }
        }}
        onConfirm={() => void handleConfirmClearHistory()}
      />

      <ChatPageOverlays
        drawerOpen={drawerOpen}
        historyImagePreview={historyImagePreview}
        loadingTrace={loadingTrace}
        onCloseHistoryImagePreview={() => setHistoryImagePreview(null)}
        onCloseTraceDrawer={closeTraceDrawer}
        traceSnapshot={traceSnapshot}
        traceFailed={traceFailed}
      />
    </div>
    </TTSChatProvider>
  );
};

export default ChatPage;
