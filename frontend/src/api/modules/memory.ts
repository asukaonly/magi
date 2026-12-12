import { APP_EVENTS } from '@/constants/events';
import { validateAssertionDisplay, validateCorrectionCommandDisplay, validateCorrectionHistoryDisplay, validateMemorySearchDisplay, validateReviewDisplay } from '../memory-fact-contract';
import { type LifecycleWire, parseDeletedEvent, parseForgottenEntity, parseForgottenEpisode, parseForgottenSource, parseForgetSourcePreview } from '../lifecycle-contract';
import { api, unwrapGatewayPayload } from '../client';
import { z } from 'zod';
import type { GatewayResponse } from '../client';
import type { EmbeddingVectorIdentity, VectorLayerId } from './config';

import type {
  L0Session,
  L0Stats,
  L0Workbench,
} from './memory/attention';
import type {
  L2Relation,
  L2Assertion,
  L2PendingReview,
  L2PendingReviewAction,
  L2PendingReviewResolution,
  MemoryCorrectionTargetKind,
  MemoryCorrectionRequest,
  MemoryCorrectionCommandResponse,
  MemoryCorrectionHistoryResponse,
  MemoryCorrectionContextOptionsResponse,
  L2Entity,
  L2Mention,
  L2Snapshot,
} from './memory/knowledge';
import type {
  L2Episode,
  L2ExperienceWithReview,
  L2ExperienceSeed,
  ExperienceSeedPromotionResponse,
  ExperienceSeedCreatePayload,
  ExperienceDraft,
  ExperienceDraftOrganizeResponse,
  ExperienceDraftUpdatePayload,
  L2EpisodeReviewDetail,
  L2ExperienceReviewDetail,
  EpisodeReconsolidateResult,
  EpisodeAnnotationPayload,
  ExperienceAnnotationPayload,
} from './memory/experiences';

export * from './memory/attention';
export type * from './memory/knowledge';
export type * from './memory/experiences';

export interface ModelDownloadStatus {
  model: string;
  status: 'not_downloaded' | 'downloading' | 'ready';
  progress: number;
  message?: string;
  updated_at: number;
}

