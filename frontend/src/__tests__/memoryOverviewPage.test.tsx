import { OverviewPendingSection } from '@/pages/memory-pages/overview/OverviewPendingSection';
import { buildPendingItems } from '@/pages/memory-pages/overview/overviewModel';
import { strawberryAssertion } from './fixtures/memoryFacts';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router';
import { MemoryOverviewPage } from '@/pages/memory-pages';
import { buildSourceRows } from '@/pages/memory-pages/overview/overviewModel';
import type { SourceStatusItem } from '@/api/modules/sources';
import { memoryApi } from '@/api/modules/memory';
import { localEmbeddingApi, RECOMMENDED_LOCAL_EMBEDDING_MODEL_ID } from '@/api/modules/local-embedding';
import { sourcesApi } from '@/api/modules/sources';
import { memoryStoriesApi } from '@/api/modules/memoryStories';
import { usePendingMemoryCountStore } from '@/stores/pending-memory-count';
import { APP_EVENTS } from '@/constants/events';
import { useChatShellStore } from '@/stores/chat-shell';

vi.mock('react-i18next', () => ({
  useTranslation: (_ns: string, config?: { keyPrefix: string }) => ({
    t: (key: string, options?: Record<string, unknown>) => {
      if (config?.keyPrefix) key = `${config.keyPrefix}.${key}`;
      const translations: Record<string, string> = {
        'memory.sourcesPage.unknown': 'Unknown',
        'memory.sourcesPage.unknownTime': 'Time unknown',
        'memory.overview.metrics.sourceRecords': 'Source records',
        'memory.overview.metrics.profileCandidates': 'Profile statements',
        'memory.overview.metrics.summaries': 'Reviews & summaries',
        'memory.overview.metrics.sources': 'Active sources',
        'memory.overview.metrics.storage': 'Storage',
        'memory.overview.summaryLabel': 'Memory summary',
        'memory.overview.metricDelta.current': 'Current',
        'memory.overview.sections.sources': 'Source coverage',
        'memory.overview.sections.pending': 'Pending review',
        'memory.overview.sections.recent': 'Latest summaries',
        'memory.overview.pendingOverflowCallout': '{{count}} memory update(s) waiting for your review',
        'memory.overview.actions.openPending': 'Browse reviews',
        'memory.overview.actions.viewAllPending': 'View all ({{count}})',
        'memory.overview.actions.reviewPending': 'Review',
        'memory.overview.actions.viewAllStories': 'View all',
        'memory.overview.pendingKinds.review': 'Memory to confirm',
        'memory.overview.pendingKinds.assertion': 'Structured assertion',
        'memory.overview.pendingKinds.story': 'Memory update',
        'memory.overview.actions.confirm': 'Confirm',
        'memory.overview.actions.edit': 'Edit',
        'memory.overview.actions.reject': 'Not right',
        'memory.overview.actions.confirmReview': 'Confirm this memory',
        'memory.overview.actions.editReview': 'Edit and confirm',
        'memory.overview.actions.rejectReview': 'Do not use this memory',
        'memory.overview.actions.confirmAssertion': 'Confirm assertion',
        'memory.overview.actions.rejectAssertion': 'Reject assertion',
        'memory.overview.actions.confirmStory': 'Confirm memory update',
        'memory.overview.actions.rejectStory': 'Reject memory update',
        'memory.overview.sourceColumns.source': 'Source',
        'memory.overview.sourceColumns.status': 'Status',
        'memory.overview.sourceColumns.events': 'Stored',
        'memory.overview.sourceColumns.sync': 'Sync',
        'memory.overview.actions.manageSources': 'Manage',
        'memory.overview.sourceStatus.live': 'Recorded live',
        'memory.overview.sourceStatus.noEvents': 'No events',
        'memory.overview.sourceLastActive': 'Last active {{time}}',
        'memory.overview.sourceStatus.ready': 'Normal',
        'memory.overview.sourceStatus.running': 'Syncing',
        'memory.overview.sourceStatus.retrying': 'Retrying',
        'memory.overview.sourceStatus.stale': 'Delayed',
        'memory.overview.sourceStatus.error': 'Error',
        'memory.overview.sourceStatus.never_synced': 'Never synced',
        'memory.overview.sourceStatus.setup_required': 'Setup required',
        'memory.overview.sourceStatus.disabled': 'Disabled',
        'memory.overview.actions.addSource': 'Add source',
        'memory.overview.actions.startChat': 'Start a conversation',
        'memory.overview.actions.connectSource': 'Connect your first source',
        'memory.overview.empty.title': 'Magi has no memories to organize yet',
        'memory.overview.empty.body': 'Add a source or start a conversation, and your memory overview will begin to take shape here.',
        'memory.overview.empty.storage': '{{value}} currently in use',
        'memory.overview.empty.sources': 'No sources connected yet',
        'memory.overview.empty.sourcesBody': 'Connect a source to see where your memories are forming.',
        'memory.sources.chat_projector': 'Chat',
        'timeline.sources.chat': 'Chat',
        'memory.stories.categories.day': 'Daily summary',
        'memory.pending.assertions.tentativeTitle': 'I found an about-you judgment: "{{value}}"',
        'memory.pending.assertions.tentativeBody': 'Is this judgment right?',
        'memory.pending.assertions.traitBody': 'Judgment type: {{trait}}',
        'memory.pending.assertions.unknownValue': 'this memory judgment',
        'memory.pending.assertions.conflictPairTitle': '"{{oldValue}}" and "{{newValue}}" do not agree',
        'memory.pending.assertions.conflictPairBody': 'The older judgment was "{{oldValue}}". Newer evidence supports "{{newValue}}" more. Confirm whether the older judgment is still accurate.',
        'memory.pending.assertions.uncertainTitle': 'I am not sure about "{{value}}"',
        'memory.pending.assertions.uncertainBody': 'The evidence is not consistent enough. Confirm whether this is accurate.',
        'memory.pending.reviews.title': 'Do you want Magi to remember “{{value}}”?',
        'memory.pending.reviews.body': 'This needs your confirmation first.',
        'memory.pending.reviews.unknownValue': 'this',
        'memory.pending.reviewEdit.title': 'Edit and confirm',
        'memory.pending.reviewEdit.description': 'Edit what you want Magi to remember.',
        'memory.pending.reviewEdit.valueLabel': 'Memory',
        'memory.pending.reviewEdit.summaryLabel': 'Note (optional)',
        'memory.pending.reviewEdit.summaryPlaceholder': 'Describe this memory',
        'memory.pending.reviewEdit.confirm': 'Confirm and save',
        'common.cancel': 'Cancel',
        'common.close': 'Close',
        'memory.pages.knowledge.readable.assertions.communication_address_preferred': 'You want me to call you "{{value}}".',
      };
      let result = translations[key] ?? '';
      if (key === 'memory.overview.metricDelta.today') {
        result = `Today +${options?.value ?? 0}`;
      } else if (!result && options && typeof options.count === 'number') {
        result = `${key}:${options.count}`;
      } else if (!result) {
        result = key;
      }
      if (options) {
        for (const [name, value] of Object.entries(options)) {
          result = result.replace(`{{${name}}}`, String(value));
        }
      }
      return result;
    },
    i18n: { language: 'en' },
  }),
}));

