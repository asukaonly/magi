import { StrictMode, type PropsWithChildren } from 'react';
import { renderHook, act, cleanup } from '@testing-library/react';
import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import {
  sourcesApi,
  type MemoryReadinessResponse,
  type SourceStatusItem,
  type SourceStatusResponse,
} from '@/api/modules/sources';
import {
  pluginsApi,
  type ActivationFlowSpec,
  type ExtensionFieldSpec,
  type PluginConnection,
  type PluginInstallJobSnapshot,
  type PluginPackageState,
} from '@/api/modules/plugins';
import { usePluginInstallFlow } from '@/hooks/usePluginInstallFlow';

const { translate } = vi.hoisted(() => ({ translate: (key: string) => key }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: translate }) }));

const field = (key: string, overrides: Partial<ExtensionFieldSpec> = {}): ExtensionFieldSpec => ({
  key, type: 'input', label: key, description: '', required: false, options: [],
  section: 'general', surface: 'timeline', order: 0, ...overrides,
});
const FLOW = (fields: ExtensionFieldSpec[] = []): ActivationFlowSpec => ({
  title: 'Connect', description: 'Description', confirm_label: 'Connect', cancel_label: 'Cancel',
  authorize_on_confirm: false, enabled_key: 'sources.s.enabled', configured_key: 'sources.s.configured', fields,
});
const installed = (
  activation: ActivationFlowSpec | null = FLOW(),
  settingsFields: ExtensionFieldSpec[] = activation?.fields ?? [],
  pluginId = 'p',
): PluginPackageState => ({
  manifest: {
    plugin_id: pluginId, name: `Plugin ${pluginId}`, version: '1.0.0', description: 'Plugin description',
    author: '', official: false, contribution_types: ['source'], source: 'installed',
    plugin_dir: '', manifest_path: '', capabilities: [], protocol_version: 2,
    min_sdk_version: '0.2.0', execution_mode: 'restricted_process', settings_actions: [],
    settings_resources: [], settings_ui_blocks: [], activation_flow: activation,
    settings_fields: [
      field('sources.s.enabled', { type: 'switch', default: false }),
      field('sources.s.configured', { type: 'switch', default: false }),
      ...settingsFields,
    ],
  },
  enabled: false, trusted: true, loaded: false, healthy: false, contributions: [], current_settings: {},
});
const connection = (pluginId = 'p', overrides: Partial<PluginConnection> = {}): PluginConnection => ({
  plugin_id: pluginId, connection_id: `connection-${pluginId}`, display_name: `Account ${pluginId}`,
  enabled: true, settings: {}, credential_refs: {}, revision: 1, readiness: [], ...overrides,
});
const source = (overrides: Partial<SourceStatusItem> = {}): SourceStatusItem => ({
  source_name: 's', connection_id: 'connection-p', connection_display_name: 'Account p',
  connection_revision: 1, plugin_id: 'p', contribution_id: 's', display_name: 'Source', description: '',
  fields: [], current_settings: {}, enabled: true, sync_mode: 'interval', sync_interval_minutes: 10,
  storage_mode: 'events', fetch_page_content: false, edge_whitelist: [], supports_pull_sync: true,
  running: false, last_result_count: 12, last_raw_result_count: 15, last_success: null, ...overrides,
});
const readiness = (overrides: Partial<MemoryReadinessResponse> = {}): MemoryReadinessResponse => ({
  source_name: 's', connection_id: 'connection-p', l1_event_count: 12, l2_ready: true,
  l2_total_count: 12, l2_processed_count: 12, l2_remaining_count: 0, l2_failed_count: 0, ...overrides,
});
const deferred = <T,>() => {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
};
const advance = async (ms = 0) => { await act(async () => { await vi.advanceTimersByTimeAsync(ms); }); };
const mockPackages = (...packages: PluginPackageState[]) => {
  vi.mocked(pluginsApi.list).mockResolvedValue({ plugins: packages, total: packages.length });
};

