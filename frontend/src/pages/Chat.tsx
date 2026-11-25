import { asEventHandler } from '@/utils/as-event-handler';
import { getErrorMessage } from '@/utils/error-handler';
import { reportStartupMilestone } from '@/runtime/startup-diagnostics';
/**
 * Chat page - desktop-focused conversation workspace
 */
import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { motion, useReducedMotion } from 'framer-motion';
import { useChatComposerController } from '@/hooks/useChatComposerController';
import { ComposerDeliveryControl } from '@/components/chat/ComposerDeliveryControl';
import { SuggestedChatDraft } from '@/components/chat/SuggestedChatDraft';
import { QuietThoughtSuggestion } from '@/components/chat/QuietThoughtSuggestion';
import type { PendingAskAnswerPayload } from '@/hooks/useChatSendMessage';
import { useChatMessageOverlays } from '@/hooks/useChatMessageOverlays';
import { useChatMessageMutations } from '@/hooks/useChatMessageMutations';
import { useChatRealtimeEffects } from '@/hooks/useChatRealtimeEffects';
import { useChatSessionLifecycle } from '@/hooks/useChatSessionLifecycle';
import { useChatTraceDrawer } from '@/hooks/useChatTraceDrawer';
import { useChatExecutionControls } from '@/hooks/useChatExecutionControls';
import { useChatInlineSkillSend } from '@/hooks/useChatInlineSkillSend';
import { useChatDestructiveCleanupEvents } from '@/hooks/useChatDestructiveCleanupEvents';
import { useConversationStore } from '@/stores';
import { useContextUsageStore } from '@/stores/context-usage';
import { useDelegationsStore } from '@/stores/delegations-store';
import { ComposerVoiceRecorder, type ComposerVoiceRecorderHandle } from '@/components/chat/ComposerVoiceRecorder';
import { ChatComposerPane } from '@/components/chat/ChatComposerPane';
import { ChatClearHistoryDialog } from '@/components/chat/ChatClearHistoryDialog';
import { SystemSuggestionTopBar } from '@/components/chat/SystemSuggestionTopBar';
import { SystemSuggestionSideCard } from '@/components/chat/SystemSuggestionSideCard';
import { useSystemSuggestions } from '@/hooks/useSystemSuggestions';
import type { SuggestionProposal } from '@/api/modules/systemSuggestions';
import { ComposerAskQuickReplies } from '@/components/chat/ComposerAskQuickReplies';
import { FirstContextMemoryPreview } from '@/components/chat/FirstContextMemoryPreview';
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
import {
  useChatComposerCommands,
  type SlashInternalAction,
} from '@/hooks/useChatComposerCommands';
import { commandsApi, messagesApi, type CommandDescriptor, type SkillCommandDescriptor } from '@/api';
import { DEFAULT_USER_ID } from '@/constants';
import { APP_EVENTS, dispatchAppEvent } from '@/constants/events';
import {
  captureBrowserContentGeneration,
  isBrowserContentGenerationCurrent,
} from '@/lib/browserContentGeneration';
import {
  clearPersistedChatRetriesForSession,
  clearPersistedChatRetriesForTurn,
} from '@/hooks/chatRetryLifecycle';
import {
  activateRealtimeChatSession,
  retireRealtimeChatDelegations,
  retireRealtimeChatHistory,
  retireRealtimeChatMessageIds,
  retireRealtimeChatTurns,
} from '@/realtime/chat-projection-retirement';
import { toast } from 'sonner';
import {
  buildSystemSuggestionTriggerText,
  type ChatTimelineMessage,
} from '@/domain/chat/state';
import {
  applyReasoningModifier,
  type ReasoningPreference,
} from '@/domain/chat/reasoning';
import {
  answeredFirstContextQuestionIds,
  readFirstContextQuestionId,
  canOfferFirstContextContinuation,
  chooseAlternativeFirstContextQuestion,
  chooseNextFirstContextQuestion,
  clearFirstChatSourceHandoff,
  loadFirstChatSourceHandoff,
  loadFirstContextContinuationSelection,
  saveFirstContextContinuationSelection,
  type FirstChatSourceHandoff,
  type FirstContextContinuationSelection,
  type FirstContextQuestionContext,
} from '@/domain/chat/first-context';
import {
  ChatTurnAdmissionCoordinator,
  type ExistingTurnAdmissionCheck,
  type RunWithChatTurnAdmission,
} from '@/hooks/chatTurnAdmission';
import {
  findLatestPendingResponseTurn,
  getNextRhythmPresentationAt,
  isTerminalRunState,
  messagesReadyForPresentation,
  resolvePendingTurnFromHistory,
} from '@/domain/chat/turn-completion';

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
type PendingAskComposerState = {
  requestId: string;
  sessionId: string;
  messageId: string | null;
  question: string;
  options: string[];
  allowFreeText: boolean;
  expiresAtMs: number | null;
};

const numberOrNull = (value: unknown): number | null => {
  if (value === null || value === undefined || value === '') {
    return null;
  }
  const numeric = Number(value);
  return Number.isFinite(numeric) ? numeric : null;
};

const normalizeAskOptions = (value: unknown): string[] => (
  Array.isArray(value)
    ? value.map((item) => String(item || '').trim()).filter(Boolean)
    : []
);

