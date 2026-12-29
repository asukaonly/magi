import { hasSettledSurface, isTurnPlaceholder } from './timeline';
import { isRecord } from '@/utils/value-guards';
import type {
  ChatAttachment,
  ChatRunState,
} from '@/api';
import type { NormalizedExecutionTraceSummary } from '@/domain/chat/state.trace';

export {
  normalizeHistoryMessage,
  normalizeHistoryMessages,
  normalizeMessageLabel,
} from '@/domain/chat/state.history';
export {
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
  presentation?: TurnPresentation;
  replyTo?: ChatTimelineReplyPreview | null;
  label?: ChatTimelineMessageLabel | null;
  attachments?: ChatAttachment[];
  traceDisplayMode?: string | null;
  allowTraceCollapse?: boolean;
  traceSummary?: NormalizedExecutionTraceSummary | null;
  traceAvailable?: boolean;
  runState?: ChatRunState | null;
  streaming?: boolean;
  preview?: { seq: number; interrupted: boolean };
  runtimeStatuses?: RuntimeStatusTrace[];
  recalledMemories?: RecalledMemory[];
  recalledMemorySummary?: RecalledMemorySummary;
  payload?: Record<string, unknown> | null;
}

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

export type TurnPresentation =
  | { assistantSurfaceMode: 'none' }
  | { assistantSurfaceMode: 'reaction_only'; reactionEmoji: string };

export const normalizeTurnPresentation = (raw: unknown): TurnPresentation | null => {
  if (!isRecord(raw)) return null;
  const { assistant_surface_mode: assistantSurfaceMode, reaction_emoji: emoji } = raw;
  if (assistantSurfaceMode === 'none') return { assistantSurfaceMode };
  if (assistantSurfaceMode !== 'reaction_only' || typeof emoji !== 'string' || !emoji.trim()) return null;
  return { assistantSurfaceMode, reactionEmoji: emoji.trim() };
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
  plan: TurnPresentation,
): ChatTimelineMessage[] => {
  if (!turnId || messages.some(message => message.turnId === turnId && hasSettledSurface(message))) {
    return messages;
  }
  return messages
    .filter(message => message.turnId !== turnId || !isTurnPlaceholder(message))
    .map(message => {
      if (message.turnId !== turnId || message.role !== 'user'
        || (message.messageKind && message.messageKind !== 'user_text')) return message;
      return { ...message, presentation: plan, traceDisplayMode: 'none', allowTraceCollapse: false };
    });
};
