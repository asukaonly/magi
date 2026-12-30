import { chatTrace } from '@/test/trace';
import nativeNotification from '../../../contracts/api/frontend-native-notification.json';
import { validateProductEvent, validateProductTurnControl } from '@/api/generated/product-events-validators';
import { messagesApi } from '@/api/modules/messages';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import examples from '../../../contracts/api/frontend-events-examples.json';
import { parseConversationHistory, parseChatMessage, parseChatSession, validateRunEvent } from '@/api/event-contract';
import { resetRealtimeChatProjectionRetirementForTests } from '@/realtime/chat-projection-retirement';
import { applyRealtimeStoreProjection } from '@/realtime/store-projection';
import { useConversationStore } from '@/stores/conversation-store';
import { useBackgroundTaskStore } from '@/stores/background-tasks';
import { backgroundTasksApi } from '@/api/modules/backgroundTasks';
import { projectChatRealtimeEffectPlan, createChatRealtimeResponseTracker } from '@/domain/chat/realtime';

const current = <T extends { user_id: string }>(event: T) => ({ ...event, user_id: 'local_user' });

const { get } = vi.hoisted(() => ({ get: vi.fn<(path: string) => Promise<unknown>>() }));
vi.mock('@/api/client', () => ({ api: { get }, unwrapGatewayPayload: (value: unknown) => value }));

beforeEach(() => {
  get.mockReset();
  resetRealtimeChatProjectionRetirementForTests();
  useConversationStore.getState().reset();
  useBackgroundTaskStore.getState().reset();
});

