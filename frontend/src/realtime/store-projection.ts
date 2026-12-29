import { isDelegateResult } from '@/api/code-agent-contract';
import {
  isCurrentTurnControl, isCurrentHide, isCurrentPresentation, isCurrentPreview,
  readCurrentUpsert, readCurrentResponse, readCurrentContextUsage,
  parseBackgroundTask, validateRunEvent, delegationStateSchema,
} from '@/api/event-contract';
import { isRecord } from '@/utils/value-guards';
import {
  normalizeHistoryMessages,
  normalizeTurnUxPlan,
} from '@/domain/chat/state';
import { normalizeChatTimestamp } from '@/domain/chat/timestamps';
import { invalidateChatHistorySession } from '@/hooks/chatRetryInvalidation';
import { useBackgroundTaskStore } from '@/stores/background-tasks';
import { useNotificationStore } from '@/stores/notifications';
import { useConversationStore } from '@/stores/conversation-store';
import { useContextUsageStore } from '@/stores/context-usage';
import { useDelegationsStore } from '@/stores/delegations-store';
import {
  canApplyRealtimeChatProjection,
  isRealtimeChatSessionProjectionAllowed,
  retireRealtimeChatMessageIds,
} from './chat-projection-retirement';

export interface RealtimeStoreProjectionMessage {
  type?: string;
  data?: unknown;
  event?: string;
}

export const applyRealtimeStoreProjection = (
  message: RealtimeStoreProjectionMessage,
): boolean => {
  const eventName = String(message.event || message.type || '').trim();
  const conversationStore = useConversationStore.getState();
  if (!canApplyRealtimeChatProjection(eventName, message.data)) {
    return false;
  }

  if (eventName === 'turn_execution_control') return isCurrentTurnControl(message.data);

  if (eventName === 'agent_response') {
    const payload = readCurrentResponse(message.data);
    if (!payload) return false;
    const uxPlan = normalizeTurnUxPlan(payload.ux_plan);
    if (payload.ux_plan?.assistant_surface_mode !== undefined && !uxPlan) return false;
    if (uxPlan && uxPlan.assistantSurfaceMode !== 'final_only') return false;
    conversationStore.receiveAgentResponse({
      sessionId: payload.session_id,
      turnId: payload.turn_id,
      content: payload.content,
      attachments: payload.attachments,
      timestamp: normalizeChatTimestamp(payload.timestamp),
      messageId: payload.message_id,
      messageKind: payload.message_kind,
      personaId: payload.persona_id ?? undefined,
      traceAvailable: payload.trace_available,
      uxPlan,
      payload: payload.message_payload,
    });
    return true;
  }

  if (eventName === 'agent_response_chunk') {
    if (!isCurrentPreview(message.data)) return false;
    const { session_id: sessionId, turn_id: turnId, persona_id: personaId, event } = message.data;
    const target = { sessionId, turnId, personaId };
    switch (event.kind) {
      case 'text_delta':
        if (!event.text) return false;
        conversationStore.appendStreamTextDelta({ ...target, textDelta: event.text });
        break;
      case 'text_flush':
      case 'done':
        conversationStore.appendStreamTextFlush(target);
        break;
      case 'text_reset':
        conversationStore.appendStreamTextReset(target);
        break;
      case 'status_update':
        if (!event.text) return false;
        conversationStore.appendStreamStatusUpdate({
          ...target,
          source: event.step_label === 'tool_call_narration' ? 'assistant_tool_call' : 'assistant',
          stepLabel: event.step_label,
          content: event.text,
        });
        break;
      case 'error':
        // Only the committed turn state can report a terminal failure.
        break;
    }
    return true;
  }

  if (eventName === 'chat_message_upserted') {
    const payload = readCurrentUpsert(message.data);
    if (!payload) return false;
    const { session_id: sessionId, session_summary: session } = payload;
    const normalizedMessage = normalizeHistoryMessages([payload.message])[0];
    if (!normalizedMessage) return false;
    conversationStore.upsertMessage(sessionId, normalizedMessage);
    if (session && isRealtimeChatSessionProjectionAllowed(sessionId)) conversationStore.upsertSession(session);
    return true;
  }

  if (eventName === 'chat_message_hidden') {
    if (!isCurrentHide(message.data)) return false;
    const { session_id: sessionId, message_id: messageId, session_summary: session } = message.data;
    invalidateChatHistorySession(sessionId);
    // A replacement may still arrive on this turn. Retire just the hidden message.
    retireRealtimeChatMessageIds(sessionId, [messageId]);
    conversationStore.removeMessage(sessionId, messageId);
    if (session && isRealtimeChatSessionProjectionAllowed(sessionId)) conversationStore.upsertSession(session);
    return true;
  }

  if (eventName === 'turn_ux_plan') {
    if (!isCurrentPresentation(message.data)) return false;
    const { session_id: sessionId, turn_id: turnId } = message.data;
    const uxPlan = normalizeTurnUxPlan(message.data.ux_plan);
    if (!uxPlan || uxPlan.assistantSurfaceMode === 'final_only') return false;
    conversationStore.applyTurnUxPlan({ sessionId, turnId, uxPlan });
    return true;
  }

  if (eventName === 'context_usage') {
    const payload = readCurrentContextUsage(message.data);
    if (!payload) return false;
    useContextUsageStore.getState().update(payload.session_id, {
      ...payload, updated_at_ms: payload.updated_at_ms ?? undefined,
    });
    return true;
  }

  if (eventName === 'background_task_state_changed') {
    try {
      return useBackgroundTaskStore.getState().upsert(parseBackgroundTask(message.data));
    } catch {
      return false;
    }
  }

  if (eventName === 'user_notification_added') {
    void useNotificationStore.getState().refresh();
    return true;
  }

  if (eventName === 'code_agent_delegation_event' && isRecord(message.data)) {
    const payload = message.data;
    const sid = typeof payload.session_id === 'string' ? payload.session_id : null;
    const tid = typeof payload.turn_id === 'string' ? payload.turn_id : null;
    const did = typeof payload.delegation_id === 'string' ? payload.delegation_id : null;
    const event = payload.event;
    if (sid && tid && did && validateRunEvent(event)) {
      useDelegationsStore.getState().upsertEvent(sid, did, tid, event);
      return true;
    }
    return false;
  }

  if (eventName === 'code_agent_delegation_state' && isRecord(message.data)) {
    const payload = message.data;
    const sid = typeof payload.session_id === 'string' ? payload.session_id : null;
    const tid = typeof payload.turn_id === 'string' ? payload.turn_id : null;
    const did = typeof payload.delegation_id === 'string' ? payload.delegation_id : null;
    const state = delegationStateSchema.safeParse(payload.state);
    const summary = payload.summary ?? {};
    if (sid && tid && did && state.success && isRecord(summary)) {
      const terminal = state.data === 'finished' || state.data === 'failed' || state.data === 'cancelled';
      const result = terminal && isDelegateResult(summary, did) ? summary : null;
      if (terminal && !result) return false;
      useDelegationsStore.getState().upsertState(sid, did, tid, state.data, result);
      return true;
    }
    return false;
  }

  return false;
};