beforeEach(() => {
  vi.useFakeTimers();
  const syncCounts = new Map<string, number>();
  vi.spyOn(pluginsApi, 'list').mockResolvedValue({ plugins: [installed()], total: 1 });
  vi.spyOn(pluginsApi, 'createConnection').mockImplementation(async (pluginId) => connection(pluginId));
  vi.spyOn(pluginsApi, 'getConnection').mockImplementation(async (pluginId, id) => connection(pluginId, { connection_id: id }));
  vi.spyOn(pluginsApi, 'updateConnection').mockImplementation(async (pluginId, id, input) =>
    connection(pluginId, { connection_id: id, revision: input.expected_revision + 1 }));
  vi.spyOn(pluginsApi, 'installFromRegistryWithProgress').mockResolvedValue(installed());
  vi.spyOn(sourcesApi, 'getStatus').mockImplementation(async () => ({
    sources: [
      source({ connection_id: 'other-account', last_success: '2026-01-02T00:00:00Z', last_result_count: 999 }),
      ...['p', 'q'].map((id) => {
        const count = syncCounts.get(`connection-${id}`) ?? 0;
        return source({ plugin_id: id, connection_id: `connection-${id}`,
          last_success: count ? `2026-01-01T00:00:0${count}Z` : null });
      }),
    ],
  }));
  vi.spyOn(sourcesApi, 'requestSync').mockImplementation(async (name, id) => {
    syncCounts.set(id, (syncCounts.get(id) ?? 0) + 1);
    return { source_name: name, connection_id: id, queued: true };
  });
  vi.spyOn(sourcesApi, 'requestAuthorization').mockResolvedValue({
    authorized: true, requested_types: [], granted_types: [], denied_types: [],
  });
  vi.spyOn(sourcesApi, 'getMemoryReadiness').mockImplementation(async (name, id) =>
    readiness({ source_name: name, connection_id: id }));
});
afterEach(() => {
  cleanup();
  vi.clearAllTimers();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('usePluginInstallFlow', () => {
  it('uses installed manifest metadata and scopes creation, sync and readiness to one new account', async () => {
    const { result } = renderHook(() => usePluginInstallFlow('p', false));
    await advance(1500);
    expect(result.current.phase).toBe('done');
    expect(pluginsApi.createConnection).toHaveBeenCalledExactlyOnceWith('p', {
      display_name: 'Plugin p', enabled: true,
      settings: { sources: { s: { enabled: true, configured: true } } }, credentials: {},
    });
    expect(sourcesApi.requestSync).toHaveBeenCalledWith('s', 'connection-p', undefined);
    expect(sourcesApi.getMemoryReadiness).toHaveBeenCalledWith('s', 'connection-p', { maxWaitMs: 1500 });
    expect(result.current).toMatchObject({
      connectionId: 'connection-p', sourceName: 's', syncedCount: 12, syncedRawCount: 15,
      memoryReady: true, memoryTotalCount: 12, memoryProcessedCount: 12, memoryRemainingCount: 0,
    });
    expect(result.current.steps.every((step) => step.status === 'done')).toBe(true);
  });

  it('collects canonical required fields before any connection, authorization or status lookup', async () => {
    const path = field('directory', { type: 'path', required: true });
    const token = field('account.token', { type: 'secret', required: true });
    mockPackages(installed({ ...FLOW([field('directory')]), authorize_on_confirm: true }, [path, token]));
    const { result } = renderHook(() => usePluginInstallFlow('p', false));
    await advance();
    expect(result.current.phase).toBe('awaiting_fields');
    expect(result.current.flow?.fields).toEqual([path, token]);
    expect(pluginsApi.createConnection).not.toHaveBeenCalled();
    expect(sourcesApi.getStatus).not.toHaveBeenCalled();
    expect(sourcesApi.requestAuthorization).not.toHaveBeenCalled();
    act(() => result.current.submitFields({ directory: '/accounts/work', 'account.token': 'private-token' }));
    await advance(1500);
    expect(pluginsApi.createConnection).toHaveBeenCalledWith('p', {
      display_name: 'Plugin p', enabled: true,
      settings: { directory: '/accounts/work', sources: { s: { enabled: true, configured: true } } },
      credentials: { 'account.token': 'private-token' },
    });
    expect(sourcesApi.requestAuthorization).toHaveBeenCalledWith('s', 'connection-p', expect.objectContaining({ directory: '/accounts/work' }));
    expect(result.current.phase).toBe('done');
  });

  it('waits for explicit calendar selection before enabling first context', async () => {
    const ids = 'sources.s.selected_calendar_ids';
    const calendar = installed({ ...FLOW(), authorize_on_confirm: true }, [field(ids, { type: 'tags', default: [] })]);
    calendar.manifest.settings_ui_blocks = [{
      block_id: 'selected_calendars', presentation: 'calendar_list', resource_name: 'calendar_lists',
      type: 'resource_picker', title: 'Calendars', description: '', value_key: ids,
      depends_on_key: 'sources.s.configured', depends_on_values: ['true'],
    }];
    mockPackages(calendar);
    const { result } = renderHook(() => usePluginInstallFlow('p', false, 'first_context'));
    await advance();
    act(() => result.current.submitFields({}));
    await advance();
    expect(pluginsApi.createConnection).toHaveBeenCalledWith('p', expect.objectContaining({
      settings: { sources: { s: { enabled: false, configured: false, selected_calendar_ids: [] } } },
    }));
    expect(sourcesApi.requestAuthorization).toHaveBeenCalledOnce();
    expect(result.current.calendarSelection?.value_key).toBe(ids);
    act(() => result.current.submitFields({ [ids]: [] }));
    await advance();
    expect(pluginsApi.updateConnection).not.toHaveBeenCalled();
    expect(sourcesApi.requestSync).not.toHaveBeenCalled();
    act(() => result.current.submitFields({ [ids]: ['my-id'] }));
    await advance(1500);
    expect(pluginsApi.updateConnection).toHaveBeenCalledExactlyOnceWith('p', 'connection-p', {
      expected_revision: 1, settings: { sources: { s: {
        enabled: true, configured: true, selected_calendar_ids: ['my-id'],
      } } },
    });
    expect(sourcesApi.requestSync).toHaveBeenCalledWith('s', 'connection-p', { firstContext: true });
    expect(result.current.phase).toBe('done');
  });

  it('first context displays time grants while keeping technical page limits internal', async () => {
    const fields = [
      field('sources.s.lookback_days', { type: 'number', default: 7 }),
      field('sources.s.max_items_per_sync', { type: 'number', default: 500 }),
    ];
    mockPackages(installed(FLOW(fields)));
    const { result } = renderHook(() => usePluginInstallFlow('p', false, 'first_context'));
    await advance();
    expect(result.current.phase).toBe('awaiting_fields');
    expect(pluginsApi.createConnection).not.toHaveBeenCalled();
    act(() => result.current.submitFields({}));
    await advance(1500);
    expect(result.current.flow?.fields).toEqual([fields[0]]);
    expect(pluginsApi.createConnection).toHaveBeenCalledWith('p', expect.objectContaining({
      settings: { sources: { s: { enabled: true, configured: true, lookback_days: 7, max_items_per_sync: 200 } } },
    }));
    expect(sourcesApi.requestSync).toHaveBeenCalledWith('s', 'connection-p', { firstContext: true });
    expect(sourcesApi.getMemoryReadiness).toHaveBeenCalledWith('s', 'connection-p', { maxWaitMs: 0 });
  });

  it('first context applies declared overrides and still asks for required directories', async () => {
    const fields = [
      field('sources.s.paths', { type: 'tags', required: true }),
      field('sources.s.lookback_days', { type: 'number', default: 90 }),
      field('sources.s.max_items_per_sync', { type: 'number', default: 500 }),
    ];
    mockPackages(installed({ ...FLOW(fields), first_context: {
      max_items_per_sync: 75, settings_overrides: { 'sources.s.lookback_days': 14 },
    } }));
    const { result } = renderHook(() => usePluginInstallFlow('p', false, 'first_context'));
    await advance();
    expect(result.current.flow?.fields.map((item) => item.key)).toEqual(['sources.s.paths', 'sources.s.lookback_days']);
    expect(result.current.flow?.fields[1].default).toBe(14);
    act(() => result.current.submitFields({ 'sources.s.paths': ['/history'] }));
    await advance(1500);
    expect(pluginsApi.createConnection).toHaveBeenCalledWith('p', expect.objectContaining({
      settings: { sources: { s: { enabled: true, configured: true, paths: ['/history'], lookback_days: 14, max_items_per_sync: 75 } } },
    }));
    expect(result.current.phase).toBe('done');
  });

  it.each(['first_context', 'default', 'source_marketplace', 'manual_source'] as const)(
    'shows only declared history choices and preserves the selected date range in %s', async (context) => {
      const policy = field('sources.s.initial_sync_policy', { type: 'select', default: 'full',
        options: [{ value: 'lookback_days', label: 'Recent' }, { value: 'full', label: 'All' }],
      });
      const days = field('sources.s.initial_sync_lookback_days', {
        type: 'number', default: 30, depends_on_key: policy.key, depends_on_values: ['lookback_days'],
      });
      const library = field('sources.s.photos_library_path', { type: 'path', default: '' });
      const hidden = field('sources.s.initial_sync_start_date', { default: '' });
      mockPackages(installed({ ...FLOW([policy, days, library]), first_context: {
        settings_overrides: { [policy.key]: 'lookback_days', [days.key]: 7 },
      } }, [policy, days, library, hidden]));
      const { result } = renderHook(() => usePluginInstallFlow('p', false, context));
      await advance();
      expect(result.current.phase).toBe('awaiting_fields');
      expect(result.current.flow?.fields.map(item => item.key)).toEqual([policy.key, days.key, library.key]);
      expect(result.current.flow?.fields[0].options.map(option => option.value)).toEqual(['lookback_days', 'full']);
      expect(result.current.flow?.fields[1].default).toBe(context === 'first_context' ? 7 : 30);
      expect(pluginsApi.createConnection).not.toHaveBeenCalled();
      act(() => result.current.submitFields({
        [policy.key]: 'lookback_days', [days.key]: 2, [library.key]: '/selected.photoslibrary',
      }));
      await advance(1500);
      expect(pluginsApi.createConnection).toHaveBeenCalledWith('p', expect.objectContaining({
        settings: { sources: { s: expect.objectContaining({
          initial_sync_policy: 'lookback_days', initial_sync_lookback_days: 2,
          photos_library_path: '/selected.photoslibrary',
        }) } },
      }));
    },
  );

  it('never rewrites an explicit new-only grant to the suggested recent history', async () => {
    const policy = field('sources.s.initial_sync_policy', { type: 'select', default: 'lookback_days',
      options: [{ value: 'lookback_days', label: 'Recent' }, { value: 'from_now', label: 'From now' }],
    });
    mockPackages(installed({ ...FLOW([policy]), first_context: {
      settings_overrides: { [policy.key]: 'unsupported' },
    } }));
    const { result } = renderHook(() => usePluginInstallFlow('p', false, 'first_context'));
    await advance();
    expect(result.current.flow?.fields[0].default).toBe('lookback_days');
    act(() => result.current.submitFields({ [policy.key]: 'from_now' }));
    await advance(1500);
    expect(pluginsApi.createConnection).toHaveBeenCalledWith('p', expect.objectContaining({
      settings: { sources: { s: expect.objectContaining({ initial_sync_policy: 'from_now' }) } },
    }));
  });

  it('keeps automatic sync choices visible and honors the manual choice over metadata defaults', async () => {
    const mode = field('sources.s.sync_mode', { type: 'select', default: 'interval', required: true,
      options: [{ label: 'Manual', value: 'manual' }, { label: 'Scheduled', value: 'interval' }] });
    const interval = field('sources.s.sync_interval_minutes', { type: 'number', default: 30 });
    mockPackages(installed({ ...FLOW([]), first_context: { settings_overrides: {
      'sources.s.sync_mode': 'interval',
    } } }, [mode, interval]));
    const { result } = renderHook(() => usePluginInstallFlow('p', false, 'first_context'));
    await advance();
    expect(result.current.flow?.fields.map(item => item.key)).toEqual([mode.key, interval.key]);
    expect(pluginsApi.createConnection).not.toHaveBeenCalled();
    act(() => result.current.submitFields({ [mode.key]: 'manual', [interval.key]: 60 }));
    await advance(1500);
    expect(pluginsApi.createConnection).toHaveBeenCalledWith('p', expect.objectContaining({
      settings: { sources: { s: { enabled: true, configured: true, sync_mode: 'manual', sync_interval_minutes: 60 } } },
    }));
    expect(result.current.phase).toBe('done');
  });

  it.each([0, 12])('first context can use visible L1 input with %i failed projections', async (failed) => {
    vi.mocked(sourcesApi.getMemoryReadiness).mockResolvedValue(readiness({ l2_ready: false, l2_processed_count: 0, l2_remaining_count: 12 - failed, l2_failed_count: failed }));
    const { result } = renderHook(() => usePluginInstallFlow('p', false, 'first_context'));
    await advance();
    expect(result.current.phase).toBe('awaiting_fields');
    expect(pluginsApi.createConnection).not.toHaveBeenCalled();
    act(() => result.current.submitFields({}));
    await advance(1500);
    expect(result.current.phase).toBe('done');
    expect(result.current.memoryReady).toBe(false);
    expect(result.current.steps.find((step) => step.id === 'memory')?.status).toBe('done');
    expect(result.current.backfillNote).toBe(false);
    expect(sourcesApi.getMemoryReadiness).toHaveBeenCalledOnce();
  });

  it('finishes empty memory input without a background organizing note', async () => {
    vi.mocked(sourcesApi.getStatus)
      .mockResolvedValueOnce({ sources: [source()] })
      .mockResolvedValue({ sources: [source({ last_success: '2026-01-01T00:00:01Z', last_result_count: 0, last_raw_result_count: 7 })] });
    vi.mocked(sourcesApi.getMemoryReadiness).mockResolvedValue(readiness({ l1_event_count: 0, l2_ready: false, l2_total_count: 0, l2_processed_count: 0 }));
    const { result } = renderHook(() => usePluginInstallFlow('p', false));
    await advance(1500);
    expect(result.current).toMatchObject({ phase: 'done', syncedCount: 0, syncedRawCount: 7, memoryReady: false, memoryTotalCount: 0, backfillNote: false });
    expect(sourcesApi.getMemoryReadiness).toHaveBeenCalledOnce();
  });

  it('keeps sync pending for this account despite another account completing and skips memory on timeout', async () => {
    vi.mocked(sourcesApi.getStatus).mockResolvedValue({ sources: [
      source({ connection_id: 'other-account', last_success: '2026-01-01T00:00:01Z' }), source(),
    ] });
    const { result } = renderHook(() => usePluginInstallFlow('p', false));
    await advance(95_000);
    expect(result.current).toMatchObject({ phase: 'done', syncDeferred: true, backfillNote: true });
    expect(result.current.steps.find((step) => step.id === 'memory')?.status).toBe('skipped');
    expect(sourcesApi.getMemoryReadiness).not.toHaveBeenCalled();
  });

  it.each([0, 1, 3])('finishes background polling with %i failed records', async (failed) => {
    vi.mocked(sourcesApi.getMemoryReadiness).mockResolvedValue(readiness({ l1_event_count: 3, l2_ready: false, l2_total_count: 3, l2_processed_count: 1, l2_remaining_count: 2 }));
    const { result } = renderHook(() => usePluginInstallFlow('p', false));
    await advance(22_000);
    expect(result.current).toMatchObject({ phase: 'done', memoryProcessedCount: 1, memoryTotalCount: 3, backfillNote: true });
    expect(result.current.steps.find((step) => step.id === 'memory')?.status).toBe('background');
    vi.mocked(sourcesApi.getMemoryReadiness).mockResolvedValue(readiness({ l1_event_count: 3, l2_total_count: 3, l2_processed_count: 3 - failed, l2_failed_count: failed, l2_ready: failed === 0 }));
    await advance(3000);
    expect(result.current.memoryReady).toBe(failed === 0);
    expect(result.current.backfillNote).toBe(false);
    expect(result.current.steps.find((step) => step.id === 'memory')?.status).toBe(failed ? 'error' : 'done');
    const calls = vi.mocked(sourcesApi.getMemoryReadiness).mock.calls.length;
    await advance(6000);
    expect(sourcesApi.getMemoryReadiness).toHaveBeenCalledTimes(calls);
  });

  it('rejects readiness for a different connection without showing its counts', async () => {
    vi.mocked(sourcesApi.getMemoryReadiness).mockResolvedValue(readiness({ connection_id: 'other-account', l1_event_count: 999 }));
    const { result } = renderHook(() => usePluginInstallFlow('p', false));
    await advance(1500);
    expect(result.current.phase).toBe('error');
    expect(result.current.memoryCount).toBeNull();
  });

  it('rejects a mismatched sync receipt instead of polling another account', async () => {
    vi.mocked(sourcesApi.requestSync).mockResolvedValue({ source_name: 's', connection_id: 'other-account', queued: true });
    const { result } = renderHook(() => usePluginInstallFlow('p', false));
    await advance();
    expect(result.current.phase).toBe('error');
    expect(sourcesApi.getStatus).toHaveBeenCalledOnce();
    expect(sourcesApi.getMemoryReadiness).not.toHaveBeenCalled();
  });

  it('does not create a connection for an absent package or use live source activation metadata', async () => {
    mockPackages();
    const { result } = renderHook(() => usePluginInstallFlow('p', false));
    await advance();
    expect(result.current.phase).toBe('error');
    expect(pluginsApi.createConnection).not.toHaveBeenCalled();
    expect(sourcesApi.getStatus).not.toHaveBeenCalled();
  });

  it('reports missing activation metadata as unsupported without enabling', async () => {
    mockPackages(installed(null));
    const { result } = renderHook(() => usePluginInstallFlow('p', false));
    await advance();
    expect(result.current.phase).toBe('unsupported');
    expect(pluginsApi.createConnection).not.toHaveBeenCalled();
  });

  it.each(['manual_source', 'source_marketplace'] as const)('uses manifest fields for a manual source in %s', async (context) => {
    const pkg = installed(null);
    pkg.manifest.settings_fields = [field('feed', { required: true }), field('token', { required: true, type: 'secret' })];
    mockPackages(pkg);
    vi.mocked(sourcesApi.getStatus).mockResolvedValue({ sources: [source({ supports_pull_sync: false })] });
    const { result } = renderHook(() => usePluginInstallFlow('p', true, context, 'approved-plan'));
    await advance();
    expect(pluginsApi.installFromRegistryWithProgress).toHaveBeenCalledExactlyOnceWith('p', 'approved-plan', expect.any(Function));
    expect(result.current.phase).toBe('awaiting_fields');
    expect(result.current.flow?.fields).toEqual(pkg.manifest.settings_fields);
    expect(pluginsApi.createConnection).not.toHaveBeenCalled();
    act(() => result.current.submitFields({ feed: 'my-feed', token: 'private' }));
    await advance();
    expect(pluginsApi.createConnection).toHaveBeenCalledExactlyOnceWith('p', {
      display_name: 'Plugin p', enabled: true, settings: { feed: 'my-feed' }, credentials: { token: 'private' },
    });
    expect(sourcesApi.requestSync).not.toHaveBeenCalled();
    expect(result.current).toMatchObject({ phase: 'done', sourceName: 's', connectionId: 'connection-p' });
  });

  it('requires confirmation even for an installed manual source with no fields and allows cancellation', async () => {
    const pkg = installed(null);
    pkg.manifest.settings_fields = [];
    mockPackages(pkg);
    const { result, unmount } = renderHook(() => usePluginInstallFlow('p', false, 'manual_source'));
    await advance();
    expect(result.current.phase).toBe('awaiting_fields');
    unmount();
    await advance();
    expect(pluginsApi.createConnection).not.toHaveBeenCalled();
    expect(sourcesApi.requestSync).not.toHaveBeenCalled();
  });

  it('history import creates and returns an explicit connection without invoking source APIs', async () => {
    // Import-only packages can declare no source settings at all.
    const importer = installed(null, []);
    importer.manifest.settings_fields = [];
    mockPackages(importer);
    const { result } = renderHook(() => usePluginInstallFlow('p', false, 'history_import'));
    await advance();
    expect(result.current).toMatchObject({ phase: 'done', connectionId: 'connection-p', sourceName: null });
    expect(result.current.steps).toEqual([{ id: 'enable', status: 'done' }]);
    expect(pluginsApi.createConnection).toHaveBeenCalledExactlyOnceWith('p', {
      display_name: 'Plugin p', enabled: true, settings: {}, credentials: {},
    });
    expect(sourcesApi.getStatus).not.toHaveBeenCalled();
    expect(sourcesApi.requestSync).not.toHaveBeenCalled();
    expect(sourcesApi.getMemoryReadiness).not.toHaveBeenCalled();
  });

  it('history import collects required manifest configuration and scoped credentials before creation', async () => {
    const importer = installed(null);
    importer.manifest.settings_fields = [field('directory', { type: 'path', required: true }), field('token', { type: 'secret', required: true })];
    mockPackages(importer);
    const { result } = renderHook(() => usePluginInstallFlow('p', false, 'history_import'));
    await advance();
    expect(result.current.phase).toBe('awaiting_fields');
    expect(pluginsApi.createConnection).not.toHaveBeenCalled();
    act(() => result.current.submitFields({ directory: '/history', token: 'secret' }));
    await advance();
    expect(result.current.connectionId).toBe('connection-p');
    expect(pluginsApi.createConnection).toHaveBeenCalledWith('p', {
      display_name: 'Plugin p', enabled: true, settings: { directory: '/history' }, credentials: { token: 'secret' },
    });
    expect(sourcesApi.requestSync).not.toHaveBeenCalled();
  });

  it('installs with the confirmed fingerprint and retries sync without another install, account, or credential write', async () => {
    const token = field('token', { type: 'secret', required: true });
    mockPackages(installed(FLOW([token])));
    vi.mocked(sourcesApi.requestSync).mockRejectedValueOnce(new Error('Temporary sync failure'));
    const { result } = renderHook(() => usePluginInstallFlow('p', true, 'default', 'fingerprint-1'));
    await advance();
    act(() => result.current.submitFields({ token: 'private-token' }));
    await advance();
    expect(result.current.phase).toBe('error');
    act(() => { result.current.retry(); result.current.retry(); });
    await advance(1500);
    expect(result.current.phase).toBe('done');
    expect(pluginsApi.installFromRegistryWithProgress).toHaveBeenCalledExactlyOnceWith('p', 'fingerprint-1', expect.any(Function));
    expect(pluginsApi.createConnection).toHaveBeenCalledOnce();
    expect(pluginsApi.getConnection).toHaveBeenCalledExactlyOnceWith('p', 'connection-p');
    expect(pluginsApi.updateConnection).not.toHaveBeenCalled();
    expect(sourcesApi.requestSync).toHaveBeenCalledTimes(2);
  });

  it('resumes a disabled connection with its current revision while retaining its settings', async () => {
    vi.mocked(sourcesApi.requestSync).mockRejectedValueOnce(new Error('Temporary sync failure'));
    vi.mocked(pluginsApi.getConnection).mockResolvedValue(connection('p', { enabled: false, revision: 9, settings: { changedDuringSetup: true } }));
    const { result } = renderHook(() => usePluginInstallFlow('p', false));
    await advance();
    act(() => result.current.retry());
    await advance(1500);
    expect(result.current.phase).toBe('done');
    expect(pluginsApi.updateConnection).toHaveBeenCalledExactlyOnceWith('p', 'connection-p', { enabled: true, expected_revision: 9 });
    expect(pluginsApi.createConnection).toHaveBeenCalledOnce();
  });

  it('ignores retry while connection creation is still pending', async () => {
    const pending = deferred<PluginConnection>();
    vi.mocked(pluginsApi.createConnection).mockReturnValue(pending.promise);
    const { result } = renderHook(() => usePluginInstallFlow('p', false));
    await advance();
    act(() => result.current.retry());
    await advance();
    expect(pluginsApi.createConnection).toHaveBeenCalledOnce();
    await act(async () => pending.resolve(connection()));
    await advance(1500);
    expect(result.current.phase).toBe('done');
  });

  it('isolates a late old create result from the next account, including its retry target', async () => {
    const oldCreate = deferred<PluginConnection>();
    vi.mocked(pluginsApi.createConnection).mockReturnValueOnce(oldCreate.promise);
    mockPackages(installed(), installed(FLOW(), [], 'q'));
    vi.mocked(sourcesApi.requestSync).mockRejectedValueOnce(new Error('Retry q'));
    const { result, rerender } = renderHook(({ id }) => usePluginInstallFlow(id, false), { initialProps: { id: 'p' } });
    await advance();
    rerender({ id: 'q' });
    await advance();
    expect(result.current).toMatchObject({ phase: 'error', connectionId: 'connection-q' });
    await act(async () => oldCreate.resolve(connection('p')));
    act(() => result.current.retry());
    await advance(1500);
    expect(pluginsApi.getConnection).toHaveBeenCalledExactlyOnceWith('q', 'connection-q');
    expect(result.current).toMatchObject({ phase: 'done', connectionId: 'connection-q', syncedCount: 12 });
    expect(vi.mocked(sourcesApi.requestSync).mock.calls.every((call) => call[1] === 'connection-q')).toBe(true);
  });

  it('does not update the previous account after a retry read finishes during a switch', async () => {
    const oldRead = deferred<PluginConnection>();
    mockPackages(installed(), installed(FLOW(), [], 'q'));
    vi.mocked(sourcesApi.requestSync).mockRejectedValueOnce(new Error('Retry p'));
    vi.mocked(pluginsApi.getConnection).mockReturnValueOnce(oldRead.promise);
    const { result, rerender } = renderHook(({ id }) => usePluginInstallFlow(id, false), { initialProps: { id: 'p' } });
    await advance();
    act(() => result.current.retry());
    await advance();
    rerender({ id: 'q' });
    await advance(1500);
    await act(async () => oldRead.resolve(connection('p', { enabled: false, revision: 7 })));
    expect(result.current).toMatchObject({ phase: 'done', connectionId: 'connection-q' });
    expect(pluginsApi.updateConnection).not.toHaveBeenCalled();
  });

  it('does not authorize or sync an account after its delayed source lookup becomes stale', async () => {
    const oldStatus = deferred<SourceStatusResponse>();
    mockPackages(installed({ ...FLOW(), authorize_on_confirm: true }), installed(FLOW(), [], 'q'));
    vi.mocked(sourcesApi.getStatus).mockReturnValueOnce(oldStatus.promise);
    const { result, rerender } = renderHook(({ id }) => usePluginInstallFlow(id, false), { initialProps: { id: 'p' } });
    await advance();
    rerender({ id: 'q' });
    await advance(1500);
    await act(async () => oldStatus.resolve({ sources: [source()] }));
    expect(result.current.connectionId).toBe('connection-q');
    expect(sourcesApi.requestAuthorization).not.toHaveBeenCalled();
    expect(sourcesApi.requestSync).toHaveBeenCalledExactlyOnceWith('s', 'connection-q', undefined);
  });

  it('keeps stale readiness and field submissions out of the new account', async () => {
    const oldReadiness = deferred<MemoryReadinessResponse>();
    const required = field('directory', { required: true });
    mockPackages(installed(), installed(FLOW([required]), [required], 'q'));
    vi.mocked(sourcesApi.getMemoryReadiness).mockReturnValueOnce(oldReadiness.promise);
    const { result, rerender } = renderHook(({ id }) => usePluginInstallFlow(id, false), { initialProps: { id: 'p' } });
    await advance(1500);
    const oldSubmit = result.current.submitFields;
    rerender({ id: 'q' });
    await advance();
    act(() => oldSubmit({ directory: '/old' }));
    await act(async () => oldReadiness.resolve(readiness({ l1_event_count: 999 })));
    expect(result.current).toMatchObject({ phase: 'awaiting_fields', memoryCount: null, connectionId: null });
    expect(pluginsApi.createConnection).toHaveBeenCalledOnce();
    act(() => result.current.submitFields({ directory: '/new' }));
    await advance(1500);
    expect(result.current).toMatchObject({ phase: 'done', connectionId: 'connection-q', memoryCount: 12 });
  });

  it('isolates a late create when the same package is closed and reopened for a different account', async () => {
    const oldCreate = deferred<PluginConnection>();
    vi.mocked(pluginsApi.createConnection).mockReturnValueOnce(oldCreate.promise);
    const { result, rerender } = renderHook(({ id }: { id: string | null }) => usePluginInstallFlow(id, false), { initialProps: { id: 'p' as string | null } });
    await advance();
    rerender({ id: null });
    rerender({ id: 'p' });
    await advance(1500);
    await act(async () => oldCreate.resolve(connection('p', { connection_id: 'closed-account' })));
    expect(result.current).toMatchObject({ phase: 'done', connectionId: 'connection-p' });
    expect(sourcesApi.requestSync).toHaveBeenCalledExactlyOnceWith('s', 'connection-p', undefined);
  });

  it('stops after unmount even if account creation completes later', async () => {
    const pending = deferred<PluginConnection>();
    vi.mocked(pluginsApi.createConnection).mockReturnValueOnce(pending.promise);
    const { unmount } = renderHook(() => usePluginInstallFlow('p', false));
    await advance();
    unmount();
    await act(async () => pending.resolve(connection()));
    expect(sourcesApi.getStatus).not.toHaveBeenCalled();
    expect(sourcesApi.requestSync).not.toHaveBeenCalled();
  });

  it('does not create duplicate connections under strict effect replay', async () => {
    const wrapper = ({ children }: PropsWithChildren) => <StrictMode>{children}</StrictMode>;
    const { result } = renderHook(() => usePluginInstallFlow('p', false), { wrapper });
    await advance(1500);
    expect(result.current.phase).toBe('done');
    expect(pluginsApi.createConnection).toHaveBeenCalledOnce();
  });

  it('waits for registry consent and reports progress from the actual install', async () => {
    const snapshot: PluginInstallJobSnapshot = {
      job_id: 'install-1', operation: 'install', plugin_id: 'p', filename: null, status: 'running',
      stage: 'download', progress_pct: 25, message: 'Downloading', logs: [], created_at_ms: 1, updated_at_ms: 2,
    };
    const pending = deferred<PluginPackageState>();
    vi.mocked(pluginsApi.installFromRegistryWithProgress).mockImplementation((_id, _fingerprint, onProgress) => {
      onProgress?.(snapshot);
      return pending.promise;
    });
    const { result, rerender } = renderHook(({ fingerprint }: { fingerprint: string | null }) =>
      usePluginInstallFlow('p', true, 'default', fingerprint), { initialProps: { fingerprint: null as string | null } });
    await advance();
    expect(pluginsApi.installFromRegistryWithProgress).not.toHaveBeenCalled();
    expect(pluginsApi.list).not.toHaveBeenCalled();
    rerender({ fingerprint: 'confirmed' });
    await advance();
    expect(result.current.installProgress).toEqual(snapshot);
    expect(pluginsApi.list).not.toHaveBeenCalled();
    await act(async () => pending.resolve(installed()));
    await advance(1500);
    expect(result.current.phase).toBe('done');
  });

  it('clears running state before requesting new consent for a changed registry', async () => {
    const onRegistryChanged = vi.fn();
    vi.mocked(pluginsApi.installFromRegistryWithProgress).mockRejectedValue({ code: 'PLUGIN_REGISTRY_CHANGED', message: 'Registry changed' });
    const { result } = renderHook(() => usePluginInstallFlow('p', true, 'default', 'old', onRegistryChanged));
    await advance();
    expect(onRegistryChanged).toHaveBeenCalledOnce();
    expect(result.current).toMatchObject({ phase: 'loading', steps: [], installProgress: null, error: null, connectionId: null });
    expect(pluginsApi.createConnection).not.toHaveBeenCalled();
  });
});

it('ends sync promptly on a new failed job and can retry without reusing the old failure', async () => {
  const failed = { job_id: 'failed-job', mode: 'latest' as const, status: 'failed', error: 'Access to browser data denied', failure: { code: 'file_access_denied' as const, platform: 'darwin' } };
  let syncing = false;
  vi.mocked(sourcesApi.requestSync).mockImplementation(async () => {
    syncing = true;
    return { queued: true, connection_id: 'connection-p', source_name: 's' };
  });
  vi.mocked(sourcesApi.getStatus).mockImplementation(async () => ({ sources: [source({ sync_activity: syncing ? failed : null })] }));
  const { result } = renderHook(() => usePluginInstallFlow('p', false, 'first_context'));
  await advance();
  await act(async () => result.current.submitFields({}));
  await advance(1500);
  expect(result.current.phase).toBe('error');
  expect(result.current.syncFailure).toEqual(failed);
  expect(result.current.syncDeferred).toBe(false);
  expect(sourcesApi.getMemoryReadiness).not.toHaveBeenCalled();
  expect(result.current.steps.find(step => step.id === 'sync')?.status).toBe('error');
  await act(async () => result.current.retry());
  await advance(1500);
  expect(result.current.phase).toBe('running');
  vi.mocked(sourcesApi.getStatus).mockResolvedValue({ sources: [source({ last_success: 'new-success', sync_activity: { ...failed, job_id: 'retry-job', status: 'success', error: null, failure: null } })] });
  await advance(1500);
  expect(result.current.phase).toBe('done');
  expect(pluginsApi.createConnection).toHaveBeenCalledTimes(1);
});
