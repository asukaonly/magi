import { ttsConfiguration } from './fixtures/tts';
import { useEffect } from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import SettingsCenterDialog from '@/components/layout/SettingsCenterDialog';
import { APP_EVENTS } from '@/constants/events';
import { SettingsPage } from '@/pages/Settings';
import { ttsApi } from '@/api/modules/tts';
import { asrApi } from '@/api/modules/asr';
import { configApi, DEFAULT_SYSTEM_CONFIG } from '@/api/modules/config';
import { getControlSettings, updateControlSettings } from '@/api/modules/control';
import memoryApi from '@/api/modules/memory';
import { memoryPortabilityApi } from '@/api/modules/memoryPortability';
import { pluginsApi } from '@/api/modules/plugins';
import { sourcesApi } from '@/api/modules/sources';
import { skillsApi } from '@/api/modules/skills';
import { toolsApi } from '@/api/modules/tools';
import { useDesktopPreferencesStore } from '@/stores/desktop-preferences';
import { useChatShellStore } from '@/stores/chat-shell';
import { readDevicePreferences } from '@/runtime/device-preferences';

const {
  syncCloseToTrayPreferenceMock,
  syncAutoStartPreferenceMock,
  syncStartMinimizedPreferenceMock,
  requestDesktopNotificationPermissionMock,
  syncDesktopNotificationPreferencesMock,
  pickDirectoryMock,
  pickMemoryBackupFileMock,
  openExternalUrlMock,
  changeLanguageMock,
  llmFormAutoChangeRef,
  translateMock,
} = vi.hoisted(() => ({
  syncCloseToTrayPreferenceMock: vi.fn(),
  syncAutoStartPreferenceMock: vi.fn(),
  syncStartMinimizedPreferenceMock: vi.fn(),
  requestDesktopNotificationPermissionMock: vi.fn(),
  syncDesktopNotificationPreferencesMock: vi.fn(),
  pickDirectoryMock: vi.fn(),
  pickMemoryBackupFileMock: vi.fn(),
  openExternalUrlMock: vi.fn(),
  changeLanguageMock: vi.fn(),
  llmFormAutoChangeRef: {
    current: null as null | ((args: { value: any; view?: 'all' | 'providers' | 'models' }) => any | null),
  },
  translateMock: (key: string, params?: Record<string, any>) => {
    if (params?.message) {
      return `${key}:${params.message}`;
    }
    let result = translationMap[key] ?? key;
    if (params) {
      for (const [name, value] of Object.entries(params)) {
        result = result.replace(`{{${name}}}`, String(value));
      }
    }
    return result;
  },
}));

const llmFormMock = vi.fn();
const translationMap: Record<string, string> = {
  'settings.tabs.photo_library': '照片库',
  'settings.tabs.chrome_history': 'Chrome 历史',
  'settings.timeline.sourceDesc.photo_library': '引用照片库或导出目录，并决定保留多少原始媒体信息。',
  'settings.timeline.actions.backfill': '补旧数据',
  'settings.timeline.statuses.retrying': '等待重试（已尝试 {{count}} 次）',
  'sourceBackfill.title': '补回历史',
  'sourceBackfill.description': '选择 {{source}} 要补回的范围。',
  'sourceBackfill.rangeLabel': '时间范围',
  'sourceBackfill.ranges.last7Days': '近 7 天',
  'sourceBackfill.ranges.last30Days': '近 30 天',
  'sourceBackfill.ranges.custom': '自定义',
  'sourceBackfill.ranges.full': '全部历史',
  'sourceBackfill.rangeDescriptions.last7Days': '快速补最近几天的内容。',
  'sourceBackfill.rangeDescriptions.last30Days': '默认范围，适合补近期活动。',
  'sourceBackfill.rangeDescriptions.custom': '选择明确的开始和结束日期。',
  'sourceBackfill.rangeDescriptions.full': '尽量补完整历史，可能需要更久。',
  'sourceBackfill.custom.title': '选择日期',
  'sourceBackfill.custom.start': '开始日期',
  'sourceBackfill.custom.end': '结束日期',
  'sourceBackfill.custom.errorRequired': '请选择开始和结束日期',
  'sourceBackfill.custom.errorOrder': '结束日期不能早于开始日期',
  'sourceBackfill.idempotencyNote': '重复记录会自动跳过。',
  'sourceBackfill.cancel': '取消',
  'sourceBackfill.submit': '开始补回',
};

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: translateMock,
    i18n: { language: 'zh-CN' },
  }),
}));

vi.mock('@/i18n', () => ({
  default: {
    changeLanguage: changeLanguageMock,
  },
}));

vi.mock('@/components/config-forms/LLMForm', () => ({
  default: function MockLLMForm({
    value,
    onChange,
    onAutoNormalize,
    view,
    showAdvancedByDefault,
  }: {
    value: any;
    onChange: (next: any) => void;
    onAutoNormalize?: (next: any) => void;
    view?: 'all' | 'providers' | 'models';
    showAdvancedByDefault?: boolean;
  }) {
    useEffect(() => {
      const nextValue = llmFormAutoChangeRef.current?.({ value, view });
      if (nextValue) {
        if (onAutoNormalize) {
          onAutoNormalize(nextValue);
          return;
        }
        onChange(nextValue);
      }
    }, [onAutoNormalize, onChange, value, view]);

    return (
      <div>
        {llmFormMock({ value, onChange, view, showAdvancedByDefault })}
        <div>{`llm-view:${view || 'all'}`}</div>
        {value?.normalized ? <div>llm-normalized</div> : null}
        <button type="button" onClick={() => onChange({ ...value, model: 'gpt-5' })}>
          change-llm
        </button>
      </div>
    );
  },
}));

vi.mock('@/components/personality/PersonalityModern', () => ({
  default: ({ embedded = false }: { embedded?: boolean }) => (
    <div>{`personality-modern:${embedded ? 'embedded' : 'standalone'}`}</div>
  ),
}));

vi.mock('@/components/config-forms/DynamicToolConfig', async () => {
  const actual = await vi.importActual<typeof import('@/components/config-forms/DynamicToolConfig')>(
    '@/components/config-forms/DynamicToolConfig'
  );
  return {
    ...actual,
    DynamicToolsConfig: ({ tools }: { tools: Array<{ name: string; display_name: string }> }) => (
      <div>
        <div>tools-config</div>
        {tools.map((tool) => (
          <div key={tool.name}>{tool.display_name}</div>
        ))}
      </div>
    ),
  };
});


vi.mock('@/components/settings/LLMStatisticsSection', () => ({
  LLMStatisticsSection: () => <div data-testid="llm-statistics-section">llm-statistics-section</div>,
}));

vi.mock('@/components/settings/RuntimeStatisticsSection', () => ({
  RuntimeStatisticsSection: () => <div data-testid="runtime-statistics-section">runtime-statistics-section</div>,
}));

vi.mock('@/runtime/center-files', () => ({  pickCenterDirectory: pickDirectoryMock,}));
vi.mock('@/runtime/desktop', () => ({
  syncCloseToTrayPreference: syncCloseToTrayPreferenceMock,
  syncAutoStartPreference: syncAutoStartPreferenceMock,
  syncStartMinimizedPreference: syncStartMinimizedPreferenceMock,
  syncSkipQuitConfirmationPreference: vi.fn(),

  openExternalUrl: openExternalUrlMock,}));

vi.mock('@/runtime/desktop-notifications', () => ({
  requestDesktopNotificationPermission: requestDesktopNotificationPermissionMock,
  syncDesktopNotificationPreferences: syncDesktopNotificationPreferencesMock,
}));

vi.mock('@/api/modules/tts', async original => ({
  ...await original<typeof import('@/api/modules/tts')>(),
  ttsApi: { settings: vi.fn() },
}));
vi.mock('@/api/modules/asr', async original => ({
  ...await original<typeof import('@/api/modules/asr')>(),
  asrApi: { models: vi.fn() },
}));

vi.mock('@/api/modules/config', async () => {
  const actual = await vi.importActual<typeof import('@/api/modules/config')>('@/api/modules/config');
  return {
    ...actual,
    configApi: {
      ...actual.configApi,
      get: vi.fn(),
      getTemplate: vi.fn(),
      update: vi.fn(),
      embeddingPreflight: vi.fn(),
    },
  };
});

vi.mock('@/api/modules/control', async () => {
  const actual = await vi.importActual<typeof import('@/api/modules/control')>('@/api/modules/control');
  return {
    ...actual,
    getControlSettings: vi.fn(),
    updateControlSettings: vi.fn(),
  };
});

vi.mock('@/api/modules/memory', async () => {
  const actual = await vi.importActual<typeof import('@/api/modules/memory')>('@/api/modules/memory');
  return {
    ...actual,
    default: {
      ...actual.default,
      getEmbeddingVectorStatus: vi.fn(),
    },
  };
});

vi.mock('@/api/modules/memoryPortability', async () => {
  const actual = await vi.importActual<typeof import('@/api/modules/memoryPortability')>(
    '@/api/modules/memoryPortability',
  );
  return {
    ...actual,
    memoryPortabilityApi: {
      createBackup: vi.fn(),
      createExport: vi.fn(),
      inspectRestore: vi.fn(),
      confirmRestore: vi.fn(),
      discardRestoreCandidate: vi.fn(),
      getActiveOperation: vi.fn(),
      getLatestOperation: vi.fn(),
      getOperation: vi.fn(),
    },
  };
});

vi.mock('@/api/modules/sources', () => ({
  sourcesApi: {
    getStatus: vi.fn(),
    requestSync: vi.fn(),
    requestStateFlush: vi.fn(),
    requestAuthorization: vi.fn(),
  },
}));

vi.mock('@/api/modules/plugins', async () => {
  const actual = await vi.importActual<typeof import('@/api/modules/plugins')>('@/api/modules/plugins');
  return {
    ...actual,
    pluginsApi: {
      ...actual.pluginsApi,
      list: vi.fn(),
      rescan: vi.fn(),
      reload: vi.fn(),
      getSettingsResource: vi.fn(),
      getRegistry: vi.fn(),
      getInstallPlan: vi.fn(),
      installFromRegistryWithProgress: vi.fn(),
      listConnections: vi.fn(),
      getConnection: vi.fn(),
      updateConnection: vi.fn(),
      startSettingsAction: vi.fn(),
      pollSettingsAction: vi.fn(),
      cancelSettingsAction: vi.fn(),
    },
  };
});

vi.mock('@/api/modules/tools', async () => {
  const actual = await vi.importActual<typeof import('@/api/modules/tools')>('@/api/modules/tools');
  return {
    ...actual,
    toolsApi: {
      ...actual.toolsApi,
      listWithConfig: vi.fn(),
      updateToolConfig: vi.fn(),
    },
  };
});

vi.mock('@/api/modules/skills', async () => {
  const actual = await vi.importActual<typeof import('@/api/modules/skills')>('@/api/modules/skills');
  return {
    ...actual,
    skillsApi: {
      ...actual.skillsApi,
      list: vi.fn(),
    },
  };
});

