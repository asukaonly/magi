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

export const normalizeTraceSummary = (raw: unknown): NormalizedExecutionTraceSummary | null => {
  if (!raw || typeof raw !== 'object') return null;
  const summary = raw as ExecutionTraceSummary;
  const turnId = String(summary.turn_id || '').trim();
  if (!turnId) return null;
  const rawPlanSummary = summary.plan_summary;
  const normalizedPlanSummary = rawPlanSummary && typeof rawPlanSummary === 'object'
    ? {
      planner: rawPlanSummary.planner || null,
      parallelMode: String(rawPlanSummary.parallel_mode || 'parallel'),
      totalSteps: Number(rawPlanSummary.total_steps || 0),
      remainingSteps: Number(rawPlanSummary.remaining_steps || 0),
      steps: Array.isArray(rawPlanSummary.steps)
        ? rawPlanSummary.steps
          .filter((step): step is NonNullable<typeof rawPlanSummary.steps>[number] => Boolean(step && typeof step === 'object'))
          .map((step) => ({
            subtaskId: step.subtask_id || null,
            label: String(step.label || ''),
            status: String(step.status || 'pending'),
          }))
          .filter((step) => step.label.length > 0)
        : [],
    }
    : null;
  return {
    turnId,
    mode: String(summary.mode || 'unknown'),
    status: String(summary.status || 'running'),
    headline: String(summary.headline || ''),
    activeSteps: Number(summary.active_steps || 0),
    completedSteps: Number(summary.completed_steps || 0),
    failedSteps: Number(summary.failed_steps || 0),
    durationSeconds: Number(summary.duration_seconds || 0),
    traceAvailable: Boolean(summary.trace_available),
    planSummary: normalizedPlanSummary,
    continuedFromTurnId: summary.continued_from_turn_id || null,
    continuedFromTraceId: summary.continued_from_trace_id || null,
    supersededByTurnId: summary.superseded_by_turn_id || null,
    supersessionReason: summary.supersession_reason || null,
    totalInputTokens: Number(summary.total_input_tokens || 0),
    totalOutputTokens: Number(summary.total_output_tokens || 0),
    totalReasoningTokens: Number(summary.total_reasoning_tokens || 0),
    runtimeMetrics: Object.fromEntries(
      Object.entries(summary.runtime_metrics || {})
        .filter(([, value]) => value === null || typeof value === 'number'),
    ),
  };
};

export const normalizeTraceNode = (raw: ExecutionTraceNode): NormalizedExecutionTraceNode => ({
  id: raw.id,
  kind: raw.kind,
  label: raw.label,
  status: raw.status,
  startedAt: raw.started_at ?? null,
  endedAt: raw.ended_at ?? null,
  resultPreview: raw.result_preview || '',
  error: raw.error || null,
  metadata: (raw.metadata || {}) as Record<string, unknown>,
  children: Array.isArray(raw.children) ? raw.children.map(normalizeTraceNode) : [],
});

const normalizeContextSections = (
  sections: ExecutionTraceContextSection[] | undefined,
): NormalizedExecutionTraceContextSection[] => (
  Array.isArray(sections)
    ? sections
      .filter((section): section is ExecutionTraceContextSection => Boolean(section && typeof section === 'object'))
      .map((section) => ({
        title: String(section.title || ''),
        preview: String(section.preview || ''),
        charCount: Number(section.char_count || 0),
      }))
      .filter((section) => section.title.length > 0 || section.preview.length > 0)
    : []
);

const normalizeContextSent = (
  raw: ExecutionTraceContextSent | null | undefined,
): NormalizedExecutionTraceContextSent | null => {
  if (!raw || typeof raw !== 'object') return null;
  return {
    provider: String(raw.provider || 'unknown'),
    model: String(raw.model || 'unknown'),
    isLocalProvider: Boolean(raw.is_local_provider),
    redacted: Boolean(raw.redacted),
    excludedLocalOnlyCount: Number(raw.excluded_local_only_count || 0),
    recentLifeBriefItems: Array.isArray(raw.recent_life_brief_items)
      ? raw.recent_life_brief_items.map((item) => String(item || '').trim()).filter(Boolean)
      : [],
    recalledMemoryItems: Array.isArray(raw.recalled_memory_items)
      ? raw.recalled_memory_items.map((item) => String(item || '').trim()).filter(Boolean)
      : [],
    systemPromptSections: normalizeContextSections(raw.system_prompt_sections),
    workingContextSections: normalizeContextSections(raw.working_context_sections),
    messageCount: Number(raw.message_count || 0),
    capturedAt: raw.captured_at ?? null,
  };
};

export const normalizeTraceSnapshot = (response: TraceResponse): NormalizedExecutionTraceSnapshot | null => {
  const raw = response.trace;
  if (!raw) return null;
  const summary = normalizeTraceSummary(raw.summary);
  if (!summary) return null;
  return {
    turnId: raw.turn_id,
    userId: raw.user_id,
    sessionId: raw.session_id,
    status: raw.status,
    mode: raw.mode,
    startedAt: raw.started_at ?? null,
    endedAt: raw.ended_at ?? null,
    continuedFromTurnId: raw.continued_from_turn_id || null,
    continuedFromTraceId: raw.continued_from_trace_id || null,
    supersededByTurnId: raw.superseded_by_turn_id || null,
    supersessionReason: raw.supersession_reason || null,
    summary,
    root: normalizeTraceNode(raw.root),
    taskUsage: response.task_usage,
    contextSent: normalizeContextSent(raw.context_sent),
  };
};

export const shouldShowTraceEntry = (
  message: TraceEntryMessage,
  summary?: { traceAvailable?: boolean } | null,
): boolean => {
  const turnId = String(message.turnId || '').trim();
  if (!turnId) return false;
  const traceDisplayMode = String(message.traceDisplayMode || '').trim() || 'collapsible';
  if (traceDisplayMode === 'none') return false;
  return Boolean(
    message.traceAvailable ||
    message.traceSummary?.traceAvailable ||
    summary?.traceAvailable
  );
};