// L1 Event Types
export interface L1Event {
  id?: number;
  event_id: string;
  correlation_id?: string | null;
  event_type: string;
  source?: string;
  source_item_id?: string | null;
  idempotency_key?: string | null;
  timestamp: number;
  created_at?: number;
  session_id?: string | null;
  turn_id?: string | null;
  user_id?: string | null;
  task_id?: string | null;
  content: string;
  author_type?: string | null;
  content_type?: string | null;
  memory_domain: string;
  ingest_target?: string | string[] | null;
  tom_depth?: string | null;
  retention_class: string;
  importance_score: number;
  cognition_eligible: boolean;
  level?: string | null;
  media_path?: string | null;
  metadata_json?: Record<string, unknown> | null;
  embedding_status?: string | null;
  embedding_profile_id?: string | null;
  embedding_chunk_count?: number | null;
  last_embedded_at?: number | null;
  deleted_at?: number | null;
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface MemoryConsolidationStatus {
  state: 'disabled' | 'unavailable' | 'queued' | 'running' | 'failed' | 'waiting' | 'ready' | 'insufficient_evidence';
  reason_code: string;
  pending_events: number;
  last_run_at?: number | null;
  last_success_at?: number | null;
  model_selection?: 'enabled' | 'disabled' | 'unavailable';
  stats: Record<string, unknown>;
}

export interface PaginationParams {
  limit?: number;
  offset?: number;
}

export type MemoryListQueryParams = PaginationParams & {
  query?: string;
  include_inactive?: boolean;
  status_group?: 'needsReview' | 'active' | 'conflicted' | 'deprecated';
  entity_type?: string;
};

export type L2RelationsQueryParams = MemoryListQueryParams & { triple_id?: string };
export type L2AssertionsQueryParams = MemoryListQueryParams & { assertion_id?: string };

export interface L1EventQueryParams {
  limit?: number;
  offset?: number;
  event_id?: string;
  event_type?: string;
  user_id?: string;
  session_id?: string;
  query?: string;
  source?: string;
  source_item_id?: string;
  idempotency_key?: string;
  start_date?: string;
  end_date?: string;
}

export type ForgetEpisodeResponse = LifecycleWire<'ForgetEpisodeResponse'>;

export type DeleteL1EventResponse = LifecycleWire<'DeleteL1EventResponse'>;

export type ForgetEntityResponse = LifecycleWire<'ForgetEntityResponse'>;

export type ForgetSourcePreview = LifecycleWire<'ForgetSourcePreview'>;
export type ForgetSourceResponse = LifecycleWire<'ForgetSourceResponse'>;

export interface L2GraphConflictRule {
  predicate: string;
  opposite_predicates: string[];
  opposite_resolution: string;
  exclusive_group?: string | null;
  exclusive_scope: string;
  exclusive_resolution: string;
}

export interface L2GraphConflictRulePayload {
  predicate: string;
  opposite_predicates: string[];
  opposite_resolution: string;
  exclusive_group?: string | null;
  exclusive_scope?: string;
  exclusive_resolution: string;
}

export interface ManualL2EventPayload {
  text: string;
  user_id: string;
  session_id?: string;
  source?: string;
  entity_focus_hint?: string;
}

export interface L2QueuedActionResponse {
  queued: boolean;
  event_id?: string;
  entity_ids?: string[];
  batch_count?: number;
}

export interface L2Statistics {
  canonical_self_id?: string;
  identity_link_count?: number;
  relation_count: number;
  assertion_count: number;
  extract_skipped?: number;
  extract_by_evidence_class?: Record<string, number>;
  skip_by_reason?: Record<string, number>;
  db_path?: string;
}

export interface MemoryIdentityLink {
  namespace: string;
  runtime_user_id: string;
  memory_owner_id: string;
  link_type: string;
}

export interface MemoryIdentityLinksResponse {
  canonical_self_id: string;
  links: MemoryIdentityLink[];
}

// L3 Summary Types
export interface L3ChangeAndPattern {
  timeline?: string[];
  source_signals?: string[];
  decisions_and_actions?: string[];
  changes?: string[];
  patterns?: string[];
  open_threads?: string[];
  [key: string]: string[] | string | number | boolean | null | undefined;
}

export interface L3Summary {
  summary_id: string;
  summary_type: string;
  summary_category: string;
  period_start: number;
  period_end: number;
  content: string;
  key_topics: string[];
  key_entities?: Array<{ entity_id?: string; entity_type?: string }>;
  sentiment_summary?: Record<string, unknown> | null;
  change_and_pattern?: L3ChangeAndPattern | null;
  source_event_ids?: string[];
  source_event_count: number;
  importance_aggregate?: number;
  event_type_distribution?: Record<string, number>;
  generated_by_model?: string | null;
  insight_key?: string | null;
  review_state?: string | null;
  insight_metadata?: Record<string, unknown>;
  created_at: number;
  updated_at?: number;
}

// L4 Procedural Types
export interface L4Skill {
  skill_id: string;
  skill_name: string;
  skill_category: string;
  proficiency: number;
  success_rate: number;
  total_attempts: number;
  success_count: number;
  failure_count: number;
  circuit_breaker_state: string;
  last_used_at: number | null;
}

// Statistics Types
export interface MemoryAttention {
  pending_assertions: number;
  open_circuit_breakers: number;
}

export interface MemoryStatistics {
  identity?: { canonical_self_id: string; identity_link_count: number };
  l0: L0Stats;
  l1: { event_count: number; db_path?: string };
  l2: { relation_count: number; assertion_count: number; db_path?: string };
  l3: { summary_count: number; db_path?: string };
  l4: { skill_count: number; open_circuit_breakers: number; db_path?: string };
  stored_records?: number;
  disk_usage_bytes?: number | null;
  attention?: MemoryAttention;
}

export interface MemorySourceCount {
  source: string;
  event_count: number;
  avg_importance: number;
  first_event_at: number | null;
  last_event_at: number | null;
}

export interface MemoryEmbeddingBacklog {
  pending: number;
  worker_running: boolean;
  vector_enabled: boolean;
  async_embeddings: boolean;
}

export interface MemoryL2ProcessingBacklog {
  extract_pending: number;
  reconcile_pending: number;
  snapshot_pending: number;
  projection_pending: number;
  projection_claimed: number;
  projection_failed: number;
}

export interface MemoryProcessingBacklog {
  all_idle: boolean;
  total_pending: number;
  l2: MemoryL2ProcessingBacklog;
  l1_embeddings: MemoryEmbeddingBacklog;
  l3_embeddings: MemoryEmbeddingBacklog;
  l4_embeddings: MemoryEmbeddingBacklog;
  post_turn: MemoryPostTurnProcessingBacklog | null;
}

const postTurnProcessingBacklogSchema = z.object({
  pending: z.number().int().nonnegative(),
  claimed: z.number().int().nonnegative(),
  failed: z.number().int().nonnegative(),
  error_kinds: z.array(z.string()),
});

export type MemoryPostTurnProcessingBacklog = z.infer<typeof postTurnProcessingBacklogSchema>;

const memoryFailureReasonSchema = z.enum(['auth', 'rate_limit', 'timeout', 'service_unavailable', 'content_filter', 'invalid_parameter', 'content_inspection_failed', 'model_unavailable', 'invalid_response', 'interrupted', 'missing_source', 'unknown']);
const memoryFailureDiagnosticSchema = z.object({
  source: z.string(),
  reason: memoryFailureReasonSchema,
  retry_allowed: z.boolean(),
  last_failed_at: z.number().finite().nonnegative(),
  error: z.string().nullable(),
});

const memoryFailureSummarySchema = z.object({
  total: z.number().int().nonnegative(),
  other_count: z.number().int().nonnegative(),
  retryable_count: z.number().int().nonnegative(),
  groups: z.array(memoryFailureDiagnosticSchema.extend({
    count: z.number().int().positive(),
  })).max(12),
}).refine((value) => value.retryable_count <= value.total && value.total === value.other_count + value.groups.reduce((sum, group) => sum + group.count, 0), { message: 'Failure counts do not match the total' });

export type MemoryFailureSummary = z.infer<typeof memoryFailureSummarySchema>;
export type MemoryFailureReason = z.infer<typeof memoryFailureReasonSchema>;

const memoryFailureRecordSchema = memoryFailureDiagnosticSchema.extend({
  event_id: z.string().min(1),
  status: z.enum(['failed', 'ignored']),
  attempt_count: z.number().int().nonnegative(),
  updated_at: z.number().finite().nonnegative(),
  content: z.string().nullable(),
  content_truncated: z.boolean(),
  recorded_at: z.number().finite().nonnegative().nullable(),
});
const memoryFailureRecordsSchema = z.object({
  items: z.array(memoryFailureRecordSchema).max(100),
  total: z.number().int().nonnegative(),
  limit: z.number().int().min(1).max(100),
  offset: z.number().int().nonnegative(),
});
export type MemoryFailureRecord = z.infer<typeof memoryFailureRecordSchema>;
export type MemoryFailureRecords = z.infer<typeof memoryFailureRecordsSchema>;
export interface MemoryFailureRecordsQuery {
  status?: 'failed' | 'ignored';
  source?: string;
  reason?: MemoryFailureReason;
  event_id?: string;
  include_content?: boolean;
  limit?: number;
  offset?: number;
}

export interface MemoryDashboardDeltaWindow {
  stored_records: number;
  l1_events: number;
  l2_assertions: number;
  l3_summaries: number;
  disk_usage_bytes: number | null;
}

export interface MemoryDashboardDeltas {
  today: MemoryDashboardDeltaWindow;
}

export interface MemoryQualityDiagnostics {
  runtime: { scope: 'process_attempts'; counts: Record<string, number | boolean | Record<string, number>> };
  stored: { scope: 'active_store_records'; l1_events: number; projection_backlog: Record<string, number> };
  user: { user_id: string; grounded_claims: number; routed_claims: number; route_by_disposition: Record<string, number>; route_by_reason: Record<string, number>; profile_visible_assertions: number; profile_visible_items: number; profile_review_items: number };
}

export interface MemoryDashboard {
  statistics: MemoryStatistics;
  source_counts: MemorySourceCount[];
  attention: MemoryAttention;
  processing_backlog: MemoryProcessingBacklog;
  deltas: MemoryDashboardDeltas;
  pending_assertions: PaginatedResponse<L2Assertion>;
}

export type ClearMemoryResult = LifecycleWire<'ClearResultModel'>;

export type ClearMemoryResponse = LifecycleWire<'ClearMemoryResponseModel'>;

export type EmbeddingRebuildJobStatus = 'pending' | 'running' | 'succeeded' | 'failed' | 'cancelled';

export interface EmbeddingRebuildJobLayer {
  layer: VectorLayerId;
  status: EmbeddingRebuildJobStatus;
  total_items: number;
  processed_items: number;
  succeeded_items: number;
  failed_items: number;
  error?: string | null;
  started_at?: number | null;
  finished_at?: number | null;
  updated_at: number;
}

export interface EmbeddingRebuildJob {
  job_id: string;
  status: EmbeddingRebuildJobStatus;
  requested_layers: VectorLayerId[];
  active_layer?: VectorLayerId | null;
  total_items: number;
  processed_items: number;
  succeeded_items: number;
  failed_items: number;
  cancel_requested: boolean;
  error?: string | null;
  created_at: number;
  started_at?: number | null;
  finished_at?: number | null;
  updated_at: number;
  terminal: boolean;
  layers: EmbeddingRebuildJobLayer[];
}

export interface EmbeddingVectorStatus {
  ready_counts: Record<VectorLayerId, number>;
  ready_total: number;
  active_identities: Record<VectorLayerId, EmbeddingVectorIdentity | null>;
  latest_job?: EmbeddingRebuildJob | null;
}

const archiveCoverage = z.object({
  status: z.enum(['complete', 'partial', 'skipped', 'failed', 'stale']),
  reason: z.string(),
  scanned_files: z.number().int().nonnegative(),
  total_candidate_files: z.number().int().nonnegative(),
  scanned_rows: z.number().int().nonnegative(),
  errors: z.number().int().nonnegative(),
  oldest_scanned_ts: z.number().finite().min(-8.64e12).max(8.64e12).nullable(),
  budget_exhausted: z.boolean(),
  next_cursor: z.string().regex(/^[a-zA-Z0-9_-]{32}$/).nullable(),
});

export interface MemorySearchResultPayload {
  l0_workbench: Array<Record<string, unknown>>;
  l1_events: Array<Record<string, unknown>>;
  l1_evidence_bundles?: Array<Record<string, unknown>>;
  l1_timeline_summary?: Array<Record<string, unknown>>;
  l2_entity_cards: Array<Record<string, unknown>>;
  l2_relationships: Array<Record<string, unknown>>;
  l2_assertions?: Array<Record<string, unknown>>;
  l2_episodes?: Array<Record<string, unknown>>;
  l2_experiences?: Array<Record<string, unknown>>;
  l2_state_facts?: Array<Record<string, unknown>>;
  l2_state_history?: Array<Record<string, unknown>>;
  l3_reflections: Array<Record<string, unknown>>;
  l4_procedures: Array<Record<string, unknown>>;
  structured_results?: Array<Record<string, unknown>>;
  trace: Record<string, unknown> & { archive_coverage?: z.infer<typeof archiveCoverage> };
}

export type MemorySearchQueryMode =
  | 'event_stream'
  | 'exact_fact'
  | 'current_state'
  | 'episode_recall'
  | 'summary'
  | 'strategy';

type L0SessionsResponse = PaginatedResponse<L0Session> & { stats: L0Stats };
type L3SummariesParams = MemoryListQueryParams & { summary_type?: string; summary_category?: string };

const unwrapMemoryResponse = <T>(response: GatewayResponse<T>): T => unwrapGatewayPayload<T>(response);

const requireExperienceDraft = (draft: ExperienceDraft, draftId: string): ExperienceDraft => {
  if (draft.draft_id !== draftId || !Number.isFinite(draft.updated_at) || draft.updated_at < 0) {
    throw new Error('Invalid experience draft snapshot');
  }
  return draft;
};

const requireExperience = (experience: L2ExperienceReviewDetail, experienceId: string): L2ExperienceReviewDetail => {
  if (experience.experience_id !== experienceId || typeof experience.annotation_revision !== 'string'
    || !/^[a-f0-9]{64}$/.test(experience.annotation_revision)) throw new Error('Invalid experience annotation snapshot');
  return experience;
};

// Memory API client
export interface MemoryMaintenanceTask {
  id: 'events' | 'structure' | 'chapter' | 'summary' | 'skills';
  status: 'enabled' | 'disabled' | 'paused' | 'partial' | 'unavailable';
  schedule_count: number;
  enabled_count: number;
  last_run_at: number | null;
  last_result: string | null;
}

function forgetSourceScope(sourceName: string, connectionId: string | null) {
  return { source_name: sourceName, ...(connectionId === null ? { all_connections: true } : { connection_id: connectionId }) };
}

function afterWithdrawal<T>(result: T): T {
  window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: { resource: 'memory' } }));
  return result;
}

