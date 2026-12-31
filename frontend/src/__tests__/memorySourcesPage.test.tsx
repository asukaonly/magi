import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router';
import { toast } from 'sonner';

import { historyImportsApi, type HistoryImportJob } from '@/api/modules/historyImports';
import { memoryApi } from '@/api/modules/memory';
import { pluginsApi } from '@/api/modules/plugins';
import { sourcesApi } from '@/api/modules/sources';
import { api } from '@/api/client';
import { clearPrivateResourceAccessCache } from '@/api/modules/privateResources';
import { centerLocalStorage, setCenterStorageScope } from '@/runtime/center-storage';
import { APP_EVENTS } from '@/constants/events';
import MemorySourceDetailPage from '@/pages/memory-pages/MemorySourceDetailPage';
import MemorySourcesPage from '@/pages/memory-pages/MemorySourcesPage';
import { useChatShellStore } from '@/stores';
import { usePluginInstallPanelStore } from '@/stores/pluginInstallPanel';

const { mockUseInstallableSources } = vi.hoisted(() => ({
  mockUseInstallableSources: vi.fn(),
}));

vi.mock('@/hooks/useInstallableSources', () => ({
  useInstallableSources: () => mockUseInstallableSources(),
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, options?: Record<string, unknown>) => {
      const translations: Record<string, string> = {
        'common.retry': '重试',
        'memory.overview.partialError': '部分内容暂时无法读取，已保留可用内容。',
        'memory.sourcesPage.unknown': '未知',
        'memory.sourcesPage.unknownTime': '时间未知',
        'memory.overview.sourceStatus.error': '同步异常',
        'memory.processing.pending': '{{count}} 条记忆整理中',
        'memory.processing.postTurn.pending': '{{count}} 条对话整理中',
        'memory.processing.records.title': '处理记录',
        'memory.overview.sourceStatus.live': '实时记录',
        'memory.overview.sourceLastActive': '最近记录 {{time}}',
        'plugins.connections.title': '连接',
        'plugins.connections.choose': '选择连接',
        'memory.sourcesPage.gaps': '有 {{count}} 段尚未核实',
        'memory.sourcesPage.excluded': '本批按规则排除 {{count}} 条',
        'memory.sourcesPage.chooseConnection': '请选择连接，再同步或调整这个来源。',
        'memory.sourcesPage.connectionScope': '数量按来源汇总。选择连接后，只显示和管理该连接的记录。',
        'memory.sourcesPage.title': '来源',
        'memory.sourcesPage.subtitle': '看看 Magi 今天从哪里形成记忆',
        'memory.sourcesPage.sections.pulse': '今日脉搏',
        'memory.sourcesPage.sections.ledger': '持续来源',
        'memory.sourcesPage.historyImports.title': '历史导入',
        'memory.sourcesPage.empty.title': '连接第一个来源',
        'memory.sourcesPage.empty.body': '把日历、浏览、照片或终端活动接入 Magi，记忆会从这些真实经历中逐渐形成。',
        'memory.sourcesPage.empty.privacy': '记录保存在当前 Magi 服务中。授权前请查看插件权限和模型的联网配置。',
        'memory.sourcesPage.ongoingEmpty.title': '添加持续来源',
        'memory.sourcesPage.ongoingEmpty.body': '连接日历、浏览、照片等来源，让新的生活记录持续进入 Magi。',
        'memory.sourcesPage.ongoingEmpty.bodyWithHistory': '历史内容已经可以使用。连接日历、浏览、照片等来源，让新的生活记录持续进入 Magi。',
        'memory.sourcesPage.ongoingEmpty.action': '浏览来源',
        'timeline.emptyState.sourcePageHeading': '可以从这些来源开始',
        'timeline.emptyState.connect': '启用',
        'timeline.emptyState.installAndConnect': '安装并启用',
        'timeline.emptyState.browseSources': '浏览全部来源',
        'memory.sourcesPage.columns.source': '来源',
        'memory.sourcesPage.columns.status': '状态',
        'memory.sourcesPage.columns.lastSync': '最近同步',
        'memory.sourcesPage.columns.today': '今日事件',
        'memory.sourcesPage.columns.stored': '已入库',
        'memory.sourcesPage.columns.action': '操作',
        'memory.sourcesPage.actions.view': '查看',
        'memory.sourcesPage.actions.sync': '同步一次',
        'memory.sourcesPage.actions.configure': '配置来源',
        'memory.sourcesPage.actions.enable': '启用来源',
        'memory.sourcesPage.actions.startSync': '开始同步',
        'memory.sourcesPage.actions.retrySync': '重试同步',
        'memory.sourcesPage.actions.syncing': '同步中',
        'memory.sourcesPage.actions.backfilling': '补数据中',
        'memory.sourcesPage.actions.waitingRetry': '等待重试',
        'memory.sourcesPage.actions.viewIssue': '查看原因',
        'memory.sourcesPage.actions.backfill': '补旧数据',
        'memory.sourcesPage.actions.settings': '打开设置',
        'memory.sourcesPage.actions.pause': '暂停',
        'memory.sourcesPage.actions.resume': '恢复',
        'memory.sourcesPage.actions.more': '更多操作',
        'memory.sourcesPage.actions.clearRecords': '清空记录',
        'memory.sourcesPage.actions.clearAllAccounts': '清空所有账号的记录',
        'memory.sourcesPage.detail.disconnectedAccount': '{{id}} · 已断开',
        'memory.sourcesPage.detail.previewChecking': '正在核对连接',
        'memory.sourcesPage.detail.previewPaused': '已暂停显示',
        'memory.sourcesPage.detail.revoke': '移除授权',
        'memory.sourcesPage.actions.add': '添加来源',
        'memory.sourcesPage.pulseEmpty': '今天还没有来源活动；有新内容进入记忆后会显示在这里。',
        'memory.sourcesPage.feedback.backfillQueued': '{{source}} 已开始在后台补旧数据',
        'memory.sourcesPage.feedback.backfillCompleted': '{{source}} 补数据已完成',
        'memory.sourcesPage.feedback.backfillFailed': '{{source}} 补数据失败：{{message}}',
        'memory.sourcesPage.backfillStatus.queued': '等待补数据',
        'memory.sourcesPage.backfillStatus.running': '补数据中',
        'memory.sourcesPage.backfillStatus.retrying': '补数据重试中（已尝试 {{count}} 次）',
        'memory.sourcesPage.detail.backfillRange': '补数据范围：{{range}}',
        'sourceBackfill.title': '补回历史',
        'sourceBackfill.description': '选择 {{source}} 要补回的范围。',
        'sourceBackfill.rangeLabel': '时间范围',
        'sourceBackfill.ranges.last7Days': '近 7 天',
        'sourceBackfill.ranges.last30Days': '近 30 天',
        'sourceBackfill.ranges.full': '全部历史',
        'sourceBackfill.ranges.custom': '自定义',
        'sourceBackfill.custom.start': '开始日期',
        'sourceBackfill.custom.end': '结束日期',
        'sourceBackfill.custom.errorRequired': '请选择开始和结束日期',
        'sourceBackfill.custom.errorOrder': '结束日期不能早于开始日期',
        'sourceBackfill.idempotencyNote': '重复记录会自动跳过。',
        'sourceBackfill.cancel': '取消',
        'sourceBackfill.submit': '开始补回',
        'memory.sourcesPage.syncModes.interval': '定时同步',
        'memory.sourcesPage.syncModes.manual': '手动同步',
        'memory.sourcesPage.detail.recentTitle': '最近进入记忆的内容',
        'timeline.find.original': '查看原始记录',
        'memory.sourcesPage.detail.preview': '显示「{{name}}」的图片',
        'memory.sourcesPage.detail.enlarge': '查看图片 · {{title}}',
        'memory.sourcesPage.detail.mediaUnavailable': '图片不可用',
        'memory.sourcesPage.detail.gallery': '有图记录 · {{count}}',
        'memory.sourcesPage.detail.recentCount': '已显示 {{count}} 条',
        'memory.sourcesPage.detail.searchPlaceholder': '搜索内容',
        'memory.sourcesPage.detail.searchAction': '搜索',
        'memory.sourcesPage.detail.loadMore': '加载更多',
        'memory.sourcesPage.detail.loadingMore': '正在加载',
        'memory.sourcesPage.detail.timeRange.all': '全部',
        'memory.sourcesPage.detail.timeRange.today': '今天',
        'memory.sourcesPage.detail.timeRange.last7Days': '近 7 天',
        'memory.sourcesPage.detail.timeRange.last30Days': '近 30 天',
        'memory.sourcesPage.detail.timeRange.custom': '自定义',
        'memory.sourcesPage.detail.customStart': '开始日期',
        'memory.sourcesPage.detail.customEnd': '结束日期',
        'memory.sourcesPage.detail.applyCustomRange': '应用',
        'memory.sourcesPage.detail.visitCount': '访问 {{count}} 次',
        'memory.sourcesPage.localOnly': '由当前 Magi 服务保存',
        'memory.sourcesPage.pulseStats.today': '今日事件',
        'memory.sourcesPage.pulseStats.backlog': '待处理',
        'memory.sourcesPage.pulseStats.errors': '异常',
        'memory.overview.sourceStatus.ready': '正常',
        'memory.overview.sourceStatus.stale': '延迟',
        'memory.overview.sourceStatus.setup_required': '待配置',
        'memory.sources.chrome_history': 'Chrome 历史',
        'memory.sources.claude_code_agent_history': 'Claude Code',
        'memory.sources.chat_projector': '对话',
        'memory.sources.manual_entry': '你写下的记录',
        'memory.sources.netease_music': '网易云音乐',
      };
      let result = translations[key] ?? options?.defaultValue ?? key;
      if (options) {
        for (const [name, value] of Object.entries(options)) {
          result = result.replace(`{{${name}}}`, String(value));
        }
      }
      return result;
    },
    i18n: { language: 'zh-CN' },
  }),
}));

vi.mock('@/api/modules/memory', async () => {
  const actual = await vi.importActual<typeof import('@/api/modules/memory')>('@/api/modules/memory');
  return {
    ...actual,
    memoryApi: {
      ...actual.memoryApi,
      getDashboard: vi.fn(),
      getSourceRecords: vi.fn(),
      getL2FailureRecords: vi.fn(),
    },
  };
});

vi.mock('@/api/modules/sources', () => ({
  sourcesApi: {
    getStatus: vi.fn(),
    getTodaySummary: vi.fn(),
    getSyncHistory: vi.fn(),
    requestAuthorization: vi.fn(),
    requestSync: vi.fn(),
  },
}));

vi.mock('@/api/modules/plugins', () => ({
  pluginsApi: {
    list: vi.fn().mockResolvedValue({ plugins: [], total: 0 }),
    getSourceCatalog: vi.fn().mockResolvedValue({ items: [], catalog_mode: 'full' }),
    getRegistry: vi.fn().mockResolvedValue({
      plugins: [],
      registry_version: '5',
      install_fingerprint: 'registry-fingerprint',
    }),
    getConnection: vi.fn(),
    updateConnection: vi.fn(),
  },
}));