describe('production chat and task serialization contracts', () => {
  it('accepts actual Python serializers and notification builders', () => {
    expect(parseChatMessage(examples.message).content).toBe('Hello');
    expect(parseChatSession(examples.session).history_version).toBe(0);
    expect(validateRunEvent(examples.runEvent)).toBe(true);
    expect(validateProductTurnControl(examples.control)).toBe(true);
    expect(applyRealtimeStoreProjection({ event: 'chat_message_upserted', data: current(examples.upsert) })).toBe(true);
    expect(useConversationStore.getState().messagesBySession['fixture-session'][0].content).toBe('Hello');
    expect(applyRealtimeStoreProjection({ event: 'agent_response', data: current(examples.response) })).toBe(true);
    expect(applyRealtimeStoreProjection({ event: 'chat_message_hidden', data: current(examples.hidden) })).toBe(true);
    expect(useConversationStore.getState().messagesBySession['fixture-session']).toEqual([]);
    expect(applyRealtimeStoreProjection({ event: 'agent_response', data: current(examples.response) })).toBe(false);
    expect(applyRealtimeStoreProjection({ event: 'chat_message_upserted', data: current(examples.upsert) })).toBe(false);
    expect(useConversationStore.getState().messagesBySession['fixture-session']).toEqual([]);
    expect(applyRealtimeStoreProjection({ event: 'agent_response', data: { ...current(examples.response), message_id: 'replacement' } })).toBe(true);
    expect(applyRealtimeStoreProjection({ event: 'agent_response_chunk', data: current(examples.chunk) })).toBe(true);
  });

  it.each([
    { ...examples.message, content: 123 },
    { ...examples.message, role: 'system' },
    { ...examples.message, attachments: [{ attachment_id: 'a', kind: 'file', original_name: 1 }] },
    { ...examples.message, run_state: { state: 'running', can_cancel: 'false' } },
  ])('rejects malformed message fields without partially changing the stores', message => {
    expect(() => parseChatMessage(message)).toThrow();
    expect(applyRealtimeStoreProjection({ event: 'chat_message_upserted', data: { ...current(examples.upsert), message } })).toBe(false);
    expect(useConversationStore.getState().messagesBySession).toEqual({});
  });

  it('reads owner-serialized session and notification fixtures through the real clients', async () => {
    expect(validateProductEvent(nativeNotification)).toBe(true);
    get.mockResolvedValueOnce(examples.sessionPage);
    await expect(messagesApi.listSessions('fixture-user')).resolves.toEqual(examples.sessionPage);
    get.mockResolvedValueOnce(examples.historyPage);
    await expect(messagesApi.getHistory('fixture-user', 'fixture-session')).resolves.toEqual(examples.historyPage);
    expect(examples.historyPage.messages).toEqual([examples.upsert.message]);
    get.mockResolvedValueOnce({ ...examples.sessionPage, sessions: [{ ...examples.sessionPage.sessions[0], history_version: '7' }] });
    await expect(messagesApi.listSessions('fixture-user')).rejects.toThrow();
  });

  it('accepts only a scoped, content-free chat projection hint', () => {
    const hint = { ...nativeNotification, event_type: 'chat_memory_projected', data: examples.memoryProjected };
    expect(validateProductEvent(hint)).toBe(true);
    expect(validateProductEvent({ ...hint, data: { ...hint.data, text: 'private' } })).toBe(false);
    expect(validateProductEvent({ ...hint, data: { ...hint.data, message_id: '' } })).toBe(false);
  });

  it('rejects inconsistent pagination and validates an exact session identity', async () => {
    for (const metadata of [
      { has_more: true, next_before: null },
      { has_more: false, next_before: 'unexpected-page' },
      { not_modified: true },
    ]) {
      get.mockResolvedValueOnce({ ...examples.sessionPage, ...metadata });
      await expect(messagesApi.listSessions('fixture-user')).rejects.toThrow();
    }
    get.mockResolvedValueOnce(examples.sessionPage.sessions[0]);
    await expect(messagesApi.getSession('fixture-user', examples.sessionPage.sessions[0].session_id)).resolves.toEqual(examples.sessionPage.sessions[0]);
    get.mockResolvedValueOnce(examples.sessionPage.sessions[0]);
    await expect(messagesApi.getSession('fixture-user', 'other-session')).rejects.toThrow('identity mismatch');
  });

  it('checks history data before accepting empty or complete transcripts', async () => {
    const history = { revision: 'test:1', not_modified: false, has_more: false, next_before: null, user_id: 'fixture-user', session_id: 'fixture-session', messages: [examples.message], count: 1, history_version: 1, context_usage: null };
    get.mockResolvedValueOnce(history);
    await expect(messagesApi.getHistory('fixture-user', 'fixture-session')).resolves.toEqual(history);
    get.mockResolvedValueOnce({ ...history, messages: [] });
    await expect(messagesApi.getHistory('fixture-user', 'fixture-session')).rejects.toThrow();
    get.mockResolvedValueOnce({ ...history, messages: [], count: 0 });
    await expect(messagesApi.getHistory('fixture-user', 'fixture-session')).resolves.toMatchObject({ messages: [], count: 0 });
  });

  it('rejects mismatched session summaries before writing a message or deleting it', () => {
    const summary = { ...examples.session, session_id: 'other-session' };
    expect(applyRealtimeStoreProjection({ event: 'chat_message_upserted', data: { ...current(examples.upsert), session_summary: summary } })).toBe(false);
    expect(applyRealtimeStoreProjection({ event: 'chat_message_hidden', data: { ...current(examples.hidden), session_summary: summary } })).toBe(false);
    expect(useConversationStore.getState().messagesBySession).toEqual({});
  });

  it('consumes tasks only through validated REST snapshots after gateway invalidation', async () => {
    expect(applyRealtimeStoreProjection({ event: 'background_task_state_changed', data: examples.task })).toBe(false);
    for (const task of [
      { ...examples.task, result_payload: {} },
      { ...examples.task, can_retry: 'yes' },
      { ...examples.task, spec: { ...examples.task.spec, agent_run_checkpoint: {} } },
    ]) {
      get.mockResolvedValueOnce({ tasks: [task], active_count: 1, total: 1 });
      await expect(backgroundTasksApi.list()).rejects.toThrow();
    }
    expect(applyRealtimeStoreProjection({ event: 'background_task_state_changed', data: { task_id: 't', status: 'running' } })).toBe(false);
    get.mockResolvedValueOnce({ tasks: [{ ...examples.task, status: 'unknown' }], active_count: 1, total: 1 });
    await expect(backgroundTasksApi.list()).rejects.toThrow();
    get.mockResolvedValueOnce({ tasks: [examples.task], active_count: 1, total: 1 });
    await expect(backgroundTasksApi.list()).resolves.toMatchObject({ tasks: [{ status: 'suspended_waiting_user' }] });
  });

  it('bounds invalid rhythm tracking as well as valid tracking', () => {
    const tracker = createChatRealtimeResponseTracker();
    for (let index = 0; index < 33; index += 1) {
      tracker.observeRhythm({ session_id: 's', turn_id: `turn-${index}` });
    }
    expect(tracker.observeRhythm({
      session_id: 's', turn_id: 'turn-0', message_id: 'new-message',
      message_payload: { rhythm: { segment_index: 0, segment_count: 1 } },
    })).toBe(true);
  });

  it('does not clear pending turns with a coerced identity or a malformed final flag', () => {
    for (const data of [
      { session_id: 12, turn_id: 'turn', is_final: true },
      { session_id: '12', turn_id: 'turn', is_final: 'false' },
    ]) {
      expect(projectChatRealtimeEffectPlan({ event: 'agent_response', data }, {
        allowInterjection: false, turnsBySession: { '12': 'turn' },
      }).clearPendingResponseTurn).toBeUndefined();
    }
  });
});


