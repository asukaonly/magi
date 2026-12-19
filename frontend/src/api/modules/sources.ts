import { api, unwrapGatewayPayload } from '../client';
import { z } from 'zod';
import type {
  ActivationFlowSpec,
  ExtensionFieldSpec,
  PluginSettingsActionSpec,
  PluginSettingsLayoutSpec,
  PluginSettingsUiBlockSpec,
} from './plugins';

/** Honest memory-readiness signal for one source (see backend GET /sources/{source}/memory-readiness). */
const count = z.number().int().nonnegative();
const memoryReadinessSchema = z.object({
  connection_id: z.string().min(1),
  source_name: z.string().min(1),
  l1_event_count: count,
  l2_ready: z.boolean(),
  l2_total_count: count,
  l2_processed_count: count,
  l2_remaining_count: count,
  l2_failed_count: count,
}).refine(row => row.l2_total_count === row.l2_processed_count + row.l2_remaining_count + row.l2_failed_count
  && (!row.l2_ready || (row.l2_remaining_count === 0 && row.l2_failed_count === 0)));
export type MemoryReadinessResponse = z.infer<typeof memoryReadinessSchema>;

export interface SourceSyncActivity {
  job_id: string;
  mode: 'latest' | 'backfill';
  status: 'queued' | 'running' | 'retrying' | 'continuing' | 'success' | 'failed' | string;
  backfill_scope?: SourceBackfillScope | null;
  backfill_start_date?: string | null;
  backfill_end_date?: string | null;
  created_at?: number | null;
  started_at?: number | null;
  finished_at?: number | null;
  attempt_count?: number;
  next_attempt_at?: number | null;
  error?: string | null;
  failure?: SourceSyncFailure | null;
}

const syncFailureSchema = z.object({
  code: z.enum(['file_access_denied', 'permission_required', 'missing_observation_time', 'sync_failed']),
  platform: z.string(),
});
export type SourceSyncFailure = z.infer<typeof syncFailureSchema>;

const syncHistorySchema = z.object({
  source_name: z.string(), connection_id: z.string(), total: z.number().int().nonnegative(),
  items: z.array(z.object({
    job_id: z.string().min(1), mode: z.enum(['latest', 'backfill']), status: z.string(),
    created_at: z.number().nullable(), started_at: z.number().nullable(), finished_at: z.number().nullable(),
    attempt_count: z.number().int().nonnegative(), next_attempt_at: z.number().nullable(),
    error: z.string().nullable(),
    failure: syncFailureSchema.nullable(),
  })),
});
export type SourceSyncHistory = z.infer<typeof syncHistorySchema>;

export interface SourceStatusItem {
  source_name: string;
  connection_id: string;
  connection_display_name: string;
  connection_revision: number;
  plugin_id: string;
  contribution_id: string;
  icon?: string | null;
  display_name: string;
  /**
   * Pre-translated display_name supplied by the backend from the plugin's own
   * i18n. Prefer this over host i18n fallbacks. Falls back to the raw English
   * ``display_name`` when the plugin has no translation entry.
   */
  display_name_translated?: string | null;
  description: string;
  /** Pre-translated description; see ``display_name_translated``. */
  description_translated?: string | null;
  capability_id?: string | null;
  capability_display_name?: string | null;
  capability_display_name_translated?: string | null;
  capability_description?: string | null;
  capability_description_translated?: string | null;
  entry_id?: string | null;
  entry_display_name?: string | null;
  entry_display_name_translated?: string | null;
  entry_description?: string | null;
  entry_description_translated?: string | null;
  entry_order?: number | null;
  available?: boolean | null;
  unavailable_reason?: string | null;
  unavailable_reason_translated?: string | null;
  platforms?: string[] | null;
  fields: ExtensionFieldSpec[];
  current_settings: Record<string, unknown>;
  enabled: boolean;
  sync_mode: string;
  sync_interval_minutes: number;
  storage_mode: string;
  source_path?: string | null;
  fetch_page_content: boolean;
  edge_whitelist: string[];
  supports_pull_sync: boolean;
  backfill_scopes?: SourceBackfillScope[];
  backfill_timezone?: string | null;
  supports_state_flush?: boolean;
  activation_flow?: ActivationFlowSpec | null;
  settings_layout?: PluginSettingsLayoutSpec | null;
  settings_ui_blocks?: PluginSettingsUiBlockSpec[];
  settings_actions?: PluginSettingsActionSpec[];
  activation_required?: boolean;
  status?: 'ready' | 'running' | 'retrying' | 'stale' | 'error' | 'never_synced' | 'setup_required' | 'disabled' | string;
  running?: boolean;
  last_run_at?: number | string | null;
  last_result_count?: number;
  last_excluded_count?: number;
  coverage?: {
    latest: 'unknown' | 'complete' | 'partial';
    start?: number | null;
    end?: number | null;
    gap_count: number;
    first_gap?: { start: number; end: number };
  };
  last_raw_result_count?: number;
  last_error?: string | null;
  last_success?: string | null;
  last_sync_at?: number | string | null;
  next_run_at?: number | string | null;
  scheduler_job_id?: string | null;
  runtime_base_dir?: string | null;
  sync_activity?: SourceSyncActivity | null;
}

export interface SourceStatusResponse {
  sources: SourceStatusItem[];
}

export interface SourceAuthorizationResponse {
  authorized: boolean;
  requested_types: string[];
  granted_types: string[];
  denied_types: string[];
  message?: string | null;
}

