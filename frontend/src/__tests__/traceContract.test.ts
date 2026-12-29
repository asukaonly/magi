import { describe, expect, it, vi } from 'vitest';
import { api } from '@/api/client';
import { messagesApi } from '@/api/modules/messages';
import { chatTrace } from '@/test/trace';

vi.mock('@/api/client', async (importOriginal) => ({
  ...await importOriginal<typeof import('@/api/client')>(),
  api: { get: vi.fn() },
}));

async function read(data: unknown) {
  vi.mocked(api.get).mockResolvedValueOnce({ success: true, message: '', data });
  return messagesApi.getTrace('local_user', 'session', 'view');
}

describe('trace wire contract', () => {
  const body = chatTrace();
  const { trace, task_usage: usage } = body;
  const { root, summary } = trace;
  const scope = { user_id: body.user_id, session_id: body.session_id, turn_id: body.turn_id };

  it('binds the trace to the request and keeps unpriced work separate', async () => {
    expect(await read(body)).toEqual(body);
    expect(api.get).toHaveBeenCalledWith('/messages/trace', {
      params: { user_id: 'local_user', session_id: 'session', turn_id: 'view' },
    });
    const absent = { ...scope, success: false, trace: null, task_usage: null };
    expect(await read(absent)).toEqual(absent);
    const noLedger = { ...body, task_usage: null };
    expect(await read(noLedger)).toEqual(noLedger);
  });

  it.each([
    {}, scope, { ...body, success: false }, { ...body, trace: null },
    { ...body, session_id: 'elsewhere' }, { ...body, turn_id: 'other' }, { ...body, user_id: 'foreign' },
    { ...body, trace: { ...trace, user_id: 'foreign' } }, { ...body, trace: { ...trace, session_id: 'other' } },
    { ...body, trace: { ...trace, turn_id: 'other' } },
    { ...body, trace: { ...trace, summary: { ...summary, turn_id: 'other' } } },
    { ...body, trace: { ...trace, summary: { ...summary, total_input_tokens: '91234' } } },
    { ...body, trace: { ...trace, root: { ...root, children: [{ ...root, status: 1 }] } } },
    { ...body, trace: { ...trace, context_sent: { provider: 'PRIVATE-CONTEXT' } } },
    { ...body, trace: { ...trace, task_root_turn_id: 'private' } },
  ])('rejects a mismatched or malformed result (%#)', async (value) => {
    await expect(read(value)).rejects.toMatchObject({ code: 'INVALID_API_RESPONSE' });
  });

  it.each([
    { dispatches: 0 }, { retries: 5 }, { observed_decisions: 4 }, { known_tokens: 10 },
    { unpriced: 0 }, { auxiliary: 1 }, { unmetered: -1 }, { groups: [] },
    { cost_by_currency: [{ currency: 'USD', amount: 0.160004 }] },
    { cost_by_currency: [...usage.cost_by_currency, ...usage.cost_by_currency] },
    { groups: usage.groups.map((g) => ({ ...g, branch_id: 'PRIVATE-ID' })) },
    { groups: usage.groups.map((g) => ({ ...g, known_cost: null })) },
    { groups: usage.groups.map((g) => ({ ...g, unmetered: 1.5 })) },
  ])('rejects invalid accounting without logging private values (%#)', async (patch) => {
    await expect(read({ ...body, task_usage: { ...usage, ...patch } })).rejects.toMatchObject({
      code: 'INVALID_API_RESPONSE', message: 'Invalid execution trace response',
    });
  });
});
