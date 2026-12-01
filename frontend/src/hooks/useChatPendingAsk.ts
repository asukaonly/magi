import React, { useEffect, useState } from 'react';
import type { PendingAskAnswerPayload } from '@/hooks/useChatSendMessage';
import { useConversationStore } from '@/stores';
import type { ChatTimelineMessage } from '@/domain/chat/state';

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

export function useChatPendingAsk(
  currentSessionId: string | null,
  messages: ChatTimelineMessage[],
) {
  const upsertMessage = useConversationStore((state) => state.upsertMessage);
  const [pendingAskNowMs, setPendingAskNowMs] = useState(() => Date.now());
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
  return { activePendingAsk, handleAskAnswerSent };
}