vi.mock('@/api/modules/memory', async () => {
  const actual = await vi.importActual<typeof import('@/api/modules/memory')>('@/api/modules/memory');
  return {
    ...actual,
    memoryApi: {
      getDashboard: vi.fn(),
      getL2FailureRecords: vi.fn(),
      listPendingReviews: vi.fn(),
      resolvePendingReview: vi.fn(),
      submitAssertionFeedback: vi.fn(),
      applyCorrection: vi.fn(),
      getEmbeddingVectorStatus: vi.fn().mockResolvedValue({
        configuration: { mode: 'off', l1_enabled: true, remote_model: null },
        ready_counts: { l1: 0, l2_entities: 0, l2_edges: 0, l3: 0, l4: 0 },
        ready_total: 0,
        active_identities: { l1: null, l2_entities: null, l2_edges: null, l3: null, l4: null },
        latest_job: null,
      }),
    },
  };
});

vi.mock('@/api/modules/sources', () => ({
  sourcesApi: {
    getStatus: vi.fn(),
  },
}));

vi.mock('@/api/modules/memoryStories', () => ({
  memoryStoriesApi: {
    list: vi.fn(),
    review: vi.fn(),
  },
}));

const dashboardPayload = {
  statistics: {
    l0: { active_sessions: 0, total_attention_items: 0 },
    l1: { event_count: 12 },
    l2: { relation_count: 4, assertion_count: 6 },
    l3: { summary_count: 5 },
    l4: { skill_count: 1, open_circuit_breakers: 0 },
    stored_records: 28,
    disk_usage_bytes: 1536,
    attention: { pending_assertions: 1, open_circuit_breakers: 0 },
  },
  source_counts: [
    {
      source: 'chrome-history',
      event_count: 9,
      avg_importance: 0.6,
      first_event_at: 1710000000,
      last_event_at: 1710003600,
    },
    {
      source: 'chat_projector',
      event_count: 3,
      avg_importance: 0.8,
      first_event_at: 1710000100,
      last_event_at: 1710000200,
    },
  ],
  processing_backlog: {
    all_idle: false,
    total_pending: 5,
    post_turn: { pending: 0, claimed: 0, failed: 0, error_kinds: [] },
    l2: {
      extract_pending: 2,
      reconcile_pending: 1,
      snapshot_pending: 1,
      projection_pending: 1,
      projection_claimed: 1,
      projection_failed: 0,
    },
    l1_embeddings: { pending: 0, worker_running: false, vector_enabled: false, async_embeddings: false },
    l3_embeddings: { pending: 1, worker_running: true, vector_enabled: true, async_embeddings: true },
    l4_embeddings: { pending: 0, worker_running: false, vector_enabled: false, async_embeddings: false },
  },
  deltas: {
    today: {
      stored_records: 9,
      l1_events: 4,
      l2_assertions: 3,
      l3_summaries: 2,
      disk_usage_bytes: null,
    },
  },
  attention: { pending_assertions: 1, open_circuit_breakers: 0 },
  pending_assertions: {
    items: [
      {
        assertion_id: 'assert-1',
        updated_at: 1710000020,
        entity_id: 'user:self',
        entity_type: 'user',
        trait_family: 'preference_profile',
        trait_name: 'communication.response_style.preferred',
        trait_value: 'concise',
        display_text: 'The user prefers concise answers.', display_status: 'complete' as const,
        confidence_score: 0.3,
        evidence_events: ['evt-1'],
        validation_state: 'tentative',
        volatility_index: 0.4,
        source_domain: 'conversation',
        inference_depth: 'semantic',
        first_inferred_at: 1710000000,
        last_validated_at: 1710000000,
        user_feedback: null,
        user_feedback_at: null,
        status: 'tentative',
      },
    ],
    total: 1,
    limit: 8,
    offset: 0,
  },
};

