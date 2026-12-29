import type { ChatPreview } from '@/domain/chat/preview';

export function previewChunk(
  turnId: string,
  seq: number,
  event: ChatPreview['event'],
  sessionId = 'session-a',
): ChatPreview {
  return {
    session_id: sessionId,
    user_id: 'local_user',
    turn_id: turnId,
    timestamp: 100,
    seq,
    event,
    is_final: event.kind === 'done',
  };
}