vi.mock('@/api/modules/historyImports', () => ({
  historyImportsApi: {
    list: vi.fn(),
    listImporters: vi.fn(),
    get: vi.fn(),
    previewMarkdown: vi.fn(),
    previewWithImporter: vi.fn(),
    updateSelection: vi.fn(),
    confirm: vi.fn(),
    resume: vi.fn(),
    delete: vi.fn(),
  },
}));

vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

const dashboardPayload = {
  statistics: {
    l0: { active_sessions: 0, total_attention_items: 0 },
    l1: { event_count: 288 },
    l2: { relation_count: 0, assertion_count: 0 },
    l3: { summary_count: 0 },
    l4: { skill_count: 0, open_circuit_breakers: 0 },
  },
  source_counts: [
    {
      source: 'chrome_history',
      event_count: 233,
      avg_importance: 0.5,
      first_event_at: 1782864000,
      last_event_at: 1783049433,
    },
    {
      source: 'claude_code_agent_history',
      event_count: 34,
      avg_importance: 0.7,
      first_event_at: 1781570000,
      last_event_at: 1781589871,
    },
    {
      source: 'netease_music',
      event_count: 21,
      avg_importance: 0.4,
      first_event_at: 1782510000,
      last_event_at: 1782913076,
    },
    {
      source: 'history_import',
      event_count: 5,
      avg_importance: 0.6,
      first_event_at: 1782500000,
      last_event_at: 1782503600,
    },
  ],
  processing_backlog: {
    l2: { extract_pending: 3, reconcile_pending: 0, snapshot_pending: 0, projection_pending: 3, projection_claimed: 0, projection_failed: 0 },
    post_turn: { pending: 0, claimed: 0, failed: 0, error_kinds: [] },
    total_pending: 3,
    all_idle: false,
  },
  deltas: { today: { stored_records: 42, l1_events: 31, l2_assertions: 8, l3_summaries: 3, disk_usage_bytes: null } },
  attention: { pending_assertions: 0, open_circuit_breakers: 0 },
  pending_assertions: { items: [], total: 0, limit: 8, offset: 0 },
};

const sourcePayload = {
  sources: [
    {
      source_name: 'chrome_history',
      connection_id: 'chrome-work',
      connection_display_name: 'Work',
      connection_revision: 3,
      plugin_id: 'chrome-history',
      contribution_id: 'chrome_history',
      display_name: 'Chrome History',
      display_name_translated: 'Chrome 历史',
      description: 'Browser history',
      description_translated: '浏览记录会成为可回看的线索',
      icon: 'googlechrome',
      enabled: true,
      status: 'ready',
      running: false,
      last_sync_at: 1783049433,
      last_result_count: 7,
      last_excluded_count: 1,
      coverage: { latest: 'complete', gap_count: 2 },
      last_raw_result_count: 18,
      supports_pull_sync: true,
      backfill_scopes: ['last_7_days', 'last_30_days', 'custom', 'full'],
      fields: [],
      current_settings: {},
      sync_mode: 'interval',
      sync_interval_minutes: 30,
      storage_mode: 'local',
      fetch_page_content: false,
      edge_whitelist: [],
    },
    {
      connection_id: 'code-work',
      connection_display_name: 'Work',
      connection_revision: 0,
      source_name: 'claude_code_agent_history',
      plugin_id: 'coding-agent-history',
      contribution_id: 'claude_code_agent_history',
      display_name: 'Claude Code',
      display_name_translated: 'Claude Code',
      description: 'Coding history',
      description_translated: '代码会话提供工作上下文',
      icon: 'code',
      enabled: true,
      status: 'ready',
      running: false,
      last_sync_at: 1781589871,
      last_result_count: 5,
      supports_pull_sync: true,
      backfill_scopes: ['last_7_days', 'last_30_days', 'custom', 'full'],
      fields: [],
      current_settings: {},
      sync_mode: 'manual',
      sync_interval_minutes: 0,
      storage_mode: 'local',
      fetch_page_content: false,
      edge_whitelist: [],
    },
    {
      connection_id: 'photos-home',
      connection_display_name: 'Home',
      connection_revision: 0,
      source_name: 'photo_library',
      plugin_id: 'photo-library',
      contribution_id: 'photo_library',
      display_name: 'Photos',
      display_name_translated: '照片',
      description: 'Photos',
      description_translated: '照片可以补充地点和时间线',
      icon: 'photo-library',
      enabled: false,
      activation_required: true,
      status: 'setup_required',
      running: false,
      last_sync_at: null,
      supports_pull_sync: true,
      backfill_scopes: ['last_7_days', 'last_30_days', 'custom', 'full'],
      fields: [],
      current_settings: {},
      sync_mode: 'manual',
      sync_interval_minutes: 0,
      storage_mode: 'local',
      fetch_page_content: false,
      edge_whitelist: [],
    },
  ],
};

const todayPayload = {
  date: '2026-07-03',
  weekday: 4,
  sources: [
    {
      source_name: 'chrome_history',
      connection_id: 'chrome-work',
      connection_display_name: 'Work',
      connection_revision: 3,
      plugin_id: 'chrome-history',
      display_name: 'Chrome 历史',
      enabled: true,
      count: 36,
      last_event_at: 1783049433,
    },
    {
      source_name: 'netease_music',
      plugin_id: 'netease-music',
      display_name: '网易云音乐',
      enabled: true,
      count: 21,
      last_event_at: 1782913076,
    },
    {
      connection_id: 'code-work',
      connection_display_name: 'Work',
      connection_revision: 0,
      source_name: 'claude_code_agent_history',
      plugin_id: 'coding-agent-history',
      display_name: 'Claude Code',
      enabled: true,
      count: 0,
      last_event_at: null,
    },
  ],
};

const LocationProbe = () => {
  const location = useLocation();
  return <div data-testid="location">{location.pathname}{location.search}</div>;
};

const completedHistoryImport = (): HistoryImportJob => ({
  job_id: 'him-1',
  source_type: 'markdown',
  connection_id: null,
  importer_plugin_id: null,
  importer_id: null,
  source_ids: ['一次旅行后的复盘.md'],
  included_source_ids: ['一次旅行后的复盘.md'],
  detected_kind: 'document',
  status: 'completed',
  total_records: 1,
  meaningful_records: 1,
  quick_target_records: 200,
  quick_max_records: 500,
  quick_imported_count: 1,
  imported_count: 1,
  projection_target_count: 1,
  projected_count: 1,
  self_participant_ids: ['__document_author__'],
  warning_summary: {
    total_count: 0,
    codes: [],
    truncated: false,
  },
  quick_ready: true,
  error_code: null,
  created_at: 1_800_000_000,
  updated_at: 1_800_000_100,
  participants: [],
  sources: [{
    source_id: '一次旅行后的复盘.md',
    source_name: '一次旅行后的复盘.md',
    detected_kind: 'document',
    record_count: 1,
    meaningful_count: 1,
    first_event_at: 1_800_000_000,
    last_event_at: 1_800_000_000,
    timestamp_confidence: 'file_mtime',
    sample: '一次旅行后的复盘',
    included: true,
  }],
  preview_records: [],
});

const buildEvent = (index: number, overrides: Record<string, unknown> = {}) => ({
  event_id: `evt-${index}`,
  event_type: 'SOURCE_EVENT',
  source: 'chrome_history',
  timestamp: 1783049000 - index * 60,
  content: `Chrome event ${index}`,
  memory_domain: 'activity',
  retention_class: 'normal',
  importance_score: 0.6,
  cognition_eligible: true,
  ...overrides,
});

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(historyImportsApi.list).mockResolvedValue([]);
  mockUseInstallableSources.mockReturnValue({
    items: [{
      plugin_id: 'calendar',
      name: 'Calendar',
      name_i18n: { 'zh-CN': '日历' },
      description: 'Read calendar events',
      description_i18n: { 'zh-CN': '读取日历事件' },
      icon: 'brand:googlecalendar',
      category: 'calendar',
      installed: false,
      rationale: { zh: '', en: '' },
      setup_time_estimate_seconds: 20,
      data_locality: 'local_only',
      surfaces: {
        empty_state: {
          order: 30,
          rationale: { zh: '让 Magi 看到你的日程', en: 'Lets Magi see your schedule' },
        },
      },
    }],
    loading: false,
    error: null,
    refresh: vi.fn(),
  });
  vi.mocked(memoryApi.getDashboard).mockResolvedValue(dashboardPayload as never);
  vi.mocked(sourcesApi.getStatus).mockResolvedValue(sourcePayload as never);
  vi.mocked(sourcesApi.getTodaySummary).mockResolvedValue(todayPayload as never);
  vi.mocked(sourcesApi.getSyncHistory).mockImplementation(async (name, id) => ({ source_name: name, connection_id: id, total: 0, items: [] }));
  vi.mocked(pluginsApi.getConnection).mockImplementation(async (pluginId, connectionId) => ({ plugin_id: pluginId, connection_id: connectionId, revision: 3, settings: {} } as never));
  vi.mocked(pluginsApi.updateConnection).mockResolvedValue({} as never);
  useChatShellStore.setState({ activePanel: 'none', settingsNavigationIntent: null });
  usePluginInstallPanelStore.getState().closePanel();
  vi.mocked(memoryApi.getSourceRecords).mockResolvedValue({
    items: [
      {
        event_id: 'evt-1',
        event_type: 'SOURCE_EVENT',
        source: 'chrome_history',
        timestamp: 1783049000,
        content: 'Chrome 浏览 Opened docs about Magi memory sources',
        memory_domain: 'activity',
        retention_class: 'normal',
        importance_score: 0.6,
        cognition_eligible: true,
        metadata_json: { source_connection_id: 'chrome-work' },
        presentation: { kind: 'browser', title: 'Opened docs about Magi memory sources', domain: 'docs.example.com', visit_count: 3 },
      },
      {
        event_id: 'evt-2',
        event_type: 'SOURCE_EVENT',
        source: 'netease_music',
        timestamp: 1782912000,
        content: 'Played a playlist',
        memory_domain: 'activity',
        retention_class: 'normal',
        importance_score: 0.4,
        cognition_eligible: true,
      },
    ],
    partial: false, next_cursor: null,
  } as never);
  vi.mocked(sourcesApi.requestSync).mockResolvedValue({ queued: true, source_name: 'chrome_history' } as never);
});