const storyPayload = {
  items: [
    {
      summary_id: 'story-1',
      summary_type: 'insight',
      summary_category: 'state_change',
      title: 'Sleep changed',
      content: 'Your sleep pattern looks different this week.',
      period_start: 1710000000,
      period_end: 1710003600,
      updated_at: 1710003600,
      review_state: 'pending_confirmation',
      insight_key: 'state:sleep',
      insight_metadata: {},
      evidence_event_count: 4,
      feed_group: 'memory_update',
      summary_feed_visible: false,
      featured_rank: null,
      display_timestamp: 1710003600,
      preview_text: 'Sleep changed',
      detail_lead_text: 'Your sleep pattern looks different this week.',
    },
    {
      summary_id: 'story-trend',
      summary_type: 'insight',
      summary_category: 'trend_shift',
      title: 'Trend observed',
      content: 'Sustained interest: Codex and DeepSeek.',
      period_start: 1710000000,
      period_end: 1710003600,
      updated_at: 1710003550,
      review_state: 'pending_confirmation',
      insight_key: 'trend:tools',
      insight_metadata: {},
      evidence_event_count: 6,
      feed_group: 'observations',
      summary_feed_visible: true,
      featured_rank: null,
      display_timestamp: 1710003600,
      preview_text: 'Trend observed',
      detail_lead_text: 'Sustained interest: Codex and DeepSeek.',
    },
    {
      summary_id: 'story-2',
      summary_type: 'temporal',
      summary_category: 'day',
      title: '',
      content: 'A normal chat projector day.',
      period_start: 1710000000,
      period_end: 1710003600,
      updated_at: 1710003500,
      review_state: 'neutral',
      insight_key: null,
      insight_metadata: {},
      evidence_event_count: 2,
      feed_group: 'periodic',
      summary_feed_visible: true,
      featured_rank: null,
      display_timestamp: 1710003600,
      preview_text: 'A normal chat projector day.',
      detail_lead_text: '',
    },
    {
      summary_id: 'story-duplicate',
      summary_type: 'temporal',
      summary_category: 'day',
      title: 'Yesterday copy',
      content: 'A normal chat projector day.',
      period_start: 1710000000,
      period_end: 1710003400,
      updated_at: 1710003400,
      review_state: 'neutral',
      insight_key: null,
      insight_metadata: {},
      evidence_event_count: 2,
      feed_group: 'periodic',
      summary_feed_visible: true,
      featured_rank: null,
      display_timestamp: 1710003400,
      preview_text: 'Yesterday copy',
      detail_lead_text: 'A normal chat projector day.',
    },
  ],
  total: 2,
  limit: 12,
  offset: 0,
  stats: {
    highlights: 1,
    periodic: 2,
    observations: 1,
    tasks: 0,
  },
};

const SVG_ICON = 'data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciLz4=';

const sourcePayload = {
  sources: [
    {
      source_name: 'chrome-history',
      plugin_id: 'chrome-history',
      contribution_id: 'chrome-history',
      display_name: 'Chrome History',
      display_name_translated: 'Chrome History',
      icon: SVG_ICON,
      description: '',
      fields: [],
      current_settings: {},
      enabled: true,
      status: 'ready',
      sync_mode: 'manual',
      sync_interval_minutes: 60,
      storage_mode: 'local',
      fetch_page_content: false,
      edge_whitelist: [],
      supports_pull_sync: true,
      running: false,
      last_result_count: 2,
      last_sync_at: 1710003600,
    },
    {
      source_name: 'screen-time',
      plugin_id: 'screen-time',
      contribution_id: 'screen-time',
      display_name: 'Screen Time',
      display_name_translated: 'Screen Time',
      icon: 'lucide:monitor',
      description: '',
      fields: [],
      current_settings: {},
      enabled: false,
      status: 'disabled',
      sync_mode: 'manual',
      sync_interval_minutes: 60,
      storage_mode: 'local',
      fetch_page_content: false,
      edge_whitelist: [],
      supports_pull_sync: true,
      running: false,
      last_result_count: 0,
      last_sync_at: null,
    },
    {
      source_name: 'safari-history',
      plugin_id: 'safari-history',
      contribution_id: 'safari-history',
      display_name: 'Safari History',
      display_name_translated: 'Safari History',
      icon: 'brand:safari',
      description: '',
      fields: [],
      current_settings: {},
      enabled: true,
      status: 'ready',
      sync_mode: 'manual',
      sync_interval_minutes: 60,
      storage_mode: 'local',
      fetch_page_content: false,
      edge_whitelist: [],
      supports_pull_sync: true,
      running: false,
      last_result_count: 0,
      last_sync_at: 1710003600,
    },
  ],
};

const renderOverview = () => render(
  <MemoryRouter>
    <MemoryOverviewPage />
  </MemoryRouter>,
);

