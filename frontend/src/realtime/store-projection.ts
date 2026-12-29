import { isDelegateResult } from '@/api/code-agent-contract';
import { agentResponseSchema, contextUsageSchema, parseChatMessage, parseChatSession, parseBackgroundTask, validateRunEvent, delegationStateSchema } from '@/api/event-contract';
import { isRecord } from '@/utils/value-guards';
import {
  normalizeHistoryMessages,
  normalizeTraceSummary,
  normalizeTurnUxPlan,
} from '@/domain/chat/state';
import { normalizeChatTimestamp } from '@/domain/chat/timestamps';
import { invalidateChatHistorySession } from '@/hooks/chatRetryInvalidation';
import { useBackgroundTaskStore } from '@/stores/background-tasks';
import { useNotificationStore } from '@/stores/notifications';
import { useChatTraceStore } from '@/stores/chat-trace';
import { useConversationStore } from '@/stores/conversation-store';
import { useContextUsageStore } from '@/stores/context-usage';
import { useDelegationsStore } from '@/stores/delegations-store';
import { validateProductResponsePreview } from '@/api/generated/product-events-validators';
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

const normalizeOptionalString = (value: unknown): string | undefined => {
  const normalized = typeof value === 'string' ? value.trim() : '';
  return normalized || undefined;
};

export const applyRealtimeStoreProjection = (
  message: RealtimeStoreProjectionMessage,
): boolean => {
  const eventName = String(message.event || message.type || '').trim();
  const conversationStore = useConversationStore.getState();
  if (!canApplyRealtimeChatProjection(eventName, message.data)) {
    return false;
  }

  if (eventName === 'agent_response' && isRecord(message.data)) {
    const parsed = agentResponseSchema.safeParse(message.data);
    if (!parsed.success) return false;
    const payload = parsed.data;
    const { session_id: sessionId, turn_id: turnId } = payload;
    const summary = normalizeTraceSummary(payload.trace_summary);
    if (summary && summary.turnId !== turnId) return false;
    const uxPlan = normalizeTurnUxPlan(payload.ux_plan);
    if (payload.ux_plan?.assistant_surface_mode !== undefined && !uxPlan) return false;

    if (uxPlan?.assistantSurfaceMode === 'none') {
      conversationStore.applyTurnUxPlan({ sessionId, turnId, uxPlan });
    } else {
      conversationStore.receiveAgentResponse({
        sessionId, turnId,
        content: payload.content,
        attachments: payload.attachments,
        timestamp: normalizeChatTimestamp(payload.timestamp),
        messageId: normalizeOptionalString(payload.message_id),
        messageKind: payload.message_kind,
        personaId: normalizeOptionalString(payload.persona_id),
        traceSummary: summary,
        traceAvailable: payload.trace_available ?? summary?.traceAvailable,
        uxPlan,
        payload: payload.message_payload,
      });
    }
    if (summary) {
      useChatTraceStore.getState().upsertSummary(summary);
      conversationStore.upsertTraceSummary(sessionId, turnId, summary);
    }
    return true;
  }

  if (eventName === 'agent_response_chunk') {
    if (!validateProductResponsePreview(message.data)) return false;
    const { session_id: sessionId, turn_id: turnId, persona_id: personaId, event, is_final: final } = message.data;
    if (!sessionId.trim() || !turnId.trim() || final !== (event.kind === 'done')) return false;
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

  if (eventName === 'chat_message_upserted' && isRecord(message.data)) {
    const payload = message.data;
    const sessionId = normalizeOptionalString(payload.session_id) || '';
    if (!sessionId) return false;
    try {
      const rawMessage = parseChatMessage(payload.message);
      const session = payload.session_summary == null ? null : parseChatSession(payload.session_summary);
      if (session && session.session_id !== sessionId) return false;
      const normalizedMessage = normalizeHistoryMessages([rawMessage])[0];
      if (!normalizedMessage) return false;
      conversationStore.upsertMessage(sessionId, normalizedMessage);
      if (session && isRealtimeChatSessionProjectionAllowed(sessionId)) conversationStore.upsertSession(session);
      return true;
    } catch {
      return false;
    }
  }

  if (eventName === 'chat_message_hidden' && isRecord(message.data)) {
    const payload = message.data;
    const sessionId = normalizeOptionalString(payload.session_id);
    const messageId = normalizeOptionalString(payload.message_id);
    if (!sessionId || !messageId) return false;
    try {
      const session = payload.session_summary == null ? null : parseChatSession(payload.session_summary);
      if (session && session.session_id !== sessionId) return false;
      invalidateChatHistorySession(sessionId);
      // A replacement may still arrive on this turn. Retire just the hidden message.
      retireRealtimeChatMessageIds(sessionId, [messageId]);
      conversationStore.removeMessage(sessionId, messageId);
      if (session && isRealtimeChatSessionProjectionAllowed(sessionId)) conversationStore.upsertSession(session);
      return true;
    } catch {
      return false;
    }
  }

  if (eventName === 'turn_ux_plan' && isRecord(message.data)) {
    const payload = message.data;
    const sessionId = normalizeOptionalString(payload.session_id) || '';
    const turnId = normalizeOptionalString(payload.turn_id) || '';
    const uxPlan = normalizeTurnUxPlan(payload.ux_plan);

    if (!sessionId || !turnId || !uxPlan) {
      return false;
    }

    conversationStore.applyTurnUxPlan({ sessionId, turnId, uxPlan });
    return true;
  }

  if (eventName === 'execution_trace_update' && isRecord(message.data)) {
    const payload = message.data;
    const sessionId = normalizeOptionalString(payload.session_id) || '';
    const turnId = normalizeOptionalString(payload.turn_id) || '';
    const summary = normalizeTraceSummary(payload.trace_summary);
    if (sessionId && turnId && summary) {
      useChatTraceStore.getState().upsertSummary(summary);
      conversationStore.upsertTraceSummary(sessionId, turnId, summary);
      return true;
    }
    return Boolean(sessionId && turnId);
  }

  if (eventName === 'context_usage' && isRecord(message.data)) {
    const parsed = contextUsageSchema.safeParse(message.data);
    if (!parsed.success) return false;
    const payload = parsed.data;
    useContextUsageStore.getState().update(payload.session_id, {
      ...payload, turn_id: payload.turn_id ?? null, updated_at_ms: payload.updated_at_ms ?? undefined,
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