const multiAccountPayload = () => ({ sources: [
  sourcePayload.sources[0],
  { ...sourcePayload.sources[0], connection_id: 'chrome-home', connection_display_name: 'Home', last_result_count: 999 },
] });
const renderDetail = (search = '') => render(
  <MemoryRouter initialEntries={[`/memory/sources/chrome_history${search}`]}>
    <Routes><Route path="/memory/sources/:sourceName" element={<MemorySourceDetailPage />} /></Routes>
  </MemoryRouter>,
);
const chooseConnection = async (user: ReturnType<typeof userEvent.setup>, name: string) => {
  await user.click(await screen.findByRole('combobox', { name: '连接' }));
  await user.click(await screen.findByRole('option', { name }));
};
const chooseDate = async (user: ReturnType<typeof userEvent.setup>, name: string, value: string) => {
  await user.click(screen.getByRole('button', { name }));
  fireEvent.change(await screen.findByRole('textbox', { name: 'controls.date' }), { target: { value } });
  await user.click(screen.getByRole('button', { name: 'controls.apply' }));
};
const deferred = <T,>() => {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};

describe('MemorySourcesPage', () => {
  it.each(['dashboard', 'status', 'today'] as const)('preserves successful source sections when %s fails and recovers on retry', async (part) => {
    const request = {
      dashboard: vi.mocked(memoryApi.getDashboard),
      status: vi.mocked(sourcesApi.getStatus),
      today: vi.mocked(sourcesApi.getTodaySummary),
    }[part];
    request.mockRejectedValueOnce(new Error(`${part} unavailable`));
    render(<MemoryRouter><MemorySourcesPage /></MemoryRouter>);

    expect(await screen.findByRole('alert')).toHaveTextContent('部分内容暂时无法读取，已保留可用内容。');
    const row = within(screen.getByTestId('source-ledger-chrome_history'));
    expect(row.getByText('Chrome 历史')).toBeInTheDocument();
    if (part !== 'dashboard') expect(row.getByText('233')).toBeInTheDocument();
    if (part !== 'today') expect(row.getByText('36')).toBeInTheDocument();
    if (part !== 'status') expect(row.getByText('正常')).toBeInTheDocument();
    expect(row.getAllByText('未知').length).toBeGreaterThan(0);
    expect(screen.queryByTestId('memory-sources-empty')).not.toBeInTheDocument();
    expect(screen.queryByText('今天还没有来源活动；有新内容进入记忆后会显示在这里。')).not.toBeInTheDocument();

    const retry = screen.getByRole('button', { name: '重试' });
    await waitFor(() => expect(retry).toBeEnabled());
    await userEvent.click(retry);
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
    expect(within(screen.getByTestId('source-ledger-chrome_history')).getByText('233')).toBeInTheDocument();
  });

  it('shows loaded sources before the activity request finishes', async () => {
    const activity = deferred<Awaited<ReturnType<typeof sourcesApi.getTodaySummary>>>();
    vi.mocked(sourcesApi.getTodaySummary).mockReturnValueOnce(activity.promise);
    render(<MemoryRouter><MemorySourcesPage /></MemoryRouter>);
    expect(await screen.findByTestId('source-ledger-chrome_history')).toHaveTextContent('233');
    await act(async () => activity.reject(new Error('activity unavailable')));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(screen.getByTestId('source-ledger-chrome_history')).toHaveTextContent('233');
  });

  it('does not claim there are no sources when every source read fails', async () => {
    vi.mocked(memoryApi.getDashboard).mockRejectedValueOnce(new Error('dashboard unavailable'));
    vi.mocked(sourcesApi.getStatus).mockRejectedValueOnce(new Error('status unavailable'));
    vi.mocked(sourcesApi.getTodaySummary).mockRejectedValueOnce(new Error('today unavailable'));
    render(<MemoryRouter><MemorySourcesPage /></MemoryRouter>);
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    expect(screen.queryByTestId('memory-sources-empty')).not.toBeInTheDocument();
    expect(screen.queryByTestId('memory-sources-ongoing-empty')).not.toBeInTheDocument();
    expect(screen.queryByTestId('memory-sources-pulse')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: '重试' }));
    expect(await screen.findByTestId('source-ledger-chrome_history')).toHaveTextContent('233');
    await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  });

  it('reports a silent refresh failure while keeping the prior totals and fresh runtime status', async () => {
    render(<MemoryRouter><MemorySourcesPage /></MemoryRouter>);
    await screen.findByTestId('source-ledger-chrome_history');
    vi.mocked(memoryApi.getDashboard).mockRejectedValueOnce(new Error('dashboard unavailable'));
    vi.mocked(sourcesApi.getStatus).mockResolvedValue({ sources: [{ ...sourcePayload.sources[0], status: 'error' }] } as never);
    act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: { resource: 'sources' } })));
    expect(await screen.findByRole('alert')).toBeInTheDocument();
    const row = within(screen.getByTestId('source-ledger-chrome_history'));
    expect(row.getByText('233')).toBeInTheDocument();
    expect(row.getByText('同步异常')).toBeInTheDocument();
  });

  it('keeps the newest source snapshot when an older dashboard finishes later', async () => {
    const oldDashboard = deferred<Awaited<ReturnType<typeof memoryApi.getDashboard>>>();
    vi.mocked(memoryApi.getDashboard).mockReturnValueOnce(oldDashboard.promise);
    render(<MemoryRouter><MemorySourcesPage /></MemoryRouter>);
    await screen.findByTestId('source-ledger-chrome_history');
    act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: { resource: 'sources' } })));
    await waitFor(() => expect(screen.getByTestId('source-ledger-chrome_history')).toHaveTextContent('233'));
    await act(async () => oldDashboard.resolve({ ...dashboardPayload, source_counts: [{ ...dashboardPayload.source_counts[0], event_count: 999 }] } as never));
    expect(screen.getByTestId('source-ledger-chrome_history')).toHaveTextContent('233');
    expect(within(screen.getByTestId('source-ledger-chrome_history')).queryByText('999')).not.toBeInTheDocument();
  });

  it('opens the connected accounts before the first source record exists', async () => {
    const user = userEvent.setup();
    vi.mocked(memoryApi.getDashboard).mockResolvedValue({ ...dashboardPayload, source_counts: [] } as never);
    vi.mocked(sourcesApi.getStatus).mockResolvedValue(multiAccountPayload() as never);
    render(
      <MemoryRouter initialEntries={['/memory/sources']}>
        <Routes>
          <Route path="/memory/sources" element={<MemorySourcesPage />} />
          <Route path="/memory/sources/:sourceName" element={<MemorySourceDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );
    await user.click(await screen.findByTestId('source-ledger-chrome_history'));
    expect(await screen.findByRole('combobox', { name: '连接' })).toHaveTextContent('选择连接');
  });

  it('shows aggregate totals and the combined status without borrowing a connected account label or sync time', async () => {
    vi.mocked(sourcesApi.getStatus).mockResolvedValue({ sources: [
      { ...sourcePayload.sources[0], display_name_translated: 'Work account' },
      { ...sourcePayload.sources[0], connection_id: 'chrome-home', display_name_translated: 'Home account', status: 'error', last_result_count: 999 },
    ] } as never);
    vi.mocked(sourcesApi.getTodaySummary).mockResolvedValue({ ...todayPayload, sources: [
      todayPayload.sources[0], { ...todayPayload.sources[0], connection_id: 'chrome-home', count: 8 },
    ] } as never);
    render(<MemoryRouter><MemorySourcesPage /></MemoryRouter>);
    const row = within(await screen.findByTestId('source-ledger-chrome_history'));
    expect(row.getByText('Chrome 历史')).toBeInTheDocument();
    expect(row.getByText('233')).toBeInTheDocument();
    expect(row.getByText('44')).toBeInTheDocument();
    expect(row.getByText('同步异常')).toBeInTheDocument();
    expect(row.getByText('时间未知')).toBeInTheDocument();
    expect(row.queryByText('Work account')).not.toBeInTheDocument();
    expect(row.queryByText('Home account')).not.toBeInTheDocument();
    expect(row.queryByText('浏览记录会成为可回看的线索')).not.toBeInTheDocument();
  });

  it('does not count pending conversation understanding again as L2 processing', async () => {
    vi.mocked(memoryApi.getDashboard).mockResolvedValue({ ...dashboardPayload, processing_backlog: {
      ...dashboardPayload.processing_backlog,
      total_pending: 8,
      post_turn: { pending: 5, claimed: 0, failed: 0, error_kinds: [] },
    } } as never);
    render(<MemoryRouter><MemorySourcesPage /></MemoryRouter>);
    expect(await screen.findByText('5 条对话整理中')).toBeInTheDocument();
    expect(screen.getByText('3 条记忆整理中')).toBeInTheDocument();
    expect(screen.queryByText('8 条记忆整理中')).not.toBeInTheDocument();
    expect(screen.getByTestId('memory-sources-pulse')).toHaveTextContent('8');
  });

  it('places the aggregate pulse at the latest connection event regardless of response order', async () => {
    vi.mocked(sourcesApi.getTodaySummary).mockResolvedValue({ ...todayPayload, sources: [
      { ...todayPayload.sources[0], last_event_at: new Date('2026-07-03T12:00:00').getTime() / 1000 },
      { ...todayPayload.sources[0], connection_id: 'chrome-home', count: 8, last_event_at: new Date('2026-07-03T01:00:00').getTime() / 1000 },
    ] } as never);
    vi.mocked(memoryApi.getSourceRecords).mockResolvedValue({ items: [], partial: false, next_cursor: null });
    render(<MemoryRouter><MemorySourcesPage /></MemoryRouter>);
    const row = await screen.findByTestId('source-pulse-row-chrome_history');
    const mark = row.querySelector<HTMLElement>('[style*="--pulse-center"]');
    expect(mark?.style.getPropertyValue('--pulse-center')).toBe('50%');
    expect(mark?.style.width).toBe('0%');
  });

  it('anchors a dense midnight cluster to the observed interval on the source page', async () => {
    const first = new Date('2026-07-03T23:50:00').getTime() / 1000;
    vi.mocked(sourcesApi.getTodaySummary).mockResolvedValue({ ...todayPayload, sources: [{
      ...todayPayload.sources[0], count: 16, activity: [{ first, last: first + 150, count: 16 }],
    }] });
    render(<MemoryRouter><MemorySourcesPage /></MemoryRouter>);
    const row = await screen.findByTestId('source-pulse-row-chrome_history');
    await waitFor(() => {
      const mark = row.querySelector<HTMLElement>('[style*="--pulse-center"]');
      expect(Number.parseFloat(mark?.style.width ?? '')).toBeCloseTo(150 / 864, 4);
      expect(Number.parseFloat(mark?.style.getPropertyValue('--pulse-center') ?? '')).toBeCloseTo(100 - 525 / 864, 4);
    });
  });

  it('plots both intervals beyond 500 events without first fetching any event bodies', async () => {
    const start = new Date('2026-07-03T00:00:00').getTime() / 1000;
    const interval = (hour: number, count: number) => ({ first: start + 3600 * hour, last: start + 3600 * hour + 60, count });
    vi.mocked(sourcesApi.getTodaySummary).mockResolvedValue({
      ...todayPayload,
      activity_ticks: Array.from({ length: 7 }, (_, i) => start + i * 4 * 3600),
      sources: [
        { ...todayPayload.sources[0], count: 560, activity: [interval(8, 60), interval(22, 500)] },
        { ...todayPayload.sources[1], count: 501, activity: [interval(23, 501)] },
      ],
    });
    render(<MemoryRouter><MemorySourcesPage /></MemoryRouter>);
    const row = await screen.findByTestId('source-pulse-row-chrome_history');
    const marks = row.querySelectorAll<HTMLElement>('[style*="--pulse-center"]');
    expect(marks).toHaveLength(2);
    for (const [index, hour] of [8, 22].entries()) {
      expect(parseFloat(marks[index].style.getPropertyValue('--pulse-center'))).toBeCloseTo((hour * 3600 + 30) / 864, 4);
    }
    expect(screen.getByTestId('memory-sources-pulse')).toHaveTextContent('1,061');
    expect(sourcesApi.getTodaySummary).toHaveBeenCalledWith({ includeActivity: true });
    expect(memoryApi.getSourceRecords).not.toHaveBeenCalled();
  });

  it('requires an explicit account and keeps semantic totals unchanged by selection', async () => {
    const user = userEvent.setup();
    vi.mocked(sourcesApi.getStatus).mockResolvedValue(multiAccountPayload() as never);
    vi.mocked(sourcesApi.getTodaySummary).mockResolvedValue({ ...todayPayload, sources: [
      todayPayload.sources[0], { ...todayPayload.sources[0], connection_id: 'chrome-home', count: 8 },
    ] } as never);
    renderDetail();
    const chooser = await screen.findByRole('combobox', { name: '连接' });
    expect(chooser).toHaveTextContent('选择连接');
    expect(screen.getByText('请选择连接，再同步或调整这个来源。')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '同步一次' })).not.toBeInTheDocument();
    expect(within(screen.getByTestId('source-detail-facts')).getByText('233')).toBeInTheDocument();
    expect(within(screen.getByTestId('source-detail-facts')).getByText('44')).toBeInTheDocument();
    await chooseConnection(user, 'Home');
    await user.click(screen.getByRole('button', { name: '同步一次' }));
    await waitFor(() => expect(sourcesApi.requestSync).toHaveBeenCalledWith('chrome_history', 'chrome-home'));
    expect(within(screen.getByTestId('source-detail-facts')).getByText('233')).toBeInTheDocument();
    expect(memoryApi.getSourceRecords).toHaveBeenLastCalledWith({ source: 'chrome_history', limit: 50, source_connection_id: 'chrome-home' });
    await chooseConnection(user, '选择连接');
    expect(screen.queryByRole('button', { name: '同步一次' })).not.toBeInTheDocument();
  });

  it('does not fall back to another account when the URL connection is absent', async () => {
    renderDetail('?connection=removed-account');
    expect(await screen.findByRole('combobox', { name: '连接' })).toHaveTextContent('removed-account · 已断开');
    expect(screen.queryByRole('button', { name: '同步一次' })).not.toBeInTheDocument();
    expect(pluginsApi.getConnection).not.toHaveBeenCalled();
    expect(sourcesApi.requestSync).not.toHaveBeenCalled();
  });

  it('submits backfill to the selected account and shows its own runtime status', async () => {
    const user = userEvent.setup();
    const payload = multiAccountPayload();
    payload.sources[0] = { ...payload.sources[0], enabled: false, status: 'disabled' };
    vi.mocked(sourcesApi.getStatus).mockResolvedValue(payload as never);
    renderDetail();
    await chooseConnection(user, 'Work');
    expect(screen.getByRole('button', { name: '启用来源' })).toBeInTheDocument();
    await chooseConnection(user, 'Home');
    await user.click(screen.getByRole('button', { name: '补旧数据' }));
    await user.click(screen.getByRole('button', { name: '开始补回' }));
    await waitFor(() => expect(sourcesApi.requestSync).toHaveBeenCalledWith('chrome_history', 'chrome-home', {
      mode: 'backfill', backfillScope: 'last_30_days', backfillStartDate: undefined, backfillEndDate: undefined,
    }));
  });

  it('never continues a settings write after its account is changed during the revision read', async () => {
    const user = userEvent.setup();
    const pending = deferred<Awaited<ReturnType<typeof pluginsApi.getConnection>>>();
    vi.mocked(sourcesApi.getStatus).mockResolvedValue(multiAccountPayload() as never);
    vi.mocked(pluginsApi.getConnection).mockReturnValueOnce(pending.promise);
    renderDetail('?connection=chrome-work');
    await user.click(await screen.findByRole('button', { name: '更多操作' }));
    await user.click(screen.getByRole('menuitem', { name: '暂停' }));
    await waitFor(() => expect(pluginsApi.getConnection).toHaveBeenCalledWith('chrome-history', 'chrome-work'));
    await chooseConnection(user, 'Home');
    await act(async () => pending.resolve({ plugin_id: 'chrome-history', connection_id: 'chrome-work', revision: 3, settings: {} } as never));
    expect(pluginsApi.updateConnection).not.toHaveBeenCalled();
    expect(toast.success).not.toHaveBeenCalled();
  });

  it('ignores an old sync completion while the next account is still syncing', async () => {
    const user = userEvent.setup();
    const first = deferred<Awaited<ReturnType<typeof sourcesApi.requestSync>>>();
    const second = deferred<Awaited<ReturnType<typeof sourcesApi.requestSync>>>();
    vi.mocked(sourcesApi.getStatus).mockResolvedValue(multiAccountPayload() as never);
    vi.mocked(sourcesApi.requestSync).mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
    renderDetail('?connection=chrome-work');
    await user.click(await screen.findByRole('button', { name: '同步一次' }));
    await chooseConnection(user, 'Home');
    await user.click(screen.getByRole('button', { name: '同步一次' }));
    await act(async () => first.resolve({ source_name: 'chrome_history', connection_id: 'chrome-work', queued: true }));
    expect(screen.getByRole('button', { name: '同步中' })).toBeDisabled();
    expect(sourcesApi.getStatus).toHaveBeenCalledOnce();
    await act(async () => second.resolve({ source_name: 'chrome_history', connection_id: 'chrome-home', queued: true }));
    expect(screen.getByRole('button', { name: '同步中' })).toBeDisabled();
  });

  it('reports a failed connection save and leaves the source usable', async () => {
    const user = userEvent.setup();
    vi.mocked(pluginsApi.updateConnection).mockRejectedValueOnce(new Error('revision conflict'));
    renderDetail();
    await user.click(await screen.findByRole('button', { name: '更多操作' }));
    await user.click(screen.getByRole('menuitem', { name: '暂停' }));
    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('memory.sourcesPage.feedback.toggleFailed'));
    expect(screen.getByRole('button', { name: '同步一次' })).toBeEnabled();
  });

  it('does not report a backfill complete when the tracked account disappears', async () => {
    const initial = multiAccountPayload();
    vi.mocked(sourcesApi.getStatus).mockResolvedValueOnce({ sources: [
      { ...initial.sources[0], sync_activity: { job_id: 'work-job', mode: 'backfill', status: 'running' } },
      initial.sources[1],
    ] } as never).mockResolvedValue({ sources: [
      { ...initial.sources[1], sync_activity: { job_id: 'home-job', mode: 'backfill', status: 'success' } },
    ] } as never);
    renderDetail('?connection=chrome-work');
    await screen.findByRole('button', { name: '补数据中' });
    await waitFor(() => expect(sourcesApi.getStatus).toHaveBeenCalledTimes(2), { timeout: 2000 });
    expect(toast.success).not.toHaveBeenCalled();
  });

  it('opens the in-page AddSourceSheet from a populated source ledger and links to full plugin marketplace', async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={['/memory/sources']}>
        <Routes>
          <Route path="/memory/sources" element={<><MemorySourcesPage /><LocationProbe /></>} />
          <Route path="/memory/sources/:sourceName" element={<LocationProbe />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText('持续来源')).toBeInTheDocument();
    expect(screen.queryByTestId('memory-sources-empty')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '添加来源' }));
    const addSheet = await screen.findByTestId('memory-sources-add-sheet');
    expect(addSheet).toBeInTheDocument();
    expect(useChatShellStore.getState().activePanel).not.toBe('settings');

    await user.click(within(addSheet).getByRole('button', { name: 'memory.sourcesPage.addSheet.browseAllPlugins' }));
    expect(useChatShellStore.getState()).toMatchObject({
      activePanel: 'settings',
      settingsNavigationIntent: {
        section: 'pluginsMarketplace',
        origin: 'memory_sources',
        onSourceInstallDone: expect.any(Function),
      },
    });
    act(() => useChatShellStore.getState().settingsNavigationIntent?.onSourceInstallDone?.({
      pluginId: 'chrome-history',
      connectionId: 'chrome-work',
      sourceName: 'chrome_history',
    }, 1));
    expect(screen.getByTestId('location')).toHaveTextContent(
      '/memory/sources/chrome_history?connection=chrome-work',
    );
    expect(screen.queryByTestId('memory-sources-empty')).not.toBeInTheDocument();
  });

  it('shows source suggestions immediately when empty and refreshes after connection', async () => {
    const user = userEvent.setup();
    vi.mocked(memoryApi.getDashboard).mockResolvedValue({
      ...dashboardPayload,
      source_counts: [],
      processing_backlog: { ...dashboardPayload.processing_backlog, l2: { ...dashboardPayload.processing_backlog.l2, extract_pending: 0, projection_pending: 0 }, total_pending: 0, all_idle: true },
      deltas: {
        ...dashboardPayload.deltas,
        today: { ...dashboardPayload.deltas.today, l1_events: 0 },
      },
    } as never);
    vi.mocked(sourcesApi.getStatus).mockResolvedValue({ sources: [] } as never);
    vi.mocked(sourcesApi.getTodaySummary).mockResolvedValue({
      ...todayPayload,
      sources: [],
    } as never);
    vi.mocked(memoryApi.getSourceRecords).mockResolvedValue({
      items: [],
      partial: false, next_cursor: null,
    } as never);

    render(
      <MemoryRouter initialEntries={['/memory/sources']}>
        <Routes>
          <Route path="/memory/sources" element={<MemorySourcesPage />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByTestId('memory-sources-empty')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '连接第一个来源' })).toBeInTheDocument();
    expect(screen.getByText('把日历、浏览、照片或终端活动接入 Magi，记忆会从这些真实经历中逐渐形成。')).toBeInTheDocument();
    expect(screen.getByText('记录保存在当前 Magi 服务中。授权前请查看插件权限和模型的联网配置。')).toBeInTheDocument();
    expect(screen.getByTestId('source-page-suggestions')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '浏览全部来源' })).toBeInTheDocument();
    expect(screen.queryByTestId('memory-sources-pulse')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '添加来源' })).not.toBeInTheDocument();
    expect(screen.queryByText('持续来源')).not.toBeInTheDocument();
    expect(screen.getByTestId('empty-state-connect-calendar')).toBeInTheDocument();

    await user.click(screen.getByTestId('empty-state-connect-calendar'));
    const onDone = usePluginInstallPanelStore.getState().onDone;
    expect(onDone).not.toBeNull();
    act(() => onDone?.({ pluginId: 'calendar', connectionId: 'calendar-connection', sourceName: 'calendar' }));

    await waitFor(() => expect(memoryApi.getDashboard).toHaveBeenCalledTimes(2));
    expect(sourcesApi.getStatus).toHaveBeenCalledTimes(2);
  });

  it('shows a compact ongoing-source prompt when history has already been imported', async () => {
    const user = userEvent.setup();
    vi.mocked(historyImportsApi.list).mockResolvedValue([completedHistoryImport()]);
    vi.mocked(memoryApi.getDashboard).mockResolvedValue({
      ...dashboardPayload,
      source_counts: [{
        source: 'history_import',
        event_count: 1,
        avg_importance: 0.6,
        first_event_at: 1_800_000_000,
        last_event_at: 1_800_000_000,
      }],
      processing_backlog: { ...dashboardPayload.processing_backlog, l2: { ...dashboardPayload.processing_backlog.l2, extract_pending: 0, projection_pending: 0 }, total_pending: 0, all_idle: true },
      deltas: {
        ...dashboardPayload.deltas,
        today: { ...dashboardPayload.deltas.today, l1_events: 0 },
      },
    } as never);
    vi.mocked(sourcesApi.getStatus).mockResolvedValue({ sources: [] } as never);
    vi.mocked(sourcesApi.getTodaySummary).mockResolvedValue({
      ...todayPayload,
      sources: [],
    } as never);
    vi.mocked(memoryApi.getSourceRecords).mockResolvedValue({
      items: [],
      partial: false, next_cursor: null,
    } as never);

    render(
      <MemoryRouter initialEntries={['/memory/sources']}>
        <Routes>
          <Route path="/memory/sources" element={<MemorySourcesPage />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByTestId('memory-sources-ongoing-empty')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '添加持续来源' })).toBeInTheDocument();
    expect(screen.getByText('历史内容已经可以使用。连接日历、浏览、照片等来源，让新的生活记录持续进入 Magi。')).toBeInTheDocument();
    expect(screen.getByText('一次旅行后的复盘.md')).toBeInTheDocument();
    expect(screen.queryByTestId('memory-sources-empty')).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: '连接第一个来源' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '浏览来源' }));
    expect(await screen.findByTestId('memory-sources-add-sheet')).toBeInTheDocument();
    expect(useChatShellStore.getState().activePanel).not.toBe('settings');
  });

  it('keeps the pulse visible when work is still waiting despite no source activity', async () => {
    vi.mocked(memoryApi.getDashboard).mockResolvedValue({
      ...dashboardPayload,
      source_counts: [],
      processing_backlog: { ...dashboardPayload.processing_backlog, l2: { ...dashboardPayload.processing_backlog.l2, extract_pending: 2, projection_pending: 2 }, total_pending: 2, all_idle: false },
      deltas: {
        ...dashboardPayload.deltas,
        today: { ...dashboardPayload.deltas.today, l1_events: 0 },
      },
    } as never);
    vi.mocked(sourcesApi.getStatus).mockResolvedValue({ sources: [] } as never);
    vi.mocked(sourcesApi.getTodaySummary).mockResolvedValue({
      ...todayPayload,
      sources: [],
    } as never);
    vi.mocked(memoryApi.getSourceRecords).mockResolvedValue({
      items: [],
      partial: false, next_cursor: null,
    } as never);

    render(
      <MemoryRouter initialEntries={['/memory/sources']}>
        <Routes>
          <Route path="/memory/sources" element={<MemorySourcesPage />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByTestId('memory-sources-pulse')).toBeInTheDocument();
    expect(screen.getByText('今天还没有来源活动；有新内容进入记忆后会显示在这里。')).toBeInTheDocument();
    expect(screen.getByText('2')).toBeInTheDocument();
  });

  it('renders the pulse strip and source ledger, then opens a source detail route', async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={['/memory/sources']}>
        <Routes>
          <Route path="/memory/sources" element={<><MemorySourcesPage /><LocationProbe /></>} />
          <Route path="/memory/sources/:sourceName" element={<><MemorySourceDetailPage /><LocationProbe /></>} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText('今日脉搏')).toBeInTheDocument();
    expect(screen.getByText('00:00')).toBeInTheDocument();
    expect(screen.getByText('24:00')).toBeInTheDocument();
    expect(screen.getAllByText('异常').length).toBeGreaterThan(0);
    expect(screen.queryByText('今天')).not.toBeInTheDocument();
    expect(screen.queryByText('数据较多')).not.toBeInTheDocument();
    expect(screen.queryByText('无数据')).not.toBeInTheDocument();
    const ongoingHeading = screen.getByText('持续来源');
    const historyHeading = screen.getByText('历史导入');
    expect(ongoingHeading).toBeInTheDocument();
    expect(historyHeading).toBeInTheDocument();
    expect(
      ongoingHeading.compareDocumentPosition(historyHeading)
      & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(screen.queryByText('history_import')).not.toBeInTheDocument();
    expect(screen.getAllByText('Chrome 历史').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Claude Code').length).toBeGreaterThan(0);
    expect(screen.getAllByText('网易云音乐').length).toBeGreaterThan(0);
    expect(screen.getAllByText('照片').length).toBeGreaterThan(0);
    expect(screen.getByTestId('source-pulse-row-chrome_history')).toBeInTheDocument();
    expect(screen.getByTestId('source-pulse-row-netease_music')).toBeInTheDocument();
    expect(screen.queryByTestId('source-pulse-row-claude_code_agent_history')).not.toBeInTheDocument();
    expect(screen.getAllByText('查看')).toHaveLength(4);

    await user.click(screen.getAllByText('查看')[0]);

    expect(await screen.findByTestId('location')).toHaveTextContent('/memory/sources/chrome_history');
    expect(await screen.findByText('最近进入记忆的内容')).toBeInTheDocument();
    expect(screen.getByText('Opened docs about Magi memory sources')).toBeInTheDocument();
  });

  it('uses the conversation glyph for the built-in chat source', async () => {
    vi.mocked(memoryApi.getDashboard).mockResolvedValue({
      ...dashboardPayload,
      source_counts: [{
        source: 'chat_projector',
        event_count: 1,
        avg_importance: 0.8,
        first_event_at: 1783049000,
        last_event_at: 1783049000,
      }],
      processing_backlog: { l2: { projection_failed: 0 }, total_pending: 0, all_idle: true },
      deltas: {
        ...dashboardPayload.deltas,
        today: { ...dashboardPayload.deltas.today, l1_events: 1 },
      },
    } as never);
    vi.mocked(sourcesApi.getStatus).mockResolvedValue({ sources: [] } as never);
    vi.mocked(sourcesApi.getTodaySummary).mockResolvedValue({
      ...todayPayload,
      sources: [{
        source_name: 'chat_projector',
        plugin_id: null,
        display_name: '对话',
        enabled: true,
        count: 1,
        last_event_at: 1783049000,
      }],
    } as never);
    vi.mocked(memoryApi.getSourceRecords).mockResolvedValue({
      items: [buildEvent(1, { source: 'chat_projector' })],
      partial: false, next_cursor: null,
    } as never);

    render(
      <MemoryRouter initialEntries={['/memory/sources']}>
        <Routes>
          <Route path="/memory/sources" element={<MemorySourcesPage />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByTestId('memory-source-conversation-icon')).toHaveClass(
      'lucide-message-circle',
    );
    const chatRow = within(screen.getByTestId('source-ledger-chat_projector'));
    expect(chatRow.getByText('实时记录')).toBeInTheDocument();
    expect(chatRow.getByText(/^最近记录 /)).toBeInTheDocument();
    expect(chatRow.queryByText('未知')).not.toBeInTheDocument();
  });

  it('uses a notebook glyph and live status for manual entries, and keeps them unknown when status fails', async () => {
    vi.mocked(memoryApi.getDashboard).mockResolvedValue({
      ...dashboardPayload,
      source_counts: [{
        source: 'manual_entry',
        event_count: 2,
        avg_importance: 0.8,
        first_event_at: 1783049000,
        last_event_at: 1783049000,
      }],
      processing_backlog: { l2: { extract_pending: 0, reconcile_pending: 0, snapshot_pending: 0, projection_failed: 0 }, total_pending: 0, all_idle: true },
    } as never);
    vi.mocked(sourcesApi.getStatus).mockResolvedValueOnce({ sources: [] } as never);
    const { unmount } = render(<MemoryRouter><MemorySourcesPage /></MemoryRouter>);

    const manualRow = within(await screen.findByTestId('source-ledger-manual_entry'));
    expect(manualRow.getByTestId('memory-source-manual-icon')).toBeInTheDocument();
    expect(manualRow.getByText('实时记录')).toBeInTheDocument();
    expect(manualRow.getByText(/^最近记录 /)).toBeInTheDocument();
    expect(manualRow.queryByText('未知')).not.toBeInTheDocument();
    unmount();

    vi.mocked(sourcesApi.getStatus).mockRejectedValueOnce(new Error('status unavailable'));
    render(<MemoryRouter><MemorySourcesPage /></MemoryRouter>);
    const unknownRow = within(await screen.findByTestId('source-ledger-manual_entry'));
    expect(unknownRow.getAllByText('未知').length).toBeGreaterThan(0);
    expect(unknownRow.getByText('时间未知')).toBeInTheDocument();
    expect(unknownRow.queryByText('实时记录')).not.toBeInTheDocument();
  });

  it('anchors processing records inside the ongoing sources toolbar when queues are idle', async () => {
    vi.mocked(memoryApi.getDashboard).mockResolvedValue({
      ...dashboardPayload,
      processing_backlog: {
        all_idle: true,
        total_pending: 0,
        post_turn: { pending: 0, claimed: 0, failed: 0, error_kinds: [] },
        l2: {
          extract_pending: 0,
          reconcile_pending: 0,
          snapshot_pending: 0,
          projection_pending: 0,
          projection_claimed: 0,
          projection_failed: 0,
        },
      },
    } as never);
    vi.mocked(memoryApi.getL2FailureRecords).mockResolvedValue({ total: 0, items: [], limit: 20, offset: 0 });
    render(<MemoryRouter><MemorySourcesPage /></MemoryRouter>);

    const trigger = await screen.findByRole('button', { name: '处理记录' });
    expect(screen.queryByTestId('memory-processing-status')).not.toBeInTheDocument();
    expect(trigger.closest('section')).toContainElement(screen.getByTestId('memory-sources-add'));

    await userEvent.click(trigger);
    expect(await screen.findByRole('dialog', { name: '处理记录' })).toBeInTheDocument();
    await userEvent.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.queryByTestId('memory-processing-status')).not.toBeInTheDocument();
  });

  it('loads one source as a full detail page and queues a manual sync', async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={['/memory/sources/chrome_history']}>
        <Routes>
          <Route path="/memory/sources/:sourceName" element={<MemorySourceDetailPage />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText('Chrome 历史')).toBeInTheDocument();
    expect(memoryApi.getSourceRecords).toHaveBeenCalledWith({ source: 'chrome_history', limit: 50 });
    expect(screen.getByText('36')).toBeInTheDocument();
    expect(screen.getByText('定时同步')).toBeInTheDocument();
    expect(screen.queryByText('interval')).not.toBeInTheDocument();
    expect(screen.getByText('已显示 2 条')).toBeInTheDocument();
    expect(within(screen.getByTestId('source-detail-facts')).getByText('本批按规则排除 1 条 · 有 2 段尚未核实')).toBeInTheDocument();
    expect(screen.getByText('docs.example.com')).toBeInTheDocument();
    expect(screen.getByText('访问 3 次')).toBeInTheDocument();
    expect(screen.queryByText('Chrome 浏览 Opened docs about Magi memory sources')).not.toBeInTheDocument();
    expect(screen.queryByText('这个来源如何使用')).not.toBeInTheDocument();
    expect(screen.queryByText('memory.sourcesPage.detail.usageTitle')).not.toBeInTheDocument();
    expect(screen.queryByTestId('memory-source-detail-drawer')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '更多操作' }));
    await user.click(screen.getByRole('menuitem', { name: '打开设置' }));

    expect(await screen.findByTestId('memory-source-config-sheet')).toBeInTheDocument();
    expect(useChatShellStore.getState().activePanel).not.toBe('settings');
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByTestId('memory-source-config-sheet')).not.toBeInTheDocument());

    await user.click(screen.getByRole('button', { name: '更多操作' }));
    await user.click(screen.getByRole('menuitem', { name: '暂停' }));

    await waitFor(() => expect(pluginsApi.updateConnection).toHaveBeenCalledWith('chrome-history', 'chrome-work', {
      expected_revision: 3, settings: { sources: { chrome_history: { enabled: false } } },
    }));

    await user.click(screen.getByRole('button', { name: '同步一次' }));

    await waitFor(() => expect(sourcesApi.requestSync).toHaveBeenCalledWith('chrome_history', 'chrome-work'));
  });

  it('offers configuration instead of sync actions when setup is required', async () => {
    vi.mocked(memoryApi.getSourceRecords).mockResolvedValue({ items: [], partial: false, next_cursor: null });
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={['/memory/sources/photo_library']}>
        <Routes>
          <Route path="/memory/sources/:sourceName" element={<MemorySourceDetailPage />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText('照片')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '配置来源' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: '同步一次' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '补旧数据' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '配置来源' }));

    expect(await screen.findByTestId('memory-source-config-sheet')).toBeInTheDocument();
    expect(useChatShellStore.getState().activePanel).not.toBe('settings');
    expect(pluginsApi.list).not.toHaveBeenCalled();
    expect(pluginsApi.updateConnection).not.toHaveBeenCalled();
  });

  it('offers enablement before sync for a configured disabled source', async () => {
    const user = userEvent.setup();
    vi.mocked(sourcesApi.getStatus).mockResolvedValue({
      sources: sourcePayload.sources.map((source) => (
        source.source_name === 'chrome_history'
          ? {
              ...source,
              enabled: false,
              activation_required: false,
              status: 'disabled',
            }
          : source
      )),
    } as never);

    render(
      <MemoryRouter initialEntries={['/memory/sources/chrome_history']}>
        <Routes>
          <Route path="/memory/sources/:sourceName" element={<MemorySourceDetailPage />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByRole('button', { name: '启用来源' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: '同步一次' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '补旧数据' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '启用来源' }));

    await waitFor(() => expect(pluginsApi.updateConnection).toHaveBeenCalledWith('chrome-history', 'chrome-work', {
      expected_revision: 3, settings: { sources: { chrome_history: { enabled: true } } },
    }));
    expect(sourcesApi.requestSync).not.toHaveBeenCalled();
  });

  it('disables duplicate sync actions while a sync is queued', async () => {
    vi.mocked(sourcesApi.getStatus).mockResolvedValue({
      sources: sourcePayload.sources.map((source) => (
        source.source_name === 'chrome_history'
          ? {
              ...source,
              sync_activity: {
                job_id: 'latest-job-1',
                mode: 'latest',
                status: 'queued',
              },
            }
          : source
      )),
    } as never);

    render(
      <MemoryRouter initialEntries={['/memory/sources/chrome_history']}>
        <Routes>
          <Route path="/memory/sources/:sourceName" element={<MemorySourceDetailPage />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByRole('button', { name: '同步中' })).toBeDisabled();
    expect(screen.getByRole('button', { name: '补旧数据' })).toBeDisabled();
  });

  it('offers retry without backfill after a terminal sync error', async () => {
    const user = userEvent.setup();
    vi.mocked(sourcesApi.getStatus).mockResolvedValue({
      sources: sourcePayload.sources.map((source) => (
        source.source_name === 'chrome_history'
          ? {
              ...source,
              status: 'error',
              last_error: 'authorization expired',
            }
          : source
      )),
    } as never);

    render(
      <MemoryRouter initialEntries={['/memory/sources/chrome_history']}>
        <Routes>
          <Route path="/memory/sources/:sourceName" element={<MemorySourceDetailPage />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByRole('button', { name: '重试同步' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: '补旧数据' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '重试同步' }));
    await waitFor(() => expect(sourcesApi.requestSync).toHaveBeenCalledWith('chrome_history', 'chrome-work'));
  });

  it('queues a historical backfill from a source detail page', async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={['/memory/sources/chrome_history']}>
        <Routes>
          <Route path="/memory/sources/:sourceName" element={<MemorySourceDetailPage />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText('Chrome 历史')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '补旧数据' }));
    expect(await screen.findByText('选择 Chrome 历史 · Work 要补回的范围。')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '开始补回' }));

    await waitFor(() =>
      expect(sourcesApi.requestSync).toHaveBeenCalledWith('chrome_history', 'chrome-work', {
        mode: 'backfill',
        backfillScope: 'last_30_days',
      })
    );
  });

  it('queues a custom-range historical backfill from a source detail page', async () => {
    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={['/memory/sources/chrome_history']}>
        <Routes>
          <Route path="/memory/sources/:sourceName" element={<MemorySourceDetailPage />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText('Chrome 历史')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '补旧数据' }));
    await user.click(await screen.findByRole('radio', { name: '自定义' }));
    await chooseDate(user, '开始日期', '2026-06-01');
    expect(screen.getByRole('button', { name: '开始补回' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: '结束日期' }));
    fireEvent.change(await screen.findByRole('textbox', { name: 'controls.date' }), { target: { value: '2026-05-31' } });
    expect(screen.getByRole('button', { name: 'controls.apply' })).toBeDisabled();
    await user.keyboard('{Escape}');
    await chooseDate(user, '结束日期', '2026-06-30');
    await user.click(screen.getByRole('button', { name: '开始补回' }));

    await waitFor(() =>
      expect(sourcesApi.requestSync).toHaveBeenCalledWith('chrome_history', 'chrome-work', {
        mode: 'backfill',
        backfillScope: 'custom',
        backfillStartDate: '2026-06-01',
        backfillEndDate: '2026-06-30',
      })
    );
  });

  it('keeps an active backfill status and selected range visible', async () => {
    vi.mocked(sourcesApi.getStatus).mockResolvedValue({
      sources: sourcePayload.sources.map((source) => (
        source.source_name === 'chrome_history'
          ? {
              ...source,
              sync_activity: {
                job_id: 'backfill-job-1',
                mode: 'backfill',
                status: 'queued',
                backfill_scope: 'custom',
                backfill_start_date: '2026-06-01',
                backfill_end_date: '2026-06-30',
              },
            }
          : source
      )),
    } as never);

    render(
      <MemoryRouter initialEntries={['/memory/sources/chrome_history']}>
        <Routes>
          <Route path="/memory/sources/:sourceName" element={<MemorySourceDetailPage />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText('等待补数据')).toBeInTheDocument();
    expect(screen.getByText('补数据范围：2026-06-01 – 2026-06-30')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '补旧数据' })).toBeDisabled();
  });

  it('keeps a retrying backfill active and shows its attempt count', async () => {
    vi.mocked(sourcesApi.getStatus).mockResolvedValue({
      sources: sourcePayload.sources.map((source) => (
        source.source_name === 'chrome_history'
          ? {
              ...source,
              status: 'retrying',
              sync_activity: {
                job_id: 'backfill-job-retry',
                mode: 'backfill',
                status: 'retrying',
                attempt_count: 2,
                next_attempt_at: 1783049533,
                backfill_scope: 'last_30_days',
                error: 'temporary source failure',
              },
            }
          : source
      )),
    } as never);

    render(
      <MemoryRouter initialEntries={['/memory/sources/chrome_history']}>
        <Routes>
          <Route path="/memory/sources/:sourceName" element={<MemorySourceDetailPage />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText('补数据重试中（已尝试 2 次）')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: '补旧数据' })).toBeDisabled();
  });

  it('polls an active backfill and reports completion', async () => {
    const activePayload = {
      sources: sourcePayload.sources.map((source) => (
        source.source_name === 'chrome_history'
          ? {
              ...source,
              sync_activity: {
                job_id: 'backfill-job-2',
                mode: 'backfill',
                status: 'running',
                backfill_scope: 'last_30_days',
              },
            }
          : source
      )),
    };
    const completedPayload = {
      sources: activePayload.sources.map((source) => (
        source.source_name === 'chrome_history'
          ? {
              ...source,
              sync_activity: {
                job_id: 'backfill-job-2',
                mode: 'backfill',
                status: 'success',
                backfill_scope: 'last_30_days',
              },
            }
          : source
      )),
    };
    vi.mocked(sourcesApi.getStatus)
      .mockResolvedValueOnce(activePayload as never)
      .mockResolvedValue(completedPayload as never);

    render(
      <MemoryRouter initialEntries={['/memory/sources/chrome_history']}>
        <Routes>
          <Route path="/memory/sources/:sourceName" element={<MemorySourceDetailPage />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByRole('button', { name: '补数据中' })).toBeDisabled();
    await waitFor(
      () => expect(toast.success).toHaveBeenCalledWith('Chrome 历史 补数据已完成'),
      { timeout: 2500 },
    );
    expect(await screen.findByText('正常')).toBeInTheDocument();
  });

  it('loads additional source detail events without replacing the first page', async () => {
    const firstPage = Array.from({ length: 50 }, (_, index) => buildEvent(index + 1));
    const secondPage = Array.from({ length: 25 }, (_, index) => buildEvent(index + 51));
    vi.mocked(memoryApi.getSourceRecords).mockImplementation(async (params) => ({
      items: params?.cursor === 'page2' ? secondPage : firstPage,
      partial: false, next_cursor: params?.cursor ? null : 'page2',
    }) as never);
    const user = userEvent.setup();

    render(
      <MemoryRouter initialEntries={['/memory/sources/chrome_history']}>
        <Routes>
          <Route path="/memory/sources/:sourceName" element={<MemorySourceDetailPage />} />
        </Routes>
      </MemoryRouter>
    );

    expect(await screen.findByText('已显示 50 条')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: '加载更多' }));

    expect(await screen.findByText('Chrome event 75')).toBeInTheDocument();
    expect(screen.getByText('已显示 75 条')).toBeInTheDocument();
    expect(memoryApi.getSourceRecords).toHaveBeenCalledWith({ source: 'chrome_history', limit: 50, cursor: 'page2' });
    const callsBeforeRefresh = vi.mocked(memoryApi.getSourceRecords).mock.calls.length;
    act(() => window.dispatchEvent(new Event(APP_EVENTS.CENTER_STATE_CHANGED)));
    await waitFor(() => expect(memoryApi.getSourceRecords).toHaveBeenCalledTimes(callsBeforeRefresh + 2), { timeout: 3000 });
    expect(screen.getByText('Chrome event 75')).toBeInTheDocument();
    expect(screen.getByText('已显示 75 条')).toBeInTheDocument();
  });

  it.each([
    ['今天', '2026-03-15'],
    ['近 7 天', '2026-03-09'],
    ['近 30 天', '2026-02-14'],
  ])('anchors %s to the viewer calendar, independent of the center date', async (name, start_date) => {
    vi.useFakeTimers({ toFake: ['Date'] });
    try {
      vi.setSystemTime(new Date(2026, 2, 15, 0, 30));
      vi.mocked(sourcesApi.getTodaySummary).mockResolvedValue({ ...todayPayload, date: '2026-03-14' } as never);
      const user = userEvent.setup();
      renderDetail();
      await user.click(await screen.findByRole('button', { name: '全部' }));
      await user.click(screen.getByRole('button', { name }));
      expect(memoryApi.getSourceRecords).toHaveBeenLastCalledWith({
        source: 'chrome_history', limit: 50, start_date, end_date: '2026-03-15',
      });
    } finally {
      vi.useRealTimers();
    }
  });

  it('keeps open-ended event filters when one date is cleared', async () => {
    const user = userEvent.setup();
    renderDetail();
    await user.click(await screen.findByRole('button', { name: '全部' }));
    await chooseDate(user, '开始日期', '2026-06-01');
    await chooseDate(user, '结束日期', '2026-06-30');
    await user.click(screen.getByRole('button', { name: '结束日期' }));
    await user.click(await screen.findByRole('button', { name: 'controls.clear' }));
    await user.click(screen.getByRole('button', { name: '应用' }));
    await waitFor(() => expect(memoryApi.getSourceRecords).toHaveBeenLastCalledWith({
      source: 'chrome_history', limit: 50, start_date: '2026-06-01',
    }));
  });

  it('filters source detail events by text and a custom date range', async () => {
    vi.mocked(memoryApi.getSourceRecords).mockResolvedValue({
      items: [buildEvent(1, { event_id: 'filtered-1', content: 'Bilibili result' })],
      partial: false, next_cursor: null,
    } as never);
    const user = userEvent.setup();

    render(
      <MemoryRouter initialEntries={['/memory/sources/chrome_history']}>
        <Routes>
          <Route path="/memory/sources/:sourceName" element={<MemorySourceDetailPage />} />
        </Routes>
      </MemoryRouter>
    );

    await screen.findByText('最近进入记忆的内容');
    expect(screen.queryByLabelText('全部类型')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: '全部' }));
    await chooseDate(user, '开始日期', '2026-07-01');
    await chooseDate(user, '结束日期', '2026-07-03');
    await user.click(screen.getByRole('button', { name: '应用' }));
    await user.type(screen.getByPlaceholderText('搜索内容'), 'bilibili');
    await user.click(screen.getByRole('button', { name: '搜索' }));

    await waitFor(() => expect(memoryApi.getSourceRecords).toHaveBeenLastCalledWith({
      source: 'chrome_history',
      limit: 50,
      start_date: '2026-07-01',
      end_date: '2026-07-03',
      query: 'bilibili',
    }));
    expect(screen.getByText('Bilibili result')).toBeInTheDocument();
  });

  it('finishes loading the requested page while a source update arrives', async () => {
    const pending = deferred<Awaited<ReturnType<typeof memoryApi.getSourceRecords>>>();
    const firstPage = Array.from({ length: 50 }, (_, i) => buildEvent(i + 1));
    vi.mocked(memoryApi.getSourceRecords).mockImplementation(async (params) => {
      if (params?.cursor === 'page2') return pending.promise;
      return { items: firstPage, partial: false, next_cursor: 'page2' } as never;
    });
    renderDetail();
    await screen.findByText('已显示 50 条');
    await userEvent.click(screen.getByRole('button', { name: '加载更多' }));
    const before = vi.mocked(sourcesApi.getStatus).mock.calls.length;
    act(() => window.dispatchEvent(new Event(APP_EVENTS.CENTER_STATE_CHANGED)));
    await waitFor(() => expect(vi.mocked(sourcesApi.getStatus).mock.calls.length).toBeGreaterThan(before));
    await act(async () => pending.resolve({ items: [buildEvent(51)], partial: false, next_cursor: null } as never));
    expect(await screen.findByText('已显示 51 条')).toBeInTheDocument();
  });

  it('shows the first load error when a refresh supersedes the initial request', async () => {
    const first = deferred<Awaited<ReturnType<typeof memoryApi.getDashboard>>>();
    vi.mocked(memoryApi.getDashboard).mockReturnValueOnce(first.promise).mockRejectedValueOnce(new Error('offline'));
    renderDetail();
    await waitFor(() => expect(memoryApi.getDashboard).toHaveBeenCalled());
    act(() => window.dispatchEvent(new Event(APP_EVENTS.CENTER_STATE_CHANGED)));
    expect(await screen.findByRole('alert', {}, { timeout: 3000 })).toBeInTheDocument();
    await act(async () => first.resolve(dashboardPayload as never));
    expect(screen.getByRole('alert')).toBeInTheDocument();
  });

  it('ignores an old load-more response after changing the search query', async () => {
    const firstPage = Array.from({ length: 50 }, (_, index) => buildEvent(index + 1));
    let finishAppend!: (value: Awaited<ReturnType<typeof memoryApi.getSourceRecords>>) => void;
    const pendingAppend = new Promise<Awaited<ReturnType<typeof memoryApi.getSourceRecords>>>((resolve) => { finishAppend = resolve; });
    vi.mocked(memoryApi.getSourceRecords).mockImplementation(async (params) => {
      if (params?.cursor === 'page2') return pendingAppend;
      if (params?.query) return { items: [buildEvent(91, { content: 'Current search result' })], partial: false, next_cursor: null } as never;
      return { items: firstPage, partial: false, next_cursor: 'page2' } as never;
    });
    const user = userEvent.setup();
    render(<MemoryRouter initialEntries={['/memory/sources/chrome_history']}><Routes>
      <Route path="/memory/sources/:sourceName" element={<MemorySourceDetailPage />} />
    </Routes></MemoryRouter>);
    await screen.findByText('已显示 50 条');
    await user.click(screen.getByRole('button', { name: '加载更多' }));
    await user.type(screen.getByPlaceholderText('搜索内容'), 'current');
    await user.click(screen.getByRole('button', { name: '搜索' }));
    await screen.findByText('Current search result');
    await act(async () => { finishAppend({ items: [buildEvent(75)], partial: false, next_cursor: null } as never); });
    expect(screen.getByText('Current search result')).toBeInTheDocument();
    expect(screen.queryByText('Chrome event 75')).not.toBeInTheDocument();
    expect(screen.getByText('已显示 1 条')).toBeInTheDocument();
  });
});

