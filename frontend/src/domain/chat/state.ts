import { insertTimelineMessageForTurn, isReply, isTurnPlaceholder, upsertTimelineMessage } from './timeline';
import { isRecord } from '@/utils/value-guards';
import type {
  ChatAttachment,
  ChatRunState,
} from '@/api';
import {
  normalizeRecalledMemories,
  normalizeRecalledMemorySummary,
} from '@/domain/chat/state.history';
import type { NormalizedExecutionTraceSummary } from '@/domain/chat/state.trace';
import { normalizeChatTimestamp } from '@/domain/chat/timestamps';
import { isUnsuccessfulAssistantOutcome } from './run-state';
import {
  orderCompleteRhythmItems,
  readRhythmSegmentMeta,
  type RhythmSegmentMeta,
} from '@/domain/chat/rhythm';

export {
  normalizeHistoryMessages,
  normalizeMessageLabel,
} from '@/domain/chat/state.history';
export {
  flattenPlanningNodeForDisplay,
  normalizeTraceNode,
  normalizeTraceSnapshot,
  normalizeTraceSummary,
  shouldShowTraceEntry,
} from '@/domain/chat/state.trace';
export type {
  NormalizedExecutionPlanStep,
  NormalizedExecutionPlanSummary,
  NormalizedExecutionTraceContextSection,
  NormalizedExecutionTraceContextSent,
  NormalizedExecutionTraceNode,
  NormalizedExecutionTraceSnapshot,
  NormalizedExecutionTraceSummary,
} from '@/domain/chat/state.trace';

export const createClientTurnId = (): string => {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `turn_${crypto.randomUUID()}`;
  }
  return `turn_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}`;
};

export type ChatMessageKind = 'user' | 'assistant' | 'status';

export interface ChatTimelineMessage {
  id: string;
  role: 'user' | 'assistant';
  kind: ChatMessageKind;
  content: string;
  timestamp: number;
  messageId?: string;
  messageKind?: string | null;
  personaId?: string | null;
  turnId?: string;
  reaction?: string | null;
  assistantSurfaceMode?: NormalizedTurnUxPlan['assistantSurfaceMode'];
  replyTo?: ChatTimelineReplyPreview | null;
  label?: ChatTimelineMessageLabel | null;
  attachments?: ChatAttachment[];
  traceDisplayMode?: string | null;
  allowTraceCollapse?: boolean;
  traceSummary?: NormalizedExecutionTraceSummary | null;
  traceAvailable?: boolean;
  runState?: ChatRunState | null;
  streaming?: boolean;
  runtimeStatuses?: RuntimeStatusTrace[];
  reasoning?: ReasoningTrace[];
  toolCalls?: ToolCallTrace[];
  recalledMemories?: RecalledMemory[];
  recalledMemorySummary?: RecalledMemorySummary;
  payload?: Record<string, unknown> | null;
}

const getRhythmSegmentMeta = (message: ChatTimelineMessage): RhythmSegmentMeta | null => {
  return readRhythmSegmentMeta(message.payload?.rhythm);
};

export const buildSystemSuggestionTriggerText = (messages: ChatTimelineMessage[]): string => {
  if (messages.length < 2) {
    return '';
  }
  const lastMessage = messages[messages.length - 1];
  if (!lastMessage || lastMessage.role !== 'assistant' || lastMessage.streaming || isUnsuccessfulAssistantOutcome(lastMessage)) {
    return '';
  }

  if (lastMessage.messageKind === 'assistant_rhythm_segment') {
    const turnId = String(lastMessage.turnId || '').trim();
    const lastMeta = getRhythmSegmentMeta(lastMessage);
    if (!turnId || !lastMeta) {
      return '';
    }
    const segments: ChatTimelineMessage[] = [];
    let index = messages.length - 1;
    while (index >= 0) {
      const message = messages[index];
      if (
        !message
        || message.role !== 'assistant'
        || message.messageKind !== 'assistant_rhythm_segment'
        || String(message.turnId || '').trim() !== turnId
      ) {
        break;
      }
      segments.unshift(message);
      index -= 1;
    }
    const orderedSegments = orderCompleteRhythmItems(
      segments,
      getRhythmSegmentMeta,
    );
    if (
      !orderedSegments
      || orderedSegments.length !== lastMeta.segmentCount
    ) {
      return '';
    }
    const userMessage = messages[index];
    if (!userMessage || userMessage.role !== 'user') {
      return '';
    }
    return `${userMessage.content}\n${orderedSegments.map((message) => message.content).join('\n')}`;
  }

  const lastTwo = messages.slice(-2);
  if (lastTwo.length < 2) {
    return '';
  }
  const [maybeUser, maybeAssistant] = lastTwo;
  if (maybeUser.role !== 'user' || maybeAssistant.role !== 'assistant') {
    return '';
  }
  if (maybeAssistant.streaming) {
    return '';
  }
  return `${maybeUser.content}\n${maybeAssistant.content}`;
};