const resolvePendingAskComposerState = (
  messages: ChatTimelineMessage[],
  currentSessionId: string | null,
  nowMs: number,
): PendingAskComposerState | null => {
  const sessionId = String(currentSessionId || '').trim();
  if (!sessionId) {
    return null;
  }
  for (const message of [...messages].reverse()) {
    if (message.messageKind !== 'ask_request') {
      continue;
    }
    const payload = message.payload && typeof message.payload === 'object'
      ? message.payload as Record<string, unknown>
      : {};
    const payloadSessionId = String(payload.session_id || '').trim();
    if (payloadSessionId && payloadSessionId !== sessionId) {
      continue;
    }
    const status = String(payload.status || 'pending').trim().toLowerCase();
    if (status !== 'pending') {
      continue;
    }
    const expiresAtMs = numberOrNull(payload.expires_at_ms);
    if (expiresAtMs !== null && expiresAtMs <= nowMs) {
      continue;
    }
    const requestId = String(payload.ask_request_id || '').trim();
    if (!requestId) {
      continue;
    }
    const messageId = String(message.messageId || message.id || '').trim() || null;
    const question = String(payload.question || message.content || '').trim();
    return {
      requestId,
      sessionId,
      messageId,
      question,
      options: normalizeAskOptions(payload.options),
      allowFreeText: payload.allow_free_text !== false,
      expiresAtMs,
    };
  }
  return null;
};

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
  const [presentationNowMs, setPresentationNowMs] = useState(() => Date.now());
  const [pendingAskNowMs, setPendingAskNowMs] = useState(() => Date.now());
  const nextRhythmPresentationAt = useMemo(
    () => getNextRhythmPresentationAt(storedMessages, presentationNowMs),
    [presentationNowMs, storedMessages],
  );
  const messages = useMemo(
    () => messagesReadyForPresentation(storedMessages, presentationNowMs),
    [presentationNowMs, storedMessages],
  );
  const [firstContextSelectionState, setFirstContextSelectionState] = useState<{
    sessionId: string | null;
    selection: FirstContextContinuationSelection | null;
  }>(() => ({
    sessionId: currentSessionId,
    selection: loadFirstContextContinuationSelection(currentSessionId),
  }));
  const [firstChatSourceHandoff, setFirstChatSourceHandoff] = useState<FirstChatSourceHandoff | null>(
    () => loadFirstChatSourceHandoff(),
  );
  const userMessageCount = useMemo(
    () => messages.filter((message) => message.role === 'user').length,
    [messages],
  );
  const handleDismissSourceHandoff = React.useCallback(() => {
    clearFirstChatSourceHandoff();
    setFirstChatSourceHandoff(null);
  }, []);

  useEffect(() => {
    setFirstChatSourceHandoff(loadFirstChatSourceHandoff());
  }, [currentSessionId]);

  useEffect(() => {
    const handleClear = () => {
      clearFirstChatSourceHandoff();
      setFirstChatSourceHandoff(null);
    };
    window.addEventListener(APP_EVENTS.MEMORY_CLEAR_STARTED, handleClear);
    return () => {
      window.removeEventListener(APP_EVENTS.MEMORY_CLEAR_STARTED, handleClear);
    };
  }, []);

  useEffect(() => {
    if (firstChatSourceHandoff && userMessageCount >= 2) {
      clearFirstChatSourceHandoff();
      setFirstChatSourceHandoff(null);
    }
  }, [firstChatSourceHandoff, userMessageCount]);
  const firstContextSelection = (
    firstContextSelectionState.sessionId === currentSessionId
      ? firstContextSelectionState.selection
      : null
  );
  const answeredFirstContextQuestions = useMemo(
    () => answeredFirstContextQuestionIds(messages),
    [messages],
  );
  const activeFirstContextQuestion = useMemo<FirstContextQuestionContext | null>(() => {
    if (
      firstContextSelection?.mode !== 'active'
      || answeredFirstContextQuestions.includes(firstContextSelection.questionId)
    ) {
      return null;
    }
    return {
      questionId: firstContextSelection.questionId,
      questionText: tOnboarding(
        `firstContext.story.questions.${firstContextSelection.questionId}`,
      ),
    };
  }, [answeredFirstContextQuestions, firstContextSelection, tOnboarding]);

  useEffect(() => {
    setFirstContextSelectionState({
      sessionId: currentSessionId,
      selection: loadFirstContextContinuationSelection(currentSessionId),
    });
  }, [currentSessionId]);

  useEffect(() => {
    if (
      !currentSessionId
      || firstContextSelection?.mode !== 'active'
      || !answeredFirstContextQuestions.includes(firstContextSelection.questionId)
    ) {
      return;
    }
    saveFirstContextContinuationSelection(currentSessionId, null);
    setFirstContextSelectionState({
      sessionId: currentSessionId,
      selection: null,
    });
  }, [
    answeredFirstContextQuestions,
    currentSessionId,
    firstContextSelection,
  ]);
  const appendPendingTurnToStore = useConversationStore((state) => state.appendPendingTurn);
  const upsertMessage = useConversationStore((state) => state.upsertMessage);
  const applyMessageLabel = useConversationStore((state) => state.applyMessageLabel);
  const removeMessage = useConversationStore((state) => state.removeMessage);
  const clearSessionHistory = useConversationStore((state) => state.clearSessionHistory);
  const resetConversation = useConversationStore((state) => state.reset);

  const [historyImagePreview, setHistoryImagePreview] = useState<HistoryImagePreview | null>(null);
  const timelineScrollRef = useRef<HTMLDivElement>(null);
  const timelineContentRef = useRef<HTMLDivElement>(null);
  const lastTimelineScrollKeyRef = useRef<string | null>(null);
  const wasAtTimelineBottomRef = useRef(true);
  const historyScrollAnchorRef = useRef<{ sessionId: string | null; row: HTMLElement; offset: number } | null>(null);
  const appendPendingTurn = React.useCallback<typeof appendPendingTurnToStore>((payload) => {
    if (payload.sessionId === useConversationStore.getState().currentSessionId) {
      wasAtTimelineBottomRef.current = true;
      historyScrollAnchorRef.current = null;
    }
    appendPendingTurnToStore(payload);
  }, [appendPendingTurnToStore]);

  useEffect(() => {
    setPresentationNowMs(Date.now());
  }, [currentSessionId]);

  useEffect(() => {
    if (nextRhythmPresentationAt === null) {
      return;
    }
    const delayMs = Math.max(1, nextRhythmPresentationAt - Date.now() + 1);
    const timer = window.setTimeout(() => {
      setPresentationNowMs(Date.now());
    }, delayMs);
    return () => window.clearTimeout(timer);
  }, [nextRhythmPresentationAt]);

  const {
    loadingTrace,
    summaries,
    snapshots,
    drawerOpen,
    activeTurnId,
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
    for (let index = messages.length - 1; index >= 0; index -= 1) {
      const turnId = String(messages[index]?.turnId || '').trim();
      if (
        turnId
        && executionControlByTurnId[turnId]?.state === 'running'
      ) {
        return turnId;
      }
    }
    return null;
  }, [executionControlByTurnId, messages]);

  const activePendingAsk = React.useMemo(
    () => resolvePendingAskComposerState(
      messages,
      currentSessionId,
      pendingAskNowMs,
    ),
    [currentSessionId, messages, pendingAskNowMs],
  );
  useEffect(() => {
    setPendingAskNowMs(Date.now());
  }, [currentSessionId, messages]);
  useEffect(() => {
    const expiresAtMs = activePendingAsk?.expiresAtMs;
    if (expiresAtMs === null || expiresAtMs === undefined) {
      return undefined;
    }
    const timeout = window.setTimeout(
      () => setPendingAskNowMs(Date.now()),
      Math.max(1, expiresAtMs - Date.now() + 1),
    );
    return () => window.clearTimeout(timeout);
  }, [activePendingAsk?.expiresAtMs]);

  const handleAskAnswerSent = React.useCallback((answerPayload: PendingAskAnswerPayload) => {
    const state = useConversationStore.getState();
    const sessionMessages = state.messagesBySession[answerPayload.sessionId] || [];
    const askMessage = sessionMessages.find((message) => {
      const messageId = String(message.messageId || message.id || '').trim();
      return messageId === answerPayload.messageId;
    }) || null;
    const askMessageId = answerPayload.messageId || `ask:${answerPayload.requestId}`;
    const askQuestion = String(askMessage?.content || answerPayload.question || '').trim();
    const askPayload = askMessage?.payload && typeof askMessage.payload === 'object'
      ? askMessage.payload as Record<string, unknown>
      : {};

    upsertMessage(answerPayload.sessionId, askMessage ? {
      ...askMessage,
      payload: {
        ...askPayload,
        status: 'answered',
        answer: answerPayload.answer,
        answered_at_ms: answerPayload.timestamp,
      },
    } : {
      id: askMessageId,
      messageId: askMessageId,
      role: 'assistant',
      kind: 'assistant',
      messageKind: 'ask_request',
      content: askQuestion,
      timestamp: Math.max(0, answerPayload.timestamp - 1),
      payload: {
        ask_request_id: answerPayload.requestId,
        session_id: answerPayload.sessionId,
        status: 'answered',
        question: askQuestion,
        answer: answerPayload.answer,
        answered_at_ms: answerPayload.timestamp,
      },
    });

    upsertMessage(answerPayload.sessionId, {
      id: `ask-response:${answerPayload.requestId}`,
      messageId: `ask-response:${answerPayload.requestId}`,
      role: 'user',
      kind: 'user',
      messageKind: 'ask_response',
      content: answerPayload.answer,
      timestamp: answerPayload.timestamp,
      replyTo: askQuestion ? {
        messageId: askMessageId,
        role: 'assistant',
        messageKind: 'ask_request',
        contentExcerpt: askQuestion.length > 140 ? `${askQuestion.slice(0, 137)}...` : askQuestion,
      } : null,
      payload: {
        ask_request_id: answerPayload.requestId,
        session_id: answerPayload.sessionId,
        answer: answerPayload.answer,
      },
      traceDisplayMode: null,
      allowTraceCollapse: false,
    });
  }, [upsertMessage]);


  const {
    labelPopoverState,
    labelPopoverDraft,
    messageContextMenu,
    labelPopoverRef,
    messageContextMenuRef,
    closeLabelPopover,
    closeMessageContextMenu,
    openLabelPopover,
    openMessageContextMenu,
    handleLabelDraftChange,
    handleLabelDraftCompositionStart,
    handleLabelDraftCompositionEnd,
  } = useChatMessageOverlays(currentSessionId);

  const inlineSkillReconciliationRef = useRef<(
    sessionId: string,
    excludedRetryKey?: string,
  ) => Promise<ExistingTurnAdmissionCheck>>(async () => ({
    kind: 'unconfirmed',
  }));
  const reconcileInlineSkillBeforeComposerTurn = React.useCallback((
    sessionId: string,
    excludedRetryKey?: string,
  ) => inlineSkillReconciliationRef.current(
    sessionId,
    excludedRetryKey,
  ), []);
  const turnAdmissionCoordinatorRef = useRef<ChatTurnAdmissionCoordinator | null>(
    null,
  );
  if (!turnAdmissionCoordinatorRef.current) {
    turnAdmissionCoordinatorRef.current = new ChatTurnAdmissionCoordinator();
  }
  const ensureAdmissionHistoryReady = React.useCallback(async (
    sessionId: string,
  ): Promise<boolean> => {
    const historyState = await ensureSessionHistoryReady(sessionId);
    if (!historyState.loaded) {
      return false;
    }
    const pendingTurnId = findLatestPendingResponseTurn(
      historyState.messages,
      Date.now(),
    );
    if (pendingTurnId) {
      turnAdmissionCoordinatorRef.current!.markPendingTurn(
        sessionId,
        pendingTurnId,
      );
      return true;
    }
    const trackedTurnId = turnAdmissionCoordinatorRef.current!
      .getPendingTurnId(sessionId);
    if (
      trackedTurnId
      && resolvePendingTurnFromHistory(
        historyState.messages,
        trackedTurnId,
        Date.now(),
        { resolveMissing: false },
      ).resolved
    ) {
      turnAdmissionCoordinatorRef.current!.clearPendingTurn(
        sessionId,
        trackedTurnId,
      );
    }
    return true;
  }, [ensureSessionHistoryReady]);
  const runWithTurnAdmission = React.useCallback<RunWithChatTurnAdmission>(
    (sessionId, kind, operation) => (
      turnAdmissionCoordinatorRef.current!.run(
        sessionId,
        kind,
        ensureAdmissionHistoryReady,
        operation,
      )
    ),
    [ensureAdmissionHistoryReady],
  );
  const markAdmissionPendingTurn = React.useCallback((
    sessionId: string,
    turnId: string,
  ) => {
    turnAdmissionCoordinatorRef.current!.markPendingTurn(
      sessionId,
      turnId,
    );
  }, []);
  const clearAdmissionPendingTurn = React.useCallback((
    sessionId: string,
    turnId?: string,
  ) => {
    turnAdmissionCoordinatorRef.current!.clearPendingTurn(
      sessionId,
      turnId,
    );
  }, []);
  useLayoutEffect(() => {
    turnAdmissionCoordinatorRef.current!.setInterjectionPolicy({
      loaded: interjectionSettingLoaded,
      allow: allowInterjection,
    });
  }, [allowInterjection, interjectionSettingLoaded]);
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
    recallFeedbackDraft,
    removeDraftAttachment,
    replyTarget,
    reasoningPreference,
    deliveryTargets,
    setDeliveryTargets,
    sendingMessage,
    setAttachmentMenuOpen,
    setInputValue,
    setReplyTarget,
    startRecallFeedback,
    cancelRecallFeedback,
    convertRecallFeedbackToNormal,
    waitingForReply,
  } = useChatComposerController({
    currentSessionId,
    currentWorkspacePath: currentSession?.workspace_path,
    allowInterjection,
    coreModelSupportsVision,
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
  }, [reconcileInlineSkillOperationsBeforeComposerTurn]);

  const getCurrentSessionId = React.useCallback(
    () => useConversationStore.getState().currentSessionId,
    [],
  );
  const clearAllAdmissionPendingTurns = React.useCallback(() => {
    turnAdmissionCoordinatorRef.current!.clearAllPendingTurns();
  }, []);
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

  const recoveredPendingResponseTurnId = useMemo(() => (
    allowInterjection
      ? null
      : findLatestPendingResponseTurn(storedMessages, presentationNowMs)
  ), [allowInterjection, presentationNowMs, storedMessages]);

  useLayoutEffect(() => {
    if (!currentSessionId || !recoveredPendingResponseTurnId) {
      return;
    }
    trackPendingResponseTurn(currentSessionId, recoveredPendingResponseTurnId);
  }, [
    currentSessionId,
    recoveredPendingResponseTurnId,
    trackPendingResponseTurn,
  ]);

  const pendingTurnHistoryResolution = useMemo(() => (
    currentSessionId && pendingResponseTurnId
      ? resolvePendingTurnFromHistory(
        storedMessages,
        pendingResponseTurnId,
        presentationNowMs,
        { resolveMissing: false },
      )
      : null
  ), [
    currentSessionId,
    pendingResponseTurnId,
    presentationNowMs,
    storedMessages,
  ]);

  useEffect(() => {
    if (
      !currentSessionId
      || !pendingResponseTurnId
      || !pendingTurnHistoryResolution?.resolved
    ) {
      return;
    }
    clearPendingResponseTurn({
      sessionId: currentSessionId,
      turnId: pendingResponseTurnId,
    });
  }, [
    clearPendingResponseTurn,
    currentSessionId,
    pendingResponseTurnId,
    pendingTurnHistoryResolution,
  ]);

  const composerTextareaRef = useRef<HTMLTextAreaElement | null>(null);

  // System suggestions: fire after each completed user→assistant turn.
  const triggerText = useMemo(() => buildSystemSuggestionTriggerText(messages), [messages]);
  const suggestionLocale: 'zh' | 'en' = (i18n.language === 'zh-CN' || i18n.language === 'zh') ? 'zh' : 'en';
  const { proposals: systemSuggestions, dismiss: dismissSystemSuggestion } = useSystemSuggestions({
    triggerText,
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

  const [toolDialogDescriptor, setToolDialogDescriptor] = useState<CommandDescriptor | null>(null);
  const [skillDialogDescriptor, setSkillDialogDescriptor] = useState<SkillCommandDescriptor | null>(null);
  const [clearHistorySessionId, setClearHistorySessionId] = useState<string | null>(null);
  const [clearHistoryLoading, setClearHistoryLoading] = useState(false);
  const [clearHistoryError, setClearHistoryError] = useState<string | null>(null);
  const clearHistoryInFlightRef = useRef(false);

  const handleConfirmClearHistory = React.useCallback(async () => {
    const targetSessionId = String(clearHistorySessionId || '').trim();
    if (!targetSessionId || clearHistoryInFlightRef.current) return;

    const contentGeneration = captureBrowserContentGeneration();
    const operationIsCurrent = () => (
      isBrowserContentGenerationCurrent(contentGeneration)
    );
    clearHistoryInFlightRef.current = true;
    setClearHistoryLoading(true);
    setClearHistoryError(null);
    let cleanupPending = false;
    try {
      const admission = await turnAdmissionCoordinatorRef.current!.runExclusive(
        targetSessionId,
        async () => {
          const result = await messagesApi.clearHistory(
            DEFAULT_USER_ID,
            targetSessionId,
          );
          if (!operationIsCurrent()) {
            return;
          }
          if (!result.success) {
            throw new Error('Clear history request was not completed');
          }
          if (String(result.session_id || '').trim() !== targetSessionId) {
            throw new Error('Clear history request returned another session');
          }
          cleanupPending = result.cleanup_pending;
          retireRealtimeChatMessageIds(
            targetSessionId,
            result.cleared_message_ids,
          );
          retireRealtimeChatTurns(
            targetSessionId,
            result.cleared_turn_ids,
          );
          retireRealtimeChatHistory(
            targetSessionId,
            useConversationStore.getState().messagesBySession[targetSessionId] || [],
          );
          useContextUsageStore.getState().clear(targetSessionId);
          retireRealtimeChatDelegations(
            targetSessionId,
            Object.keys(
              useDelegationsStore.getState().delegationsBySession[targetSessionId]
              || {},
            ),
          );
          useDelegationsStore.getState().clearSession(targetSessionId);
          clearSessionHistory(targetSessionId);
          clearSessionLifecycleState(targetSessionId);
          clearPersistedChatRetriesForSession(targetSessionId);
          clearRetryableSendsForSession(targetSessionId);
          clearInlineSkillRetriesForSession(targetSessionId);
          clearPendingResponseTurn({ sessionId: targetSessionId });
          if (currentSessionId === targetSessionId) {
            clearHistoryBoundDraftState();
            resetTraceDrawer();
          }
          dispatchAppEvent.chatHistoryCleared(targetSessionId);
        },
      );
      if (!operationIsCurrent()) {
        return;
      }
      if (!admission.entered) {
        throw new Error('Clear history admission was not completed');
      }
      setClearHistorySessionId(null);
      if (cleanupPending) {
        toast.warning(t('chat.clearHistoryDialog.cleanupPending'));
      } else {
        toast.success(t('chat.clearHistoryDialog.success'));
      }
    } catch {
      if (operationIsCurrent()) {
        const message = t('chat.clearHistoryDialog.error');
        setClearHistoryError(message);
        toast.error(message);
      }
    } finally {
      clearHistoryInFlightRef.current = false;
      setClearHistoryLoading(false);
    }
  }, [
    clearHistorySessionId,
    clearPendingResponseTurn,
    clearInlineSkillRetriesForSession,
    clearRetryableSendsForSession,
    clearSessionLifecycleState,
    clearSessionHistory,
    clearHistoryBoundDraftState,
    currentSessionId,
    resetTraceDrawer,
    t,
  ]);

  const handleInternalCommand = React.useCallback(
    async (action: SlashInternalAction) => {
      const contentGeneration = captureBrowserContentGeneration();
      const operationIsCurrent = () => (
        isBrowserContentGenerationCurrent(contentGeneration)
      );
      try {
        if (action === 'clear') {
          if (!currentSessionId) {
            toast.warning(t('chat.sessionRequired'));
            return;
          }
          setClearHistoryError(null);
          setClearHistorySessionId(currentSessionId);
          return;
        }
        if (action === 'new-session') {
          const created = await messagesApi.createNewSession(DEFAULT_USER_ID);
          if (!operationIsCurrent()) {
            return;
          }
          const newId = created?.session_id ?? null;
          if (newId) {
            activateRealtimeChatSession(newId);
            setCurrentSessionId(String(newId));
            toast.success(t('chat.sessionSwitched'));
          }
          return;
        }
        if (action === 'cancel') {
          if (!allowInterjection || !activeCancelableTurnId) {
            return;
          }
          await requestRunCancel(activeCancelableTurnId);
          return;
        }
        if (action === 'help') {
          const list = await commandsApi.list();
          if (!operationIsCurrent()) {
            return;
          }
          const lines = list
            .filter((command) => (
              (command.visibility ?? 'composer') === 'composer'
              && (
                command.name !== 'cancel'
                || (allowInterjection && Boolean(activeCancelableTurnId))
              )
            ))
            .map((command) => `/${command.name} — ${command.description}`)
            .join('\n');
          toast.message('Commands', {
            description: lines || t('chat.commands.empty', { defaultValue: 'No matching commands.' }),
          });
        }
      } catch (exc) {
        if (operationIsCurrent()) {
          toast.error(getErrorMessage(exc) ?? String(exc));
        }
      }
    },
    [
      activeCancelableTurnId,
      allowInterjection,
      currentSessionId,
      requestRunCancel,
      setCurrentSessionId,
      t,
    ],
  );

  const handleToolPicked = React.useCallback((descriptor: CommandDescriptor) => {
    setToolDialogDescriptor(descriptor);
  }, []);

  const handleSkillPicked = React.useCallback(
    async (descriptor: SkillCommandDescriptor) => {
      // If the skill declares no argument_hint, expand immediately and submit.
      // Otherwise open a small dialog so the user can fill them in.
      if (!descriptor.argument_hint) {
        try {
          const outcome = await runSkillExpansion(descriptor, '');
          if (outcome.kind === 'not_sent') {
            toast.warning(outcome.message);
          }
        } catch (exc) {
          toast.error(getErrorMessage(exc) ?? String(exc));
        }
      } else {
        setSkillDialogDescriptor(descriptor);
      }
    },
    [runSkillExpansion],
  );

  const handleRunTool = React.useCallback(
    async (descriptor: CommandDescriptor, args: Record<string, unknown>, invocationText: string) => {
      if (!currentSessionId) {
        throw new Error(t('chat.sessionRequired'));
      }
      const result = await commandsApi.run({
        user_id: DEFAULT_USER_ID,
        session_id: currentSessionId,
        tool_name: descriptor.name,
        arguments: args,
        invocation_text: invocationText,
        workspace_path: currentSession?.workspace_path ?? null,
      });
      if (!result.success && result.error) {
        toast.error(result.error);
      }
    },
    [currentSession?.workspace_path, currentSessionId, t],
  );

  const commands = useChatComposerCommands({
    setInputValue,
    textareaRef: composerTextareaRef,
    allowInlineSkills: !activePendingAsk && !activeFirstContextQuestion,
    allowMessageModifiers: !activePendingAsk && !recallFeedbackDraft,
    allowCancelAction: allowInterjection && Boolean(activeCancelableTurnId),
    onPickInternal: handleInternalCommand,
    onPickTool: handleToolPicked,
    onPickSkill: asEventHandler(handleSkillPicked),
  });

  const handleInputChangeWithMentions = React.useCallback(
    (next: string) => {
      setInputValue(next);
      if (recallFeedbackDraft) {
        return;
      }
      mentions.onValueChange(next);
      commands.onValueChange(next);
    },
    [commands, mentions, recallFeedbackDraft, setInputValue],
  );

  const handleReasoningPreferenceChange = React.useCallback((
    preference: ReasoningPreference,
  ) => {
    const nextValue = applyReasoningModifier(inputValue, preference);
    setInputValue(nextValue);
    window.requestAnimationFrame(() => {
      const textarea = composerTextareaRef.current;
      textarea?.focus();
      textarea?.setSelectionRange(nextValue.length, nextValue.length);
    });
  }, [inputValue, setInputValue]);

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

  const updateFirstContextSelection = React.useCallback((
    selection: FirstContextContinuationSelection | null,
  ) => {
    saveFirstContextContinuationSelection(currentSessionId, selection);
    setFirstContextSelectionState({
      sessionId: currentSessionId,
      selection,
    });
  }, [currentSessionId]);

  const handleContinueFirstContext = React.useCallback(() => {
    if (!currentSessionId) {
      return;
    }
    const questionId = chooseNextFirstContextQuestion(
      currentSessionId,
      answeredFirstContextQuestions,
    );
    if (!questionId) {
      updateFirstContextSelection({ mode: 'dismissed' });
      return;
    }
    setReplyTarget(null);
    setAttachmentMenuOpen(false);
    updateFirstContextSelection({
      mode: 'active',
      questionId,
      seenQuestionIds: [questionId],
    });
    window.requestAnimationFrame(() => composerTextareaRef.current?.focus());
  }, [
    answeredFirstContextQuestions,
    currentSessionId,
    setAttachmentMenuOpen,
    setReplyTarget,
    updateFirstContextSelection,
  ]);

  const handleChangeFirstContextQuestion = React.useCallback(() => {
    if (!currentSessionId || !activeFirstContextQuestion) {
      return;
    }
    const seenQuestionIds = firstContextSelection?.mode === 'active'
      ? firstContextSelection.seenQuestionIds
      : [activeFirstContextQuestion.questionId];
    const questionId = chooseAlternativeFirstContextQuestion(
      activeFirstContextQuestion.questionId,
      currentSessionId,
      answeredFirstContextQuestions,
      seenQuestionIds,
    );
    const startsNewCycle = seenQuestionIds.includes(questionId);
    updateFirstContextSelection({
      mode: 'active',
      questionId,
      seenQuestionIds: startsNewCycle
        ? Array.from(new Set([activeFirstContextQuestion.questionId, questionId]))
        : [...seenQuestionIds, questionId],
    });
    window.requestAnimationFrame(() => composerTextareaRef.current?.focus());
  }, [
    activeFirstContextQuestion,
    answeredFirstContextQuestions,
    currentSessionId,
    firstContextSelection,
    updateFirstContextSelection,
  ]);

  const handleDismissFirstContext = React.useCallback(() => {
    updateFirstContextSelection({ mode: 'dismissed' });
    window.requestAnimationFrame(() => composerTextareaRef.current?.focus());
  }, [updateFirstContextSelection]);

  const handleKeyDownWithMentions = React.useCallback(
    (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
      if (recallFeedbackDraft) {
        handleComposerKeyDown(event);
        return;
      }
      if (mentions.onKeyDown(event)) return;
      if (commands.onKeyDown(event)) return;
      handleComposerKeyDown(event);
    },
    [commands, handleComposerKeyDown, mentions, recallFeedbackDraft],
  );

  const lastMessage = messages.length > 0 ? messages[messages.length - 1] : null;
  const lastReasoningFootprint = (lastMessage?.reasoning || [])
    .map((item) => `${item.source}:${item.content.length}`)
    .join('|');
  const lastToolFootprint = (lastMessage?.toolCalls || [])
    .map((item) => `${item.toolCallId || ''}:${item.status}:${item.toolArgsText?.length || 0}`)
    .join('|');
  const timelineScrollKey = [
    currentSessionId || 'none',
    messages.length,
    lastMessage?.id || 'empty',
    lastMessage?.messageId || '',
    lastMessage?.messageKind || '',
    lastMessage?.role || '',
    lastMessage?.kind || '',
    lastMessage?.content?.length || 0,
    lastMessage?.streaming ? 'streaming' : 'settled',
    waitingForReply ? 'waiting' : 'ready',
    lastReasoningFootprint,
    lastToolFootprint,
  ].join('::');

  const previousScrollSessionRef = useRef(currentSessionId);
  const handleLoadOlderHistory = React.useCallback(async () => {
    if (loadingOlderHistory) return;
    const timeline = timelineScrollRef.current;
    if (timeline) {
      const viewport = timeline.getBoundingClientRect();
      const row = Array.from(timeline.querySelectorAll<HTMLElement>('[data-chat-history-row]'))
        .find((element) => {
          const bounds = element.getBoundingClientRect();
          return bounds.bottom > viewport.top && bounds.top < viewport.bottom;
        });
      historyScrollAnchorRef.current = row
        ? { sessionId: currentSessionId, row, offset: row.getBoundingClientRect().top - viewport.top }
        : null;
      wasAtTimelineBottomRef.current = false;
    }
    await loadOlderHistory();
  }, [currentSessionId, loadingOlderHistory, loadOlderHistory]);

  useLayoutEffect(() => {
    const anchor = historyScrollAnchorRef.current;
    if (anchor?.sessionId !== currentSessionId) historyScrollAnchorRef.current = null;
    if (!anchor || anchor.sessionId !== currentSessionId || loadingOlderHistory) return;
    const timeline = timelineScrollRef.current;
    historyScrollAnchorRef.current = null;
    if (timeline?.contains(anchor.row)) {
      // Follow the visible row, independent of replies growing below it.
      const offset = anchor.row.getBoundingClientRect().top - timeline.getBoundingClientRect().top;
      timeline.scrollTop += offset - anchor.offset;
    }
  }, [currentSessionId, loadingOlderHistory, messages]);

  useEffect(() => {
    const timeline = timelineScrollRef.current;
    if (!timeline) return;
    const STICKY_THRESHOLD = 32;
    const updateStickiness = () => {
      const distanceFromBottom = timeline.scrollHeight - timeline.scrollTop - timeline.clientHeight;
      wasAtTimelineBottomRef.current = distanceFromBottom <= STICKY_THRESHOLD;
    };
    updateStickiness();
    const handleScroll = () => {
      historyScrollAnchorRef.current = null;
      updateStickiness();
    };
    timeline.addEventListener('scroll', handleScroll, { passive: true });
    return () => {
      timeline.removeEventListener('scroll', handleScroll);
    };
  }, []);

  useLayoutEffect(() => {
    if (lastTimelineScrollKeyRef.current === timelineScrollKey) {
      return;
    }
    lastTimelineScrollKeyRef.current = timelineScrollKey;
    const sessionChanged = previousScrollSessionRef.current !== currentSessionId;
    previousScrollSessionRef.current = currentSessionId;
    if (!sessionChanged && (!wasAtTimelineBottomRef.current || historyScrollAnchorRef.current)) return;
    const timeline = timelineScrollRef.current;
    if (!timeline) {
      return;
    }
    // Smooth scrolling emits intermediate positions that look like the reader scrolled away.
    timeline.scrollTop = timeline.scrollHeight;
    wasAtTimelineBottomRef.current = true;
  }, [currentSessionId, timelineScrollKey]);

  useEffect(() => {
    const timeline = timelineScrollRef.current;
    if (!timeline || typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(() => {
      if (!wasAtTimelineBottomRef.current) return;
      timeline.scrollTop = timeline.scrollHeight;
    });
    observer.observe(timeline);
    if (timelineContentRef.current) observer.observe(timelineContentRef.current);
    return () => {
      observer.disconnect();
    };
  }, []);

  useLayoutEffect(() => {
    const timeline = timelineScrollRef.current;
    if (!timeline) return;
    if (!wasAtTimelineBottomRef.current) return;
    timeline.scrollTop = timeline.scrollHeight;
  }, [inputValue]);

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
    handleCopyMessage,
  } = useChatMessageMutations({
    currentSessionId,
    activeLabelMessageId: labelPopoverState?.messageId || null,
    applyMessageLabel,
    removeMessage,
    clearRetryableTurn,
    clearPendingResponseTurn,
    clearComposerReferenceToMessage,
    closeLabelPopover,
    closeMessageContextMenu,
    normalizeCopyText: toPlainText,
    translate: t,
  });

  return (
    <TTSChatProvider sessionId={currentSessionId} messages={messages} submittedTurns={submittedResponseTurnsBySession}>
    <motion.div
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      transition={{ duration: 0.15 }}
      className="relative flex h-full min-h-0 flex-col bg-[hsl(var(--app-chrome-surface))] px-4 pb-4 pt-3"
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
        messages={messages}
        assistantName={aiName}
        assistantAvatar={aiAvatar}
        assistantPersonas={assistantPersonas}
        currentSessionId={currentSessionId}
        shouldReduceMotion={reduceTimelineMotion}
        summaries={summaries}
        executionControlByTurnId={executionControlByTurnId}
        cancellingTurnIds={cancellingTurnIds}
        detachingTurnIds={detachingTurnIds}
        labelPopoverState={labelPopoverState}
        labelPopoverDraft={labelPopoverDraft}
        labelPopoverRef={labelPopoverRef}
        messageContextMenu={messageContextMenu}
        messageContextMenuRef={messageContextMenuRef}
        timelineRef={timelineScrollRef}
        timelineContentRef={timelineContentRef}
        waitingForReply={waitingForReply}
        historyReadState={historyReadState}
        loadingOlderHistory={loadingOlderHistory}
        onLoadOlderHistory={asEventHandler(handleLoadOlderHistory)}
        onSetReplyTarget={setReplyTarget}
        onOpenImagePreview={setHistoryImagePreview}
        onOpenTraceDrawer={openTraceDrawer}
        onRequestRunCancel={asEventHandler(requestRunCancel)}
        onRequestRunDetach={asEventHandler(requestRunDetach)}
        onCloseLabelPopover={closeLabelPopover}
        onCloseMessageContextMenu={closeMessageContextMenu}
        onOpenLabelPopover={openLabelPopover}
        onOpenMessageContextMenu={openMessageContextMenu}
        onApplyLabelToMessage={asEventHandler(applyLabelToMessage)}
        onLabelDraftChange={handleLabelDraftChange}
        onLabelDraftCompositionStart={handleLabelDraftCompositionStart}
        onLabelDraftCompositionEnd={handleLabelDraftCompositionEnd}
        onCopyMessage={asEventHandler(handleCopyMessage)}
        onDeleteMessage={asEventHandler(handleDeleteMessage)}
        recallFeedbackDisabled={Boolean(activePendingAsk)}
        onStartRecallFeedback={startRecallFeedback}
      />

      <QuietThoughtSuggestion busy={sendingMessage || waitingForReply || Boolean(inputValue || activePendingAsk || recallFeedbackDraft || activeFirstContextQuestion)} onDiscuss={setInputValue} />
      <SuggestedChatDraft disabled={sendingMessage || Boolean(activePendingAsk || recallFeedbackDraft || activeFirstContextQuestion)}
        onInsert={(text) => setInputValue(inputValue ? `${inputValue}\n${text}` : text)} />
      <ChatComposerPane
        deliverySlot={<ComposerDeliveryControl
          value={deliveryTargets}
          onChange={setDeliveryTargets}
          disabled={sendingMessage || Boolean(pendingResponseTurnId || activePendingAsk || recallFeedbackDraft || activeFirstContextQuestion)}
        />}
        voiceSlot={activePendingAsk && !activePendingAsk.allowFreeText ? null : <ComposerVoiceRecorder
          ref={voiceRecorderRef}
          scopeKey={`${currentSessionId ?? 'new'}:${activePendingAsk?.requestId ?? ''}:${recallFeedbackDraft ? 'feedback' : 'message'}:${activeFirstContextQuestion?.questionId ?? ''}`}
          draft={inputValue}
          textareaRef={composerTextareaRef}
          onInsert={handleInputChangeWithMentions}
          disabled={sendingMessage || waitingForReply || Boolean(activePendingAsk && !activePendingAsk.allowFreeText)}
        />}
        composerRef={composerRef}
        textareaRef={composerTextareaRef}
        replyTarget={
          recallFeedbackDraft || activePendingAsk || activeFirstContextQuestion
            ? null
            : replyTarget
        }
        onCancelReply={() => setReplyTarget(null)}
        attachments={recallFeedbackDraft ? [] : draftAttachments}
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
        onToggleAttachmentMenu={() => setAttachmentMenuOpen((open) => !open)}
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
        recallFeedbackDraft={recallFeedbackDraft}
        onCancelRecallFeedback={cancelRecallFeedback}
        onConvertRecallFeedbackToNormal={convertRecallFeedbackToNormal}
        reasoningPreference={reasoningPreference}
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
        ) : !recallFeedbackDraft
          && !waitingForReply
          && activeFirstContextQuestion ? (
          <FirstContextContinuationCard
            mode="question"
            question={activeFirstContextQuestion.questionText}
            onContinue={handleContinueFirstContext}
            onDismiss={handleDismissFirstContext}
            onChangeQuestion={handleChangeFirstContextQuestion}
          />
        ) : !recallFeedbackDraft
          && firstContextSelection?.mode !== 'dismissed'
          && canOfferFirstContextContinuation(messages, waitingForReply) ? (
          <div>
            {currentSessionId && <FirstContextMemoryPreview
              sessionId={currentSessionId}
              sourceMessageIds={messages.filter((message) => readFirstContextQuestionId(message)).map((message) => message.messageId ?? message.id)}
              onAsk={(question) => {
                handleInputChangeWithMentions(inputValue.trim() ? `${inputValue}\n${question}` : question);
                composerTextareaRef.current?.focus();
              }}
            />}
            <FirstContextContinuationCard
              mode="offer"
              onContinue={handleContinueFirstContext}
              onDismiss={handleDismissFirstContext}
            />
          </div>
        ) : !recallFeedbackDraft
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
          recallFeedbackDraft || activePendingAsk || activeFirstContextQuestion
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
        activeTurnId={activeTurnId}
        drawerOpen={drawerOpen}
        historyImagePreview={historyImagePreview}
        loadingTrace={loadingTrace}
        onCloseHistoryImagePreview={() => setHistoryImagePreview(null)}
        onCloseTraceDrawer={closeTraceDrawer}
        traceSnapshots={snapshots}
      />
    </motion.div>
    </TTSChatProvider>
  );

};

export default ChatPage;