describe('source media through the detail route', () => {
  const ticket = (ref: string) => ({
    success: true, message: 'ok',
    data: { access_url: '/api/timeline/asset/' + encodeURIComponent(ref) + '?resource_ticket=issued', expires_at_ms: Date.now() + 60_000 },
  });
  const photo = (id: string, title: string) => ({
    ...buildEvent(1), event_id: id, content: title,
    metadata_json: { source_connection_id: id },
    presentation: {
      kind: 'photo' as const,
      image: { event_id: id, source: 'chrome_history', connection_id: id, asset_ref: 'source-object://' + id + '.' + 'a'.repeat(64) },
    },
  });
  const home = photo('chrome-home', 'Home bridge');
  const work = photo('chrome-work', 'Work hall');
  const requests: string[] = [];
  const accountSwitch = (name: string) => screen.findByRole('switch', { name: '显示「' + name + '」的图片' });

  beforeEach(() => {
    setCenterStorageScope('media-tests', 'source-epoch');
    centerLocalStorage().clear();
    clearPrivateResourceAccessCache();
    requests.length = 0;
    vi.spyOn(api, 'post').mockImplementation(async (path, body) => {
      if (path !== '/private-resource-tickets' || !body || typeof body !== 'object' || !('asset_ref' in body)) {
        throw new Error('Unexpected resource request');
      }
      requests.push(String(body.asset_ref));
      return ticket(String(body.asset_ref));
    });
    vi.mocked(sourcesApi.getStatus).mockResolvedValue(multiAccountPayload() as never);
    vi.mocked(memoryApi.getSourceRecords).mockImplementation(async ({ source_connection_id: account }) => ({
      items: [home, work].filter(item => !account || item.event_id === account),
      partial: false, next_cursor: null,
    }));
  });
  afterEach(() => {
    vi.restoreAllMocks();
    clearPrivateResourceAccessCache();
    centerLocalStorage().clear();
  });

  it('requires independent grants, restricts requests to the chosen account and drops a revoked preview', async () => {
    const user = userEvent.setup();
    renderDetail();
    expect(await accountSwitch('Home')).not.toBeChecked();
    expect(requests).toEqual([]);
    await user.click(await accountSwitch('Home'));
    const ref = home.presentation.image.asset_ref;
    await waitFor(() => expect(requests).toEqual(['thumbnail://256/' + ref]));
    expect(await accountSwitch('Work')).not.toBeChecked();
    await user.click(screen.getByText('有图记录 · 1'));
    expect(screen.queryByText('Work hall')).toBeNull();
    await user.click(screen.getByRole('button', { name: '查看图片 · Home bridge' }));
    const viewer = await screen.findByRole('dialog');
    expect(within(viewer).getByText('查看原始记录')).toBeVisible();
    expect(requests).toContain(ref);
    act(() => {
      centerLocalStorage().clear();
      window.dispatchEvent(new Event('storage'));
    });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.querySelector('img[src*="resource_ticket"]')).toBeNull();
    await chooseConnection(user, 'Work');
    expect(await accountSwitch('Work')).not.toBeChecked();
    expect(screen.queryByText('Home bridge')).toBeNull();
    expect(requests.every(item => item.endsWith(ref))).toBe(true);
    await user.click(await accountSwitch('Work'));
    await waitFor(() => expect(requests).toContain('thumbnail://256/' + work.presentation.image.asset_ref));
    await user.click(await accountSwitch('Work'));
    expect(document.querySelector('img[src*="resource_ticket"]')).toBeNull();
  });

  const invalidate = (resource: string) => act(() => {
    window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: { resource } }));
  });

  it('uses the same unique label in filters, media grants and the single-record confirmation', async () => {
    const payload = multiAccountPayload();
    payload.sources[1] = { ...payload.sources[1], connection_display_name: 'Work' };
    vi.mocked(sourcesApi.getStatus).mockResolvedValue(payload as never);
    const user = userEvent.setup();
    renderDetail();
    expect(await accountSwitch('Work · chrome-home')).not.toBeChecked();
    expect(await accountSwitch('Work · chrome-work')).not.toBeChecked();
    await chooseConnection(user, 'Work · chrome-home');
    await user.click(await accountSwitch('Work · chrome-home'));
    expect(requests).toEqual(['thumbnail://256/' + home.presentation.image.asset_ref]);
    await user.click(screen.getByRole('button', { name: 'memory.sourcesPage.detail.forgetEventAria' }));
    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('Work · chrome-home');
    expect(dialog).toHaveTextContent('Home bridge');
  });

  it('keeps the selected disconnected account visible without granting the remaining account', async () => {
    const user = userEvent.setup();
    renderDetail('?connection=chrome-home');
    await user.click(await accountSwitch('Home'));
    vi.mocked(sourcesApi.getStatus).mockResolvedValue(sourcePayload as never);
    invalidate('sources');
    await waitFor(() => expect(screen.getByRole('combobox', { name: '连接' })).toHaveTextContent('chrome-home · 已断开'));
    expect(screen.getByText('已暂停显示')).toBeVisible();
    expect(await accountSwitch('chrome-home · 已断开')).toBeDisabled();
    expect(screen.queryByText('Work hall')).toBeNull();
    expect(memoryApi.getSourceRecords).toHaveBeenLastCalledWith({ source: 'chrome_history', limit: 50, source_connection_id: 'chrome-home' });
    await chooseConnection(user, '选择连接');
    await screen.findByText('Work hall');
    expect(screen.getByText('chrome-home · 已断开')).toBeVisible();
    expect(await accountSwitch('Work')).not.toBeChecked();
    expect(requests).toHaveLength(1);
  });

  it('preserves an open grid viewer and its focus on unrelated chat updates', async () => {
    const user = userEvent.setup();
    renderDetail();
    await user.click(await accountSwitch('Home'));
    await user.click(screen.getByText('有图记录 · 1'));
    await user.click(screen.getByRole('button', { name: '查看图片 · Home bridge' }));
    const viewer = await screen.findByRole('dialog');
    const button = within(viewer).getByRole('button', { name: '查看原始记录' });
    button.focus();
    invalidate('chat');
    expect(viewer).toBeVisible();
    expect(button).toHaveFocus();
    await user.keyboard('{Escape}');
    expect(screen.getByText('有图记录 · 1')).toHaveAttribute('aria-pressed', 'true');
  });

  it('does not show fresh records under a stale grant while status lags behind', async () => {
    const user = userEvent.setup();
    renderDetail();
    await user.click(await accountSwitch('Home'));
    await waitFor(() => expect(requests).toHaveLength(1));
    const pending = deferred<Awaited<ReturnType<typeof sourcesApi.getStatus>>>();
    vi.mocked(sourcesApi.getStatus).mockReturnValueOnce(pending.promise);
    const replacement = photo('chrome-home', 'Rebound photo');
    replacement.presentation.image.asset_ref = 'source-object://chrome-home.' + 'b'.repeat(64);
    vi.mocked(memoryApi.getSourceRecords).mockResolvedValue({ items: [replacement], partial: false, next_cursor: null });
    invalidate('plugins');
    await waitFor(() => expect(memoryApi.getSourceRecords).toHaveBeenCalledTimes(2));
    expect(document.querySelector('img[src*="resource_ticket"]')).toBeNull();
    expect(requests).toHaveLength(1);
    expect(screen.getByRole('button', { name: '查看图片 · Home bridge' })).toBeDisabled();
    const payload = multiAccountPayload();
    payload.sources[1] = { ...payload.sources[1], connection_revision: 4 };
    await act(async () => pending.resolve(payload as never));
    expect(await screen.findByText('Rebound photo')).toBeVisible();
    expect(await accountSwitch('Home')).not.toBeChecked();
    expect(requests).toHaveLength(1);
  });

  it.each(['plugins', 'visibility'])(
    'obscures media until %s revalidation and restores the same viewer for an unchanged binding', async reason => {
      const user = userEvent.setup();
      renderDetail();
      await user.click(await accountSwitch('Home'));
      await user.click(screen.getByRole('button', { name: '查看图片 · Home bridge' }));
      const viewer = await screen.findByRole('dialog');
      const button = within(viewer).getByRole('button', { name: '查看原始记录' });
      button.focus();
      const pending = deferred<Awaited<ReturnType<typeof sourcesApi.getStatus>>>();
      vi.mocked(sourcesApi.getStatus).mockReturnValueOnce(pending.promise);
      if (reason === 'plugins') invalidate(reason);
      else act(() => { document.dispatchEvent(new Event('visibilitychange')); });
      expect(within(viewer).queryByRole('img')).toBeNull();
      await waitFor(() => expect(sourcesApi.getStatus).toHaveBeenCalledTimes(2));
      expect(document.querySelector('img[src*="resource_ticket"]')).toBeNull();
      expect(requests).toHaveLength(2);
      await act(async () => pending.resolve(multiAccountPayload() as never));
      await waitFor(() => expect(within(viewer).getByRole('img')).toHaveAttribute('src', expect.stringContaining('resource_ticket')));
      expect(button).toHaveFocus();
    });

  it('lets an offline visitor revoke a saved grant before the first status snapshot', async () => {
    const user = userEvent.setup();
    const view = renderDetail();
    await user.click(await accountSwitch('Home'));
    await user.click(await accountSwitch('Work'));
    view.unmount();
    requests.length = 0;
    clearPrivateResourceAccessCache();
    vi.mocked(sourcesApi.getStatus).mockRejectedValueOnce(new Error('offline'));
    renderDetail();
    await screen.findByRole('alert');
    const homeGroup = screen.getByRole('group', { name: '显示「chrome-home」的图片' });
    expect(within(homeGroup).getByRole('switch')).toBeDisabled();
    await user.click(within(homeGroup).getByRole('button', { name: '移除授权' }));
    expect(requests).toHaveLength(0);
    await user.click(screen.getByRole('button', { name: '重试' }));
    expect(await accountSwitch('Home')).not.toBeChecked();
    expect(await accountSwitch('Work')).toBeChecked();
    await waitFor(() => expect(requests).toHaveLength(1));
    expect(requests[0]).toContain('chrome-work');
  });

  it('keeps grants revocable when a records refresh is rejected', async () => {
    const user = userEvent.setup();
    renderDetail();
    await user.click(await accountSwitch('Home'));
    vi.mocked(memoryApi.getSourceRecords).mockRejectedValueOnce(new Error('offline'));
    invalidate('sources');
    await screen.findByRole('alert');
    const enabled = await accountSwitch('Home');
    expect(enabled).toBeEnabled();
    expect(enabled).toBeChecked();
    await user.click(enabled);
    await user.click(screen.getByRole('button', { name: '重试' }));
    expect(await accountSwitch('Home')).not.toBeChecked();
    expect(requests).toHaveLength(1);
  });

  it.each(['dashboard', 'status', 'today', 'malformed'])(
    'does not widen the clear scope when a background %s read fails', async failure => {
      const user = userEvent.setup();
      renderDetail();
      await user.click(await accountSwitch('Home'));
      const offline = new Error('offline');
      if (failure === 'status') vi.mocked(sourcesApi.getStatus).mockRejectedValueOnce(offline);
      if (failure === 'today') vi.mocked(sourcesApi.getTodaySummary).mockRejectedValueOnce(offline);
      if (failure === 'dashboard') vi.mocked(memoryApi.getDashboard).mockRejectedValueOnce(offline);
      if (failure === 'malformed') vi.mocked(sourcesApi.getStatus).mockResolvedValueOnce({} as never);
      invalidate('sources');
      await screen.findByRole('alert');
      expect(document.querySelector('img[src*="resource_ticket"]')).toBeNull();
      await user.click(screen.getByRole('button', { name: '更多操作' }));
      expect(screen.queryByRole('menuitem', { name: /清空/ })).toBeNull();
      await user.keyboard('{Escape}');
      await user.click(await accountSwitch('Home'));
      await user.click(screen.getByRole('button', { name: '重试' }));
      await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
      expect(await accountSwitch('Home')).not.toBeChecked();
      expect(requests).toHaveLength(1);
    });

  it('closes the viewer immediately on invalidation and drops a deleted record on refresh', async () => {
    const user = userEvent.setup();
    renderDetail('?connection=chrome-home');
    await user.click(await accountSwitch('Home'));
    await user.click(screen.getByRole('button', { name: '查看图片 · Home bridge' }));
    await screen.findByRole('dialog');
    vi.mocked(memoryApi.getSourceRecords).mockResolvedValue({ items: [], partial: false, next_cursor: null });
    act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: { resource: 'memory' } })));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.querySelector('img[src*="resource_ticket"]')).toBeNull();
    await waitFor(() => expect(screen.queryByText('Home bridge')).toBeNull(), { timeout: 3000 });
    expect(await accountSwitch('Home')).toBeChecked();
    await waitFor(() => expect(document.querySelector('[data-photo-reader]')).toHaveFocus());
    await user.click(await accountSwitch('Home'));
    expect(screen.queryByRole('switch')).toBeNull();
  });

  it('degrades to metadata on ticket refusal and requires fresh consent after a connection revision', async () => {
    const user = userEvent.setup();
    renderDetail('?connection=chrome-home');
    vi.mocked(api.post).mockRejectedValueOnce(new Error('Access denied'));
    await user.click(await accountSwitch('Home'));
    expect(await screen.findByText('图片不可用')).toBeVisible();
    expect(screen.getByText('Home bridge')).toBeVisible();
    expect(screen.queryByText('有图记录 · 1')).toBeNull();
    const payload = multiAccountPayload();
    payload.sources[1] = { ...payload.sources[1], connection_revision: 25 };
    vi.mocked(sourcesApi.getStatus).mockResolvedValue(payload as never);
    act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: { resource: 'plugins' } })));
    await waitFor(async () => expect(await accountSwitch('Home')).not.toBeChecked(), { timeout: 3000 });
    expect(requests).toEqual([]);
  });
});