/**
 * Compact record of a memory finding the assistant pulled in to ground its
 * reply. Surfaced in the bubble's "called memories" row and the click-through
 * popover; the full retrieval trace stays inside the assistant runtime panel.
 */
export interface RecalledMemory {
  kind: string;
  sourceLayer: string;
  statement: string;
  topic: string;
  confidence?: number | null;
  occurredAt?: number | null;
  evidenceText?: string | null;
  feedbackRef?: string | null;
  recordRef?: { kind: 'event' | 'assertion' | 'relationship'; id: string };
  evidenceEventIds?: string[];
  experienceId?: string;
  source?: string | null;
}

export interface RecalledMemorySummary {
  coverageKind: string;
  canClaimTotal: boolean;
  totalCount?: number | null;
  domain?: string | null;
}

export interface RuntimeStatusTrace {
  source: string;
  stepLabel?: string | null;
  content: string;
}

export interface ReasoningTrace {
  source: string;
  stepLabel?: string | null;
  content: string;
}

export interface ToolCallTrace {
  toolCallId?: string | null;
  toolName: string;
  status: 'running' | 'completed';
  toolArgsText?: string;
  toolArguments?: Record<string, unknown> | null;
}

export interface ChatTimelineReplyPreview {
  messageId: string;
  role: 'user' | 'assistant';
  messageKind?: string | null;
  contentExcerpt: string;
}

export interface ChatTimelineMessageLabel {
  kind: string;
  text: string;
  appliedBy: string;
  source: string;
  createdAtMs: number;
}

export interface NormalizedTurnUxPlan {
  assistantSurfaceMode: 'none' | 'reaction_only' | 'final_only';
  traceDisplayMode?: string | null;
  allowTraceCollapse?: boolean;
  reactionEmoji?: string | null;
}

const applyUxMetadata = (
  message: ChatTimelineMessage,
  plan: NormalizedTurnUxPlan,
): ChatTimelineMessage => ({
  ...message,
  traceDisplayMode: plan.traceDisplayMode ?? message.traceDisplayMode ?? null,
  allowTraceCollapse: typeof plan.allowTraceCollapse === 'boolean'
    ? plan.allowTraceCollapse
    : Boolean(message.allowTraceCollapse),
});

export const normalizeTurnUxPlan = (raw: unknown): NormalizedTurnUxPlan | null => {
  if (!isRecord(raw)) return null;
  const {
    assistant_surface_mode: assistantSurfaceMode,
    trace_display_mode: traceDisplayMode,
    allow_trace_collapse: allowTraceCollapse,
    reaction_emoji: reactionEmoji,
  } = raw;
  if (
    assistantSurfaceMode !== 'none'
    && assistantSurfaceMode !== 'reaction_only'
    && assistantSurfaceMode !== 'final_only'
  ) return null;
  if (traceDisplayMode != null && typeof traceDisplayMode !== 'string') return null;
  if (allowTraceCollapse !== undefined && typeof allowTraceCollapse !== 'boolean') return null;
  if (assistantSurfaceMode === 'reaction_only') {
    if (typeof reactionEmoji !== 'string' || !reactionEmoji.trim()) return null;
    return { assistantSurfaceMode, traceDisplayMode, allowTraceCollapse, reactionEmoji: reactionEmoji.trim() };
  }
  return { assistantSurfaceMode, traceDisplayMode, allowTraceCollapse };
};

export const createPendingTurn = (
  input: string,
  turnId: string,
  timestamp: number,
  attachments: ChatAttachment[] = [],
  replyTo: ChatTimelineReplyPreview | null = null,
  payload: Record<string, unknown> | null = null,
): ChatTimelineMessage[] => [
  {
    id: `${turnId}-user`,
    role: 'user',
    kind: 'user',
    content: input,
    timestamp,
    turnId,
    replyTo,
    attachments: attachments.length > 0 ? attachments : undefined,
    traceDisplayMode: null,
    allowTraceCollapse: false,
    payload,
  },
];

export const applyTurnUxPlan = (
  messages: ChatTimelineMessage[],
  turnId: string,
  plan: NormalizedTurnUxPlan | null,
): ChatTimelineMessage[] => {
  const target = turnId.trim();
  if (!target || !plan) return messages;
  if (plan.assistantSurfaceMode === 'final_only') {
    return messages.map(message => message.turnId === target ? applyUxMetadata(message, plan) : message);
  }

  const reaction = plan.assistantSurfaceMode === 'reaction_only' ? plan.reactionEmoji?.trim() : undefined;
  if (plan.assistantSurfaceMode === 'reaction_only' && !reaction) return messages;
  if (messages.some(message => message.turnId === target && isReply(message))) {
    return messages;
  }

  return messages
    .filter(message => message.turnId !== target || !isTurnPlaceholder(message))
    .map(message => {
      if (message.turnId !== target || message.role !== 'user') return message;
      return applyUxMetadata({
        ...message, assistantSurfaceMode: plan.assistantSurfaceMode, reaction: reaction ?? message.reaction,
      }, { ...plan, traceDisplayMode: 'none' });
    });
};