const timelineSourceFixture = {
  connection_id: 'photo-account', connection_display_name: 'Photo Account', connection_revision: 4,
  source_name: 'photo_library',
  plugin_id: 'photo-library',
  contribution_id: 'timeline.photo_library',
  display_name: 'Photo Library',
  description: 'Photo assets referenced from a local library path.',
  fields: [
    {
      key: 'sources.photo_library.enabled',
      type: 'switch',
      label: 'Enabled',
      description: 'Whether this source is active.',
      default: true,
      required: false,
      options: [],
      section: 'general',
      surface: 'timeline',
      order: 10,
    },
    {
      key: 'sources.photo_library.sync_interval_minutes',
      type: 'number',
      label: 'Sync Interval (minutes)',
      description: 'Polling interval for interval-based sources.',
      default: 60,
      required: false,
      options: [],
      section: 'general',
      surface: 'timeline',
      order: 30,
    },
    {
      key: 'sources.photo_library.source_path',
      type: 'path',
      label: 'Source Path',
      description: 'Optional local path or root directory for this source.',
      default: '',
      required: false,
      options: [],
      section: 'storage',
      surface: 'timeline',
      order: 45,
    },
  ],
  current_settings: {
    'sources.photo_library.enabled': true,
    'sources.photo_library.sync_interval_minutes': 60,
    'sources.photo_library.source_path': '/tmp/photo-library',
  },
  enabled: true,
  sync_mode: 'interval',
  sync_interval_minutes: 60,
  storage_mode: 'external_reference',
  source_path: '/tmp/photo-library',
  fetch_page_content: false,
  edge_whitelist: ['CAPTURED', 'RELATED_TO'],
  supports_pull_sync: false,
  supports_state_flush: false,
  running: false,
  last_run_at: '2026-03-11T08:58:00Z',
  last_result_count: 4,
  last_raw_result_count: 7,
  last_error: null,
  last_success: null,
  last_sync_at: '2026-03-11T09:00:00Z',
  next_run_at: '2026-03-11T09:30:00Z',
  scheduler_job_id: 'timeline-photo-library',
  runtime_base_dir: '/tmp/magi-runtime',
};

const chromeTimelineSourceFixture = {
  connection_id: 'chrome-account', connection_display_name: 'Chrome Account', connection_revision: 4,
  source_name: 'chrome_history',
  plugin_id: 'chrome-history',
  contribution_id: 'timeline.chrome_history',
  display_name: 'Chrome History',
  description: 'Local Google Chrome browsing history ingested into the user timeline.',
  fields: [
    {
      key: 'sources.chrome_history.enabled',
      type: 'switch',
      label: 'Enabled',
      description: 'Whether this source is active.',
      default: false,
      required: false,
      options: [],
      section: 'general',
      surface: 'timeline',
      order: 10,
    },
    {
      key: 'sources.chrome_history.sync_interval_minutes',
      type: 'number',
      label: 'Sync Interval (minutes)',
      description: 'Polling interval for interval-based sources.',
      default: 30,
      required: false,
      options: [],
      section: 'general',
      surface: 'timeline',
      order: 30,
      depends_on_key: 'sources.chrome_history.sync_mode',
      depends_on_values: ['interval'],
    },
  ],
  current_settings: {
    'sources.chrome_history.enabled': false,
    'sources.chrome_history.sync_mode': 'manual',
    'sources.chrome_history.sync_interval_minutes': 30,
    'sources.chrome_history.initial_sync_configured': false,
    'sources.chrome_history.initial_sync_policy': 'lookback_days',
    'sources.chrome_history.initial_sync_lookback_days': 7,
  },
  enabled: false,
  sync_mode: 'manual',
  sync_interval_minutes: 30,
  storage_mode: 'managed',
  source_path: '',
  fetch_page_content: false,
  edge_whitelist: ['VISITED', 'VIEWED'],
  supports_pull_sync: true,
  supports_state_flush: false,
  activation_required: true,
  activation_flow: {
    title: 'Enable Chrome History',
    description: 'Choose how the first sync should seed the timeline.',
    confirm_label: 'Enable source',
    cancel_label: 'Not now',
    enabled_key: 'sources.chrome_history.enabled',
    configured_key: 'sources.chrome_history.initial_sync_configured',
    fields: [
      {
        key: 'sources.chrome_history.initial_sync_policy',
        type: 'select',
        label: 'First Sync Scope',
        description: 'Decide how much history should be imported the first time.',
        default: 'lookback_days',
        required: false,
        options: [
          { label: 'Sync full history', value: 'full' },
          { label: 'Sync recent days', value: 'lookback_days' },
          { label: 'Only new records from now on', value: 'from_now' },
        ],
        section: 'activation',
        surface: 'timeline',
        order: 10,
      },
      {
        key: 'sources.chrome_history.initial_sync_lookback_days',
        type: 'number',
        label: 'Recent Days',
        description: 'Used when the first-sync scope is set to recent days.',
        default: 7,
        required: false,
        options: [],
        section: 'activation',
        surface: 'timeline',
        order: 20,
        depends_on_key: 'sources.chrome_history.initial_sync_policy',
        depends_on_values: ['lookback_days'],
      },
    ],
  },
  last_error: null,
  last_success: null,
  last_sync_at: null,
  last_run_at: null,
  running: false,
  last_result_count: 0,
  last_raw_result_count: 0,
  next_run_at: null,
  scheduler_job_id: null,
  runtime_base_dir: '/tmp/magi-runtime',
};

const pluginsListFixture = {
  plugins: [
    {
      manifest: {
        protocol_version: 2, min_sdk_version: '0.2.0', execution_mode: 'restricted_process',
        settings_fields: timelineSourceFixture.fields, settings_actions: [], settings_resources: [], settings_ui_blocks: [],
        plugin_id: 'photo-library',
        name: 'Photo Library',
        version: '1.0.0',
        description: 'Photo library plugin',
        author: 'Magi Team',
        official: true,
        contribution_types: ['source'],
        source: 'external',
        plugin_dir: '/tmp/plugins/photo-library',
        manifest_path: '/tmp/plugins/photo-library/plugin.toml',
        capabilities: [],
      },
      enabled: true,
      trusted: true,
      loaded: true,
      healthy: true,
      last_error: null,
      current_settings: {
        sources: {
          photo_library: {
            enabled: true,
            sync_interval_minutes: 60,
            source_path: '/tmp/photo-library',
          },
        },
      },
      contributions: [
        {
          plugin_id: 'photo-library',
          contribution_id: 'timeline.photo_library',
          contribution_type: 'source',
          display_name: 'Photo Library',
          description: 'Photo assets referenced from a local library path.',
          surface: 'timeline',
          fields: [],
          metadata: { domain: 'timeline' },
        },
      ],
    },
    {
      manifest: {
        protocol_version: 2, min_sdk_version: '0.2.0', execution_mode: 'restricted_process',
        settings_fields: chromeTimelineSourceFixture.fields, settings_actions: [], settings_resources: [], settings_ui_blocks: [],
        plugin_id: 'chrome-history',
        name: 'Chrome History',
        version: '1.0.0',
        description: 'Chrome history plugin',
        author: 'Magi Team',
        official: true,
        contribution_types: ['source'],
        source: 'external',
        plugin_dir: '/tmp/plugins/chrome-history',
        manifest_path: '/tmp/plugins/chrome-history/plugin.toml',
      },
      enabled: true,
      trusted: true,
      loaded: true,
      healthy: true,
      last_error: null,
      current_settings: {
        sources: {
          chrome_history: {
            enabled: false,
            initial_sync_configured: false,
            initial_sync_policy: 'lookback_days',
            initial_sync_lookback_days: 7,
          },
        },
      },
      contributions: [
        {
          plugin_id: 'chrome-history',
          contribution_id: 'timeline.chrome_history',
          contribution_type: 'source',
          display_name: 'Chrome History',
          description: 'Local Google Chrome browsing history ingested into the user timeline.',
          surface: 'timeline',
          fields: [],
          metadata: { domain: 'timeline' },
        },
      ],
    },
  ],
  total: 2,
};

const toolsFixture: import('@/api/modules/tools').ToolsListResponse = {
  tools: [
    {
      revision: 'a'.repeat(64),
      configurable: true,
      name: 'weather',
      display_name: 'Weather',
      description: 'Weather tool',
      category: 'builtin',
      version: '1.0.0',
      enabled: true,
      is_ready: true,
      is_multi_provider: false,
      providers: [],
      config_specs: [
        {
          path: 'default_provider',
          type: 'string',
          description: 'Default weather provider',
          sensitive: false,
          read_only: false,
          required: true,
          enum: ['openmeteo', 'qweather'],
          is_template: false,
        },
      ],
      current_values: {
        default_provider: 'openmeteo',
      },
    },
    {
      revision: 'a'.repeat(64),
      configurable: true,
      name: 'web-search',
      display_name: 'Web Search',
      description: 'Web search tool',
      category: 'builtin',
      version: '1.0.0',
      enabled: true,
      is_ready: true,
      is_multi_provider: false,
      providers: [],
      config_specs: [],
      current_values: {
        query: '',
      },
    },
    {
      revision: 'a'.repeat(64),
      configurable: true,
      name: 'web-fetch',
      display_name: 'Web Fetch',
      description: 'Web fetch tool',
      category: 'builtin',
      version: '1.0.0',
      enabled: true,
      is_ready: true,
      is_multi_provider: false,
      providers: [],
      config_specs: [],
      current_values: {
        allow_rfc2544_benchmark_range: true,
        allow_private_network: false,
        private_network_allowlist: [],
      },
    },
    {
      revision: 'a'.repeat(64),
      configurable: true,
      name: 'browser-automation',
      display_name: 'Browser Automation',
      description: 'Plugin-provided browser automation tool',
      category: 'external',
      version: '1.0.0',
      enabled: true,
      is_ready: true,
      is_multi_provider: false,
      providers: [],
      config_specs: [],
      current_values: {},
    },
  ],
  total: 4,
};

const skillsFixture = [
  {
    name: 'browser',
    description: 'Browser automation skill',
    user_invocable: true,
    tags: [],
    directory: '/tmp/browser',
  },
];

