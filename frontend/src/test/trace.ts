export function chatTrace(turnId = 'view', sessionId = 'session', userId = 'local_user') {
  const scope = { turn_id: turnId, session_id: sessionId, user_id: userId };
  const lineage = {
    continued_from_turn_id: null, continued_from_trace_id: null,
    superseded_by_turn_id: null, supersession_reason: null,
  };
  const activity = { dispatches: 2, retries: 1, auxiliary: 0, unmetered: 1, known_tokens: 12 };
  const generation = {
    ...activity, branch: 1, decisions: 1, request_kind: 'chat', model: 'Sol', provider: 'demo',
    cost_currency: 'CNY', known_cost: 0.000004,
  };
  return {
    ...scope, success: true,
    trace: {
      ...scope, ...lineage, status: 'completed', mode: 'agent_loop', started_at: 1, ended_at: 2,
      summary: {
        ...lineage, turn_id: turnId, mode: 'agent_loop', status: 'completed', headline: 'Run completed',
        active_steps: 0, completed_steps: 1, failed_steps: 0, duration_seconds: 1,
        trace_available: true, plan_summary: null, runtime_metrics: { model_calls: 2 },
        total_input_tokens: 7, total_output_tokens: 5, total_reasoning_tokens: 0,
      },
      root: {
        id: 'run', kind: 'root', label: 'Agent run', status: 'completed', started_at: 1, ended_at: 2,
        result_preview: '', error: null, metadata: {}, children: [],
      },
    },
    task_usage: {
      dispatches: 4, retries: 1, observed_decisions: 1, auxiliary: 2, unmetered: 2,
      known_tokens: 15, unpriced: 1,
      cost_by_currency: [{ currency: 'CNY', amount: 0.000004 }, { currency: 'USD', amount: 0.16 }],
      groups: [
        generation,
        {
          branch: 2, dispatches: 1, retries: 0, auxiliary: 1, decisions: 0, unmetered: 1,
          known_tokens: 0, request_kind: 'image_generation', model: 'Image', provider: 'demo',
          cost_currency: 'USD', known_cost: 0.16,
        },
        {
          branch: 1, dispatches: 1, retries: 0, auxiliary: 1, decisions: 0, unmetered: 0, known_tokens: 3,
          request_kind: 'memory:query_expansion', model: 'Search', provider: 'demo',
          cost_currency: null, known_cost: null,
        },
      ],
    },
  };
}
