import type { ChatTimelineMessage, ChatTimelineReplyPreview } from './state';
import { buildReplyPreviewFromMessage } from './presentation.timeline';
import type { RecallFeedbackDraft } from './recall-feedback';

export const replyFeedbackScopes = ['turn', 'relationship', 'user'] as const;
export type ReplyFeedbackScope = typeof replyFeedbackScopes[number];
export const REPLY_FEEDBACK_LIMIT = 1600;

export type ReplyFeedbackDraft = {
  kind: 'reply_feedback';
  targetMessageId: string;
  targetMessageExcerpt: string;
  scope: ReplyFeedbackScope;
  customText: string;
};

export type ChatFeedbackDraft = RecallFeedbackDraft | ReplyFeedbackDraft;

export function replyFeedbackTarget(message: ChatTimelineMessage): ChatTimelineReplyPreview | null {
  if (message.role !== 'assistant' || message.kind !== 'assistant'
    || !message.turnId?.trim() || !message.personaId?.trim()
    || !message.content.trim() || message.streaming
    || (message.messageKind !== 'assistant_final' && message.messageKind !== 'assistant_rhythm_segment')
    || (message.runState?.state && message.runState.state !== 'completed')) return null;
  return buildReplyPreviewFromMessage(message);
}

export function replyFeedbackSignature(
  message: string, targetMessageId: string, scope: ReplyFeedbackScope, workspace?: string | null,
) {
  return JSON.stringify(['reply_feedback', message.trim(), targetMessageId, scope, workspace || null]);
}
