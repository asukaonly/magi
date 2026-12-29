import { describe, expect, it } from 'vitest';
import { getExecutionActionState } from '@/domain/chat/presentation';
import {
  applyAgentResponse, createPendingTurn, normalizeHistoryMessages, type ChatTimelineMessage,
} from '@/domain/chat/state';
import { mergeHistorySnapshot, upsertTimelineMessage } from '@/domain/chat/timeline';
import { applyTurnProgress } from '@/domain/chat/turn-progress';
import { applyStreamTextDelta, applyStreamTextFlush } from '@/stores/conversation-streaming';
import { turnProgress } from '@/test/trace';

const turnId = 'turn';
const active = () => normalizeHistoryMessages(turnProgress(turnId).messages);
const draft = () => applyStreamTextDelta(active(), { turnId, textDelta: 'Provisional' }).messages;
const control = (message: ChatTimelineMessage) => getExecutionActionState(message, {
  executionControlByTurnId: {}, cancellingTurnIds: [], detachingTurnIds: [],
});

describe('timeline ownership of drafts and progress', () => {
  it.each(['streaming', 'flushed'])('retains %s text across a nonterminal history refresh', state => {
    const messages = state === 'streaming' ? draft() : applyStreamTextFlush(draft(), { turnId }).messages;
    const latest = active();
    const next = mergeHistorySnapshot(messages, latest);
    expect(next).toHaveLength(2);
    const preview = next.find(item => item.role === 'assistant')!;
    expect(preview).toMatchObject({ kind: 'assistant', content: 'Provisional', streaming: state === 'streaming' });
    expect(control(preview)).toMatchObject({ executionState: 'running', showCancelButton: true });
    expect(applyStreamTextDelta(next, { turnId, textDelta: ' text' }).messages[1].content).toBe('Provisional text');
  });

  it('keeps the bound run on an interim upsert without a history projection', () => {
    const [interim] = normalizeHistoryMessages([{
      turn_id: turnId, role: 'assistant', kind: 'assistant', message_id: 'interim',
      message_kind: 'assistant_interim', content: 'Checking', timestamp: 11, run_state: null,
    }]);
    const next = upsertTimelineMessage(active(), interim);
    expect(next[1].content).toBe('Checking');
    expect(control(next[1])).toMatchObject({ executionState: 'running', showDetachButton: true });
  });

  it('discards stale running metadata when the accepted reply takes the draft slot', () => {
    const final = applyAgentResponse(draft(), { turnId, content: 'Final', messageId: 'answer', timestamp: 20 });
    expect(final[1].runState?.state).not.toBe('running');
    expect(final[1].traceSummary?.status).not.toBe('running');
    expect(control(final[1])).toMatchObject({ executionState: 'completed', showDetachButton: false });
    expect(upsertTimelineMessage(final, draft()[1])).toBe(final);
    expect(upsertTimelineMessage(final, active()[1])).toBe(final);
  });

  it('keeps the status of an accepted partial result across duplicate delivery', () => {
    const partial = normalizeHistoryMessages(turnProgress(turnId, { state: 'partial' }).messages);
    const delivered = applyAgentResponse(partial, { turnId, content: 'Receipt', messageId: 'answer', timestamp: 20 });
    expect(delivered[1].runState?.state).toBe('partial');
    const other = upsertTimelineMessage(delivered, { ...delivered[1], runState: null, traceSummary: null });
    expect(other[1].runState?.state).toBe('partial');
  });

  it('closes a provisional slot on cancellation and ignores a late draft', () => {
    const cancelled = normalizeHistoryMessages(turnProgress(turnId, { state: 'cancelled' }).messages);
    const next = applyTurnProgress(draft(), turnId, cancelled);
    expect(next[1]).toMatchObject({ kind: 'status', content: 'cancelled', runState: { state: 'cancelled' } });
    expect(next[1].streaming).toBeFalsy();
    expect(upsertTimelineMessage(next, draft()[1])).toBe(next);
    expect(mergeHistorySnapshot(draft(), cancelled.slice(0, 1))).toHaveLength(1);
    expect(applyTurnProgress(draft(), turnId, cancelled.slice(0, 1))).toHaveLength(1);
  });

  it('keeps the history reaction and removes the preview after a missed close event', () => {
    const input = createPendingTurn('Message', turnId, 1)[0];
    expect(mergeHistorySnapshot(draft(), [{ ...input, reaction: '👌' }])).toEqual([
      expect.objectContaining({ role: 'user', reaction: '👌' }),
    ]);
  });
});
