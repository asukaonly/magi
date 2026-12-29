import type { ChatTimelineMessage } from '@/domain/chat/state';

const sortTimelineMessages = (messages: ChatTimelineMessage[]): ChatTimelineMessage[] => (
  [...messages].sort((left, right) => {
    const timestampDiff = Number(left.timestamp || 0) - Number(right.timestamp || 0);
    if (timestampDiff !== 0) {
      return timestampDiff;
    }
    if (left.role === right.role) {
      return 0;
    }
    return left.role === 'user' ? -1 : 1;
  })
);

export const insertTimelineMessageForTurn = (
  messages: ChatTimelineMessage[],
  incoming: ChatTimelineMessage,
): ChatTimelineMessage[] => {
  const turnId = String(incoming.turnId || '').trim();
  if (!turnId) {
    return sortTimelineMessages([...messages, incoming]);
  }

  let lastSameTurnIndex = -1;
  messages.forEach((message, index) => {
    if (String(message.turnId || '').trim() === turnId) {
      lastSameTurnIndex = index;
    }
  });

  if (lastSameTurnIndex < 0) {
    return sortTimelineMessages([...messages, incoming]);
  }

  const nextMessages = [...messages];
  nextMessages.splice(lastSameTurnIndex + 1, 0, incoming);
  return nextMessages;
};

export const isTurnPlaceholder = (message: ChatTimelineMessage): boolean => (
  message.role === 'assistant' && !message.messageId && !message.messageKind?.trim()
);

export const isReply = (message: ChatTimelineMessage): boolean => (
  message.role === 'assistant'
  && (message.messageKind === 'assistant_final' || message.messageKind === 'assistant_rhythm_segment')
);

export const canMergeTimelineMessage = (
  existing: ChatTimelineMessage,
  incoming: ChatTimelineMessage,
): boolean => {
  if (existing === incoming) return true;
  if (existing.role !== incoming.role) return false;
  const previousTurn = existing.turnId?.trim();
  const nextTurn = incoming.turnId?.trim();
  if (previousTurn && nextTurn && previousTurn !== nextTurn) return false;
  const sameTurn = Boolean(previousTurn && previousTurn === nextTurn);
  if (sameTurn && existing.messageKind === 'assistant_interim' && incoming.messageKind === 'assistant_interim') {
    return true;
  }

  const previousId = existing.messageId?.trim();
  const nextId = incoming.messageId?.trim();
  if (previousId && nextId) {
    return previousId === nextId
      && (!existing.messageKind || !incoming.messageKind || existing.messageKind === incoming.messageKind);
  }
  if (!sameTurn) return false;
  if (existing.role === 'user') {
    return existing.kind === 'user' && incoming.kind === 'user'
      && (existing.messageKind || 'user_text') === (incoming.messageKind || 'user_text');
  }
  if (isTurnPlaceholder(existing)) {
    return isReply(incoming) || isTurnPlaceholder(incoming) || incoming.messageKind === 'assistant_interim';
  }
  return !previousId && existing.messageKind === 'assistant_final' && incoming.messageKind === 'assistant_final';
};

const mergeTimelineMessage = (
  existing: ChatTimelineMessage,
  incoming: ChatTimelineMessage,
): ChatTimelineMessage => ({
  ...existing,
  ...incoming,
  streaming: incoming.streaming ?? false,
  recalledMemories: incoming.recalledMemories ?? existing.recalledMemories,
  recalledMemorySummary: incoming.recalledMemorySummary ?? existing.recalledMemorySummary,
  id: String(incoming.messageId || existing.messageId || incoming.id || existing.id),
  messageId: incoming.messageId ?? existing.messageId,
  messageKind: incoming.messageKind ?? existing.messageKind ?? null,
  turnId: incoming.turnId ?? existing.turnId,
  replyTo: incoming.replyTo ?? existing.replyTo ?? null,
  label: incoming.label ?? existing.label ?? null,
  reaction: incoming.reaction ?? existing.reaction ?? null,
  attachments: incoming.attachments ?? existing.attachments,
  traceDisplayMode: incoming.traceDisplayMode ?? existing.traceDisplayMode ?? null,
  allowTraceCollapse: typeof incoming.allowTraceCollapse === 'boolean'
    ? incoming.allowTraceCollapse
    : Boolean(existing.allowTraceCollapse),
  traceSummary: incoming.traceSummary ?? existing.traceSummary ?? null,
  traceAvailable: typeof incoming.traceAvailable === 'boolean'
    ? incoming.traceAvailable
    : Boolean(existing.traceAvailable),
  personaId: incoming.personaId ?? existing.personaId ?? null,
  runtimeStatuses: incoming.runtimeStatuses ?? existing.runtimeStatuses,
  reasoning: incoming.reasoning ?? existing.reasoning,
  toolCalls: incoming.toolCalls ?? existing.toolCalls,
});

export const upsertTimelineMessage = (
  messages: ChatTimelineMessage[],
  incoming: ChatTimelineMessage,
): ChatTimelineMessage[] => {
  const sameId = incoming.messageId
    ? messages.findIndex(message => message.messageId === incoming.messageId)
    : -1;
  if (sameId >= 0 && !canMergeTimelineMessage(messages[sameId], incoming)) return messages;
  const existingIndex = sameId >= 0 ? sameId : messages.findIndex(message => canMergeTimelineMessage(message, incoming));

  if (incoming.turnId && (isReply(incoming) || incoming.messageKind === 'assistant_interim')) {
    const competing = messages.some((message, index) =>
      index !== existingIndex && message.turnId === incoming.turnId && isReply(message)
      && (message.messageKind !== 'assistant_rhythm_segment' || incoming.messageKind !== 'assistant_rhythm_segment'));
    if (competing) return messages;
  }
  if (existingIndex < 0) return insertTimelineMessageForTurn(messages, incoming);
  const next = [...messages];
  next[existingIndex] = mergeTimelineMessage(messages[existingIndex], incoming);
  return next;
};

export const mergeHistorySnapshot = (
  existingMessages: ChatTimelineMessage[],
  snapshotMessages: ChatTimelineMessage[],
): ChatTimelineMessage[] => {
  const mergedSnapshot = snapshotMessages.map((message) => {
    const existingMatch = existingMessages.find((current) => canMergeTimelineMessage(current, message));
    return existingMatch ? mergeTimelineMessage(existingMatch, message) : message;
  });

  const localPendingMessages = existingMessages.filter((message) => {
    const messageKind = String(message.messageKind || '').trim();
    const isLocalAskTranscript = messageKind === 'ask_request' || messageKind === 'ask_response';
    if (String(message.messageId || '').trim() && !isLocalAskTranscript) {
      return false;
    }
    return !snapshotMessages.some((snapshotMessage) => canMergeTimelineMessage(message, snapshotMessage));
  });

  return sortTimelineMessages([...mergedSnapshot, ...localPendingMessages]);
};
