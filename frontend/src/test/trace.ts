import type { ExecutionTraceSummary } from '@/api/trace-contract';
import type { ConversationHistory } from '@/api/modules/messages';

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
      ...scope, ...lineage, status: 'completed', mode: 'agent_run', started_at: 1, ended_at: 2,
      summary: {
        ...lineage, turn_id: turnId, mode: 'agent_run', status: 'completed', headline: 'Run completed',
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


export function turnProgress(
  turnId: string,
  options: {
    sessionId?: string;
    state?: string;
    headline?: string;
    canDetach?: boolean;
    summary?: Partial<ExecutionTraceSummary> | null;
    version?: number;
    runId?: string;
  } = {},
): ConversationHistory {
  const state = options.state ?? 'running';
  const run_state = {
    state, run_id: options.runId ?? 'run-1', run_revision: 0, run_disposition: 'root',
    can_cancel: state === 'running', can_detach: options.canDetach ?? state === 'running',
    error_text: null, completed_at_ms: state === 'running' ? null : 20,
  };
  const summary = options.summary === null ? null : {
    ...chatTrace(turnId).trace.summary, status: state, headline: options.headline ?? state, ...options.summary,
  };
  const identity = { turn_id: turnId, run_state, timestamp: 10, attachments: [] };
  return {
    user_id: 'local_user', session_id: options.sessionId ?? 'session-1',
    history_version: options.version ?? 10, revision: 'test:10', count: 2,
    not_modified: false, has_more: false, next_before: null, context_usage: null,
    messages: [
      {
        ...identity, role: 'user', kind: 'user', message_kind: 'user_text',
        message_id: 'input-' + turnId, content: 'Server input',
      },
      {
        ...identity, role: 'assistant', kind: 'status', message_kind: null, message_id: null,
        content: summary?.headline ?? 'Thinking', trace_summary: summary, trace_available: summary?.trace_available ?? false,
      },
    ],
  };
}
