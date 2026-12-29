import { describe, expect, it } from 'vitest';
import { getExecutionActionState, projectChatTimelineMessage } from '@/domain/chat/presentation';
import {
  applyTurnUxPlan, createPendingTurn, normalizeHistoryMessages, type ChatTimelineMessage,
} from '@/domain/chat/state';
import { mergeHistorySnapshot, upsertTimelineMessage } from '@/domain/chat/timeline';
import { applyTurnProgress } from '@/domain/chat/turn-progress';
import { applyChatPreview } from '@/domain/chat/preview';
import { previewChunk } from '@/test/preview';
import { turnProgress } from '@/test/trace';

const turnId = 'turn';
const active = () => normalizeHistoryMessages(turnProgress(turnId).messages);
const draft = () => applyChatPreview(active(), previewChunk(turnId, 0, { kind: 'text_delta', text: 'Provisional' }));
const control = (message: ChatTimelineMessage) => getExecutionActionState(message, {
  executionControlByTurnId: {}, cancellingTurnIds: [], detachingTurnIds: [],
});

describe('timeline ownership of drafts and progress', () => {
  const answer: ChatTimelineMessage = {
    turnId, id: 'answer', messageId: 'answer', messageKind: 'assistant_final', role: 'assistant',
    kind: 'assistant', timestamp: 20, content: 'Final', streaming: false,
  };
  it.each(['streaming', 'flushed'])('retains %s text across a nonterminal history refresh', state => {
    const messages = state === 'streaming' ? draft() : applyChatPreview(draft(), previewChunk(turnId, 1, { kind: 'text_flush' }));
    const latest = active();
    const next = mergeHistorySnapshot(messages, latest);
    expect(next).toHaveLength(2);
    const preview = next.find(item => item.role === 'assistant')!;
    expect(preview).toMatchObject({ kind: 'assistant', content: 'Provisional', streaming: state === 'streaming' });
    expect(control(preview)).toMatchObject({ executionState: 'running', showCancelButton: true });
    expect(applyChatPreview(next, previewChunk(turnId, state === 'streaming' ? 1 : 2, { kind: 'text_delta', text: ' text' }))[1].content).toBe('Provisional text');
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
    const final = upsertTimelineMessage(draft(), answer);
    expect(final[1].runState?.state).not.toBe('running');
    expect(final[1].traceSummary?.status).not.toBe('running');
    expect(control(final[1])).toMatchObject({ executionState: 'completed', showDetachButton: false });
    expect(upsertTimelineMessage(final, draft()[1])).toBe(final);
    expect(upsertTimelineMessage(final, active()[1])).toBe(final);
  });

  it('keeps the status of an accepted partial result across duplicate delivery', () => {
    const partial = normalizeHistoryMessages(turnProgress(turnId, { state: 'partial' }).messages);
    const delivered = upsertTimelineMessage(partial, { ...answer, content: 'Receipt' });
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


});


describe('single reaction target', () => {
  const [input] = createPendingTurn('Hello', turnId, 1);
  const accepted = normalizeHistoryMessages([{
    message_id: 'input', role: 'user', kind: 'user', content: 'Hello', timestamp: 1,
    message_kind: 'user_text', turn_id: turnId,
    label: { source: 'reaction_only', applied_by: 'assistant', text: '👌', kind: 'emoji', created_at_ms: 1000 },
  }])[0];
  const presentation = { assistantSurfaceMode: 'reaction_only', reactionEmoji: '🫡' } as const;

  it('recognizes the persisted user label after a missed presentation or closing event', () => {
    const fromHistory = mergeHistorySnapshot(draft(), [accepted]);
    expect(fromHistory).toHaveLength(1);
    expect(applyChatPreview(fromHistory, previewChunk(turnId, 2, { kind: 'text_delta', text: 'late' }))).toBe(fromHistory);
    expect(applyTurnUxPlan(fromHistory, turnId, presentation)).toBe(fromHistory);
  });

  it('targets the original user input and defers to its durable label on refresh', () => {
    const answer = { ...input, messageId: 'ask', messageKind: 'ask_response', id: 'ask', content: 'Yes', timestamp: 2000 };
    const live = applyTurnUxPlan([input, answer], turnId, presentation);
    expect(live[1]).toBe(answer);
    const refreshed = mergeHistorySnapshot(live, [accepted, answer]);
    expect(refreshed.map(message => message.messageId)).toEqual(['input', 'ask']);
    const row = projectChatTimelineMessage(refreshed[0]);
    if (row.surface !== 'transcript') throw new Error('The input must stay visible');
    expect(row.transcript.belowBubble).toMatchObject({
      label: { text: '👌' }, showMessageLabel: true, showReactionBadge: false, reactionText: null,
    });
  });
});