describe('MemoryOverviewPage', () => {
  afterEach(() => usePendingMemoryCountStore.getState().reset());

  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(memoryApi.getDashboard).mockResolvedValue(dashboardPayload as any);
    vi.mocked(memoryApi.listPendingReviews).mockResolvedValue({ items: [], total: 0 });
    vi.mocked(memoryApi.resolvePendingReview).mockResolvedValue({
      review_id: 'review-1',
      status: 'confirmed',
      version: 2,
      assertion_id: 'assert-review-1',
    });
    vi.mocked(sourcesApi.getStatus).mockResolvedValue(sourcePayload as any);
    vi.mocked(memoryStoriesApi.list).mockResolvedValue(storyPayload as any);
    vi.mocked(memoryApi.submitAssertionFeedback).mockResolvedValue(dashboardPayload.pending_assertions.items[0] as any);
    vi.mocked(memoryApi.applyCorrection).mockResolvedValue({
      correction: {
        correction_id: 'correction-1',
        correction_kind: 'record_error',
        created_at: 1710000001,
        state: 'active',
      },
      current_claim: null,
      derivation_state: 'completed',
      created: true,
    });
    vi.mocked(memoryStoriesApi.review).mockResolvedValue({
      ok: true,
      summary_id: 'story-1',
      review_state: 'confirmed',
    });
  });

  it('keeps usable sections and offers retry after one read fails', async () => {
    vi.mocked(memoryStoriesApi.list).mockRejectedValueOnce(new Error('offline'));
    render(<MemoryRouter><MemoryOverviewPage /></MemoryRouter>);
    expect(await screen.findByText('Chrome History')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('memory.overview.partialError');
    await userEvent.click(screen.getByRole('button', { name: 'memory.portrait.loadFailed.retry' }));
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  });

  it('keeps semantic event totals separate from source runtime status and plugin identity', () => {
    const source: SourceStatusItem = {
      ...sourcePayload.sources[0],
      source_name: 'browser_history',
      contribution_id: 'chromium.history',
      plugin_id: 'chromium',
      connection_id: 'browser-work',
      connection_display_name: 'Work',
      connection_revision: 2,
      last_result_count: 3,
      last_sync_at: 1710004000,
    };
    const rows = buildSourceRows([
      { source: 'browser_history', event_count: 17, avg_importance: 0.5, first_event_at: 1710001000, last_event_at: 1710003000 },
      { source: 'offline_notes', event_count: 5, avg_importance: 0.4, first_event_at: 1710001000, last_event_at: 1710002000 },
    ], { sources: [source] });

    expect(rows).toMatchObject([
      {
        key: 'browser_history',
        label: 'Chrome History',
        pluginId: 'chromium',
        eventCount: 17,
        lastResultCount: 3,
        lastEventAt: 1710003000,
        lastSyncAt: 1710004000,
        enabled: true,
      },
      {
        key: 'offline_notes',
        pluginId: null,
        eventCount: 5,
        lastResultCount: null,
        lastEventAt: 1710002000,
        lastSyncAt: null,
        enabled: null,
      },
    ]);
  });

  it('keeps missing totals and runtime state unknown instead of manufacturing zero or ready', () => {
    const sources = [{ ...sourcePayload.sources[0], connection_id: 'chrome-work', connection_display_name: 'Work', connection_revision: 1, status: undefined, last_sync_at: null, last_run_at: 1710004000 }];
    expect(buildSourceRows(null, { sources })[0]).toMatchObject({ eventCount: null, status: 'unknown', lastSyncAt: null });
    expect(buildSourceRows([{ source: 'offline_notes', event_count: 5 } as never], null)[0]).toMatchObject({ eventCount: 5, status: 'unknown', runtimeKnown: false });
  });

  it('does not attach semantic totals to the first account runtime', () => {
    const source = { ...sourcePayload.sources[0], connection_id: 'chrome-work', connection_display_name: 'Work', connection_revision: 1 };
    const rows = buildSourceRows([{ source: 'chrome-history', event_count: 233 } as never], { sources: [
      { ...source, display_name_translated: 'Work account' },
      { ...source, connection_id: 'chrome-home', display_name_translated: 'Home account', status: 'error', last_result_count: 999 },
    ] });
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({ eventCount: 233, status: 'error', runtimeKnown: false, lastResultCount: null, lastSyncAt: null, pluginId: null });
    expect(rows[0].label).not.toBe('Work account');
    expect(rows[0].label).not.toBe('Home account');
  });

  it('keeps available source status without showing zero stored records when dashboard fails', async () => {
    vi.mocked(memoryApi.getDashboard).mockRejectedValueOnce(new Error('dashboard unavailable'));
    renderOverview();
    const row = within(await screen.findByTestId('overview-source-chrome-history'));
    expect(row.getAllByText('Normal').length).toBeGreaterThan(0);
    expect(row.getByText('Unknown')).toBeInTheDocument();
    expect(row.queryByText('0')).not.toBeInTheDocument();
    expect(screen.queryByTestId('memory-overview-summary')).not.toBeInTheDocument();
    expect(screen.queryByText('No sources connected yet')).not.toBeInTheDocument();
    expect(screen.getByRole('alert')).toBeInTheDocument();
  });

  it('keeps known stored totals while source status and source count stay unknown on failure', async () => {
    vi.mocked(sourcesApi.getStatus).mockRejectedValueOnce(new Error('status unavailable'));
    renderOverview();
    const row = within(await screen.findByTestId('overview-source-chrome-history'));
    expect(row.getAllByText('Unknown').length).toBeGreaterThan(0);
    expect(row.queryByText('Normal')).not.toBeInTheDocument();
    expect(row.getByText('Time unknown')).toBeInTheDocument();
    expect(within(screen.getByTestId('memory-overview-summary')).getByText('Unknown')).toBeInTheDocument();
    expect(screen.queryByText('No sources connected yet')).not.toBeInTheDocument();
  });

  it('withdraws live status and event time when a built-in source status refresh fails', async () => {
    renderOverview();
    const row = within(await screen.findByTestId('overview-source-chat_projector'));
    expect(row.getByText('Recorded live')).toBeInTheDocument();
    vi.mocked(sourcesApi.getStatus).mockRejectedValueOnce(new Error('status unavailable'));
    act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: { resource: 'sources' } })));
    expect(await row.findByText('Unknown')).toBeInTheDocument();
    expect(row.getByText('Time unknown')).toBeInTheDocument();
    expect(row.queryByText(/^Last active /)).not.toBeInTheDocument();
    expect(row.getByText('3')).toBeInTheDocument();
  });

  it('shows live recording only for built-in streams without matching runtimes', () => {
    const counts = ['chat', 'chat_projector', 'conversation', 'manual_journal', 'manual_entry', 'offline_notes']
      .map(source => ({ ...dashboardPayload.source_counts[0], source }));
    const runtime: SourceStatusItem = {
      ...sourcePayload.sources[0], source_name: 'chat', status: 'disabled',
      connection_id: 'chat-test', connection_display_name: 'Chat test', connection_revision: 1,
    };
    const rows = buildSourceRows(counts, { sources: [runtime] });
    expect(rows.find(row => row.key === 'chat')).toMatchObject({ status: 'disabled', runtimeKnown: true, builtinRealtime: false });
    expect(rows.find(row => row.key === 'offline_notes')).toMatchObject({ status: 'unknown', builtinRealtime: false });
    expect(rows.filter(row => row.builtinRealtime).map(row => row.key).sort())
      .toEqual(['chat_projector', 'conversation', 'manual_entry', 'manual_journal']);
  });

  it('keeps zero daily changes out of the archive footer', async () => {
    vi.mocked(memoryApi.getDashboard).mockResolvedValue({ ...dashboardPayload,
      deltas: { today: { ...dashboardPayload.deltas.today, l1_events: 0, l2_assertions: 0 } },
    } as never);
    renderOverview();
    const summary = within(await screen.findByTestId('memory-overview-summary'));
    expect(summary.queryByText('Today +0')).not.toBeInTheDocument();
    expect(summary.getByText('Today +2')).toBeInTheDocument();
  });

  it('opens processing records from source coverage while the queues are idle', async () => {
    vi.mocked(memoryApi.getDashboard).mockResolvedValue({ ...dashboardPayload, processing_backlog: {
      ...dashboardPayload.processing_backlog, total_pending: 0, l2: {
        extract_pending: 0, snapshot_pending: 0, reconcile_pending: 0, projection_failed: 0,
      },
    } } as never);
    vi.mocked(memoryApi.getL2FailureRecords).mockResolvedValue({ total: 0, items: [], limit: 20, offset: 0 });
    renderOverview();
    const trigger = await screen.findByRole('button', { name: 'memory.processing.records.title' });
    expect(screen.queryByTestId('memory-processing-status')).not.toBeInTheDocument();
    expect(trigger.closest('section')).toContainElement(screen.getByRole('link', { name: 'Manage' }));
    await userEvent.click(trigger);
    expect(await screen.findByRole('dialog', { name: 'memory.processing.records.title' })).toBeInTheDocument();
    await userEvent.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.queryByTestId('memory-processing-status')).not.toBeInTheDocument();
  });

  it('withdraws the no-sources claim after a silent source read failure', async () => {
    vi.mocked(memoryApi.getDashboard).mockResolvedValue({ ...dashboardPayload, source_counts: [] } as never);
    vi.mocked(sourcesApi.getStatus).mockResolvedValue({ sources: [] });
    renderOverview();
    expect(await screen.findByText('No sources connected yet')).toBeInTheDocument();
    vi.mocked(sourcesApi.getStatus).mockRejectedValueOnce(new Error('status unavailable'));
    act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: { resource: 'sources' } })));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(screen.queryByText('No sources connected yet')).not.toBeInTheDocument();
    expect(screen.getByTestId('memory-overview-summary')).toBeInTheDocument();
  });

  it('shows conversation understanding before there are any stored memories', async () => {
    vi.mocked(memoryApi.getDashboard).mockResolvedValue({ ...dashboardPayload,
      statistics: { ...dashboardPayload.statistics, stored_records: 0 },
      source_counts: [],
      pending_assertions: { ...dashboardPayload.pending_assertions, items: [] },
      processing_backlog: { ...dashboardPayload.processing_backlog,
        total_pending: 2,
        l2: { extract_pending: 0, reconcile_pending: 0, snapshot_pending: 0, projection_pending: 0, projection_claimed: 0, projection_failed: 0 },
        post_turn: { pending: 2, claimed: 0, failed: 0, error_kinds: [] },
      },
    } as never);
    vi.mocked(sourcesApi.getStatus).mockResolvedValue({ sources: [] });
    vi.mocked(memoryStoriesApi.list).mockResolvedValue({ ...storyPayload, items: [], total: 0 } as never);
    renderOverview();
    expect(await screen.findByText('memory.processing.postTurn.pending:2')).toBeInTheDocument();
    expect(screen.queryByText('memory.processing.pending:2')).not.toBeInTheDocument();
    expect(screen.queryByText('Magi has no memories to organize yet')).not.toBeInTheDocument();
  });

  it('offers a read-only refresh when conversation processing status is unavailable', async () => {
    vi.mocked(memoryApi.getDashboard).mockResolvedValueOnce({ ...dashboardPayload,
      processing_backlog: { ...dashboardPayload.processing_backlog, post_turn: null },
    } as never);
    renderOverview();
    expect(await screen.findByText('memory.processing.postTurn.unavailable')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'common.retry' }));
    await waitFor(() => expect(screen.queryByText('memory.processing.postTurn.unavailable')).not.toBeInTheDocument());
    expect(memoryApi.getDashboard).toHaveBeenCalledTimes(2);
  });

  it('renders the compact summary, source coverage, pending review, and recent memory', async () => {
    renderOverview();

    expect(screen.queryByTestId('memory-page-header')).not.toBeInTheDocument();
    expect(screen.getByTestId('memory-page-container')).toHaveClass('max-w-[960px]', 'px-4', 'py-4');
    expect(screen.getByTestId('memory-page-container')).not.toHaveClass('px-6', 'py-6');
    expect(await screen.findByTestId('memory-overview-summary')).toBeInTheDocument();
    expect(await screen.findByText('Source records')).toBeInTheDocument();
    expect(await screen.findByText('12')).toBeInTheDocument();
    expect(screen.getByText('Today +4')).toBeInTheDocument();
    expect(screen.getByText('Profile statements')).toBeInTheDocument();
    expect(screen.getByText('6')).toBeInTheDocument();
    expect(screen.getByText('Today +3')).toBeInTheDocument();
    expect(screen.getByText('Reviews & summaries')).toBeInTheDocument();
    expect(screen.getByText('5')).toBeInTheDocument();
    expect(screen.getByText('Today +2')).toBeInTheDocument();
    expect(screen.getByText('Storage')).toBeInTheDocument();
    expect(screen.getByText('1.5 KB')).toBeInTheDocument();
    expect(screen.queryByText('Current')).not.toBeInTheDocument();
    expect(screen.getAllByText('Stored').length).toBeGreaterThan(0);
    expect(screen.getByTestId('overview-source-chrome-history')).toHaveAttribute('href', '/memory/sources/chrome-history');
    const chatRow = screen.getByTestId('overview-source-chat_projector');
    expect(chatRow).toHaveAttribute('href', '/memory/sources/chat_projector');
    expect(within(chatRow).getByTestId('memory-source-conversation-icon')).toBeInTheDocument();
    expect(within(chatRow).getByText('Recorded live')).toBeInTheDocument();
    expect(within(chatRow).getByText(/^Last active /)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Manage' })).toHaveAttribute('href', '/memory/sources');
    expect(screen.getByText('memory.overview.processingBacklog:5')).toBeInTheDocument();
    expect(screen.getByText('Chrome History')).toBeInTheDocument();
    expect(screen.getByTestId('plugin-icon-asset')).toHaveAttribute('src', SVG_ICON);
    expect(screen.getAllByText('Normal').length).toBeGreaterThan(0);
    expect(screen.getByText('9')).toBeInTheDocument();
    expect(screen.getByText('Chat')).toBeInTheDocument();
    expect(screen.getByText('Screen Time')).toBeInTheDocument();
    expect(screen.getByText('Safari History')).toBeInTheDocument();
    expect(screen.queryByText('chat_projector')).not.toBeInTheDocument();
    expect(screen.getByText('The user prefers concise answers.')).toBeInTheDocument();
    expect(screen.getByText('Is this judgment right?')).toBeInTheDocument();
    expect(screen.queryByText('communication.response_style.preferred')).not.toBeInTheDocument();
    expect(screen.queryByText('Sleep changed')).not.toBeInTheDocument();
    expect(screen.queryByText('Trend observed')).not.toBeInTheDocument();
    expect(screen.queryByText('Sustained interest: Codex and DeepSeek.')).not.toBeInTheDocument();
    const summary = screen.getByTestId('memory-overview-summary');
    expect(summary.closest('footer')).toContainElement(screen.getByTestId('memory-overview-semantic-status'));
    for (const heading of ['Pending review', 'Latest summaries', 'Source coverage']) {
      expect(screen.getByRole('heading', { name: heading }).compareDocumentPosition(summary) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
    expect(screen.getByRole('link', { name: 'Browse reviews' })).toHaveAttribute('href', '/memory/pending');
    expect(screen.getByRole('link', { name: 'View all' })).toHaveAttribute('href', '/memory/stories');
    const leadStory = screen.getByTestId('memory-overview-lead-story');
    expect(leadStory).toHaveAttribute('href', '/memory/stories');
    expect(within(leadStory).getByText('Daily summary')).toBeInTheDocument();
    expect(screen.getAllByText('A normal Chat day.')).toHaveLength(1);
    expect(screen.queryByText(/chat projector/i)).not.toBeInTheDocument();
    expect(memoryApi.getDashboard).toHaveBeenCalledWith({ pending_limit: 3 });
    expect(memoryApi.listPendingReviews).not.toHaveBeenCalled();
    expect(sourcesApi.getStatus).toHaveBeenCalled();
    expect(memoryStoriesApi.list).toHaveBeenCalledWith({ limit: 12, offset: 0, surface: 'all' });
  });

  it('shows one guided starting point when no memory data exists', async () => {
    usePendingMemoryCountStore.setState({ totalCount: 30 });
    vi.mocked(memoryApi.getDashboard).mockResolvedValue({
      ...dashboardPayload,
      statistics: {
        ...dashboardPayload.statistics,
        l1: { event_count: 0 },
        l2: { relation_count: 0, assertion_count: 0 },
        l3: { summary_count: 0 },
        stored_records: 0,
        disk_usage_bytes: 1_363_149,
        attention: { pending_assertions: 0, open_circuit_breakers: 0 },
      },
      source_counts: [],
      processing_backlog: { ...dashboardPayload.processing_backlog, all_idle: true, total_pending: 0 },
      attention: { pending_assertions: 0, open_circuit_breakers: 0 },
      pending_assertions: { items: [], total: 0, limit: 8, offset: 0 },
      deltas: {
        today: {
          stored_records: 0,
          l1_events: 0,
          l2_assertions: 0,
          l3_summaries: 0,
          disk_usage_bytes: null,
        },
      },
    } as any);
    vi.mocked(sourcesApi.getStatus).mockResolvedValue({ sources: [] } as any);
    vi.mocked(memoryStoriesApi.list).mockResolvedValue({
      ...storyPayload,
      items: [],
      total: 0,
    } as any);

    renderOverview();

    expect(await screen.findByRole('heading', { name: 'Magi has no memories to organize yet' })).toBeInTheDocument();
    expect(screen.getByText('Add a source or start a conversation, and your memory overview will begin to take shape here.')).toBeInTheDocument();
    expect(screen.getByText('1.3 MB currently in use')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Add source' })).toHaveAttribute('href', '/memory/sources');
    expect(screen.getByRole('link', { name: 'Start a conversation' })).toHaveAttribute('href', '/chat');
    expect(screen.queryByTestId('memory-overview-summary')).not.toBeInTheDocument();
    expect(screen.queryByTestId('memory-overview-pending-callout')).not.toBeInTheDocument();
    expect(screen.queryByText('Source coverage')).not.toBeInTheDocument();
    expect(screen.queryByText('Latest summaries')).not.toBeInTheDocument();
  });

  it('offers a source action without showing an empty summaries section', async () => {
    vi.mocked(memoryApi.getDashboard).mockResolvedValue({
      ...dashboardPayload,
      statistics: {
        ...dashboardPayload.statistics,
        stored_records: 1,
      },
      source_counts: [],
      attention: { pending_assertions: 0, open_circuit_breakers: 0 },
      pending_assertions: { items: [], total: 0, limit: 8, offset: 0 },
    } as any);
    vi.mocked(sourcesApi.getStatus).mockResolvedValue({ sources: [] } as any);
    vi.mocked(memoryStoriesApi.list).mockResolvedValue({
      ...storyPayload,
      items: [],
      total: 0,
    } as any);

    renderOverview();

    expect(await screen.findByTestId('memory-overview-summary')).toBeInTheDocument();
    expect(screen.getByText('Source coverage')).toBeInTheDocument();
    expect(screen.getByText('No sources connected yet')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Connect your first source' })).toHaveAttribute('href', '/memory/sources');
    expect(screen.queryByText('Latest summaries')).not.toBeInTheDocument();
  });

  it('uses the same readable wording for pending address assertions as the review page', async () => {
    vi.mocked(memoryApi.getDashboard).mockResolvedValue({
      ...dashboardPayload,
      pending_assertions: {
        items: [
          {
            assertion_id: 'assert-address',
            entity_id: 'user:self',
            entity_type: 'user',
            trait_family: 'communication_profile',
            trait_name: 'communication.address.preferred',
            trait_value: '子涵',
            display_text: 'You want me to call you "子涵".', display_status: 'complete' as const,
            confidence_score: 0.52,
            evidence_events: ['evt-1'],
            validation_state: 'tentative',
            volatility_index: 0.2,
            source_domain: 'conversation',
            inference_depth: 'semantic',
            first_inferred_at: 1710000000,
            last_validated_at: 1710000000,
            user_feedback: null,
            user_feedback_at: null,
            status: 'tentative',
          },
        ],
        total: 1,
        limit: 8,
        offset: 0,
      },
    } as any);

    renderOverview();

    expect(await screen.findByText('You want me to call you "子涵".')).toBeInTheDocument();
    expect(screen.getByText('Is this judgment right?')).toBeInTheDocument();
    expect(screen.queryByText('communication.address.preferred')).not.toBeInTheDocument();
    expect(screen.queryByText('I think you may care about "子涵"')).not.toBeInTheDocument();
  });

  it('hides the pending section when nothing needs review', async () => {
    vi.mocked(memoryApi.getDashboard).mockResolvedValue({
      ...dashboardPayload,
      attention: { pending_assertions: 0, open_circuit_breakers: 0 },
      pending_assertions: { items: [], total: 0, limit: 8, offset: 0 },
    } as any);
    vi.mocked(memoryStoriesApi.list).mockResolvedValue({
      ...storyPayload,
      items: storyPayload.items.filter((story) => story.review_state !== 'pending_confirmation'),
    } as any);

    renderOverview();

    expect(await screen.findByText('Latest summaries')).toBeInTheDocument();
    expect(screen.queryByText('Pending review')).not.toBeInTheDocument();
    expect(screen.queryByText('memory.overview.empty.pending')).not.toBeInTheDocument();
  });

  it('links directly to private decisions or conflicts without an inline preview', async () => {
    usePendingMemoryCountStore.setState({ totalCount: 30 });
    vi.mocked(memoryApi.getDashboard).mockResolvedValue({ ...dashboardPayload, pending_assertions: { items: [], total: 0, limit: 8, offset: 0 } } as never);
    vi.mocked(memoryStoriesApi.list).mockResolvedValue({ ...storyPayload, items: [] } as never);
    renderOverview();
    const callout = await screen.findByTestId('memory-overview-pending-callout');
    expect(callout).toHaveAttribute('href', '/memory/pending');
    expect(callout).toHaveTextContent('30 memory update(s) waiting for your review');
    expect(screen.queryByRole('heading', { name: 'Pending review' })).not.toBeInTheDocument();
  });

  it('confirms the displayed decision version and dismisses it', async () => {
    const user = userEvent.setup();
    renderOverview();

    await screen.findByText('The user prefers concise answers.');
    await user.click(screen.getByRole('button', { name: 'Confirm assertion' }));

    expect(memoryApi.submitAssertionFeedback).toHaveBeenCalledWith('assert-1', 'confirmed', 1710000020);

    await waitFor(() => {
      expect(screen.queryByText('The user prefers concise answers.')).not.toBeInTheDocument();
    });
    expect(memoryStoriesApi.review).not.toHaveBeenCalled();
  });

  it('keeps optional reviews and stories out of the zero-decision overview', async () => {
    usePendingMemoryCountStore.setState({ totalCount: 0 });
    vi.mocked(memoryApi.getDashboard).mockResolvedValue({
      ...dashboardPayload,
      pending_assertions: { items: [], total: 0, limit: 3, offset: 0 },
    } as never);
    renderOverview();

    expect(await screen.findByText('Latest summaries')).toBeInTheDocument();
    expect(memoryApi.listPendingReviews).not.toHaveBeenCalled();
    expect(screen.queryByText('Pending review')).not.toBeInTheDocument();
    expect(screen.queryByText('Sleep changed')).not.toBeInTheDocument();
    expect(screen.queryByTestId('memory-overview-pending-callout')).not.toBeInTheDocument();
  });

  it('opens governed correction instead of rejecting an assertion through feedback', async () => {
    const user = userEvent.setup();
    renderOverview();

    await screen.findByText('The user prefers concise answers.');
    await user.click(screen.getByRole('button', { name: 'Reject assertion' }));

    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(screen.getByText('memory.correction.title')).toBeInTheDocument();
    expect(memoryApi.submitAssertionFeedback).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'memory.correction.removeSubmit' }));
    await waitFor(() => {
      expect(memoryApi.applyCorrection).toHaveBeenCalledWith(expect.objectContaining({
        target: { kind: 'assertion', id: 'assert-1' },
        correction_kind: 'record_error',
      }));
    });
    expect(vi.mocked(memoryApi.applyCorrection).mock.calls[0][0]).not.toHaveProperty('replacement');
  });

  it('opens the selected remote model settings without opting the user in', async () => {
    const download = vi.spyOn(localEmbeddingApi, 'downloadModel');
    vi.mocked(memoryApi.getEmbeddingVectorStatus).mockResolvedValueOnce({
      configuration: { mode: 'off', l1_enabled: true, remote_model: 'text-embedding-3-small' },
      ready_counts: { l1: 4, l2_entities: 0, l2_edges: 0, l3: 0, l4: 0 },
      ready_total: 4,
      active_identities: { l1: null, l2_entities: null, l2_edges: null, l3: null, l4: null },
    });
    renderOverview();
    expect(await screen.findByText('memory.overview.semanticSearch.selectedOff')).toBeInTheDocument();
    expect(screen.getByTestId('memory-overview-enable-local-embedding')).toBeEnabled();
    await userEvent.setup().click(screen.getByText('memory.overview.semanticSearch.remoteSettings'));
    expect(useChatShellStore.getState().settingsNavigationIntent).toEqual({ section: 'llmModels', modelTab: 'embedding' });
    expect(useChatShellStore.getState().activePanel).toBe('settings');
    expect(download).not.toHaveBeenCalled();
    useChatShellStore.getState().resetPanel();
    download.mockRestore();
  });

  it('does not claim a downloaded model was activated while the center still reports off', async () => {
    const download = vi.spyOn(localEmbeddingApi, 'downloadModel').mockResolvedValue({
      model_id: RECOMMENDED_LOCAL_EMBEDDING_MODEL_ID, status: 'completed', download: null, error: null,
    });
    renderOverview();
    await userEvent.setup().click(await screen.findByTestId('memory-overview-enable-local-embedding'));
    expect(await screen.findByText('memory.overview.semanticSearch.unconfirmed')).toBeInTheDocument();
    expect(screen.queryByText('memory.overview.semanticSearch.readyLocal')).not.toBeInTheDocument();
    download.mockRestore();
  });

  it('respects disabled event vectors independently of the model choice', async () => {
    vi.mocked(memoryApi.getEmbeddingVectorStatus).mockResolvedValueOnce({
      configuration: { mode: 'off', l1_enabled: false, remote_model: 'text-embedding-3-small' },
      ready_counts: { l1: 0, l2_entities: 0, l2_edges: 0, l3: 0, l4: 0 },
      ready_total: 0,
      active_identities: { l1: null, l2_entities: null, l2_edges: null, l3: null, l4: null },
    });
    renderOverview();
    expect(await screen.findByText('memory.overview.semanticSearch.layerDisabled')).toBeInTheDocument();
    expect(screen.queryByTestId('memory-overview-enable-local-embedding')).not.toBeInTheDocument();
  });

  it('displays semantic search status and enables recommended local ONNX model in one click', async () => {
    const user = userEvent.setup();
    const downloadSpy = vi.spyOn(localEmbeddingApi, 'downloadModel').mockResolvedValue({
      model_id: RECOMMENDED_LOCAL_EMBEDDING_MODEL_ID,
      status: 'completed',
      download: null,
      error: null,
    });
    vi.mocked(memoryApi.getEmbeddingVectorStatus)
      .mockResolvedValueOnce({
        configuration: { mode: 'off', l1_enabled: true, remote_model: null },
        ready_counts: { l1: 0, l2_entities: 0, l2_edges: 0, l3: 0, l4: 0 },
        ready_total: 0,
        active_identities: { l1: null, l2_entities: null, l2_edges: null, l3: null, l4: null },
        latest_job: null,
      })
      .mockResolvedValueOnce({
        configuration: { mode: 'local', l1_enabled: true, remote_model: null },
        ready_counts: { l1: 12, l2_entities: 0, l2_edges: 0, l3: 0, l4: 0 },
        ready_total: 12,
        active_identities: {
          l1: {
            layer: 'l1',
            mode: 'local',
            text_builder_version: 'l1_v1',
            hard_key: 'local:test',
            label: RECOMMENDED_LOCAL_EMBEDDING_MODEL_ID,
            dimension: 512,
            identity_known: true,
            provenance: {},
          },
          l2_entities: null,
          l2_edges: null,
          l3: null,
          l4: null,
        },
        latest_job: null,
      });

    render(
      <MemoryRouter>
        <MemoryOverviewPage />
      </MemoryRouter>,
    );

    const statusBar = await screen.findByTestId('memory-overview-semantic-status');
    expect(statusBar).toHaveTextContent('memory.overview.semanticSearch.keywordOnly');

    await user.click(screen.getByTestId('memory-overview-enable-local-embedding'));
    expect(downloadSpy).toHaveBeenCalledWith(
      RECOMMENDED_LOCAL_EMBEDDING_MODEL_ID,
      undefined,
      { autoEnable: true },
    );
    await waitFor(() => {
      expect(screen.getByTestId('memory-overview-semantic-status')).toHaveTextContent(
        'memory.overview.semanticSearch.readyLocal',
      );
    });
    downloadSpy.mockRestore();
  });
});


it('protects private facts while linking to the shared decision count', () => {
  const items = buildPendingItems({ pending_assertions: { items: [
    { ...strawberryAssertion, validation_state: 'contradicted' },
    { ...strawberryAssertion, assertion_id: 'private', private: true, display_text: '用户喜欢蓝莓。' },
  ] } } as never, new Set(), (key) => key);
  render(<MemoryRouter><OverviewPendingSection items={items} totalPendingCount={2} actionBusyId={null} onAction={vi.fn()} /></MemoryRouter>);
  expect(screen.getByText('用户喜欢草莓。')).toBeInTheDocument();
  expect(screen.queryByText('用户喜欢蓝莓。')).not.toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'View all (2)' })).toHaveAttribute('href', '/memory/pending');
  expect(screen.queryByText(/记住.*like|判断.*like/)).not.toBeInTheDocument();
});
