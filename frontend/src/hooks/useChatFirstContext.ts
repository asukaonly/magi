import React, { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { APP_EVENTS } from '@/constants/events';
import type { ChatTimelineMessage } from '@/domain/chat/state';
import {
  answeredFirstContextQuestionIds,
  chooseAlternativeFirstContextQuestion,
  chooseNextFirstContextQuestion,
  clearFirstChatSourceHandoff,
  loadFirstChatSourceHandoff,
  loadFirstContextContinuationSelection,
  saveFirstContextContinuationSelection,
  saveFirstChatSourceHandoff,
  type FirstChatHandoffSource,
  type FirstChatSourceHandoff,
  type FirstContextContinuationSelection,
  type FirstContextQuestionContext,
} from '@/domain/chat/first-context';

export function useChatFirstContext(
  currentSessionId: string | null,
  messages: ChatTimelineMessage[],
  composerTextareaRef: React.RefObject<HTMLTextAreaElement | null>,
) {
  const { t: tOnboarding } = useTranslation('onboarding');
  const [firstContextSelectionState, setFirstContextSelectionState] = useState<{
    sessionId: string | null;
    selection: FirstContextContinuationSelection | null;
  }>(() => ({
    sessionId: currentSessionId,
    selection: loadFirstContextContinuationSelection(currentSessionId),
  }));
  const [handoff, setFirstChatSourceHandoff] = useState<FirstChatSourceHandoff | null>(
    () => loadFirstChatSourceHandoff(),
  );
  const firstChatSourceHandoff = handoff?.sessionId && handoff.sessionId !== currentSessionId ? null : handoff;
  const userMessageCount = useMemo(
    () => messages.filter((message) => message.role === 'user').length,
    [messages],
  );
  const handleDismissSourceHandoff = React.useCallback(() => {
    clearFirstChatSourceHandoff();
    setFirstChatSourceHandoff(null);
  }, []);

  useEffect(() => {
    if (!handoff || handoff.sessionId || !currentSessionId) return;
    const bound = { ...handoff, sessionId: currentSessionId };
    saveFirstChatSourceHandoff(bound);
    setFirstChatSourceHandoff(bound);
  }, [currentSessionId, handoff]);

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
  const updateFirstContextSelection = React.useCallback((
    selection: FirstContextContinuationSelection | null,
  ) => {
    saveFirstContextContinuationSelection(currentSessionId, selection);
    setFirstContextSelectionState({
      sessionId: currentSessionId,
      selection,
    });
  }, [currentSessionId]);

  const continueFirstContext = React.useCallback((prepareComposer: () => void) => {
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
    prepareComposer();
    updateFirstContextSelection({
      mode: 'active',
      questionId,
      seenQuestionIds: [questionId],
    });
    window.requestAnimationFrame(() => composerTextareaRef.current?.focus());
  }, [
    answeredFirstContextQuestions,
    currentSessionId,
    composerTextareaRef,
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
    composerTextareaRef,
  ]);

  const handleSourceConnected = React.useCallback((source: FirstChatHandoffSource) => {
    if (!currentSessionId) return;
    const connected: FirstChatSourceHandoff = {
      sessionId: currentSessionId,
      kind: 'sources', sources: [source], historyPreparedCount: 0, createdAt: Date.now(),
    };
    updateFirstContextSelection({ mode: 'dismissed' });
    saveFirstChatSourceHandoff(connected);
    setFirstChatSourceHandoff(connected);
  }, [currentSessionId, updateFirstContextSelection]);

  const handleDismissFirstContext = React.useCallback(() => {
    updateFirstContextSelection({ mode: 'dismissed' });
    window.requestAnimationFrame(() => composerTextareaRef.current?.focus());
  }, [composerTextareaRef, updateFirstContextSelection]);
  return {
    activeFirstContextQuestion, firstContextSelection, firstChatSourceHandoff, userMessageCount,
    handleSourceConnected, handleDismissSourceHandoff, continueFirstContext, handleChangeFirstContextQuestion, handleDismissFirstContext,
  };
}
