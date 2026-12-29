import type {
  ExecutionTraceContextSection,
  ExecutionTraceContextSent,
  ExecutionTraceNode,
  TaskUsage,
  TraceResponse,
  ExecutionTraceSummary,
} from '@/api';

export interface NormalizedExecutionTraceSummary {
  turnId: string;
  mode: string;
  status: string;
  headline: string;
  activeSteps: number;
  completedSteps: number;
  failedSteps: number;
  durationSeconds: number;
  traceAvailable: boolean;
  planSummary?: NormalizedExecutionPlanSummary | null;
  continuedFromTurnId?: string | null;
  continuedFromTraceId?: string | null;
  supersededByTurnId?: string | null;
  supersessionReason?: string | null;
  totalInputTokens: number;
  totalOutputTokens: number;
  totalReasoningTokens: number;
  runtimeMetrics: Record<string, number | null>;
}

export interface NormalizedExecutionPlanSummary {
  planner?: string | null;
  parallelMode: string;
  totalSteps: number;
  remainingSteps: number;
  steps: NormalizedExecutionPlanStep[];
}

export interface NormalizedExecutionPlanStep {
  subtaskId?: string | null;
  label: string;
  status: string;
}

export interface NormalizedExecutionTraceNode {
  id: string;
  kind: string;
  label: string;
  status: string;
  startedAt?: number | null;
  endedAt?: number | null;
  resultPreview?: string;
  error?: string | null;
  metadata: Record<string, unknown>;
  children: NormalizedExecutionTraceNode[];
}

export interface NormalizedExecutionTraceContextSection {
  title: string;
  preview: string;
  charCount: number;
}

export interface NormalizedExecutionTraceContextSent {
  provider: string;
  model: string;
  isLocalProvider: boolean;
  redacted: boolean;
  excludedLocalOnlyCount: number;
  recentLifeBriefItems: string[];
  recalledMemoryItems: string[];
  systemPromptSections: NormalizedExecutionTraceContextSection[];
  workingContextSections: NormalizedExecutionTraceContextSection[];
  messageCount: number;
  capturedAt?: number | null;
}

export interface NormalizedExecutionTraceSnapshot {
  turnId: string;
  userId: string;
  sessionId: string;
  status: string;
  mode: string;
  startedAt?: number | null;
  endedAt?: number | null;
  continuedFromTurnId?: string | null;
  continuedFromTraceId?: string | null;
  supersededByTurnId?: string | null;
  supersessionReason?: string | null;
  summary: NormalizedExecutionTraceSummary;
  root: NormalizedExecutionTraceNode;
  taskUsage: TaskUsage | null;
  contextSent?: NormalizedExecutionTraceContextSent | null;
}

type TraceEntryMessage = {
  turnId?: string;
  traceDisplayMode?: string | null;
  traceAvailable?: boolean;
  traceSummary?: NormalizedExecutionTraceSummary | null;
};

export const normalizeTraceSummary = (summary: ExecutionTraceSummary): NormalizedExecutionTraceSummary => {
  const plan = summary.plan_summary;
  return {
    turnId: summary.turn_id,
    mode: summary.mode,
    status: summary.status,
    headline: summary.headline,
    activeSteps: summary.active_steps,
    completedSteps: summary.completed_steps,
    failedSteps: summary.failed_steps,
    durationSeconds: summary.duration_seconds,
    traceAvailable: summary.trace_available,
    planSummary: plan ? {
      planner: plan.planner,
      parallelMode: plan.parallel_mode,
      totalSteps: plan.total_steps,
      remainingSteps: plan.remaining_steps,
      steps: plan.steps.map(step => ({ subtaskId: step.subtask_id, label: step.label, status: step.status })),
    } : null,
    continuedFromTurnId: summary.continued_from_turn_id,
    continuedFromTraceId: summary.continued_from_trace_id,
    supersededByTurnId: summary.superseded_by_turn_id,
    supersessionReason: summary.supersession_reason,
    totalInputTokens: summary.total_input_tokens,
    totalOutputTokens: summary.total_output_tokens,
    totalReasoningTokens: summary.total_reasoning_tokens,
    runtimeMetrics: summary.runtime_metrics,
  };
};

export const normalizeTraceNode = (raw: ExecutionTraceNode): NormalizedExecutionTraceNode => ({
  id: raw.id, kind: raw.kind, label: raw.label, status: raw.status,
  startedAt: raw.started_at, endedAt: raw.ended_at, resultPreview: raw.result_preview,
  error: raw.error, metadata: raw.metadata, children: raw.children.map(normalizeTraceNode),
});

const normalizeContextSections = (
  sections: ExecutionTraceContextSection[],
): NormalizedExecutionTraceContextSection[] =>
  sections.map(section => ({ title: section.title, preview: section.preview, charCount: section.char_count }));

const normalizeContextSent = (
  raw: ExecutionTraceContextSent | undefined,
): NormalizedExecutionTraceContextSent | null => raw ? {
  provider: raw.provider, model: raw.model, isLocalProvider: raw.is_local_provider, redacted: raw.redacted,
  excludedLocalOnlyCount: raw.excluded_local_only_count,
  recentLifeBriefItems: raw.recent_life_brief_items, recalledMemoryItems: raw.recalled_memory_items,
  systemPromptSections: normalizeContextSections(raw.system_prompt_sections),
  workingContextSections: normalizeContextSections(raw.working_context_sections),
  messageCount: raw.message_count, capturedAt: raw.captured_at,
} : null;

export const normalizeTraceSnapshot = (response: TraceResponse): NormalizedExecutionTraceSnapshot | null => {
  const raw = response.trace;
  if (!raw) return null;
  return {
    turnId: raw.turn_id,
    userId: raw.user_id,
    sessionId: raw.session_id,
    status: raw.status,
    mode: raw.mode,
    startedAt: raw.started_at,
    endedAt: raw.ended_at,
    continuedFromTurnId: raw.continued_from_turn_id,
    continuedFromTraceId: raw.continued_from_trace_id,
    supersededByTurnId: raw.superseded_by_turn_id,
    supersessionReason: raw.supersession_reason,
    summary: normalizeTraceSummary(raw.summary),
    root: normalizeTraceNode(raw.root),
    taskUsage: response.task_usage,
    contextSent: normalizeContextSent(raw.context_sent),
  };
};

export const shouldShowTraceEntry = (
  message: TraceEntryMessage,
): boolean => {
  const turnId = String(message.turnId || '').trim();
  if (!turnId) return false;
  const traceDisplayMode = String(message.traceDisplayMode || '').trim() || 'collapsible';
  if (traceDisplayMode === 'none') return false;
  return Boolean(
    message.traceAvailable ||
    message.traceSummary?.traceAvailable
  );
};
