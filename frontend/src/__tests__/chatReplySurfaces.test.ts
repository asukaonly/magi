import { describe, expect, it } from 'vitest';
import {
  applyAgentResponse,
  applyTurnUxPlan,
  normalizeTurnUxPlan,
  type ChatTimelineMessage,
} from '@/domain/chat/state';

const user: ChatTimelineMessage = {
  id: 'u', turnId: 't', kind: 'user', role: 'user', content: 'Thanks!', timestamp: 1,
};
const slot: ChatTimelineMessage = {
  id: 'stream_t', turnId: 't', kind: 'assistant', role: 'assistant', content: '', streaming: true, timestamp: 2,
};
const status: ChatTimelineMessage = { ...slot, id: 'progress', kind: 'status' };
const plan: ChatTimelineMessage = { ...status, id: 'plan', messageKind: 'plan_state', messageId: 'plan' };
const reply: ChatTimelineMessage = {
  ...slot, id: 'a', messageId: 'a', messageKind: 'assistant_final', content: 'Saved', streaming: false,
};
const other: ChatTimelineMessage = { ...slot, id: 'stream_other', turnId: 'other' };

describe('accepted turn presentation', () => {
  it.each([
    { assistant_surface_mode: 'unknown' },
    { assistant_surface_mode: ['final_only'] },
    { assistant_surface_mode: 'final_only', allow_trace_collapse: 'false' },
    { assistant_surface_mode: 'reaction_only' },
    { assistant_surface_mode: 'reaction_only', reaction_emoji: 34 },
    { assistant_surface_mode: 'reaction_only', reaction_emoji: '   ' },
  ])('rejects malformed plans %j', raw => {
    expect(normalizeTurnUxPlan(raw)).toBeNull();
  });

  it.each(['none', 'reaction_only'] as const)('retires only transient output for %s', mode => {
    const incoming = mode === 'reaction_only'
      ? { assistantSurfaceMode: mode, reactionEmoji: '👌' }
      : { assistantSurfaceMode: mode };
    const next = applyTurnUxPlan([user, slot, status, plan, other], 't', incoming);
    expect(next.map(message => message.id)).toEqual(['u', 'plan', 'stream_other']);
    expect(next[0].reaction).toEqual(incoming.reactionEmoji);
    expect(next[1]).toEqual(plan);
    expect(next[2]).toEqual(other);
  });

  it.each(['assistant_final', 'assistant_rhythm_segment'])('keeps a %s on a late non-message event', kind => {
    const initial = [user, plan, { ...reply, messageKind: kind }, other];
    expect(applyTurnUxPlan(initial, 't', { assistantSurfaceMode: 'reaction_only', reactionEmoji: '👌' }))
      .toEqual(initial);
    expect(applyAgentResponse(initial, { turnId: 't', messageKind: 'assistant_reaction', content: '👌' }))
      .toEqual(initial);
  });
});


describe('delivery identity', () => {
  const result = { content: 'Saved', turnId: 't', messageId: 'a', messageKind: 'assistant_final' };

  it('never consumes progress from a different turn', () => {
    const progress: ChatTimelineMessage = { ...status, turnId: 'other' };
    const next = applyAgentResponse([user, progress], result);
    expect(next.map(item => item.id)).toEqual(['u', 'a', 'progress']);
    expect(next[2]).toEqual(progress);
  });

  it('keeps a question and plan next to the reply and replaces only the stream', () => {
    const ask = { ...reply, id: 'ask', messageId: 'ask', messageKind: 'ask_request', content: 'Which branch?' };
    const next = applyAgentResponse([user, ask, plan, slot], result);
    expect(next.map(item => item.id)).toEqual(['u', 'ask', 'plan', 'a']);
    expect(next[1]).toEqual(ask);
    expect(next[3].streaming).toBeFalsy();
  });

  it('does not cross turn boundaries on a repeated segment ID', () => {
    const initial = [user, { ...reply, messageKind: 'assistant_rhythm_segment' }];
    expect(applyAgentResponse(initial, {
      ...result, turnId: 'other', messageKind: 'assistant_rhythm_segment', content: 'different',
    })).toEqual(initial);
  });

  it('rejects another final identity for one accepted turn', () => {
    const initial = [user, reply];
    expect(applyAgentResponse(initial, { ...result, messageId: 'other', content: 'different' })).toEqual(initial);
  });
});
