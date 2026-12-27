import { DEFAULT_USER_ID } from '@/constants';
import { toRecallFeedbackReplyPreview, toRecallFeedbackRequest } from '@/domain/chat/recall-feedback';
import type { ChatFeedbackDraft } from '@/domain/chat/reply-feedback';
import { createClientTurnId } from '@/domain/chat/state';
import type { RetryableChatSendOperation } from './chatRetryableSendStorage';

type FeedbackOperationInput = Pick<RetryableChatSendOperation, 'sessionId' | 'draftIdentity' | 'draftSignature'> & {
  draft: ChatFeedbackDraft;
  message: string;
  workspace?: string | null;
  pendingLabel: string;
};

export function buildFeedbackOperation({
  draft, sessionId, draftIdentity, draftSignature, message, workspace, pendingLabel,
}: FeedbackOperationInput): RetryableChatSendOperation {
  const turnId = createClientTurnId();
  const payload = draft.kind === 'reply_feedback'
    ? { reply_feedback_scope: draft.scope }
    : { recall_feedback: toRecallFeedbackRequest(draft) };
  return {
    sessionId,
    turnId,
    createdAtMs: Date.now(),
    draftIdentity,
    draftSignature,
    draftKind: draft.kind === 'reply_feedback' ? 'reply_feedback' : 'recall_feedback',
    request: {
      user_id: DEFAULT_USER_ID,
      session_id: sessionId,
      message,
      reply_to_message_id: draft.targetMessageId,
      workspace_path: workspace ?? null,
      client_turn_id: turnId,
      ...(draft.kind === 'reply_feedback' ? { delivery_targets: [] } : {}),
      ...payload,
    },
    confirmation: { kind: 'turn', sessionId, turnId },
    pendingTurn: {
      sessionId, input: message, turnId, timestamp: Date.now(), pendingLabel,
      replyTo: draft.kind === 'reply_feedback'
        ? { messageId: draft.targetMessageId, role: 'assistant', contentExcerpt: draft.targetMessageExcerpt }
        : toRecallFeedbackReplyPreview(draft),
      payload,
    },
  };
}