export const upsertTraceSummary = (
  messages: ChatTimelineMessage[],
  turnId: string,
  summary: NormalizedExecutionTraceSummary | null,
): ChatTimelineMessage[] => {
  if (!turnId) return messages;
  const nextSummary = summary || undefined;
  const anchorMessage = messages.find((message) => message.turnId === turnId);
  const traceDisplayMode = anchorMessage?.traceDisplayMode || null;
  let updated = false;
  const nextMessages = messages.map((message) => {
    if (message.turnId !== turnId) return message;
    if (message.kind === 'assistant') {
      updated = true;
      return {
        ...message,
        traceSummary: nextSummary || null,
        traceAvailable: Boolean(nextSummary?.traceAvailable),
      };
    }
    if (message.kind === 'status' && !String(message.messageKind || '').trim()) {
      updated = true;
      return {
        ...message,
        content: nextSummary?.headline || message.content,
        traceSummary: nextSummary || null,
        traceAvailable: Boolean(nextSummary?.traceAvailable),
      };
    }
    return message;
  });

  if (updated) return nextMessages;
  if (traceDisplayMode === 'none') return messages;
  if (
    nextSummary &&
    ['interrupted', 'merged'].includes(String(nextSummary.status || '').trim())
  ) {
    return messages.map((message) => (
      message.turnId === turnId && message.role === 'user'
        ? {
          ...message,
          traceSummary: nextSummary,
          traceAvailable: Boolean(nextSummary.traceAvailable),
        }
        : message
    ));
  }

  return insertTimelineMessageForTurn(
    messages,
    {
      id: `${turnId}-assistant`,
      role: 'assistant',
      kind: 'status',
      content: nextSummary?.headline || '',
      timestamp: Date.now(),
      messageKind: null,
      turnId,
      traceDisplayMode,
      allowTraceCollapse: Boolean(anchorMessage?.allowTraceCollapse),
      traceSummary: nextSummary || null,
      traceAvailable: Boolean(nextSummary?.traceAvailable),
    },
  );
};

export const applyAgentResponse = (
  messages: ChatTimelineMessage[],
  payload: {
    content: string;
    attachments?: ChatAttachment[];
    timestamp?: number;
    messageId?: string;
    messageKind?: string | null;
    personaId?: string | null;
    turnId: string;
    traceSummary?: NormalizedExecutionTraceSummary | null;
    traceAvailable?: boolean;
    uxPlan?: NormalizedTurnUxPlan | null;
    payload?: Record<string, unknown> | null;
  },
): ChatTimelineMessage[] => {
  const turnId = payload.turnId.trim();
  if (!turnId || (payload.traceSummary && payload.traceSummary.turnId !== turnId)) return messages;
  const messageKind = payload.messageKind?.trim() || 'assistant_final';
  const uxPlan = payload.uxPlan;
  const traceSummary = payload.traceSummary;
  const traceAvailable = payload.traceAvailable ?? traceSummary?.traceAvailable;
  if (messageKind === 'assistant_reaction') {
    const next = applyTurnUxPlan(messages, turnId, {
      ...uxPlan, assistantSurfaceMode: 'reaction_only', reactionEmoji: payload.content,
    });
    if (next === messages || !traceSummary) return next;
    return next.map(message => message.turnId === turnId && message.role === 'user'
      ? { ...message, traceSummary, traceAvailable }
      : message);
  }

  const messageId = payload.messageId?.trim();
  const timestamp = normalizeChatTimestamp(payload.timestamp);
  return upsertTimelineMessage(messages, {
    id: messageId || `${turnId}-assistant-${timestamp}`,
    role: 'assistant',
    kind: 'assistant',
    content: payload.content,
    attachments: payload.attachments?.length ? payload.attachments : undefined,
    timestamp,
    messageId,
    messageKind,
    personaId: payload.personaId?.trim() || null,
    turnId,
    streaming: false,
    traceDisplayMode: uxPlan?.traceDisplayMode,
    allowTraceCollapse: uxPlan?.allowTraceCollapse,
    traceSummary,
    traceAvailable,
    recalledMemories: normalizeRecalledMemories(payload.payload?.recalled_memories),
    recalledMemorySummary: normalizeRecalledMemorySummary(payload.payload?.recalled_memory_summary),
    payload: payload.payload ?? null,
  });
};