export const memoryApi = {
  async getMaintenanceTasks(): Promise<{ tasks: MemoryMaintenanceTask[] }> {
    return unwrapGatewayPayload(await api.get<{ tasks: MemoryMaintenanceTask[] }>('/memory/maintenance/tasks'));
  },
  getQuality: async (userId: string): Promise<MemoryQualityDiagnostics> => unwrapMemoryResponse(await api.get<MemoryQualityDiagnostics>('/memory/quality', { params: { user_id: userId } })),

  // L0 Working Memory
  getL0Sessions: async (params?: PaginationParams & { status?: string; query?: string }): Promise<L0SessionsResponse> =>
    unwrapMemoryResponse(await api.get<L0SessionsResponse>('/memory/l0/sessions', { params })),
  getL0Workbench: async (sessionId: string): Promise<L0Workbench> =>
    unwrapMemoryResponse(await api.get<L0Workbench>(`/memory/l0/workbench/${sessionId}`)),

  // L1 Event Stream
  getL1Events: async (params?: L1EventQueryParams): Promise<PaginatedResponse<L1Event>> =>
    unwrapMemoryResponse(await api.get<PaginatedResponse<L1Event>>('/memory/l1/events', { params })),
  deleteL1Event: async (eventId: string): Promise<DeleteL1EventResponse> =>
    afterWithdrawal(parseDeletedEvent(await api.delete<unknown>(`/memory/l1/events/${encodeURIComponent(eventId)}`), eventId)),

  // L2 Cognition
  getL2Statistics: async (): Promise<L2Statistics> =>
    unwrapMemoryResponse(await api.get<L2Statistics>('/memory/l2/statistics')),
  getIdentityLinks: async (): Promise<MemoryIdentityLinksResponse> =>
    unwrapMemoryResponse(await api.get<MemoryIdentityLinksResponse>('/memory/identity/links')),
  getL2Relations: async (params?: L2RelationsQueryParams): Promise<PaginatedResponse<L2Relation>> =>
    unwrapMemoryResponse(await api.get<PaginatedResponse<L2Relation>>('/memory/l2/relations', { params })),
  getL2Assertions: async (params?: L2AssertionsQueryParams): Promise<PaginatedResponse<L2Assertion>> => {
    const result = unwrapMemoryResponse(await api.get<PaginatedResponse<L2Assertion>>('/memory/l2/assertions', { params }));
    result.items.forEach(validateAssertionDisplay);
    return result;
  },
  listPendingReviews: async (limit = 100, offset = 0): Promise<{ items: L2PendingReview[]; total: number }> => {
    const result = unwrapMemoryResponse(await api.get<{ items: L2PendingReview[]; total: number }>(
      '/memory/l2/reviews',
      { params: { status: 'pending', limit, offset } },
    ));
    result.items.forEach(validateReviewDisplay);
    return result;
  },
  resolvePendingReview: async (
    reviewId: string,
    payload: {
      action: L2PendingReviewAction;
      expected_version: number;
      edit?: { trait_value?: string };
    },
  ): Promise<L2PendingReviewResolution> =>
    unwrapMemoryResponse(await api.post<L2PendingReviewResolution>(
      `/memory/l2/reviews/${encodeURIComponent(reviewId)}/resolve`,
      payload,
    )),
  submitAssertionFeedback: async (assertionId: string, feedback: 'confirmed'): Promise<L2Assertion> => {
    const result = unwrapMemoryResponse(await api.patch<L2Assertion>(`/memory/l2/assertions/${assertionId}/feedback`, { feedback }));
    validateAssertionDisplay(result);
    return result;
  },
  applyCorrection: async (payload: MemoryCorrectionRequest): Promise<MemoryCorrectionCommandResponse> => {
    const result = unwrapMemoryResponse(await api.post<MemoryCorrectionCommandResponse>('/memory/l2/corrections', payload));
    validateCorrectionCommandDisplay(result, payload.target.kind);
    return result;
  },
  getCorrectionHistory: async (
    targetKind: MemoryCorrectionTargetKind,
    targetId: string,
  ): Promise<MemoryCorrectionHistoryResponse> => {
    const result = unwrapMemoryResponse(await api.get<MemoryCorrectionHistoryResponse>('/memory/l2/corrections', {
      params: { target_kind: targetKind, target_id: targetId },
    }));
    validateCorrectionHistoryDisplay(result, targetKind);
    return result;
  },
  getCorrectionContextOptions: async (): Promise<MemoryCorrectionContextOptionsResponse> =>
    unwrapMemoryResponse(await api.get<MemoryCorrectionContextOptionsResponse>('/memory/l2/context-options')),
  revertCorrection: async (correctionId: string, requestId: string, targetKind: MemoryCorrectionTargetKind): Promise<MemoryCorrectionCommandResponse> => {
    const result = unwrapMemoryResponse(await api.post<MemoryCorrectionCommandResponse>(
      `/memory/l2/corrections/${encodeURIComponent(correctionId)}/revert`,
      { request_id: requestId },
    ));
    validateCorrectionCommandDisplay(result, targetKind);
    return result;
  },
  getL2Entities: async (params?: MemoryListQueryParams): Promise<PaginatedResponse<L2Entity>> =>
    unwrapMemoryResponse(await api.get<PaginatedResponse<L2Entity>>('/memory/l2/entities', { params })),
  getL2Mentions: async (params?: PaginationParams): Promise<PaginatedResponse<L2Mention>> =>
    unwrapMemoryResponse(await api.get<PaginatedResponse<L2Mention>>('/memory/l2/mentions', { params })),
  getL2Snapshots: async (params?: MemoryListQueryParams): Promise<PaginatedResponse<L2Snapshot>> =>
    unwrapMemoryResponse(await api.get<PaginatedResponse<L2Snapshot>>('/memory/l2/snapshots', { params })),
  getL2ConflictRules: async (): Promise<L2GraphConflictRule[]> =>
    unwrapMemoryResponse(await api.get<L2GraphConflictRule[]>('/memory/l2/conflict-rules')),
  createManualL2Event: async (payload: ManualL2EventPayload): Promise<L2QueuedActionResponse> =>
    unwrapMemoryResponse(await api.post<L2QueuedActionResponse>('/memory/l2/manual-event', payload)),
  replayL2Extraction: async (eventId: string): Promise<L2QueuedActionResponse> =>
    unwrapMemoryResponse(await api.post<L2QueuedActionResponse>(`/memory/l2/extract/${eventId}`)),
  retryFailedL2Extractions: async (selection?: { limit?: number; event_ids?: string[] }): Promise<{ queued_count: number; remaining_count: number }> => {
    const response = unwrapMemoryResponse(await api.post<unknown>('/memory/l2/retry-failed', { limit: 100, ...selection }));
    return z.object({ queued_count: z.number().int().nonnegative(), remaining_count: z.number().int().nonnegative() }).parse(response);
  },
  getL2Failures: async (): Promise<MemoryFailureSummary> =>
    memoryFailureSummarySchema.parse(unwrapMemoryResponse(await api.get<unknown>('/memory/l2/failures'))),
  getL2FailureRecords: async (params: MemoryFailureRecordsQuery): Promise<MemoryFailureRecords> =>
    memoryFailureRecordsSchema.parse(unwrapMemoryResponse(await api.get<unknown>('/memory/l2/failures/records', { params }))),
  setL2FailureDisposition: async (action: 'ignore' | 'restore', records: Pick<MemoryFailureRecord, 'event_id' | 'updated_at'>[]): Promise<{ changed_count: number; unchanged_count: number }> => {
    const result = unwrapMemoryResponse(await api.post<unknown>('/memory/l2/failures/disposition', {
      action, selections: records.map((record) => ({ event_id: record.event_id, expected_updated_at: record.updated_at })),
    }));
    return z.object({ changed_count: z.number().int().nonnegative(), unchanged_count: z.number().int().nonnegative() }).parse(result);
  },
  retryFailedPostTurn: async (): Promise<{ queued_count: number; remaining_count: number }> => {
    const response = unwrapMemoryResponse(await api.post<unknown>('/memory/post-turn/retry-failed', { limit: 100 }));
    return z.object({ queued_count: z.number().int().nonnegative(), remaining_count: z.number().int().nonnegative() }).parse(response);
  },
  flushL2ProjectionJobs: async (): Promise<L2QueuedActionResponse> =>
    unwrapMemoryResponse(await api.post<L2QueuedActionResponse>('/memory/l2/projection-flush')),
  reconcileL2Entities: async (entityIds: string[]): Promise<L2QueuedActionResponse> =>
    unwrapMemoryResponse(await api.post<L2QueuedActionResponse>('/memory/l2/reconcile', { entity_ids: entityIds })),
  refreshL2Snapshots: async (entityIds: string[]): Promise<L2QueuedActionResponse> =>
    unwrapMemoryResponse(await api.post<L2QueuedActionResponse>('/memory/l2/snapshot-refresh', { entity_ids: entityIds })),
  getConsolidationStatus: async (): Promise<MemoryConsolidationStatus> =>
    unwrapMemoryResponse(await api.get<MemoryConsolidationStatus>('/memory/l2/consolidation')),
  requestConsolidation: async (): Promise<{ scheduled: boolean }> =>
    unwrapMemoryResponse(await api.post<{ scheduled: boolean }>('/memory/l2/consolidation')),
  listExperiences: async (params?: PaginationParams & {
    status?: string;
    time_start?: number;
    time_end?: number;
  }): Promise<PaginatedResponse<L2ExperienceWithReview>> =>
    unwrapMemoryResponse(await api.get<PaginatedResponse<L2ExperienceWithReview>>('/memory/l2/experiences', { params })),
  listExperienceSeeds: async (params?: PaginationParams & {
    status?: string;
  }): Promise<PaginatedResponse<L2ExperienceSeed>> =>
    unwrapMemoryResponse(await api.get<PaginatedResponse<L2ExperienceSeed>>('/memory/l2/experience-seeds', { params })),
  createExperienceSeed: async (payload: ExperienceSeedCreatePayload): Promise<ExperienceSeedPromotionResponse> =>
    unwrapMemoryResponse(await api.post<ExperienceSeedPromotionResponse>('/memory/l2/experience-seeds', {
      episode_ids: payload.episode_ids ?? [],
      event_ids: payload.event_ids ?? [],
      title_hint: payload.title_hint ?? null,
      promote_now: payload.promote_now ?? false,
    })),
  listExperienceDrafts: async (params?: PaginationParams & { status?: string }): Promise<PaginatedResponse<ExperienceDraft>> =>
    unwrapMemoryResponse(await api.get<PaginatedResponse<ExperienceDraft>>('/memory/l2/experience-drafts', { params })),
  organizeExperienceDraft: async (payload: {
    query_text: string;
    time_start?: number;
    time_end?: number;
  }): Promise<ExperienceDraftOrganizeResponse> =>
    unwrapMemoryResponse(await api.post<ExperienceDraftOrganizeResponse>('/memory/l2/experience-drafts/organize', payload)),
  getExperienceDraft: async (draftId: string): Promise<ExperienceDraft> =>
    requireExperienceDraft(unwrapMemoryResponse(await api.get<ExperienceDraft>(`/memory/l2/experience-drafts/${draftId}`)), draftId),
  updateExperienceDraft: async (draftId: string, payload: ExperienceDraftUpdatePayload): Promise<ExperienceDraft> =>
    requireExperienceDraft(unwrapMemoryResponse(await api.patch<ExperienceDraft>(`/memory/l2/experience-drafts/${draftId}`, payload)), draftId),
  uploadExperienceDraftCover: async (draftId: string, file: File, expectedUpdatedAt: number): Promise<ExperienceDraft> => {
    const formData = new FormData();
    formData.append('file', file);
    return requireExperienceDraft(unwrapMemoryResponse(await api.post<ExperienceDraft>(
      `/memory/l2/experience-drafts/${draftId}/cover`,
      formData,
      { headers: { 'Content-Type': 'multipart/form-data' }, params: { expected_updated_at: expectedUpdatedAt } },
    )), draftId);
  },
  createExperienceFromDraft: async (draftId: string, expectedUpdatedAt: number): Promise<{
    draft_id: string;
    experience_id: string;
    experience?: L2ExperienceReviewDetail | null;
  }> => unwrapMemoryResponse(await api.post(`/memory/l2/experience-drafts/${draftId}/create`, undefined, { params: { expected_updated_at: expectedUpdatedAt } })),
  promoteExperienceSeed: async (seedId: string): Promise<ExperienceSeedPromotionResponse> =>
    unwrapMemoryResponse(await api.post<ExperienceSeedPromotionResponse>(`/memory/l2/experience-seeds/${seedId}/promote`)),
  rejectExperienceSeed: async (seedId: string): Promise<{ seed_id: string; seed?: L2ExperienceSeed | null }> =>
    unwrapMemoryResponse(await api.post<{ seed_id: string; seed?: L2ExperienceSeed | null }>(`/memory/l2/experience-seeds/${seedId}/reject`)),
  getExperience: async (experienceId: string): Promise<L2ExperienceReviewDetail> =>
    requireExperience(unwrapMemoryResponse(await api.get<L2ExperienceReviewDetail>(`/memory/l2/experiences/${experienceId}`)), experienceId),
  annotateExperience: async (experienceId: string, payload: ExperienceAnnotationPayload): Promise<L2ExperienceReviewDetail> =>
    requireExperience(unwrapMemoryResponse(await api.patch<L2ExperienceReviewDetail>(`/memory/l2/experiences/${experienceId}`, payload)), experienceId),
  uploadExperienceCover: async (experienceId: string, file: File, expectedRevision: string): Promise<L2ExperienceReviewDetail> => {
    const formData = new FormData();
    formData.append('file', file);
    formData.append('expected_revision', expectedRevision);
    return requireExperience(unwrapMemoryResponse(await api.post<L2ExperienceReviewDetail>(
      `/memory/l2/experiences/${experienceId}/cover`,
      formData,
      { headers: { 'Content-Type': 'multipart/form-data' } },
    )), experienceId);
  },
  regenerateExperienceReview: async (experienceId: string): Promise<L2ExperienceReviewDetail> =>
    requireExperience(unwrapMemoryResponse(await api.post<L2ExperienceReviewDetail>(`/memory/l2/experiences/${experienceId}/regenerate`)), experienceId),
  hideExperience: async (experienceId: string): Promise<L2ExperienceReviewDetail> =>
    requireExperience(unwrapMemoryResponse(await api.post<L2ExperienceReviewDetail>(`/memory/l2/experiences/${experienceId}/hide`)), experienceId),
  getEpisode: async (episodeId: string): Promise<L2EpisodeReviewDetail> =>
    unwrapMemoryResponse(await api.get<L2EpisodeReviewDetail>(`/memory/l2/episodes/${episodeId}`)),
  reconsolidateEpisodes: async (): Promise<EpisodeReconsolidateResult> =>
    unwrapMemoryResponse(await api.post<EpisodeReconsolidateResult>('/memory/l2/episodes/reconsolidate')),
  annotateEpisode: async (episodeId: string, payload: EpisodeAnnotationPayload): Promise<L2Episode> =>
    unwrapMemoryResponse(await api.patch<L2Episode>(`/memory/l2/episodes/${episodeId}`, payload)),
  forgetEpisode: async (episodeId: string, deleteEvents = false): Promise<ForgetEpisodeResponse> =>
    parseForgottenEpisode(await api.post<unknown>('/memory/forget/episode', {
      episode_id: episodeId,
      delete_events: deleteEvents,
    }), episodeId),
  forgetEntity: async (entityId: string, deleteL1Events = false): Promise<ForgetEntityResponse> =>
    parseForgottenEntity(await api.post<unknown>('/memory/forget/entity', {
      entity_id: entityId,
      delete_l1_events: deleteL1Events,
    })),
  previewForgetSource: async (sourceName: string, connectionId: string | null) =>
    parseForgetSourcePreview(await api.post<unknown>('/memory/forget/source/preview', forgetSourceScope(sourceName, connectionId)), sourceName, connectionId),
  forgetSource: async (sourceName: string, connectionId: string | null, previewToken: string): Promise<ForgetSourceResponse> =>
    afterWithdrawal(parseForgottenSource(await api.post<unknown>('/memory/forget/source', {
      ...forgetSourceScope(sourceName, connectionId), preview_token: previewToken,
    }), sourceName, connectionId)),
  upsertL2ConflictRule: async (payload: L2GraphConflictRulePayload): Promise<L2GraphConflictRule> =>
    unwrapMemoryResponse(await api.put<L2GraphConflictRule>(`/memory/l2/conflict-rules/${payload.predicate}`, {
      opposite_predicates: payload.opposite_predicates,
      opposite_resolution: payload.opposite_resolution,
      exclusive_group: payload.exclusive_group ?? null,
      exclusive_scope: payload.exclusive_scope ?? 'same_subject',
      exclusive_resolution: payload.exclusive_resolution,
    })),

  // L3 Reflection
  getL3Summaries: async (params?: L3SummariesParams): Promise<PaginatedResponse<L3Summary>> =>
    unwrapMemoryResponse(await api.get<PaginatedResponse<L3Summary>>('/memory/l3/summaries', { params })),

  // L4 Procedural
  getL4Skills: async (params?: MemoryListQueryParams): Promise<PaginatedResponse<L4Skill>> =>
    unwrapMemoryResponse(await api.get<PaginatedResponse<L4Skill>>('/memory/procedures', { params })),

  // Statistics & Search
  getDashboard: async (params?: { pending_limit?: number; pending_offset?: number }): Promise<MemoryDashboard> => {
    const result = unwrapMemoryResponse(await api.get<MemoryDashboard>('/memory/dashboard', { params }));
    result.processing_backlog.post_turn = postTurnProcessingBacklogSchema.nullable().parse(result.processing_backlog.post_turn);
    result.pending_assertions.items.forEach(validateAssertionDisplay);
    return result;
  },
  getStatistics: async (): Promise<MemoryStatistics> =>
    unwrapMemoryResponse(await api.get<MemoryStatistics>('/memory/statistics')),
  getEmbeddingVectorStatus: async (): Promise<EmbeddingVectorStatus> =>
    unwrapMemoryResponse(await api.get<EmbeddingVectorStatus>('/memory/embeddings/status')),
  startEmbeddingRebuild: async (layers?: VectorLayerId[]): Promise<EmbeddingRebuildJob> =>
    unwrapMemoryResponse(await api.post<EmbeddingRebuildJob>('/memory/embeddings/rebuild', { layers })),
  getEmbeddingRebuildJob: async (jobId: string): Promise<EmbeddingRebuildJob> =>
    unwrapMemoryResponse(await api.get<EmbeddingRebuildJob>(`/memory/embeddings/rebuild/${jobId}`)),
  cancelEmbeddingRebuild: async (jobId: string): Promise<EmbeddingRebuildJob> =>
    unwrapMemoryResponse(await api.post<EmbeddingRebuildJob>(`/memory/embeddings/rebuild/${jobId}/cancel`)),
  search: async (query: string, options?: {
    limit?: number;
    query_mode?: MemorySearchQueryMode;
    include_conversation?: boolean;
    archive_cursor?: string;
    signal?: AbortSignal;
  }): Promise<MemorySearchResultPayload> => {
    const { signal, ...filters } = options ?? {};
    const result = unwrapMemoryResponse(await api.post<MemorySearchResultPayload>(
      '/memory/search', { ...filters, query, limit: options?.limit ?? 20 }, { signal },
    ));
    z.object({ trace: z.object({ archive_coverage: archiveCoverage.optional() }) }).parse(result);
    validateMemorySearchDisplay(result);
    return result;
  },


};

export default memoryApi;
