import { z } from 'zod';
import { ApiContractError } from './config-contract';

const id = z.string().min(1);
const count = z.int().nonnegative();
const positive = z.int().positive();
const amount = z.number().nonnegative();
const activity = {
  dispatches: positive, retries: count, auxiliary: count, unmetered: count, known_tokens: count,
};
const charge = z.strictObject({ currency: id, amount });
const usageGroup = z.strictObject({
  ...activity,
  branch: positive, decisions: count,
  request_kind: id, provider: id, model: id,
  cost_currency: id.nullable(), known_cost: amount.nullable(),
}).refine((group) =>
  group.retries <= group.dispatches && group.unmetered <= group.dispatches
  && group.decisions + group.auxiliary <= group.dispatches
  && (group.decisions === 0) === (group.dispatches === group.auxiliary)
  && (group.unmetered < group.dispatches || group.known_tokens === 0)
  && (group.cost_currency === null) === (group.known_cost === null));

const taskUsage = z.strictObject({
  ...activity, observed_decisions: count, unpriced: count,
  cost_by_currency: z.array(charge), groups: z.array(usageGroup).min(1),
}).refine((report) => {
  const amounts = new Map<string, number>();
  let unpriced = 0;
  let groupDecisions = 0;
  for (const group of report.groups) {
    if (group.decisions > report.observed_decisions) return false;
    groupDecisions += group.decisions;
    if (group.known_cost === null || group.cost_currency === null) {
      unpriced += group.dispatches;
    } else {
      amounts.set(group.cost_currency, (amounts.get(group.cost_currency) ?? 0) + group.known_cost);
    }
  }
  // Retries can span providers. Count each decision only once at the root.
  if (report.observed_decisions > groupDecisions || report.unpriced !== unpriced) return false;
  for (const { currency, amount: total } of report.cost_by_currency) {
    if (amounts.get(currency) !== total) return false;
    amounts.delete(currency);
  }
  const counts = ['dispatches', 'retries', 'auxiliary', 'unmetered', 'known_tokens'] as const;
  return amounts.size === 0 && counts.every((key) =>
    report.groups.reduce((sum, group) => sum + group[key], 0) === report[key]);
});

const identity = { turn_id: id, user_id: id, session_id: id };
const timing = { started_at: z.number().nullable(), ended_at: z.number().nullable() };
const lineage = {
  continued_from_turn_id: id.nullable(), continued_from_trace_id: id.nullable(),
  superseded_by_turn_id: id.nullable(), supersession_reason: z.string().nullable(),
};
const plan = z.strictObject({
  planner: z.string().nullable(), parallel_mode: id, total_steps: count, remaining_steps: count,
  steps: z.array(z.strictObject({ subtask_id: id.nullable(), label: z.string(), status: id })),
});
export const executionTraceSummarySchema = z.strictObject({
  ...lineage, turn_id: id, mode: id, status: id, headline: z.string(),
  active_steps: count, completed_steps: count, failed_steps: count,
  duration_seconds: amount, trace_available: z.boolean(), plan_summary: plan.nullable(),
  total_input_tokens: count, total_output_tokens: count, total_reasoning_tokens: count,
  runtime_metrics: z.record(z.string(), z.number().nullable()),
});
const nodeData = z.strictObject({
  ...timing, id, kind: id, label: z.string(), status: id,
  result_preview: z.string(), error: z.string().nullable(), metadata: z.record(z.string(), z.unknown()),
});
export type ExecutionTraceNode = z.infer<typeof nodeData> & { children: ExecutionTraceNode[] };
const node: z.ZodType<ExecutionTraceNode> = nodeData.extend({
  children: z.array(z.lazy(() => node)),
});
const section = z.strictObject({ title: z.string(), preview: z.string(), char_count: count });
const contextSent = z.strictObject({
  provider: id, model: id, is_local_provider: z.boolean(), redacted: z.boolean(),
  excluded_local_only_count: count, message_count: count, captured_at: z.number(),
  recent_life_brief_items: z.array(z.string()), recalled_memory_items: z.array(z.string()),
  system_prompt_sections: z.array(section), working_context_sections: z.array(section),
});
const snapshot = z.strictObject({
  ...identity, ...timing, ...lineage, status: id, mode: id, summary: executionTraceSummarySchema, root: node,
  context_sent: contextSent.optional(),
});
const envelope = z.strictObject({
  ...identity, success: z.boolean(), trace: snapshot.nullable(), task_usage: taskUsage.nullable(),
});

export type ExecutionTraceSummary = z.infer<typeof executionTraceSummarySchema>;
export type ExecutionTraceContextSection = z.infer<typeof section>;
export type ExecutionTraceContextSent = z.infer<typeof contextSent>;
export type ExecutionTraceSnapshot = z.infer<typeof snapshot>;
export type TaskUsage = z.infer<typeof taskUsage>;
export type TraceResponse = z.infer<typeof envelope>;

export function parseTraceResponse(value: unknown, user: string, session: string, turn: string): TraceResponse {
  const result = envelope.safeParse(value);
  if (result.success) {
    const body = result.data;
    const matches = (item: Pick<TraceResponse, keyof typeof identity>) =>
      item.user_id === user && item.session_id === session && item.turn_id === turn;
    const detail = body.trace;
    if (matches(body) && (detail
      ? body.success && matches(detail) && detail.summary.turn_id === turn
        && detail.summary.status === detail.status && detail.summary.mode === detail.mode
      : !body.success && body.task_usage === null)) {
      return body;
    }
  }
  throw new ApiContractError('execution trace');
}