describe('execution control audience', () => {
  const control = { ...examples.control, state: 'running', can_cancel: true, user_id: 'local_user' };
  const effect = (data: unknown) => projectChatRealtimeEffectPlan(
    { event: 'turn_execution_control', data }, { allowInterjection: true, turnsBySession: {} },
  );
  it('publishes a typed hint for the current user only', () => {
    expect(effect(control).turnExecutionControlPayload).toEqual(control);
    for (const bad of [
      examples.control, { ...control, user_id: '' }, { ...control, turn_id: ' ' },
      { ...control, can_cancel: null }, { ...control, timestamp: 'invalid' },
      { ...control, session_id: '' }, { ...control, state: '' }, { ...control, extra: true },
    ]) {
      expect(effect(bad)).toEqual({ syncSession: false });
    }
  });
});


describe('execution summary identity', () => {
  it('parses a complete summary only on the matching history turn', () => {
    const turn_id = 'accepted-turn';
    const trace_summary = chatTrace(turn_id).trace.summary;
    const message = { ...examples.message, turn_id, trace_summary };
    expect(parseChatMessage(message).trace_summary).toEqual(trace_summary);
    for (const faulty of [
      { ...trace_summary, turn_id: 'other' }, { ...trace_summary, trace_available: 'false' },
      { ...trace_summary, active_steps: -1 }, { turn_id, status: 'completed' },
    ]) expect(() => parseChatMessage({ ...message, trace_summary: faulty })).toThrow();
  });
});


describe('product event ownership', () => {
  const pending = { allowInterjection: false, turnsBySession: { 'fixture-session': 'fixture-turn' } };

  it.each([
    ['agent_response', examples.response], ['agent_response_chunk', examples.chunk],
    ['chat_message_hidden', examples.hidden], ['chat_message_upserted', examples.upsert],
    ['turn_ux_plan', examples.presentation], ['turn_execution_control', examples.control],
    ['context_usage', examples.usage],
  ] as const)('applies %s only for the signed-in user', (event, data) => {
    expect(applyRealtimeStoreProjection({ event, data })).toBe(false);
    expect(projectChatRealtimeEffectPlan({ event, data }, pending)).toEqual({ syncSession: false });
    expect(applyRealtimeStoreProjection({ event, data: current(data) })).toBe(true);
  });

  it.each([
    ['chat_message_upserted', { ...current(examples.upsert), message_id: 'different' }],
    ['chat_message_upserted', { ...current(examples.upsert), session_summary: { ...examples.session, session_id: 'different' } }],
    ['chat_message_hidden', { ...current(examples.hidden), message_id: ' ' }],
    ['agent_response', { ...current(examples.response), message_kind: 'assistant_reaction' }],
    ['agent_response', { ...current(examples.response), is_final: false }],
    ['agent_response', { ...current(examples.response), message_id: ' ' }],
    ['agent_response', { ...current(examples.response), attachments: [{ kind: 'file' }] }],
    ['agent_response', { ...current(examples.response), ux_plan: examples.presentation.ux_plan }],
    ['agent_response_chunk', { ...current(examples.chunk), is_final: true }],
    ['turn_ux_plan', { ...current(examples.presentation), ux_plan: { assistant_surface_mode: 'final_only' } }],
    ['turn_ux_plan', { ...current(examples.presentation), ux_plan: { assistant_surface_mode: 'reaction_only' } }],
  ] as const)('rejects conflicting %s metadata before projection and settlement', (event, data) => {
    expect(applyRealtimeStoreProjection({ event, data })).toBe(false);
    expect(projectChatRealtimeEffectPlan({ event, data }, pending)).toEqual({ syncSession: false });
    expect(useConversationStore.getState().messagesBySession).toEqual({});
  });
});