describe('settings page draft saving', () => {
  beforeEach(() => {
    useChatShellStore.setState({ activePanel: 'none', settingsNavigationIntent: null });
    useDesktopPreferencesStore.setState({ autoStartSyncFailed: false });
    vi.clearAllMocks();
    vi.spyOn(XMLHttpRequest.prototype, 'open');
    llmFormMock.mockReset();
    llmFormAutoChangeRef.current = null;
    changeLanguageMock.mockResolvedValue(undefined);
    document.documentElement.lang = 'zh-CN';
    syncCloseToTrayPreferenceMock.mockReset();
    syncAutoStartPreferenceMock.mockReset();
    syncStartMinimizedPreferenceMock.mockReset();
    requestDesktopNotificationPermissionMock.mockResolvedValue(true);
    pickDirectoryMock.mockReset();
    pickDirectoryMock.mockResolvedValue(undefined);
    pickMemoryBackupFileMock.mockReset();
    pickMemoryBackupFileMock.mockResolvedValue(undefined);
    openExternalUrlMock.mockReset();
    openExternalUrlMock.mockResolvedValue(undefined);

    vi.mocked(asrApi.models).mockResolvedValue([]);
    vi.mocked(ttsApi.settings).mockResolvedValue(ttsConfiguration('missing', false));
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: structuredClone(DEFAULT_SYSTEM_CONFIG),
    } as any);
    vi.mocked(configApi.getTemplate).mockReset();
    vi.mocked(configApi.update).mockImplementation(async (nextConfig: any) => ({
      success: true,
      data: structuredClone(nextConfig),
    }) as any);
    vi.mocked(getControlSettings).mockResolvedValue({
      revision: 'a'.repeat(64),
      permission_mode: 'high_only',
      plan_approval_required: false,
    });
    vi.mocked(updateControlSettings).mockImplementation(async (nextSettings) => ({
      revision: 'b'.repeat(64),
      permission_mode: nextSettings.permission_mode ?? 'high_only',
      plan_approval_required: nextSettings.plan_approval_required ?? false,
    }));
    vi.mocked(memoryApi.getEmbeddingVectorStatus).mockResolvedValue({
      configuration: { mode: 'off', l1_enabled: true, remote_model: null },
      ready_counts: {
        l1: 0,
        l2_entities: 0,
        l2_edges: 0,
        l3: 0,
        l4: 0,
      },
      ready_total: 0,
      active_identities: {
        l1: null,
        l2_entities: null,
        l2_edges: null,
        l3: null,
        l4: null,
      },
      latest_job: null,
    });
    vi.mocked(memoryPortabilityApi.getActiveOperation).mockResolvedValue(null);
    vi.mocked(memoryPortabilityApi.getLatestOperation).mockResolvedValue(null);
    vi.mocked(memoryPortabilityApi.discardRestoreCandidate).mockResolvedValue(undefined);
    vi.mocked(configApi.embeddingPreflight).mockResolvedValue({
      severity: 'none',
      requires_rebuild: false,
      ready_total: 0,
      warnings: [],
      current: null,
      proposed: null,
    } as any);
    vi.mocked(sourcesApi.getStatus).mockResolvedValue({
      sources: [chromeTimelineSourceFixture, timelineSourceFixture],
    } as any);
    vi.mocked(sourcesApi.requestSync).mockResolvedValue({
      queued: true,
      source_name: 'photo_library',
    } as any);
    vi.mocked(sourcesApi.requestStateFlush).mockResolvedValue({
      queued: true,
      source_name: 'screen_time',
    } as any);
    vi.mocked(sourcesApi.requestAuthorization).mockResolvedValue({
      authorized: true,
      granted_types: ['steps'],
      denied_types: [],
      requested_types: ['steps'],
    } as any);
    vi.mocked(pluginsApi.list).mockResolvedValue(pluginsListFixture as any);
    vi.mocked(pluginsApi.getRegistry).mockResolvedValue({ plugins: [], total: 0 } as any);
    vi.mocked(pluginsApi.installFromRegistryWithProgress).mockResolvedValue({} as any);
    vi.mocked(pluginsApi.rescan).mockResolvedValue(pluginsListFixture as any);
    vi.mocked(pluginsApi.reload).mockImplementation(async (pluginId: string) =>
      (pluginsListFixture.plugins.find((plugin) => plugin.manifest.plugin_id === pluginId) ?? pluginsListFixture.plugins[0]) as any
    );
    vi.mocked(pluginsApi.listConnections).mockResolvedValue([]);
    vi.mocked(pluginsApi.getConnection).mockImplementation(async (pluginId, connectionId) => ({
      plugin_id: pluginId, connection_id: connectionId, display_name: 'Account', enabled: true,
      settings: {}, credential_refs: {}, readiness: [], revision: 4,
    }));
    vi.mocked(pluginsApi.updateConnection).mockImplementation(async (pluginId, connectionId, input) => ({
      plugin_id: pluginId, connection_id: connectionId, display_name: 'Account', enabled: input.enabled ?? true,
      settings: input.settings ?? {}, credential_refs: {}, readiness: [], revision: input.expected_revision + 1,
    }));
    vi.mocked(pluginsApi.startSettingsAction).mockResolvedValue({
      status: 'succeeded',
      message: 'connected',
      data: {},
      settings_updates: {},
    } as any);
    vi.mocked(pluginsApi.pollSettingsAction).mockResolvedValue({
      status: 'succeeded',
      message: 'connected',
      data: {},
      settings_updates: {},
    } as any);
    vi.mocked(pluginsApi.cancelSettingsAction).mockResolvedValue({
      status: 'cancelled',
      message: 'cancelled',
      data: {},
      settings_updates: {},
    } as any);
    vi.mocked(skillsApi.list).mockResolvedValue(skillsFixture as any);
    vi.mocked(toolsApi.listWithConfig).mockResolvedValue(toolsFixture as any);
    vi.mocked(toolsApi.updateToolConfig).mockImplementation(async (name, updates) => {
      const tool = structuredClone(toolsFixture.tools.find(tool => tool.name === name)!);
      Object.assign(tool.current_values, updates.updates);
      tool.enabled = updates.enabled ?? tool.enabled;
      return tool;
    });
  });

  it('offers a system retry without unsaved edits or an extra configuration write', async () => {
    useDesktopPreferencesStore.setState({ autoStartSyncFailed: true });
    syncAutoStartPreferenceMock.mockImplementationOnce(async () => {
      useDesktopPreferencesStore.setState({ autoStartSyncFailed: false });
    });
    const user = userEvent.setup();
    render(<SettingsPage />);
    const retry = await screen.findByRole('button', { name: 'settings.retrySystemSettings' });
    expect(retry).toBeEnabled();
    expect(screen.getByRole('alert')).toHaveTextContent('settings.autoStartSyncFailed');
    await user.click(retry);
    await waitFor(() => expect(screen.getByRole('button', { name: 'settings.actions.save' })).toBeDisabled());
    expect(configApi.update).not.toHaveBeenCalled();
    expect(syncAutoStartPreferenceMock).toHaveBeenCalledOnce();
  });

  afterEach(() => {
    expect(XMLHttpRequest.prototype.open).not.toHaveBeenCalled();
    vi.restoreAllMocks();
  });

  it('aligns the settings header and footer with the section body', async () => {
    render(<SettingsPage />);

    await screen.findByRole('button', { name: 'settings.tabs.preferences' });

    expect(screen.getByTestId('settings-main-header')).toHaveClass('px-5');
    expect(screen.getByTestId('settings-main-header')).not.toHaveClass('px-10');
    expect(screen.getByTestId('settings-main-footer')).toHaveClass('px-5');
    expect(screen.getByTestId('settings-main-footer')).not.toHaveClass('px-10');
  });

  it('splits general settings into focused sub-sections', async () => {
    const user = userEvent.setup();
    render(<SettingsPage />);

    const general = await screen.findByRole('button', { name: 'settings.tabs.preferences' });
    expect(general).toHaveAttribute('aria-expanded', 'true');
    for (const section of ['appearance', 'desktop', 'connections', 'network', 'about']) {
      expect(screen.getByRole('button', { name: `settings.tabs.${section}` })).toBeInTheDocument();
    }
    expect(screen.queryByRole('button', { name: 'settings.tabs.diagnostics' })).not.toBeInTheDocument();
    expect(screen.queryByTestId('settings-developer-nav-section')).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'settings.tabs.appearance' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.tabs.desktop' }));
    expect(screen.getByRole('heading', { name: 'settings.tabs.desktop' })).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: 'settings.closeToTrayLabel' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'settings.fields.language' })).not.toBeInTheDocument();
    expect(screen.queryByText('settings.updates.currentVersionLabel')).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'connections.notifications.title' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'connections.delivery.title' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.tabs.connections' }));
    expect(screen.getByRole('heading', { name: 'connections.access.title' })).toBeInTheDocument();
    expect(screen.queryByTestId('settings-main-footer')).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'connections.notifications.title' })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'connections.delivery.title' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.tabs.network' }));
    expect(screen.getByRole('button', { name: 'settings.fields.networkProxy' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.tabs.appearance' }));
    await user.click(screen.getByRole('switch', { name: 'settings.developerMode.label' }));
    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));
    await user.click(await screen.findByRole('button', { name: 'settings.tabs.systemDiagnostics' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.diagnostics' }));
    expect(screen.getByRole('switch', { name: 'settings.diagnostics.fullContentLoggingLabel' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'connections.delivery.title' })).toBeInTheDocument();
    await user.click(screen.getByRole('switch', { name: 'settings.diagnostics.fullContentLoggingLabel' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.connections' }));
    expect(screen.getByTestId('settings-main-footer')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'settings.actions.save' })).toBeEnabled();

    await user.click(screen.getByRole('button', { name: 'settings.tabs.about' }));
    expect(screen.getByRole('heading', { name: 'settings.tabs.about' })).toBeInTheDocument();
    expect(screen.getByText('settings.updates.currentVersionLabel')).toBeInTheDocument();
    expect(screen.queryByRole('switch', { name: 'settings.closeToTrayLabel' })).not.toBeInTheDocument();
  });

  it('centralizes speech models while retaining voice drafts across model navigation', async () => {
    const user = userEvent.setup();
    render(<SettingsPage />);
    await user.click(await screen.findByRole('button', { name: 'settings.tabs.llm' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.speech' }));
    expect(screen.getByRole('heading', { name: 'settings.tabs.speech' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'settings.audio.title' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'asr.mode' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('switch', { name: 'asr.enabled' }));

    await user.click(screen.getByRole('button', { name: 'voiceSettings.configureRecognition' }));
    expect(screen.getByRole('button', { name: 'settings.tabs.llm' })).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('heading', { name: 'settings.tabs.llmModels' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'settings.modelSetup.categories.asr' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('button', { name: 'settings.tabs.llmModels' })).toHaveAttribute('aria-current', 'page');
    expect(screen.queryByRole('button', { name: 'settings.tabs.asr' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'asr.mode' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'settings.audio.title' })).not.toBeInTheDocument();
    expect(screen.queryByRole('switch', { name: 'asr.enabled' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'asr.mode' }));
    await user.click(screen.getByRole('button', { name: 'asr.remote' }));
    await user.click(screen.getByRole('button', { name: 'asr.addProvider' }));
    expect(screen.getByRole('heading', { name: 'settings.tabs.llmProviders' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.tabs.llmModels' }));
    await user.click(screen.getByRole('tab', { name: 'settings.modelSetup.categories.tts' }));
    expect(await screen.findByRole('button', { name: 'tts.model' })).toBeInTheDocument();
    expect(screen.queryByTestId('settings-main-footer')).not.toBeInTheDocument();
    await user.click(screen.getByRole('tab', { name: 'settings.modelSetup.categories.asr' }));
    expect(screen.getByRole('button', { name: 'asr.mode' })).toHaveTextContent('asr.remote');
    await user.click(screen.getByRole('button', { name: 'settings.tabs.speech' }));
    expect(screen.getByRole('switch', { name: 'asr.enabled' })).toHaveAttribute('aria-checked', 'true');
    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));
    await waitFor(() => expect(configApi.update).toHaveBeenCalled());
    expect(vi.mocked(configApi.update).mock.calls[0]?.[0]).toMatchObject({ speech: { asr: { enabled: true, mode: 'remote' } } });
  });

  it.each(['asr', 'tts'])('opens direct %s links within model selection', async (section) => {
    window.history.replaceState(null, '', `?section=${section}`);
    try {
      render(<SettingsPage />);
      expect(await screen.findByRole('button', { name: 'settings.tabs.llm' })).toHaveAttribute('aria-expanded', 'true');
      expect(screen.getByRole('button', { name: 'settings.tabs.llmModels' })).toHaveAttribute('aria-current', 'page');
      expect(screen.getByRole('heading', { name: 'settings.tabs.llmModels' })).toBeInTheDocument();
      expect(screen.getByRole('tab', { name: `settings.modelSetup.categories.${section}` })).toHaveAttribute('aria-selected', 'true');
      expect(await screen.findByRole('button', { name: section === 'tts' ? 'tts.model' : 'asr.mode' })).toBeInTheDocument();
    } finally {
      window.history.replaceState(null, '', '/');
    }
  });

  it('switches model categories by keyboard without losing the active navigation or focus', async () => {
    const user = userEvent.setup();
    window.history.replaceState(null, '', '?section=llmModels');
    try {
      render(<SettingsPage />);
      const categories = await screen.findByRole('tablist', { name: 'settings.modelSetup.categoriesLabel' });
      await user.click(within(categories).getByRole('tab', { name: 'settings.modelSetup.categories.llmModels' }));
      await user.keyboard('{ArrowRight}');
      expect(within(categories).getByRole('tab', { name: 'settings.modelSetup.categories.asr' })).toHaveFocus();
      expect(screen.getByRole('button', { name: 'asr.mode' })).toBeInTheDocument();
      await user.keyboard('{ArrowRight}');
      expect(within(categories).getByRole('tab', { name: 'settings.modelSetup.categories.tts' })).toHaveFocus();
      expect(await screen.findByRole('button', { name: 'tts.model' })).toBeInTheDocument();
      expect(screen.getByRole('button', { name: 'settings.tabs.llmModels' })).toHaveAttribute('aria-current', 'page');
      expect(screen.queryByTestId('settings-main-footer')).not.toBeInTheDocument();
      await user.keyboard('{ArrowLeft}');
      expect(screen.getByTestId('settings-main-footer')).toBeInTheDocument();
    } finally {
      window.history.replaceState(null, '', '/');
    }
  });

  it('shows a retryable error instead of editable defaults when configuration cannot load', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockRejectedValueOnce(new Error('Sidecar unavailable'));
    render(<SettingsPage />);
    expect(await screen.findByRole('alert')).toHaveTextContent('settings.loadFailed');
    expect(screen.queryByRole('button', { name: 'settings.actions.save' })).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'settings.actions.retry' }));
    await screen.findByRole('button', { name: 'settings.tabs.preferences' });
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('preserves changes after an explicit save rejection and permits retry', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.update).mockResolvedValueOnce({ success: false, message: 'Rejected' });
    render(<SettingsPage />);
    pickDirectoryMock.mockResolvedValue('/center/workspace');
    await user.click(await screen.findByRole('button', { name: 'settings.tabs.companion' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.conversation' }));
    await user.click(await screen.findByRole('button', { name: 'settings.actions.chooseDirectory' }));
    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));
    await waitFor(() => expect(configApi.update).toHaveBeenCalledTimes(1));
    expect(screen.getByText('settings.pendingChanges')).toBeInTheDocument();
    expect(changeLanguageMock).not.toHaveBeenCalled();
    expect(syncCloseToTrayPreferenceMock).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));
    await waitFor(() => expect(configApi.update).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(screen.queryByText('settings.pendingChanges')).not.toBeInTheDocument());
  });

  it('shares the selection page language draft with conversation settings without saving a persona', async () => {
    const user = userEvent.setup();
    render(<SettingsPage />);
    await user.click(await screen.findByRole('button', { name: 'settings.tabs.companion' }));
    const openSelection = () => user.click(screen.getByRole('button', { name: 'settings.tabs.personalitySelection' }));
    await openSelection();
    const header = within(screen.getByTestId('settings-main-header'));
    expect(header.getByRole('radio', { name: 'chatLanguage.auto' })).toBeChecked();
    expect(screen.queryByTestId('settings-main-footer')).not.toBeInTheDocument();
    await user.click(header.getByRole('radio', { name: 'chatLanguage.zh' }));
    await user.click(screen.getByRole('button', { name: 'chatLanguage.discardSettings' }));
    expect(header.getByRole('radio', { name: 'chatLanguage.auto' })).toBeChecked();
    await user.click(header.getByRole('radio', { name: 'chatLanguage.en' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.conversation' }));
    expect(screen.getByRole('radio', { name: 'chatLanguage.en' })).toBeChecked();
    await openSelection();
    expect(configApi.update).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button', { name: 'chatLanguage.saveSettings' }));
    await waitFor(() => expect(screen.queryByTestId('settings-main-footer')).not.toBeInTheDocument());
    expect(configApi.update).toHaveBeenCalledTimes(1);
    expect(configApi.update).toHaveBeenCalledWith(expect.objectContaining({
      preferences: expect.objectContaining({ communication_language: 'en' }),
    }));
  });

  it('publishes a persona display refresh only after the chat language save succeeds', async () => {
    const user = userEvent.setup();
    const changed = vi.fn();
    window.addEventListener(APP_EVENTS.CENTER_STATE_CHANGED, changed);
    try {
      render(<SettingsPage />);
      await user.click(await screen.findByRole('button', { name: 'settings.tabs.companion' }));
      await user.click(screen.getByRole('button', { name: 'settings.tabs.conversation' }));
      const group = await screen.findByRole('radiogroup', { name: 'chatLanguage.label' });
      expect(within(group).getByRole('radio', { name: 'chatLanguage.auto' })).toBeChecked();
      await user.click(within(group).getByRole('radio', { name: 'chatLanguage.en' }));
      expect(configApi.update).not.toHaveBeenCalled();
      vi.mocked(configApi.update).mockRejectedValueOnce(new Error('offline'));
      await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));
      await waitFor(() => expect(configApi.update).toHaveBeenCalledTimes(1));
      expect(changed).not.toHaveBeenCalled();
      expect(within(group).getByRole('radio', { name: 'chatLanguage.en' })).toBeChecked();
      await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));
      await waitFor(() => expect(changed).toHaveBeenCalledWith(expect.objectContaining({
        detail: { resource: 'personas' },
      })));
      expect(configApi.update).toHaveBeenLastCalledWith(expect.objectContaining({
        preferences: expect.objectContaining({ language: 'zh', communication_language: 'en' }),
      }));
      expect(changeLanguageMock).not.toHaveBeenCalled();
      expect(screen.queryByText('settings.pendingChanges')).not.toBeInTheDocument();
    } finally {
      window.removeEventListener(APP_EVENTS.CENTER_STATE_CHANGED, changed);
    }
  });

  it('saves interface language on the device without center writes', async () => {
    const user = userEvent.setup();
    render(<SettingsPage />);

    await screen.findByRole('button', { name: 'settings.tabs.preferences' });
    await user.click(screen.getByRole('button', { name: 'settings.fields.language' }));
    await user.click(await screen.findByRole('button', { name: 'language.en' }));

    expect(configApi.update).not.toHaveBeenCalled();
    expect(screen.getByText('settings.pendingChanges')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));

    await waitFor(() => expect(changeLanguageMock).toHaveBeenCalledWith('en'));
    expect(document.documentElement.lang).toBe('en');
    expect(configApi.update).not.toHaveBeenCalled();
    expect(configApi.embeddingPreflight).not.toHaveBeenCalled();
  });

  it('does not apply interface language before save', async () => {
    const user = userEvent.setup();
    render(<SettingsPage />);

    await screen.findByRole('button', { name: 'settings.tabs.preferences' });
    await user.click(screen.getByRole('button', { name: 'settings.fields.language' }));
    await user.click(await screen.findByRole('button', { name: 'language.en' }));

    expect(document.documentElement.lang).toBe('zh-CN');
    expect(changeLanguageMock).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'settings.actions.save' })).toBeEnabled();
    expect(screen.getByText('settings.pendingChanges')).toBeInTheDocument();
  });

  it('keeps unsaved theme changes dirty without reloading config', async () => {
    const user = userEvent.setup();
    render(<SettingsPage />);

    await screen.findByRole('button', { name: 'settings.tabs.preferences' });
    expect(configApi.get).toHaveBeenCalledTimes(1);

    await user.click(screen.getByRole('button', { name: 'settings.fields.theme' }));
    await user.click(await screen.findByRole('button', { name: 'settings.theme.dark' }));

    expect(screen.getByRole('button', { name: 'settings.actions.save' })).toBeEnabled();
    expect(screen.getByText('settings.pendingChanges')).toBeInTheDocument();
    expect(configApi.get).toHaveBeenCalledTimes(1);
  });

  it('requires an app dialog confirmation for strong embedding preflight warnings', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.embeddingPreflight).mockResolvedValue({
      severity: 'strong',
      requires_rebuild: true,
      ready_total: 42,
      warnings: [{ layer: 'l1' }],
      current: null,
      proposed: null,
    } as any);

    const config = structuredClone(DEFAULT_SYSTEM_CONFIG);
    config.preferences.developer_mode = true;
    vi.mocked(configApi.get).mockResolvedValue({ success: true, message: 'OK', data: config });
    render(<SettingsPage />);

    pickDirectoryMock.mockResolvedValue('/center/workspace');
    await user.click(await screen.findByRole('button', { name: 'settings.tabs.companion' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.conversation' }));
    await user.click(await screen.findByRole('button', { name: 'settings.actions.chooseDirectory' }));

    await user.click(screen.getByRole('button', { name: 'settings.tabs.memoryEngine' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.memoryEvents' }));
    await user.click(await screen.findByRole('switch', { name: 'settings.memory.fields.enable_l1.label' }));

    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));

    expect(await screen.findByText('settings.memory.vector.preflightStrongTitle')).toBeInTheDocument();
    expect(configApi.update).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'settings.memory.vector.preflightStrongCancel' }));

    await waitFor(() =>
      expect(screen.queryByText('settings.memory.vector.preflightStrongTitle')).not.toBeInTheDocument()
    );
    expect(configApi.update).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));
    expect(await screen.findByText('settings.memory.vector.preflightStrongTitle')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'settings.memory.vector.preflightStrongSave' }));

    await waitFor(() =>
      expect(configApi.update).toHaveBeenCalledWith(
        expect.objectContaining({
          preferences: expect.objectContaining({ default_chat_workspace_path: '/center/workspace' }),
        })
      )
    );
  });

  it('renders the close-to-tray preference as enabled by default and saves changes', async () => {
    const user = userEvent.setup();
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.desktop' }));
    const closeToTraySwitch = await screen.findByRole('switch', { name: 'settings.closeToTrayLabel' });
    expect(closeToTraySwitch).toHaveAttribute('data-state', 'checked');

    await user.click(closeToTraySwitch);
    expect(closeToTraySwitch).toHaveAttribute('data-state', 'unchecked');

    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));

    await waitFor(() => expect(readDevicePreferences().close_to_tray_enabled).toBe(false));
    expect(configApi.update).not.toHaveBeenCalled();
    expect(syncCloseToTrayPreferenceMock).toHaveBeenCalledWith(false);
  });

  it('saves desktop notification preferences', async () => {
    const user = userEvent.setup();
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.desktop' }));
    const notificationsSwitch = await screen.findByRole('switch', { name: 'settings.desktopNotificationsLabel' });
    const previewsSwitch = await screen.findByRole('switch', { name: 'settings.desktopNotificationPreviewsLabel' });

    expect(notificationsSwitch).toHaveAttribute('data-state', 'checked');
    expect(previewsSwitch).toHaveAttribute('data-state', 'checked');

    await user.click(notificationsSwitch);
    await user.click(previewsSwitch);
    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));

    await waitFor(() => expect(readDevicePreferences()).toMatchObject({
      desktop_notifications_enabled: false,
      desktop_notification_previews_enabled: false,
    }));
    expect(configApi.update).not.toHaveBeenCalled();
    expect(requestDesktopNotificationPermissionMock).not.toHaveBeenCalled();
  });

  it('keeps full conversation diagnostics disabled by default and saves changes', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          developer_mode: true,
        },
      },
    } as any);
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.systemDiagnostics' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.diagnostics' }));
    const diagnosticsSwitch = await screen.findByRole('switch', {
      name: 'settings.diagnostics.fullContentLoggingLabel',
    });
    expect(diagnosticsSwitch).toHaveAttribute('data-state', 'unchecked');

    await user.click(diagnosticsSwitch);
    expect(diagnosticsSwitch).toHaveAttribute('data-state', 'checked');
    expect(configApi.update).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));

    await waitFor(() =>
      expect(configApi.update).toHaveBeenCalledWith(
        expect.objectContaining({
          diagnostics: {
            full_content_logging_enabled: true,
          },
        })
      )
    );
  });

  it('restores the saved diagnostic logging preference', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          developer_mode: true,
        },
        diagnostics: {
          full_content_logging_enabled: true,
        },
      },
    } as any);

    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.systemDiagnostics' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.diagnostics' }));
    const diagnosticsSwitch = await screen.findByRole('switch', {
      name: 'settings.diagnostics.fullContentLoggingLabel',
    });
    expect(diagnosticsSwitch).toHaveAttribute('data-state', 'checked');
  });

  it('saves proxy credentials from network proxy settings', async () => {
    const user = userEvent.setup();
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.network' }));
    await user.click(screen.getByRole('button', { name: 'settings.fields.networkProxy' }));
    await user.click(await screen.findByRole('button', { name: 'HTTP' }));

    await user.clear(screen.getByLabelText('settings.fields.proxyHost'));
    await user.type(screen.getByLabelText('settings.fields.proxyHost'), 'proxy.example.test');
    await user.type(screen.getByLabelText('settings.fields.proxyUsername'), 'magi-user');
    await user.type(screen.getByLabelText('settings.fields.proxyPassword'), 'secret-pass');

    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));

    await waitFor(() =>
      expect(configApi.update).toHaveBeenCalledWith(
        expect.objectContaining({
          network: expect.objectContaining({
            enabled: true,
            proxy_type: 'http',
            host: 'proxy.example.test',
            port: 7890,
            username: 'magi-user',
            password: 'secret-pass',
          }),
        })
      )
    );
  });

  it('does not expose a duplicate timeline sources section in settings', async () => {
    render(<SettingsPage />);
    await screen.findByRole('button', { name: 'settings.tabs.preferences' });
    expect(screen.queryByRole('button', { name: 'settings.tabs.timeline' })).not.toBeInTheDocument();
  });

  it('retains a tool draft when persistence cannot be confirmed', async () => {
    const user = userEvent.setup();
    vi.mocked(toolsApi.updateToolConfig).mockRejectedValueOnce(new Error('Readback failed'));
    render(<SettingsPage />);
    await user.click(await screen.findByRole('button', { name: 'settings.tabs.network' }));
    const control = await screen.findByRole('switch', { name: 'settings.fakeIpCompatibility' });
    await waitFor(() => expect(control).toBeEnabled());
    await user.click(control);
    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));
    await waitFor(() => expect(toolsApi.updateToolConfig).toHaveBeenCalledOnce());
    expect(control).toHaveAttribute('data-state', 'unchecked');
    expect(screen.getByText('settings.pendingChanges')).toBeInTheDocument();
  });

  it('saves web-fetch compatibility through tools and preserves it when saving ordinary settings', async () => {
    const user = userEvent.setup();
    const persistedTools = structuredClone(toolsFixture);
    vi.mocked(toolsApi.listWithConfig).mockImplementation(async () => structuredClone(persistedTools) as any);
    vi.mocked(toolsApi.updateToolConfig).mockImplementation(async (toolName, payload) => {
      const tool = persistedTools.tools.find((item) => item.name === toolName)!;
      Object.assign(tool.current_values, payload.updates);
      return structuredClone(tool);
    });
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.network' }));
    const compatibilitySwitch = await screen.findByRole('switch', {
      name: 'settings.fakeIpCompatibility',
    });
    await waitFor(() => expect(compatibilitySwitch).toBeEnabled());
    expect(compatibilitySwitch).toHaveAttribute('data-state', 'checked');

    await user.click(compatibilitySwitch);
    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));
    await waitFor(() => expect(toolsApi.updateToolConfig).toHaveBeenCalledWith('web-fetch', {
      revision: 'a'.repeat(64),
      updates: { allow_rfc2544_benchmark_range: false },
      enabled: undefined,
    }));
    await waitFor(() => expect(screen.queryByText('settings.pendingChanges')).not.toBeInTheDocument());
    expect(configApi.update).not.toHaveBeenCalled();

    await user.click(screen.getByRole('button', { name: 'settings.tabs.privacy' }));
    await user.click(screen.getByRole('switch', { name: 'settings.diagnostics.fullContentLoggingLabel' }));
    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));
    await waitFor(() => expect(configApi.update).toHaveBeenCalledTimes(1));
    expect(vi.mocked(configApi.update).mock.calls[0][0]).not.toHaveProperty('tools');
    expect(toolsApi.updateToolConfig).toHaveBeenCalledTimes(1);
    expect(compatibilitySwitch).toHaveAttribute('data-state', 'unchecked');
    expect(persistedTools.tools.find((item) => item.name === 'web-fetch')?.current_values).toMatchObject({
      allow_rfc2544_benchmark_range: false,
      allow_private_network: false,
      private_network_allowlist: [],
    });
  });

  it('does not mark provider settings dirty when llm form normalizes mounted values', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        llm: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.llm),
          providers: {
            openai: {
              ...structuredClone(DEFAULT_SYSTEM_CONFIG.llm.providers.openai),
              display_name: '',
            },
          },
        },
      },
    } as any);

    let consumed = false;
    llmFormAutoChangeRef.current = ({ value, view }) => {
      if (consumed || view !== 'providers') {
        return null;
      }
      consumed = true;
      return {
        ...value,
        providers: {
          ...value.providers,
          openai: {
            ...value.providers.openai,
            display_name: 'OpenAI',
          },
        },
      };
    };

    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.llm' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.llmProviders' }));

    await screen.findByText('llm-view:providers');

    await waitFor(() => {
      expect(screen.queryByText('settings.pendingChanges')).not.toBeInTheDocument();
    });
    expect(screen.getByText('settings.allChangesSaved')).toBeInTheDocument();
  });

  it('keeps llm edits dirty when a later normalization pass refines the draft', async () => {
    const user = userEvent.setup();

    llmFormAutoChangeRef.current = ({ value, view }) => {
      if (view !== 'providers' || !value?.model || value.normalized) {
        return null;
      }

      return {
        ...value,
        normalized: true,
      };
    };

    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.llm' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.llmProviders' }));
    await screen.findByText('llm-view:providers');

    await user.click(screen.getByRole('button', { name: 'change-llm' }));

    await waitFor(() => {
      expect(screen.getByText('settings.pendingChanges')).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'settings.actions.save' })).toBeEnabled();
  });

  it('feeds saved llm responses back into the provider form after saving', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.update).mockResolvedValue({
      success: true,
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        llm: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.llm),
          normalized: true,
        },
      },
    } as any);

    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.llm' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.llmProviders' }));
    await screen.findByText('llm-view:providers');

    await user.click(screen.getByRole('button', { name: 'change-llm' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'settings.actions.save' })).toBeEnabled());

    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));

    await waitFor(() => {
      expect(llmFormMock).toHaveBeenCalledWith(
        expect.objectContaining({
          value: expect.objectContaining({
            normalized: true,
          }),
        })
      );
    });
  });

  it('keeps the shared permission picker focus and boundary in conversation settings', async () => {
    const user = userEvent.setup();
    render(<SettingsPage />);
    await user.click(await screen.findByRole('button', { name: 'settings.tabs.companion' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.conversation' }));
    const picker = await screen.findByRole('button', { name: 'settings.permission_mode' });
    expect(picker).toHaveClass('border-input', 'focus-visible:ring-ring', 'data-[state=open]:ring-ring');
    picker.focus();
    await user.keyboard('{Enter}');
    expect(picker).toHaveAttribute('aria-expanded', 'true');
    await user.keyboard('{Escape}');
    expect(picker).toHaveFocus();
    expect(updateControlSettings).not.toHaveBeenCalled();
  });

  it('saves workspace and control preferences from conversation settings', async () => {
    const user = userEvent.setup();
    pickDirectoryMock.mockResolvedValue('/tmp/magi-workspace');
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.companion' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.conversation' }));
    const workspaceInput = await screen.findByLabelText('settings.fields.defaultChatWorkspace');
    const planApprovalSwitch = await screen.findByTestId('plan-approval-switch');
    expect(workspaceInput).toHaveValue('');
    expect(planApprovalSwitch).toHaveAttribute('data-state', 'unchecked');

    await user.click(screen.getByRole('button', { name: 'settings.actions.chooseDirectory' }));
    await user.click(planApprovalSwitch);

    await waitFor(() => expect(pickDirectoryMock).toHaveBeenCalledTimes(1));
    expect(pickDirectoryMock).toHaveBeenCalledWith('');
    expect(workspaceInput).toHaveValue('/tmp/magi-workspace');
    expect(planApprovalSwitch).toHaveAttribute('data-state', 'checked');
    expect(screen.getByText('settings.pendingChanges')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));

    await waitFor(() =>
      expect(configApi.update).toHaveBeenCalledWith(
        expect.objectContaining({
          preferences: expect.objectContaining({
            default_chat_workspace_path: '/tmp/magi-workspace',
          }),
        })
      )
    );
    expect(updateControlSettings).toHaveBeenCalledWith({
      revision: 'a'.repeat(64),
      permission_mode: 'high_only',
      plan_approval_required: true,
    });
  });

  it('restores the default chat workspace path before saving', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          default_chat_workspace_path: '/tmp/magi-workspace',
        },
      },
    } as any);

    vi.mocked(configApi.getTemplate).mockResolvedValue({ success: true, message: 'OK', data: {
      ...structuredClone(DEFAULT_SYSTEM_CONFIG), preferences: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences), default_chat_workspace_path: '/candidate/chat-workspace',
      },
    } });
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.companion' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.conversation' }));
    const workspaceInput = await screen.findByLabelText('settings.fields.defaultChatWorkspace');
    expect(workspaceInput).toHaveValue('/tmp/magi-workspace');

    await user.click(screen.getByRole('button', { name: 'settings.actions.restoreDefaultDirectory' }));
    await waitFor(() => expect(workspaceInput).toHaveValue('/candidate/chat-workspace'));

    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));

    await waitFor(() =>
      expect(configApi.update).toHaveBeenCalledWith(
        expect.objectContaining({
          preferences: expect.objectContaining({
            default_chat_workspace_path: '/candidate/chat-workspace',
          }),
        })
      )
    );
  });

  it('keeps the workspace draft when default directory lookup fails', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true, message: 'OK', data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG), preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences), default_chat_workspace_path: '/chosen/workspace',
        },
      },
    });
    vi.mocked(configApi.getTemplate).mockRejectedValue(new Error('Worker unavailable'));
    render(<SettingsPage />);
    await user.click(await screen.findByRole('button', { name: 'settings.tabs.companion' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.conversation' }));
    await user.click(screen.getByRole('button', { name: 'settings.actions.restoreDefaultDirectory' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'settings.actions.restoreDefaultDirectory' })).toBeEnabled());
    expect(screen.getByLabelText('settings.fields.defaultChatWorkspace')).toHaveValue('/chosen/workspace');
    expect(configApi.update).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'settings.actions.save' })).toBeDisabled();
  });

  it('saves the conversation rhythm switch in conversation settings', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          conversation_rhythm_enabled: true,
        },
      },
    } as any);

    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.companion' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.conversation' }));
    const rhythmSwitch = await screen.findByRole('switch', { name: 'settings.fields.conversationRhythm' });
    expect(rhythmSwitch).toHaveAttribute('data-state', 'checked');

    await user.click(rhythmSwitch);
    expect(rhythmSwitch).toHaveAttribute('data-state', 'unchecked');
    expect(screen.getByText('settings.pendingChanges')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));

    await waitFor(() =>
      expect(configApi.update).toHaveBeenCalledWith(
        expect.objectContaining({
          preferences: expect.objectContaining({
            conversation_rhythm_enabled: false,
          }),
        })
      )
    );
  });

  it('shows conversation rhythm off when the enabled flag is false', async () => {
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          conversation_rhythm_enabled: false,
        },
      },
    } as any);

    render(<SettingsPage />);

    await userEvent.click(await screen.findByRole('button', { name: 'settings.tabs.companion' }));
    await userEvent.click(screen.getByRole('button', { name: 'settings.tabs.conversation' }));
    const rhythmSwitch = await screen.findByRole('switch', { name: 'settings.fields.conversationRhythm' });
    expect(rhythmSwitch).toHaveAttribute('data-state', 'unchecked');
  });

  it('keeps media permission editable and explains when it cannot take effect', async () => {
    const user = userEvent.setup();
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.companion' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.conversation' }));

    const mediaGroundingSwitch = await screen.findByRole('switch', { name: 'settings.fields.mediaGrounding' });
    expect(mediaGroundingSwitch).toBeEnabled();
    expect(mediaGroundingSwitch).toHaveAttribute('data-state', 'checked');
    expect(screen.getByText('settings.mediaGroundingUnavailable')).toHaveClass('text-status-warning');
    expect(mediaGroundingSwitch).toHaveAccessibleDescription(/settings.mediaGroundingUnavailable/);

    await user.click(mediaGroundingSwitch);
    expect(mediaGroundingSwitch).toHaveAttribute('data-state', 'unchecked');
    expect(mediaGroundingSwitch).toBeEnabled();
    expect(screen.queryByText('settings.mediaGroundingUnavailable')).not.toBeInTheDocument();
    await user.keyboard(' ');
    expect(mediaGroundingSwitch).toHaveAttribute('data-state', 'checked');
    expect(mediaGroundingSwitch).toHaveAccessibleDescription(/settings.mediaGroundingUnavailable/);
  });

  it('does not warn about unavailable media grounding on a vision model', async () => {
    const config = structuredClone(DEFAULT_SYSTEM_CONFIG);
    const core = config.llm.selections.core;
    core.provider_id = 'openai';
    core.model = 'vision-example';
    core.capabilities = { ...core.capabilities, vision: true };
    vi.mocked(configApi.get).mockResolvedValue({ success: true, message: 'OK', data: config });
    const user = userEvent.setup();
    render(<SettingsPage />);
    await user.click(await screen.findByRole('button', { name: 'settings.tabs.companion' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.conversation' }));
    expect(await screen.findByRole('switch', { name: 'settings.fields.mediaGrounding' })).toBeChecked();
    expect(screen.queryByText('settings.mediaGroundingUnavailable')).not.toBeInTheDocument();
  });

  it.each([true, false])('saves a revoked image permission independently of core vision (%s)', async (vision) => {
    const user = userEvent.setup();
    const config = structuredClone(DEFAULT_SYSTEM_CONFIG);
    const core = config.llm.selections.core;
    core.provider_id = 'openai';
    core.model = 'gpt-5';
    core.capabilities = { ...core.capabilities, vision };
    config.preferences.allow_media_grounding_for_conversation = true;
    vi.mocked(configApi.get).mockResolvedValue({ success: true, message: 'OK', data: config });

    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.companion' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.conversation' }));

    const mediaGroundingSwitch = await screen.findByRole('switch', { name: 'settings.fields.mediaGrounding' });
    expect(mediaGroundingSwitch).toBeEnabled();
    expect(mediaGroundingSwitch).toHaveAttribute('data-state', 'checked');
    expect(Boolean(screen.queryByText('settings.mediaGroundingUnavailable'))).toBe(!vision);

    await user.click(mediaGroundingSwitch);
    expect(screen.queryByText('settings.mediaGroundingUnavailable')).not.toBeInTheDocument();
    expect(mediaGroundingSwitch).toHaveAttribute('data-state', 'unchecked');
    expect(screen.getByText('settings.pendingChanges')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));

    await waitFor(() =>
      expect(configApi.update).toHaveBeenCalledWith(
        expect.objectContaining({
          preferences: expect.objectContaining({
            allow_media_grounding_for_conversation: false,
          }),
        })
      )
    );
  });

  it('shows grouped memory navigation with dedicated sub-sections in developer mode', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          developer_mode: true,
        },
      },
    } as any);
    render(<SettingsPage />);

    const memoryGroupButton = await screen.findByRole('button', { name: 'settings.tabs.memory' });
    const memoryEngineButton = screen.getByRole('button', { name: 'settings.tabs.memoryEngine' });

    expect(memoryGroupButton).toHaveAttribute('aria-expanded', 'false');
    expect(memoryEngineButton).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('button', { name: 'settings.tabs.memoryGeneral' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'settings.tabs.memoryData' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'settings.tabs.memoryRetrieval' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'settings.tabs.memoryWorkbench' })).not.toBeInTheDocument();

    await user.click(memoryGroupButton);
    expect(memoryGroupButton).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('button', { name: 'settings.tabs.memoryGeneral' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'settings.tabs.memoryData' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'settings.tabs.statisticsLlm' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'settings.tabs.memoryGeneral' })).toBeInTheDocument();

    await user.click(memoryEngineButton);
    expect(memoryEngineButton).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('button', { name: 'settings.tabs.memoryRetrieval' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'settings.tabs.memoryWorkbench' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'settings.tabs.memoryEvents' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'settings.tabs.memoryKnowledge' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'settings.tabs.memoryReflection' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'settings.tabs.memorySkills' })).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.tabs.memoryKnowledge' }));
    expect(screen.getByRole('heading', { name: 'settings.tabs.memoryKnowledge' })).toBeInTheDocument();

    await user.click(memoryGroupButton);
    expect(memoryGroupButton).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('button', { name: 'settings.tabs.memoryGeneral' })).not.toBeInTheDocument();
  });

  it('places memory data management after vector maintenance and before danger on the data page without dirtying config', async () => {
    const user = userEvent.setup();
    pickDirectoryMock.mockResolvedValue('/tmp/portable memory backups');
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          developer_mode: true,
        },
      },
    } as any);
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.memory' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.memoryData' }));
    await screen.findByRole('heading', { name: 'settings.tabs.memoryData' });

    const vectorTitle = screen.getByText('settings.memory.vector.title');
    const dataManagement = screen.getByTestId('memory-data-management-section');
    const dangerZone = screen.getByTestId('memory-danger-zone');
    expect(vectorTitle.compareDocumentPosition(dataManagement) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(dataManagement.compareDocumentPosition(dangerZone) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

    // Immediate-action page: the draft save footer does not apply here.
    expect(screen.queryByText('settings.allChangesSaved')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'settings.actions.save' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', {
      name: 'settings.memory.dataManagement.backup.action',
    }));
    await user.click(screen.getByRole('button', {
      name: 'settings.memory.dataManagement.common.chooseDirectory',
    }));

    expect(screen.getByText('/tmp/portable memory backups')).toBeInTheDocument();
    expect(configApi.update).not.toHaveBeenCalled();
  });

  it('keeps memory data management visible in Quick mode', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          developer_mode: false,
        },
      },
    } as any);
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.memory' }));

    expect(screen.getByRole('button', { name: 'settings.tabs.memoryGeneral' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'settings.tabs.memoryData' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'settings.tabs.memoryWorkbench' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.tabs.memoryData' }));
    expect(await screen.findByTestId('memory-data-management-section')).toBeInTheDocument();
  });

  it('saves the workbench attention update cadence', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          developer_mode: true,
        },
      },
    } as any);
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.memoryEngine' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.memoryWorkbench' }));

    const turnThresholdInput = await screen.findByLabelText(
      'settings.memory.fields.l0_attention_update_turn_threshold.label'
    );
    const idleSecondsInput = screen.getByLabelText(
      'settings.memory.fields.l0_attention_update_idle_seconds.label'
    );
    const maxDelayInput = screen.getByLabelText(
      'settings.memory.fields.l0_attention_update_max_delay_seconds.label'
    );

    expect(turnThresholdInput).toHaveValue(3);
    expect(idleSecondsInput).toHaveValue(30);
    expect(maxDelayInput).toHaveValue(90);

    fireEvent.change(turnThresholdInput, { target: { value: '5' } });
    fireEvent.change(idleSecondsInput, { target: { value: '45' } });
    fireEvent.change(maxDelayInput, { target: { value: '120' } });

    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));

    await waitFor(() =>
      expect(configApi.update).toHaveBeenCalledWith(
        expect.objectContaining({
          memory: expect.objectContaining({
            l0: expect.objectContaining({
              attention_update_turn_threshold: 5,
              attention_update_idle_seconds: 45,
              attention_update_max_delay_seconds: 120,
            }),
          }),
        })
      )
    );
  });

  it('blocks saving when the workbench maximum delay is shorter than the idle wait', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          developer_mode: true,
        },
      },
    } as any);
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.memoryEngine' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.memoryWorkbench' }));

    fireEvent.change(
      await screen.findByLabelText('settings.memory.fields.l0_attention_update_idle_seconds.label'),
      { target: { value: '120' } }
    );

    expect(screen.getByRole('alert')).toHaveTextContent(
      'settings.memory.validation.attentionUpdateMaxDelayTooShort'
    );
    expect(screen.getByRole('button', { name: 'settings.actions.save' })).toBeDisabled();
    expect(configApi.update).not.toHaveBeenCalled();
  });

  it('saves layer-specific memory retention settings and keeps knowledge internals hidden', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          developer_mode: true,
        },
      },
    } as any);
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.memory' }));
    await screen.findByRole('heading', { name: 'settings.tabs.memoryGeneral' });

    expect(screen.queryByLabelText('settings.memory.fields.db_path.label')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'settings.actions.chooseDirectory' })).toBeInTheDocument();
    expect(screen.queryByLabelText('settings.memory.fields.retention_days.label')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.memory.fields.external_memory_use.label' }));
    await user.click(screen.getByRole('button', { name: 'settings.memory.fields.external_memory_use.chat_association' }));
    await user.click(screen.getByRole('button', { name: 'settings.memory.fields.history_behavior.label' }));
    await user.click(screen.getByRole('button', { name: 'settings.memory.options.history_behavior.archive' }));

    expect(
      screen.queryByRole('switch', { name: 'settings.memory.fields.async_embeddings.label' })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'settings.memory.fields.embedding_backend.label' })
    ).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.memory.historyPerformance.title' }));
    await user.click(screen.getByRole('button', { name: 'settings.memory.historyPerformance.speed' }));
    await user.click(screen.getByText('settings.memory.historyPerformance.customize'));
    const cache = screen.getByLabelText('settings.memory.historyPerformance.budget');
    fireEvent.change(cache, { target: { value: '0' } });
    expect(screen.getByRole('button', { name: 'settings.memory.historyPerformance.prewarm' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'settings.memory.historyPerformance.reset' }));
    expect(cache).toHaveValue(null);
    fireEvent.change(cache, { target: { value: '192' } });
    await user.click(screen.getByRole('button', { name: 'settings.memory.historyPerformance.prewarm' }));
    await user.click(screen.getByRole('button', { name: 'settings.memory.historyPerformance.off' }));

    await user.click(screen.getByRole('button', { name: 'settings.tabs.memoryEngine' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.memoryEvents' }));
    await screen.findByRole('heading', { name: 'settings.tabs.memoryEvents' });
    const l1RetentionInput = await screen.findByLabelText('settings.memory.fields.l1_retention_days.label');
    fireEvent.change(l1RetentionInput, { target: { value: '21' } });

    await user.click(screen.getByRole('button', { name: 'settings.tabs.memoryKnowledge' }));
    await screen.findByRole('heading', { name: 'settings.tabs.memoryKnowledge' });
    expect(
      screen.queryByLabelText('settings.memory.fields.l2_batch_flush_interval_seconds.label')
    ).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.tabs.memoryReflection' }));
    await screen.findByRole('heading', { name: 'settings.tabs.memoryReflection' });
    const l3RetentionInput = await screen.findByLabelText('settings.memory.fields.l3_retention_days.label');
    fireEvent.change(l3RetentionInput, { target: { value: '240' } });

    await user.click(screen.getByRole('button', { name: 'settings.tabs.memorySkills' }));
    await screen.findByRole('heading', { name: 'settings.tabs.memorySkills' });
    const strategyThreshold = await screen.findByLabelText('settings.memory.fields.l4_strategy_extraction_threshold.label');
    expect(strategyThreshold).toHaveValue(5);
    expect(strategyThreshold).toHaveAttribute('min', '1');
    expect(strategyThreshold).toHaveAttribute('max', '50');
    fireEvent.change(strategyThreshold, { target: { value: '12' } });
    await user.click(screen.getByRole('switch', { name: 'settings.memory.fields.l4_skill_extraction_enabled.label' }));
    expect(strategyThreshold).toBeDisabled();
    expect(strategyThreshold).toHaveValue(12);
    const l4RetentionInput = await screen.findByLabelText('settings.memory.fields.l4_inactive_skill_retention_days.label');
    fireEvent.change(l4RetentionInput, { target: { value: '45' } });
    const l4MinAttemptsInput = await screen.findByLabelText('settings.memory.fields.l4_inactive_skill_min_attempts.label');
    fireEvent.change(l4MinAttemptsInput, { target: { value: '9' } });

    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));

    await waitFor(() =>
      expect(configApi.update).toHaveBeenCalledWith(
        expect.objectContaining({
          memory: expect.objectContaining({
            history_behavior: 'archive',
            external_memory_use: 'chat_association',
            history_performance: { mode: 'speed', cache_mib: 192, prewarm: false },
            l1: expect.objectContaining({
              retention_days: 21,
            }),
            l2: expect.objectContaining({
              batch_flush_interval_seconds: 60,
            }),
            l3: expect.objectContaining({
              retention_days: 240,
            }),
            l4: expect.objectContaining({
              skill_extraction_enabled: false,
              strategy_extraction_threshold: 12,
              inactive_skill_retention_days: 45,
              inactive_skill_min_attempts: 9,
            }),
          }),
        })
      )
    );
  });

  it('shows archive path only when historical memory is archived', async () => {
    const user = userEvent.setup();
    const defaultArchivePath = '~/.magi/data/memory/archive';
    pickDirectoryMock.mockResolvedValue('/tmp/magi-archive');
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.memory' }));
    await screen.findByRole('heading', { name: 'settings.tabs.memoryGeneral' });

    const archivePathInput = await screen.findByLabelText('settings.memory.fields.archive_path.label');
    expect(archivePathInput).toHaveValue(defaultArchivePath);

    await user.click(screen.getByRole('button', { name: 'settings.memory.fields.history_behavior.label' }));
    await user.click(screen.getByRole('button', { name: 'settings.memory.options.history_behavior.delete' }));
    expect(screen.queryByLabelText('settings.memory.fields.archive_path.label')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.memory.fields.history_behavior.label' }));
    await user.click(screen.getByRole('button', { name: 'settings.memory.options.history_behavior.archive' }));

    const restoredArchivePathInput = await screen.findByLabelText('settings.memory.fields.archive_path.label');
    expect(restoredArchivePathInput).toHaveValue(defaultArchivePath);

    await user.click(screen.getByRole('button', { name: 'settings.actions.chooseDirectory' }));

    await waitFor(() => expect(pickDirectoryMock).toHaveBeenCalledWith(defaultArchivePath));
    expect(restoredArchivePathInput).toHaveValue('/tmp/magi-archive');

    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));

    await waitFor(() =>
      expect(configApi.update).toHaveBeenCalledWith(
        expect.objectContaining({
          memory: expect.objectContaining({
            history_behavior: 'archive',
            archive_path: '/tmp/magi-archive',
          }),
        })
      )
    );
  });

  it('disables the cross-encoder toggle when no cross-encoder model is configured', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          developer_mode: true,
        },
      },
    } as any);
    // Default config has managed_model_id: null → toggle must be disabled
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.memoryEngine' }));
    await screen.findByRole('heading', { name: 'settings.tabs.memoryRetrieval' });

    const crossEncoderSwitch = screen.getByRole('switch', { name: 'settings.memory.fields.cross_encoder_enabled.label' });
    expect(crossEncoderSwitch).toBeDisabled();
    expect(screen.getByText('settings.memory.fields.cross_encoder_no_model_hint')).toBeInTheDocument();
  });

  it('enables the cross-encoder toggle when a cross-encoder model is configured', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          developer_mode: true,
        },
        memory: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.memory),
          reranker: {
            ...structuredClone(DEFAULT_SYSTEM_CONFIG.memory.reranker),
            cross_encoder: {
              enabled: false,
              managed_model_id: 'bge-reranker-v2',
              variant: null,
            },
          },
        },
      },
    } as any);

    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.memoryEngine' }));
    await screen.findByRole('heading', { name: 'settings.tabs.memoryRetrieval' });

    const crossEncoderSwitch = screen.getByRole('switch', { name: 'settings.memory.fields.cross_encoder_enabled.label' });
    expect(crossEncoderSwitch).not.toBeDisabled();
    expect(screen.queryByText('settings.memory.fields.cross_encoder_no_model_hint')).not.toBeInTheDocument();

    await user.click(crossEncoderSwitch);

    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));

    await waitFor(() =>
      expect(configApi.update).toHaveBeenCalledWith(
        expect.objectContaining({
          memory: expect.objectContaining({
            reranker: expect.objectContaining({
              cross_encoder: expect.objectContaining({
                enabled: true,
              }),
            }),
          }),
        })
      )
    );
  });

  it('does not render the reranker top_k field in the general memory section', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        memory: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.memory),
          reranker: {
            ...structuredClone(DEFAULT_SYSTEM_CONFIG.memory.reranker),
            cross_encoder: {
              enabled: true,
              managed_model_id: 'bge-reranker-v2',
              variant: null,
            },
          },
        },
      },
    } as any);

    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.memory' }));
    await screen.findByRole('heading', { name: 'settings.tabs.memoryGeneral' });

    expect(screen.queryByLabelText('settings.memory.fields.reranker_top_k.label')).not.toBeInTheDocument();
  });

  it('saves query expansion control from retrieval tuning settings', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          developer_mode: true,
        },
      },
    } as any);
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.memoryEngine' }));
    await screen.findByRole('heading', { name: 'settings.tabs.memoryRetrieval' });

    const maxExpansionsInput = await screen.findByLabelText('settings.memory.fields.query_expansion_max_expansions.label');
    fireEvent.change(maxExpansionsInput, { target: { value: '3' } });

    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));

    await waitFor(() =>
      expect(configApi.update).toHaveBeenCalledWith(
        expect.objectContaining({
          memory: expect.objectContaining({
            query_expansion: expect.objectContaining({
              enabled: true,
              max_expansions: 3,
            }),
          }),
        })
      )
    );
  });

  it('saves graph spreading recall from retrieval tuning settings', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          developer_mode: true,
        },
      },
    } as any);
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.memoryEngine' }));
    await screen.findByRole('heading', { name: 'settings.tabs.memoryRetrieval' });

    const graphSpreadingSwitch = screen.getByRole('switch', { name: 'settings.memory.fields.graph_spreading_enabled.label' });
    expect(graphSpreadingSwitch).toHaveAttribute('data-state', 'checked');

    await user.click(graphSpreadingSwitch);
    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));

    await waitFor(() =>
      expect(configApi.update).toHaveBeenCalledWith(
        expect.objectContaining({
          memory: expect.objectContaining({
            graph_spreading: expect.objectContaining({
              enabled: false,
            }),
          }),
        })
      )
    );
  });

  it('hides query expansion count when query expansion is disabled', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          developer_mode: true,
        },
      },
    } as any);
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.memoryEngine' }));
    await screen.findByRole('heading', { name: 'settings.tabs.memoryRetrieval' });

    expect(screen.getByLabelText('settings.memory.fields.query_expansion_max_expansions.label')).toBeInTheDocument();

    await user.click(screen.getByRole('switch', { name: 'settings.memory.fields.query_expansion_enabled.label' }));

    expect(screen.queryByLabelText('settings.memory.fields.query_expansion_max_expansions.label')).not.toBeInTheDocument();
  });

  it('saves profile conflict confirmation reminders from knowledge memory settings', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          developer_mode: true,
        },
      },
    } as any);
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.memoryEngine' }));
    await user.click(await screen.findByRole('button', { name: 'settings.tabs.memoryKnowledge' }));
    await screen.findByRole('heading', { name: 'settings.tabs.memoryKnowledge' });

    await user.click(screen.getByRole('switch', { name: 'settings.memory.fields.shadow_conflict_notification_enabled.label' }));
    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));

    await waitFor(() =>
      expect(configApi.update).toHaveBeenCalledWith(
        expect.objectContaining({
          memory: expect.objectContaining({
            l2: expect.objectContaining({
              shadow_conflict_notification_enabled: false,
            }),
          }),
        })
      )
    );
  });

  it('saves portrait refresh delay from knowledge memory settings', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          developer_mode: true,
        },
      },
    } as any);
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.memoryEngine' }));
    await user.click(await screen.findByRole('button', { name: 'settings.tabs.memoryKnowledge' }));
    await screen.findByRole('heading', { name: 'settings.tabs.memoryKnowledge' });

    const delayInput = await screen.findByLabelText(
      'settings.memory.fields.l2_portrait_projection_refresh_delay_seconds.label'
    );
    fireEvent.change(delayInput, { target: { value: '45' } });

    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));

    await waitFor(() =>
      expect(configApi.update).toHaveBeenCalledWith(
        expect.objectContaining({
          memory: expect.objectContaining({
            l2: expect.objectContaining({
              portrait_projection_refresh_delay_seconds: 45,
            }),
          }),
        })
      )
    );
  });

  it('shows grouped model configuration navigation with provider and model sub-sections', async () => {
    const user = userEvent.setup();
    render(<SettingsPage />);

    const llmGroupButton = await screen.findByRole('button', { name: 'settings.tabs.llm' });

    expect(screen.getByText('settings.shellTitle')).toBeInTheDocument();
    expect(llmGroupButton).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('button', { name: 'settings.tabs.llmProviders' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'settings.tabs.llmModels' })).not.toBeInTheDocument();

    await user.click(llmGroupButton);

    expect(llmGroupButton).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('button', { name: 'settings.tabs.llmProviders' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'settings.tabs.llmModels' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'settings.tabs.llmProviders' })).toBeInTheDocument();
    expect(screen.getByText('llm-view:providers')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.tabs.llmModels' }));
    expect(screen.getByRole('heading', { name: 'settings.tabs.llmModels' })).toBeInTheDocument();
    expect(screen.getByText('llm-view:models')).toBeInTheDocument();

    await user.click(llmGroupButton);
    expect(llmGroupButton).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('button', { name: 'settings.tabs.llmProviders' })).not.toBeInTheDocument();
  });

  it('does not force advanced model settings open by default', async () => {
    const user = userEvent.setup();
    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.llm' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.llmModels' }));

    await waitFor(() => {
      expect(llmFormMock).toHaveBeenCalledWith(
        expect.objectContaining({
          view: 'models',
          showAdvancedByDefault: undefined,
        })
      );
    });
  });

  it('shows a matching marketplace entry point when no channel plugins are installed', async () => {
    const user = userEvent.setup();

    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.companion' }));
    await user.click(screen.getByRole('button', { name: 'settings.tabs.channels' }));
    const emptyState = await screen.findByTestId('settings-empty-state-channels');

    expect(within(emptyState).getByText('settings.channelsConfig.emptyTitle')).toBeInTheDocument();
    expect(within(emptyState).getByText('settings.channelsConfig.emptyDescription')).toBeInTheDocument();

    await user.click(within(emptyState).getByRole('button', { name: 'settings.channelsConfig.emptyAction' }));

    expect(await screen.findByRole('heading', { name: 'settings.tabs.pluginsMarketplace' })).toBeInTheDocument();
  });

  it('prompts before closing when there are unsaved changes', async () => {
    const user = userEvent.setup();
    const onOpenChange = vi.fn();

    render(<SettingsCenterDialog open onOpenChange={onOpenChange} />);

    await screen.findByRole('button', { name: 'settings.tabs.preferences' });
    await user.click(screen.getByRole('button', { name: 'settings.fields.language' }));
    await user.click(await screen.findByRole('button', { name: 'language.en' }));

    await user.click(screen.getByRole('button', { name: 'settings.actions.close' }));

    expect(await screen.findByText('settings.closeConfirm.title')).toBeInTheDocument();
    expect(onOpenChange).not.toHaveBeenCalledWith(false);

    await user.click(screen.getByRole('button', { name: 'settings.closeConfirm.confirm' }));

    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
  });

  it('allows changing a select field inside the settings dialog', async () => {
    const user = userEvent.setup();

    render(<SettingsCenterDialog open onOpenChange={vi.fn()} />);

    await screen.findByRole('button', { name: 'settings.tabs.preferences' });
    await user.click(screen.getByRole('button', { name: 'settings.fields.language' }));
    await user.click(await screen.findByRole('button', { name: 'language.en' }));

    await waitFor(() => expect(screen.getByRole('button', { name: 'settings.actions.save' })).toBeEnabled());
  });

  it('renders the personality editor inside settings', async () => {
    const user = userEvent.setup();

    render(<SettingsPage />);

    await user.click(await screen.findByRole('button', { name: 'settings.tabs.companion' }));

    expect(await screen.findByText('personality-modern:embedded')).toBeInTheDocument();
    expect(screen.getByTestId('settings-section-content')).not.toHaveClass('max-w-3xl');
    expect(screen.queryByRole('button', { name: 'settings.actions.save' })).not.toBeInTheDocument();
  });

  it('follows thinking and usage navigation in the open dialog while retaining the draft', async () => {
    const user = userEvent.setup();
    render(<MemoryRouter initialEntries={['/chat']}><SettingsCenterDialog open onOpenChange={vi.fn()} /></MemoryRouter>);
    await screen.findByRole('button', { name: 'settings.tabs.preferences' });
    act(() => useChatShellStore.getState().setSettingsNavigationIntent({ section: 'personalitySettings' }));
    const reflection = await screen.findByRole('switch', { name: 'personality.thoughts.enable' });
    expect(screen.getByRole('button', { name: 'settings.tabs.companion' })).toHaveAttribute('aria-expanded', 'true');
    await user.click(reflection);
    expect(reflection).toBeChecked();
    await user.click(screen.getByRole('button', { name: 'personality.thoughts.usage' }));
    expect(await screen.findByTestId('llm-statistics-section')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'settings.tabs.memory' })).toHaveAttribute('aria-expanded', 'true');
    await user.click(screen.getByRole('button', { name: 'settings.tabs.personalitySettings' }));
    expect(await screen.findByRole('switch', { name: 'personality.thoughts.enable' })).toBeChecked();
    expect(configApi.update).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'settings.actions.save' })).toBeEnabled();
  });

  it('does not expose the system settings entry in user-facing navigation', async () => {
    render(<SettingsPage />);

    await screen.findByRole('button', { name: 'settings.tabs.preferences' });

    expect(screen.queryByRole('button', { name: 'settings.tabs.system' })).not.toBeInTheDocument();
  });

  it('exposes LLM usage under memory and system runtime under developer diagnostics', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          developer_mode: true,
        },
      },
    } as any);
    render(<SettingsPage />);

    const memoryGroupButton = await screen.findByRole('button', { name: 'settings.tabs.memory' });
    expect(screen.queryByRole('button', { name: 'settings.tabs.statisticsLlm' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'settings.tabs.statisticsRuntime' })).not.toBeInTheDocument();

    await user.click(memoryGroupButton);
    await user.click(screen.getByRole('button', { name: 'settings.tabs.statisticsLlm' }));
    expect(screen.getByRole('heading', { name: 'settings.tabs.statisticsLlm' })).toBeInTheDocument();
    expect(screen.getByTestId('llm-statistics-section')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.tabs.systemDiagnostics' }));
    expect(screen.getByRole('heading', { name: 'settings.tabs.statisticsRuntime' })).toBeInTheDocument();
    expect(screen.getByTestId('runtime-statistics-section')).toBeInTheDocument();
    expect(screen.getByTestId('settings-section-content')).not.toHaveClass('max-w-3xl');
  });

  it('shows grouped developer tools navigation under agentExtensions', async () => {
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          developer_mode: true,
        },
      },
    } as any);
    render(<SettingsPage />);

    const agentGroupButton = await screen.findByRole('button', { name: 'settings.tabs.agentExtensions' });

    expect(agentGroupButton).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByRole('button', { name: 'settings.tabs.toolsBuiltin' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'settings.tabs.toolsPlugins' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'settings.tabs.toolsSkills' })).not.toBeInTheDocument();

    await user.click(agentGroupButton);

    expect(agentGroupButton).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByRole('button', { name: 'settings.tabs.toolsBuiltin' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'settings.tabs.toolsPlugins' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'settings.tabs.toolsSkills' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'settings.tabs.mcpServers' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'settings.tabs.codeAgent' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'settings.tabs.hooks' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'settings.tabs.toolsBuiltin' })).toBeInTheDocument();
    expect(screen.getByText('tools-config')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.tabs.toolsPlugins' }));

    expect(screen.getByRole('heading', { name: 'settings.tabs.toolsPlugins' })).toBeInTheDocument();
    expect(screen.getByText('tools-config')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.tabs.toolsSkills' }));

    expect(screen.getByRole('heading', { name: 'settings.tabs.toolsSkills' })).toBeInTheDocument();
    expect(await screen.findByText('browser')).toBeInTheDocument();
  });

  it('includes switch-only tools in the configurable tools filter', async () => {
    const tools = structuredClone(toolsFixture);
    const base = tools.tools[1];
    tools.tools.push(
      { ...base, name: 'bash', display_name: 'Bash', enabled: false, current_values: {} },
      { ...base, name: 'file_read', display_name: 'File Read', configurable: false, current_values: {} },
    );
    tools.total = tools.tools.length;
    vi.mocked(toolsApi.listWithConfig).mockResolvedValue(tools);
    const user = userEvent.setup();
    vi.mocked(configApi.get).mockResolvedValue({
      success: true,
      message: 'OK',
      data: {
        ...structuredClone(DEFAULT_SYSTEM_CONFIG),
        preferences: {
          ...structuredClone(DEFAULT_SYSTEM_CONFIG.preferences),
          developer_mode: true,
        },
      },
    } as any);
    render(<SettingsPage />);

    const agentGroupButton = await screen.findByRole('button', { name: 'settings.tabs.agentExtensions' });
    await user.click(agentGroupButton);

    expect(screen.getByText('Weather')).toBeInTheDocument();
    expect(screen.getByText('Web Search')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.toolsFilter.withConfig' }));

    expect(screen.getByText('Weather')).toBeInTheDocument();
    expect(screen.getByText('Web Search')).toBeInTheDocument();
    expect(screen.getByText('Bash')).toBeInTheDocument();
    expect(screen.queryByText('File Read')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.toolsFilter.withoutConfig' }));

    expect(screen.queryByText('Weather')).not.toBeInTheDocument();
    expect(screen.queryByText('Bash')).not.toBeInTheDocument();
    expect(screen.getByText('File Read')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.toolsFilter.all' }));

    expect(screen.getByText('Weather')).toBeInTheDocument();
    expect(screen.getByText('Web Search')).toBeInTheDocument();
  });

  it('toggles developer mode from appearance settings and saves preferences.developer_mode', async () => {
    const user = userEvent.setup();
    render(<SettingsPage />);

    const developerToggle = await screen.findByRole('switch', {
      name: 'settings.developerMode.label',
    });
    expect(developerToggle).toHaveAttribute('aria-checked', 'false');
    expect(screen.queryByTestId('settings-developer-nav-section')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'settings.tabs.memoryEngine' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'settings.tabs.agentExtensions' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'settings.tabs.systemDiagnostics' })).not.toBeInTheDocument();

    await user.click(developerToggle);
    expect(screen.getByRole('switch', { name: 'settings.developerMode.label' })).toHaveAttribute('aria-checked', 'true');
    // Developer navigation waits until changes are saved so Settings stays aligned with Sidebar and routes.
    expect(screen.queryByTestId('settings-developer-nav-section')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));
    await waitFor(() =>
      expect(configApi.update).toHaveBeenCalledWith(
        expect.objectContaining({
          preferences: expect.objectContaining({
            developer_mode: true,
          }),
        })
      )
    );
    expect(await screen.findByTestId('settings-developer-nav-section')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'settings.tabs.memoryEngine' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'settings.tabs.agentExtensions' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'settings.tabs.systemDiagnostics' })).toBeInTheDocument();
  });

});

vi.mock('@/runtime/file-transfers', () => ({ uploadMemoryBackup: pickMemoryBackupFileMock }));