const activitySpanSchema = z.object({
  first: z.number().finite(),
  last: z.number().finite(),
  count: z.number().int().positive(),
}).refine(span => span.first <= span.last);

const todaySourceSchema = z.object({
  source_name: z.string().min(1),
  plugin_id: z.string().nullable(),
  display_name: z.string(),
  enabled: z.boolean(),
  count,
  last_event_at: z.number().finite().nullable(),
  activity: z.array(activitySpanSchema).optional(),
});

const todaySummarySchema = z.object({
  date: z.string(),
  weekday: z.number().int().min(0).max(6),
  sources: z.array(todaySourceSchema),
  activity_ticks: z.array(z.number().finite()).length(7).optional(),
});

export type SourceActivitySpan = z.infer<typeof activitySpanSchema>;
export type SourceTodaySummaryEntry = z.infer<typeof todaySourceSchema>;
export type SourceTodaySummaryResponse = z.infer<typeof todaySummarySchema>;

function hasCompleteActivity({ sources, activity_ticks: ticks }: SourceTodaySummaryResponse) {
  return ticks && ticks.every((at, i) => i === 0 || at > ticks[i - 1]) && sources.every(({ activity, count }) =>
    activity && activity.every(span => span.first >= ticks[0] && span.last < ticks[6])
    && activity.reduce((sum, span) => sum + span.count, 0) === count
  );
}

export type SourceSyncMode = 'latest' | 'backfill';
export type SourceBackfillScope = 'last_7_days' | 'last_30_days' | 'full' | 'custom';

export interface SourceSyncRequestOptions {
  firstContext?: boolean;
  mode?: SourceSyncMode;
  backfillScope?: SourceBackfillScope;
  backfillStartDate?: string;
  backfillEndDate?: string;
}

export interface SourceSyncResponse {
  connection_id: string;
  queued: boolean;
  source_name: string;
  command_id?: number;
  mode?: SourceSyncMode;
  backfill_scope?: SourceBackfillScope;
  backfill_days?: number;
  backfill_start_date?: string;
  backfill_end_date?: string;
}

export const sourcesApi = {
  getSyncHistory: async (sourceName: string, connectionId: string, offset = 0): Promise<SourceSyncHistory> => {
    const response = await api.get<unknown>(`/sources/${encodeURIComponent(sourceName)}/sync-history`, {
      params: { connection_id: connectionId, limit: 20, offset },
    });
    const history = syncHistorySchema.parse(unwrapGatewayPayload(response));
    if (history.source_name !== sourceName || history.connection_id !== connectionId) {
      throw new Error('Sync history response identity mismatch');
    }
    return history;
  },
  getStatus: async (): Promise<SourceStatusResponse> => {
    const response = await api.get<SourceStatusResponse>('/sources/status');
    return unwrapGatewayPayload(response);
  },

  getTodaySummary: async ({ day, includeActivity = false }: { day?: string; includeActivity?: boolean } = {}): Promise<SourceTodaySummaryResponse> => {
    const params = { ...(day && { day }), ...(includeActivity && { include_activity: true }) };
    const response = await api.get<unknown>('/sources/today-summary', day || includeActivity ? { params } : undefined);
    const summary = todaySummarySchema.parse(unwrapGatewayPayload(response));
    if (includeActivity && !hasCompleteActivity(summary)) {
      throw new Error('Incomplete source activity summary');
    }
    return summary;
  },

  getMemoryReadiness: async (
    sourceName: string,
    connectionId: string,
    opts?: { maxWaitMs?: number },
  ): Promise<MemoryReadinessResponse> => {
    const response = await api.get<unknown>(
      `/sources/${encodeURIComponent(sourceName)}/memory-readiness`,
      { params: { connection_id: connectionId, ...(opts?.maxWaitMs != null ? { max_wait_ms: opts.maxWaitMs } : {}) } },
    );
    return memoryReadinessSchema.parse(unwrapGatewayPayload(response));
  },

  requestSync: async (
    sourceName: string,
    connectionId: string,
    opts?: SourceSyncRequestOptions,
  ): Promise<SourceSyncResponse> => {
    const payload: Record<string, unknown> = {};
    if (opts?.firstContext) {
      payload.first_context = true;
    }
    if (opts?.mode === 'backfill') {
      payload.mode = 'backfill';
      payload.backfill_scope = opts.backfillScope ?? 'last_30_days';
      if (opts.backfillStartDate) {
        payload.backfill_start_date = opts.backfillStartDate;
      }
      if (opts.backfillEndDate) {
        payload.backfill_end_date = opts.backfillEndDate;
      }
    }
    const response = await api.post<SourceSyncResponse>(
      `/sources/${encodeURIComponent(sourceName)}/sync`,
      payload,
      { params: { connection_id: connectionId } },
    );
    return unwrapGatewayPayload(response);
  },

  requestStateFlush: async (sourceName: string, connectionId: string): Promise<{ queued: boolean; source_name: string }> => {
    const response = await api.post<{ queued: boolean; source_name: string }>(`/sources/${encodeURIComponent(sourceName)}/flush-state`, {}, { params: { connection_id: connectionId } });
    return unwrapGatewayPayload(response);
  },

  requestAuthorization: async (
    sourceName: string,
    connectionId: string,
    fieldValues: Record<string, unknown>
  ): Promise<SourceAuthorizationResponse> => {
    const response = await api.post<SourceAuthorizationResponse>(
      `/sources/${encodeURIComponent(sourceName)}/authorize`,
      { field_values: fieldValues },
      { params: { connection_id: connectionId } }
    );
    return unwrapGatewayPayload(response);
  },
};
