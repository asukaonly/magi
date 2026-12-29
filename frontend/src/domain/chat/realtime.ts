import { isRecord } from '@/utils/value-guards';
import { type ExecutionControlPayload, isCurrentTurnControl, readCurrentUpsert, readCurrentResponse } from '@/api/event-contract';
import {
  readRhythmSegmentMeta,
} from '@/domain/chat/rhythm';
import {
  isTerminalRunState,
  type PendingResponseTurnIdentity,
  type PendingResponseTurnsBySession,
} from '@/domain/chat/turn-completion';

type ChatRealtimeEnvelope = {
  event?: string | null;
  type?: string | null;
  data?: unknown;
};

type PendingTurnState = {
  allowInterjection: boolean;
  turnsBySession: PendingResponseTurnsBySession;
};

export type ChatRealtimeEffectPlan = {
  refreshTrace?: PendingResponseTurnIdentity;
  turnExecutionControlPayload?: ExecutionControlPayload;
  syncSession: boolean;
  clearPendingResponseTurn?: PendingResponseTurnIdentity;
  reconcilePendingResponseTurn?: PendingResponseTurnIdentity;
};

const EMPTY_PLAN: ChatRealtimeEffectPlan = {
  syncSession: false,
};

const readText = (value: unknown): string => typeof value === 'string' ? value.trim() : '';

const readPayloadTurnIdentity = (
  payload: unknown,
): PendingResponseTurnIdentity | null => {
  if (!isRecord(payload)) return null;
  const sessionId = readText(payload.session_id);
  const turnId = readText(payload.turn_id);
  return sessionId && turnId ? { sessionId, turnId } : null;
};


const matchesPendingTurn = (
  payload: unknown,
  pendingTurnState: PendingTurnState,
): PendingResponseTurnIdentity | null => {
  if (pendingTurnState.allowInterjection) {
    return null;
  }
  const identity = readPayloadTurnIdentity(payload);
  if (!identity) {
    return null;
  }
  const pendingTurnId = String(
    pendingTurnState.turnsBySession[identity.sessionId] || '',
  ).trim();
  if (!pendingTurnId || identity.turnId !== pendingTurnId) {
    return null;
  }
  return identity;
};

type TrackedRhythmTurn = {
  segmentCount: number;
  segmentIds: Map<number, string>;
  invalid: boolean;
  completed: boolean;
};

export type ChatRealtimeResponseTracker = {
  observeRhythm: (payload: unknown) => boolean;
  reset: (identity?: PendingResponseTurnIdentity) => void;
};

const MAX_TRACKED_RHYTHM_TURNS = 32;

export const createChatRealtimeResponseTracker = (): ChatRealtimeResponseTracker => {
  const turns = new Map<string, TrackedRhythmTurn>();

  const reset = (identity?: PendingResponseTurnIdentity) => {
    if (identity?.sessionId && identity.turnId) {
      turns.delete(`${identity.sessionId}\u0000${identity.turnId}`);
      return;
    }
    turns.clear();
  };

  const observeRhythm = (payload: unknown): boolean => {
    const identity = readPayloadTurnIdentity(payload);
    if (!identity) {
      return false;
    }
    if (!isRecord(payload)) return false;
    const turnKey = `${identity.sessionId}\u0000${identity.turnId}`;
    if (!turns.has(turnKey) && turns.size >= MAX_TRACKED_RHYTHM_TURNS) {
      const oldestKey = turns.keys().next().value;
      if (oldestKey !== undefined) turns.delete(oldestKey);
    }
    const meta = isRecord(payload.message_payload)
      ? readRhythmSegmentMeta(payload.message_payload.rhythm)
      : null;
    if (!meta) {
      const existing = turns.get(turnKey);
      if (existing) {
        existing.invalid = true;
      } else {
        turns.set(turnKey, {
          segmentCount: 1,
          segmentIds: new Map(),
          invalid: true,
          completed: false,
        });
      }
      return false;
    }

    let state = turns.get(turnKey);
    if (!state) {
      state = {
        segmentCount: meta.segmentCount,
        segmentIds: new Map(),
        invalid: false,
        completed: false,
      };
      turns.set(turnKey, state);
    }
    if (state.completed) {
      return false;
    }
    if (state.segmentCount !== meta.segmentCount) {
      state.invalid = true;
      return false;
    }

    const messageId = readText(payload.message_id);
    const previous = state.segmentIds.get(meta.segmentIndex);
    if (!messageId || (previous !== undefined && previous !== messageId)
        || (previous === undefined && Array.from(state.segmentIds.values()).includes(messageId))) {
      state.invalid = true;
      return false;
    }
    state.segmentIds.set(meta.segmentIndex, messageId);
    if (state.invalid || state.segmentIds.size !== state.segmentCount) return false;
    state.completed = true;
    return true;
  };

  return { observeRhythm, reset };
};

const isTerminalAgentResponse = (
  payload: Record<string, unknown>,
  responseTracker?: ChatRealtimeResponseTracker,
): boolean => {
  if (payload.is_final !== true) return false;
  if (payload.message_kind === 'assistant_rhythm_segment') return responseTracker?.observeRhythm(payload) ?? false;
  const identity = readPayloadTurnIdentity(payload);
  if (!identity) return false;
  responseTracker?.reset(identity);
  return true;
};

export const projectChatRealtimeEffectPlan = (
  envelope: ChatRealtimeEnvelope,
  pendingTurnState: PendingTurnState,
  responseTracker?: ChatRealtimeResponseTracker,
): ChatRealtimeEffectPlan => {
  const eventName = envelope.event || envelope.type;
  const payload = envelope.data;
  if (!isRecord(payload)) return EMPTY_PLAN;

  if (eventName === 'turn_execution_control') {
    if (!isCurrentTurnControl(payload)) return EMPTY_PLAN;
    const state = payload.state.toLowerCase();
    const matchesPending = matchesPendingTurn(payload, pendingTurnState);
    const terminal = isTerminalRunState(state);
    return {
      ...EMPTY_PLAN,
      turnExecutionControlPayload: payload,
      reconcilePendingResponseTurn: (
        matchesPending && terminal
          ? matchesPending
          : undefined
      ),
    };
  }

  if (eventName === 'chat_message_upserted') {
    const upsert = readCurrentUpsert(payload);
    if (!upsert) return EMPTY_PLAN;
    const { message } = upsert;
    return {
      ...EMPTY_PLAN,
      clearPendingResponseTurn: (
        message.role === 'assistant' && message.message_kind === 'assistant_final'
          ? matchesPendingTurn({ session_id: upsert.session_id, turn_id: message.turn_id }, pendingTurnState) || undefined
          : undefined
      ),
    };
  }

  if (eventName !== 'agent_response') return EMPTY_PLAN;
  const response = readCurrentResponse(payload);
  if (!response) return EMPTY_PLAN;
  const matchesPending = matchesPendingTurn(response, pendingTurnState);
  return {
    refreshTrace: readPayloadTurnIdentity(response) ?? undefined,
    syncSession: response.message_kind !== 'assistant_rhythm_segment',
    clearPendingResponseTurn: (
      matchesPending && isTerminalAgentResponse(response, responseTracker)
        ? matchesPending
        : undefined
    ),
  };
};
