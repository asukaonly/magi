import type { ChatTimelineMessage } from './state';
import { isTerminalRunState } from './run-state';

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

export function hasSettledSurface(message: ChatTimelineMessage): boolean {
  return isReply(message) || (
    message.role === 'user' && (message.presentation !== undefined || message.label?.source === 'reaction_only')
  );
}

export function closesPreview(message: ChatTimelineMessage): boolean {
  return hasSettledSurface(message) || isTerminalRunState(message.runState?.state);
}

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

export const mergeTimelineMessage = (
  existing: ChatTimelineMessage,
  incoming: ChatTimelineMessage,
): ChatTimelineMessage => {
  const continuingDraft = isTurnPlaceholder(existing) && existing.kind === 'assistant'
    && isTurnPlaceholder(incoming) && incoming.kind === 'status' && !isTerminalRunState(incoming.runState?.state);
  const reply = isReply(incoming);
  const runState = incoming.runState
    ?? (!reply || isTerminalRunState(existing.runState?.state) ? existing.runState : null);
  const traceSummary = incoming.traceSummary
    ?? (!reply || isTerminalRunState(existing.traceSummary?.status) ? existing.traceSummary : null);
  return {
    ...existing,
    ...incoming,
    kind: continuingDraft ? existing.kind : incoming.kind,
    content: continuingDraft ? existing.content : incoming.content,
    streaming: continuingDraft ? existing.streaming : incoming.streaming ?? false,
    runState,
    traceSummary,
    recalledMemories: incoming.recalledMemories ?? existing.recalledMemories,
    recalledMemorySummary: incoming.recalledMemorySummary ?? existing.recalledMemorySummary,
    id: String(incoming.messageId || existing.messageId || incoming.id || existing.id),
    messageId: incoming.messageId ?? existing.messageId,
    messageKind: incoming.messageKind ?? existing.messageKind ?? null,
    turnId: incoming.turnId ?? existing.turnId,
    replyTo: incoming.replyTo ?? existing.replyTo ?? null,
    label: incoming.label ?? existing.label ?? null,
    presentation: incoming.label?.source === 'reaction_only' ? undefined : incoming.presentation ?? existing.presentation,
    attachments: incoming.attachments ?? existing.attachments,
    traceDisplayMode: incoming.traceDisplayMode ?? existing.traceDisplayMode ?? null,
    allowTraceCollapse: typeof incoming.allowTraceCollapse === 'boolean'
      ? incoming.allowTraceCollapse
      : Boolean(existing.allowTraceCollapse),
    traceAvailable: typeof incoming.traceAvailable === 'boolean'
      ? incoming.traceAvailable
      : Boolean(existing.traceAvailable),
    personaId: incoming.personaId ?? existing.personaId ?? null,
    runtimeStatuses: incoming.runtimeStatuses ?? existing.runtimeStatuses,
  };
};

export const upsertTimelineMessage = (
  messages: ChatTimelineMessage[],
  incoming: ChatTimelineMessage,
): ChatTimelineMessage[] => {
  if (incoming.turnId && isTurnPlaceholder(incoming) && messages.some(message =>
    message.turnId === incoming.turnId && (hasSettledSurface(message)
      || (isTerminalRunState(message.runState?.state) && !isTerminalRunState(incoming.runState?.state))),
  )) return messages;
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
  const localReplies = new Set(existingMessages
    .filter(item => item.turnId && isReply(item) && !item.messageId).map(item => item.turnId));
  const mergedSnapshot = snapshotMessages.filter(message =>
    !isTurnPlaceholder(message) || !localReplies.has(message.turnId),
  ).map((message) => {
    const existingMatch = existingMessages.find((current) => canMergeTimelineMessage(current, message));
    return existingMatch ? mergeTimelineMessage(existingMatch, message) : message;
  });

  const closed = new Set(mergedSnapshot.filter(item => item.turnId && closesPreview(item)).map(item => item.turnId));
  const localPendingMessages = existingMessages.filter((message) => {
    if (isTurnPlaceholder(message) && closed.has(message.turnId)) return false;
    const messageKind = String(message.messageKind || '').trim();
    const isLocalAskTranscript = messageKind === 'ask_request' || messageKind === 'ask_response';
    if (String(message.messageId || '').trim() && !isLocalAskTranscript) {
      return false;
    }
    return !snapshotMessages.some((snapshotMessage) => canMergeTimelineMessage(message, snapshotMessage));
  });

  return sortTimelineMessages([...mergedSnapshot, ...localPendingMessages]);
};