describe('committed reply identity', () => {
  it.each(['agent_response', 'chat_message_upserted'])('rejects a conflicting %s before it can complete a different turn', event => {
    expect(applyRealtimeStoreProjection({ event: 'agent_response', data: current(examples.response) })).toBe(true);
    const data = event === 'agent_response'
      ? { ...current(examples.response), turn_id: 'other' }
      : { ...current(examples.upsert), message: { ...examples.message, turn_id: 'other' } };
    const before = useConversationStore.getState();
    expect(applyRealtimeStoreProjection({ event, data })).toBe(false);
    expect(useConversationStore.getState()).toBe(before);
  });

  it('requires stored reply IDs in history and permits anonymous status cards', () => {
    const anonymous = { ...examples.message, message_id: null };
    expect(() => parseChatMessage(anonymous)).toThrow();
    expect(parseChatMessage({ ...examples.message, turn_id: null }).turn_id).toBeNull();
    expect(() => parseChatMessage({ ...examples.message, turn_id: ' ' })).toThrow();
    expect(() => parseChatMessage({ ...examples.message, role: 'user', kind: 'user' })).toThrow();
    expect(parseChatMessage({ ...anonymous, message_kind: null, kind: 'status' }).kind).toBe('status');
  });
});


describe('history request ownership', () => {
  const { historyPage: history, sessionPage: list } = examples;

  it('rejects a different owner even on a page with no items', async () => {
    get.mockResolvedValueOnce({ ...list, sessions: [], count: 0 });
    await expect(messagesApi.listSessions()).rejects.toThrow('identity');
    for (const page of [{ ...history, user_id: 'other' }, { ...history, session_id: 'other' }]) {
      get.mockResolvedValueOnce({ ...page, messages: [], count: 0 });
      await expect(messagesApi.getHistory(history.user_id, history.session_id)).rejects.toThrow('identity');
    }
  });

  it('keeps every returned row within a requested turn', async () => {
    get.mockResolvedValueOnce(history);
    await expect(messagesApi.getHistory(history.user_id, history.session_id, { turn_id: 'other' }))
      .rejects.toThrow('identity');
    get.mockResolvedValueOnce(history);
    await expect(messagesApi.getHistory(history.user_id, history.session_id, { turn_id: 'fixture-turn' }))
      .resolves.toEqual(history);
  });

  it('requires the context meter to refer to its history owner', async () => {
    const usage = { ...examples.usage };
    const { timestamp: _timestamp, ...context } = usage;
    for (const other of [{ user_id: 'other' }, { session_id: 'other' }]) {
      get.mockResolvedValueOnce({ ...history, context_usage: { ...context, ...other } });
      await expect(messagesApi.getHistory(history.user_id, history.session_id)).rejects.toThrow();
    }
    get.mockResolvedValueOnce({ ...history, context_usage: context });
    const page = await messagesApi.getHistory(history.user_id, history.session_id);
    expect(page.context_usage).toEqual(context);
    expect(parseConversationHistory(JSON.parse(JSON.stringify(page)))).toEqual(page);
  });
});
