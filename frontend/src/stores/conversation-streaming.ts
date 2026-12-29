import type {
  ChatTimelineMessage,
  RuntimeStatusTrace,
} from '@/domain/chat/state';
import { isTerminalRunState } from '@/domain/chat/run-state';
import { insertTimelineMessageForTurn, isReply, isTurnPlaceholder } from '@/domain/chat/timeline';

export type StreamTextDeltaPayload = {
  turnId: string;
  personaId?: string | null;
  textDelta: string;
};

export type StreamTextFlushPayload = {
  turnId: string;
  personaId?: string | null;
};

export type StreamTextResetPayload = {
  turnId: string;
  personaId?: string | null;
};

export type StreamStatusUpdatePayload = {
  turnId: string;
  source: string;
  stepLabel?: string | null;
  personaId?: string | null;
  content: string;
};

export type StreamMessageUpdate = {
  messages: ChatTimelineMessage[];
  changed: boolean;
  needsSession: boolean;
};

const appendRuntimeStatus = (
  prev: RuntimeStatusTrace[] | undefined,
  source: string,
  stepLabel: string | null | undefined,
  content: string,
): RuntimeStatusTrace[] => {
  const normalizedContent = String(content || '').trim();
  if (!normalizedContent) {
    return prev ? [...prev] : [];
  }
  const list = prev ? [...prev] : [];
  const normalizedSource = String(source || '').trim() || 'assistant';
  const normalizedLabel = stepLabel ?? null;
  const last = list[list.length - 1];
  if (
    last
    && last.source === normalizedSource
    && (last.stepLabel ?? null) === normalizedLabel
    && last.content.trim() === normalizedContent
  ) {
    return list;
  }
  list.push({ source: normalizedSource, stepLabel: normalizedLabel, content: normalizedContent });
  return list;
};

const streamSlot = (messages: ChatTimelineMessage[], turnId: string): number | null => {
  let slot = -1;
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index];
    if (message.turnId !== turnId) continue;
    if (isReply(message) || isTerminalRunState(message.runState?.state)
      || message.assistantSurfaceMode === 'none' || message.assistantSurfaceMode === 'reaction_only') return null;
    if (slot < 0 && isTurnPlaceholder(message)) slot = index;
  }
  return slot;
};

const trimTrailingStreamNewlines = (content: string): string => (
  String(content || '').replace(/(?:\r?\n)+$/, '')
);

const buildStreamPlaceholder = (
  turnId: string,
  personaId: string | null | undefined,
  fields: Partial<ChatTimelineMessage> = {},
): ChatTimelineMessage => ({
  id: `stream_${turnId}`,
  role: 'assistant',
  kind: 'assistant',
  content: '',
  timestamp: Date.now(),
  turnId,
  personaId: personaId ?? null,
  streaming: true,
  ...fields,
});

const unchanged = (messages: ChatTimelineMessage[]): StreamMessageUpdate => ({
  messages,
  changed: false,
  needsSession: false,
});

export const applyStreamTextDelta = (
  previousMessages: ChatTimelineMessage[],
  payload: StreamTextDeltaPayload,
): StreamMessageUpdate => {
  const { turnId, personaId, textDelta } = payload;
  if (!turnId || !textDelta) {
    return unchanged(previousMessages);
  }
  const existingIndex = streamSlot(previousMessages, turnId);
  if (existingIndex === null) return unchanged(previousMessages);
  if (existingIndex >= 0) {
    const existing = previousMessages[existingIndex];
    const nextMessages = [...previousMessages];
    nextMessages[existingIndex] = {
      ...existing,
      kind: 'assistant',
      content: existing.kind === 'assistant' ? existing.content + textDelta : textDelta,
      personaId: personaId ?? existing.personaId ?? null,
      streaming: true,
    };
    return { messages: nextMessages, changed: true, needsSession: false };
  }

  const streamingMessage = buildStreamPlaceholder(turnId, personaId, {
    content: textDelta,
  });
  return {
    messages: insertTimelineMessageForTurn(previousMessages, streamingMessage),
    changed: true,
    needsSession: true,
  };
};

export const applyStreamTextFlush = (
  previousMessages: ChatTimelineMessage[],
  payload: StreamTextFlushPayload,
): StreamMessageUpdate => {
  const { turnId, personaId } = payload;
  if (!turnId) {
    return unchanged(previousMessages);
  }
  const existingIndex = streamSlot(previousMessages, turnId);
  if (existingIndex === null || existingIndex < 0 || !previousMessages[existingIndex].streaming) {
    return unchanged(previousMessages);
  }
  const existing = previousMessages[existingIndex];
  const nextMessages = [...previousMessages];
  nextMessages[existingIndex] = {
    ...existing,
    content: trimTrailingStreamNewlines(existing.content),
    personaId: personaId ?? existing.personaId ?? null,
    streaming: false,
  };
  return { messages: nextMessages, changed: true, needsSession: false };
};

export const applyStreamTextReset = (
  previousMessages: ChatTimelineMessage[],
  payload: StreamTextResetPayload,
): StreamMessageUpdate => {
  const { turnId, personaId } = payload;
  if (!turnId) {
    return unchanged(previousMessages);
  }
  const existingIndex = streamSlot(previousMessages, turnId);
  if (existingIndex === null || existingIndex < 0) {
    return unchanged(previousMessages);
  }
  const existing = previousMessages[existingIndex];
  const nextMessages = [...previousMessages];
  nextMessages[existingIndex] = {
    ...existing,
    content: '',
    personaId: personaId ?? existing.personaId ?? null,
    streaming: true,
  };
  return { messages: nextMessages, changed: true, needsSession: false };
};

export const applyStreamStatusUpdate = (
  previousMessages: ChatTimelineMessage[],
  payload: StreamStatusUpdatePayload,
): StreamMessageUpdate => {
  const { turnId, source, stepLabel, personaId, content } = payload;
  if (!turnId || !String(content || '').trim()) {
    return unchanged(previousMessages);
  }
  const existingIndex = streamSlot(previousMessages, turnId);
  if (existingIndex === null) return unchanged(previousMessages);
  if (existingIndex < 0) {
    const placeholder = buildStreamPlaceholder(turnId, personaId, {
      runtimeStatuses: appendRuntimeStatus([], source, stepLabel, content),
    });
    return {
      messages: insertTimelineMessageForTurn(previousMessages, placeholder),
      changed: true,
      needsSession: true,
    };
  }

  const target = previousMessages[existingIndex];
  const nextMessages = [...previousMessages];
  nextMessages[existingIndex] = {
    ...target,
    personaId: personaId ?? target.personaId ?? null,
    runtimeStatuses: appendRuntimeStatus(target.runtimeStatuses, source, stepLabel, content),
  };
  return { messages: nextMessages, changed: true, needsSession: false };
};
