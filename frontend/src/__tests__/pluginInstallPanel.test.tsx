import { act, render, screen, waitFor, fireEvent } from '@testing-library/react';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { sourcesApi, type SourceStatusItem } from '../api/modules/sources';
import { pluginsApi } from '../api/modules/plugins';
import { usePluginInstallPanelStore } from '../stores/pluginInstallPanel';
import { useChatShellStore } from '../stores/chat-shell';
import { PluginInstallPanel } from '../components/plugins/PluginInstallPanel';

import { planFor } from './fixtures/pluginInstallPlan';

// Mirror the repo convention (see systemSuggestionSideCard.test.tsx): t() echoes
// the key, so assertions target the i18n key strings rather than translations.
const { translate } = vi.hoisted(() => ({ translate: vi.fn((key: string) => key) }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: translate, i18n: { language: 'zh-CN' } }),
}));

describe('PluginInstallPanel', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(pluginsApi, 'getInstallPlan').mockImplementation(async (id, update) => planFor(id, update));
    usePluginInstallPanelStore.getState().closePanel();
    vi.spyOn(pluginsApi, 'list').mockResolvedValue({ plugins: [
      'calendar', 'agent-history', 'chrome-history', 'netease-music', 'chatgpt-history', 'platform-history', 'weixin',
    ].map((pluginId) => ({ manifest: {
      plugin_id: pluginId, name: pluginId, description: `${pluginId} description`,
      settings_fields: [],
      activation_flow: ['netease-music', 'chatgpt-history', 'platform-history', 'weixin'].includes(pluginId) ? null : {
        title: pluginId, description: `${pluginId} description`, fields: [],
        enabled_key: '', configured_key: '', authorize_on_confirm: false,
      },
    } })) } as any);
    vi.spyOn(pluginsApi, 'createConnection').mockImplementation(async (pluginId) => ({
      connection_id: `${pluginId}-connection`, plugin_id: pluginId, enabled: true, revision: 1,
    } as any));
    vi.spyOn(pluginsApi, 'getConnection').mockImplementation(async (pluginId, connectionId) => ({
      connection_id: connectionId, plugin_id: pluginId, enabled: true, revision: 1,
    } as any));
  });

  it('renders nothing while the store is closed', () => {
    const { container } = render(<PluginInstallPanel />);
    expect(container).toBeEmptyDOMElement();
  });

  it.each(['default', 'source_marketplace', 'manual_source'] as const)(
    'keeps setup help and validation without redundant headings in %s', async (context) => {
      const installed = await pluginsApi.list();
      const manifest = installed.plugins[0].manifest;
      const field = {
        key: 'account', type: 'input' as const, label: 'Account',
        description: 'Only records from this account will be read.',
        required: true, options: [], section: 'general',
        section_note_translated: 'Local access permission is required.',
        surface: 'timeline' as const, order: 0,
      };
      manifest.settings_fields = [field];
      if (context === 'manual_source') manifest.activation_flow = null;
      else manifest.activation_flow!.fields = [field];
      vi.mocked(pluginsApi.list).mockResolvedValue(installed);

      render(<PluginInstallPanel />);
      act(() => usePluginInstallPanelStore.getState().openPanel('calendar', { context }));

      const account = await screen.findByRole('textbox', { name: /Account/ });
      expect(screen.queryByRole('heading', { level: 4 })).not.toBeInTheDocument();
      expect(screen.getByText(field.description)).toBeVisible();
      expect(screen.getByText(field.section_note_translated)).toBeVisible();
      const connect = screen.getByRole('button', { name: 'pluginInstallPanel.connect' });
      expect(connect).toBeDisabled();
      fireEvent.change(account, { target: { value: 'Personal' } });
      expect(connect).toBeEnabled();
      expect(pluginsApi.createConnection).not.toHaveBeenCalled();
    },
  );

  it('replaces first-context progress with permission recovery and allows skipping', async () => {
    const source: SourceStatusItem = {
      source_name: 'chrome_history', plugin_id: 'chrome-history', connection_id: 'chrome-history-connection',
      connection_display_name: 'Chrome', connection_revision: 0, contribution_id: 'chrome_history',
      display_name: 'Chrome', description: '', fields: [], current_settings: {}, enabled: true,
      sync_mode: 'interval', sync_interval_minutes: 30, storage_mode: 'local', fetch_page_content: false,
      edge_whitelist: [], supports_pull_sync: true, last_success: null,
    };
    vi.spyOn(sourcesApi, 'getStatus').mockResolvedValueOnce({ sources: [source] }).mockResolvedValue({
      sources: [{ ...source, sync_activity: {
        job_id: 'permission-failure', mode: 'latest', status: 'failed', error: 'Permission denied: History',
        failure: { code: 'file_access_denied', platform: 'darwin' },
      } }],
    });
    vi.spyOn(sourcesApi, 'requestSync').mockResolvedValue({ queued: true, connection_id: source.connection_id, source_name: source.source_name });
    const onDone = vi.fn();
    render(<PluginInstallPanel />);
    act(() => usePluginInstallPanelStore.getState().openPanel('chrome-history', { context: 'first_context', onDone }));
    fireEvent.click(await screen.findByRole('button', { name: 'pluginInstallPanel.connect' }));
    expect(await screen.findByText('sourceRecovery.permissionTitle', {}, { timeout: 8000 })).toBeInTheDocument();
    expect(screen.queryByText('pluginInstallPanel.firstContextReading')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'sourceRecovery.openSettings' })).toBeEnabled();
    expect(onDone).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'app:sourceRecovery.skip' }));
    expect(usePluginInstallPanelStore.getState().open).toBe(false);
  });

  it.each(['source_marketplace', 'first_context'] as const)(
    'offers a plugin update instead of replaying a missing timestamp in %s', async (context) => {
      const source: SourceStatusItem = {
        source_name: 'chrome_history', plugin_id: 'chrome-history', connection_id: 'chrome-history-connection',
        connection_display_name: 'Chrome', connection_revision: 1, contribution_id: 'chrome_history',
        display_name: 'Chrome', description: '', fields: [], current_settings: {}, enabled: true,
        sync_mode: 'interval', sync_interval_minutes: 30, storage_mode: 'local', fetch_page_content: false,
        edge_whitelist: [], supports_pull_sync: true,
      };
      vi.spyOn(sourcesApi, 'getStatus').mockResolvedValueOnce({ sources: [source] }).mockResolvedValue({
        sources: [{ ...source, sync_activity: {
          job_id: 'invalid', mode: 'latest', status: 'failed', error: 'Raw technical diagnostic',
          failure: { code: 'missing_observation_time', platform: 'darwin' },
        } }],
      });
      const request = vi.spyOn(sourcesApi, 'requestSync').mockResolvedValue({
        queued: true, connection_id: source.connection_id, source_name: source.source_name,
      });
      const onDone = vi.fn();
      render(<PluginInstallPanel />);
      act(() => usePluginInstallPanelStore.getState().openPanel('chrome-history', { context, onDone }));
      if (context === 'first_context') {
        fireEvent.click(await screen.findByRole('button', { name: 'pluginInstallPanel.connect' }));
      }
      expect(await screen.findByText('sourceRecovery.missingTimeTitle', {}, { timeout: 8000 })).toBeVisible();
      expect(screen.getByText('Raw technical diagnostic')).not.toBeVisible();
      expect(screen.queryByRole('button', { name: 'pluginInstallPanel.errorRetry' })).not.toBeInTheDocument();
      const marketplace = screen.queryByRole('button', { name: 'settings.timeline.actions.browseMarketplace' });
      if (context === 'first_context') {
        expect(screen.getByText('sourceRecovery.updatePluginAfterSetup')).toBeVisible();
        expect(marketplace).toBeNull();
        fireEvent.click(screen.getByRole('button', { name: 'app:sourceRecovery.skip' }));
      } else {
        expect(screen.getByText('sourceRecovery.updatePluginHelp')).toBeVisible();
        fireEvent.click(marketplace!);
        expect(useChatShellStore.getState().activePanel).toBe('settings');
        expect(useChatShellStore.getState().settingsNavigationIntent?.section).toBe('pluginsMarketplace');
        useChatShellStore.getState().resetPanel();
      }
      expect(usePluginInstallPanelStore.getState().open).toBe(false);
      expect(request).toHaveBeenCalledOnce();
      expect(onDone).not.toHaveBeenCalled();
    },
  );

  it('shows the calendar picker after authorization and never syncs an empty selection', async () => {
    const packages = await pluginsApi.list();
    const calendar = packages.plugins[0].manifest;
    const key = 'sources.calendar.selected_calendar_ids';
    calendar.activation_flow = {
      title: 'Calendar', description: '', fields: [], enabled_key: 'sources.calendar.enabled',
      configured_key: 'sources.calendar.configured', authorize_on_confirm: true,
      confirm_label: 'Authorize', cancel_label: 'Cancel',
    };
    calendar.settings_ui_blocks = [{
      block_id: 'calendars', type: 'resource_picker', title: 'Calendars', description: '',
      resource_name: 'calendar_lists', value_key: key, presentation: 'calendar_list',
      depends_on_key: 'sources.calendar.configured', depends_on_values: ['true'],
    }];
    calendar.settings_fields = [key, 'sources.calendar.enabled', 'sources.calendar.configured'].map(name => ({
      key: name, type: name === key ? 'tags' : 'switch', label: name, default: name === key ? [] : false,
      description: '', required: false, options: [], section: 'advanced', surface: 'extensions', order: 0,
    }));
    vi.mocked(pluginsApi.list).mockResolvedValue(packages);
    const info: SourceStatusItem = {
      source_name: 'calendar', plugin_id: 'calendar', connection_id: 'calendar-connection',
      connection_display_name: 'Local', connection_revision: 1, contribution_id: 'calendar', display_name: 'Local',
      description: '', fields: [], current_settings: {}, enabled: false, sync_mode: 'interval',
      sync_interval_minutes: 30, storage_mode: 'events', fetch_page_content: false, edge_whitelist: [],
      supports_pull_sync: true,
    };
    vi.spyOn(sourcesApi, 'getStatus').mockResolvedValue({ sources: [info] });
    vi.spyOn(sourcesApi, 'requestAuthorization').mockResolvedValue({
      authorized: true, requested_types: ['calendar'], granted_types: ['calendar'], denied_types: [],
    });
    vi.spyOn(pluginsApi, 'getSettingsResource').mockResolvedValue({
      connection_id: 'calendar-connection', plugin_id: 'calendar', resource_name: 'calendar_lists',
      resource_type: 'collection', data: { groups: [{
        group_id: 'local', label: 'Local', items: [{ item_id: 'id1', label: 'Work calendar' }],
      }] },
    });
    const sync = vi.spyOn(sourcesApi, 'requestSync');
    render(<PluginInstallPanel />);
    act(() => usePluginInstallPanelStore.getState().openPanel('calendar', { context: 'source_marketplace' }));
    const checkbox = await screen.findByRole('checkbox', { name: 'Work calendar' });
    expect(sourcesApi.requestAuthorization).toHaveBeenCalledOnce();
    const connect = screen.getByRole('button', { name: 'pluginInstallPanel.connect' });
    expect(connect).toBeDisabled();
    fireEvent.click(checkbox);
    expect(connect).toBeEnabled();
    fireEvent.click(checkbox);
    expect(connect).toBeDisabled();
    expect(sync).not.toHaveBeenCalled();
    act(() => usePluginInstallPanelStore.getState().closePanel());
  });

  it('runs a source-marketplace flow to a source handoff', async () => {
    vi.spyOn(sourcesApi, 'getStatus')
      .mockResolvedValueOnce({
        sources: [
          {
            source_name: 's',
            plugin_id: 'calendar', connection_id: 'calendar-connection',
            activation_flow: {
              enabled_key: 'sources.s.enabled',
              configured_key: 'sources.s.configured',
              fields: [],
              authorize_on_confirm: false,
            },
            last_success: null,
            last_result_count: 0,
          },
        ],
      } as any)
      .mockResolvedValue({
        sources: [
          { source_name: 's', plugin_id: 'calendar', connection_id: 'calendar-connection', last_success: 'x', last_result_count: 9 },
        ],
      } as any);
    vi.spyOn(sourcesApi, 'requestSync').mockResolvedValue({ queued: true, connection_id: 'calendar-connection', source_name: 's' } as any);
    vi.spyOn(sourcesApi, 'getMemoryReadiness').mockResolvedValue({
      connection_id: 'calendar-connection',
      source_name: 's',
      l1_event_count: 9,
      l2_ready: true,
      l2_total_count: 9,
      l2_processed_count: 9,
      l2_remaining_count: 0,
      l2_failed_count: 0,
    } as any);

    let pluginsChangedFired = false;
    const onPluginsChanged = () => { pluginsChangedFired = true; };
    window.addEventListener('magi-plugins-changed', onPluginsChanged);

    const onDone = vi.fn();
    render(<PluginInstallPanel />);
    usePluginInstallPanelStore.getState().openPanel('calendar', {
      context: 'source_marketplace',
      onDone,
    });

    // The flow polls /sources/status once at SYNC_POLL_MS (1500ms) before the
    // sync step completes, so allow generous headroom over the default 5s. The
    // memory step now shows the organized-progress detail; assert it plus the
    // terminal "Done" close button (only rendered once the flow settles).
    await waitFor(
      () => {
        expect(screen.getAllByText(/pluginInstallPanel\.memoryProgress/).length).toBeGreaterThan(0);
        expect(screen.getAllByText('pluginInstallPanel.readyTitle')).toHaveLength(2);
        expect(screen.getByText('pluginInstallPanel.sourceDescription')).toBeInTheDocument();
        expect(
          screen.getByRole('button', { name: 'pluginInstallPanel.viewSource' }),
        ).toBeInTheDocument();
      },
      { timeout: 8000 },
    );

    // onDone fires exactly once when the flow reaches `done`.
    expect(onDone).toHaveBeenCalledTimes(1);
    // A completed connect flow broadcasts PLUGINS_CHANGED so suggestion surfaces refresh.
    expect(pluginsChangedFired).toBe(true);
    window.removeEventListener('magi-plugins-changed', onPluginsChanged);
  }, 12000);

  it('disables the close button while memory is still importing', async () => {
    vi.spyOn(sourcesApi, 'getStatus')
      .mockResolvedValueOnce({
        sources: [
          {
            source_name: 'agent_history',
            plugin_id: 'agent-history', connection_id: 'agent-history-connection',
            activation_flow: {
              enabled_key: 'sources.agent_history.enabled',
              configured_key: 'sources.agent_history.configured',
              fields: [],
              authorize_on_confirm: false,
            },
            last_success: null,
            last_result_count: 0,
          },
        ],
      } as any)
      .mockResolvedValue({
        sources: [
          {
            source_name: 'agent_history',
            plugin_id: 'agent-history', connection_id: 'agent-history-connection',
            last_success: 'x',
            last_result_count: 34,
          },
        ],
      } as any);
    vi.spyOn(sourcesApi, 'requestSync').mockResolvedValue({
      queued: true, connection_id: 'agent-history-connection',
      source_name: 'agent_history',
    } as any);
    let resolveReadiness: ((value: any) => void) | null = null;
    vi.spyOn(sourcesApi, 'getMemoryReadiness').mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveReadiness = resolve;
        }) as any,
    );

    render(<PluginInstallPanel />);
    act(() => {
      usePluginInstallPanelStore.getState().openPanel('agent-history');
    });

    await waitFor(
      () => {
        expect(screen.getByTestId('step-memory-status')).toHaveAttribute('data-status', 'running');
      },
      { timeout: 8000 },
    );
    expect(screen.getByRole('button', { name: 'pluginInstallPanel.close' })).toBeDisabled();

    await act(async () => {
      resolveReadiness?.({ connection_id: 'agent-history-connection',
        source_name: 'agent_history',
        l1_event_count: 34,
        l2_ready: true,
        l2_total_count: 34,
        l2_processed_count: 34,
        l2_remaining_count: 0,
      });
    });
    await waitFor(
      () => {
        expect(screen.getByRole('button', { name: 'pluginInstallPanel.close' })).not.toBeDisabled();
      },
      { timeout: 8000 },
    );
  }, 12000);

  it('clears the previous flow before opening another plugin', async () => {
    vi.spyOn(sourcesApi, 'getStatus')
      .mockResolvedValueOnce({
        sources: [
          {
            source_name: 'chrome_history',
            plugin_id: 'chrome-history', connection_id: 'chrome-history-connection',
            description: 'Chrome desc',
            activation_flow: {
              enabled_key: 'sources.chrome_history.enabled',
              configured_key: 'sources.chrome_history.configured',
              fields: [],
              authorize_on_confirm: false,
            },
            last_success: null,
            last_result_count: 0,
          },
        ],
      } as any)
      .mockResolvedValueOnce({
        sources: [
          {
            source_name: 'chrome_history',
            plugin_id: 'chrome-history', connection_id: 'chrome-history-connection',
            description: 'Chrome desc',
            last_success: 'chrome-done',
            last_result_count: 9,
          },
        ],
      } as any)
      .mockResolvedValue({
        sources: [
          {
            source_name: 'agent_history',
            plugin_id: 'agent-history', connection_id: 'agent-history-connection',
            description: 'Agent desc',
            activation_flow: {
              enabled_key: 'sources.agent_history.enabled',
              configured_key: 'sources.agent_history.configured',
              fields: [],
              authorize_on_confirm: false,
            },
            last_success: null,
            last_result_count: 0,
          },
        ],
      } as any);
    vi.spyOn(sourcesApi, 'requestSync').mockResolvedValue({
      queued: true, connection_id: 'chrome-history-connection',
      source_name: 'chrome_history',
    } as any);
    vi.spyOn(sourcesApi, 'getMemoryReadiness').mockResolvedValue({
      connection_id: 'chrome-history-connection',
      source_name: 'chrome_history',
      l1_event_count: 9,
      l2_ready: true,
      l2_total_count: 9,
      l2_processed_count: 9,
      l2_remaining_count: 0,
      l2_failed_count: 0,
    } as any);

    const firstDone = vi.fn();
    const secondDone = vi.fn();
    render(<PluginInstallPanel />);
    act(() => {
      usePluginInstallPanelStore.getState().openPanel('chrome-history', { onDone: firstDone });
    });

    await waitFor(() => expect(firstDone).toHaveBeenCalledTimes(1), { timeout: 8000 });

    fireEvent.click(screen.getByRole('button', { name: 'pluginInstallPanel.close' }));
    act(() => {
      usePluginInstallPanelStore.getState().openPanel('agent-history', {
        onDone: secondDone,
        pluginName: 'Agent History',
        pluginIcon: 'lucide:bot',
      });
    });

    expect(screen.getByText('Agent History')).toBeInTheDocument();
    expect(screen.getByTestId('plugin-icon-fallback')).toBeInTheDocument();
    expect(secondDone).not.toHaveBeenCalled();
    expect(screen.queryByText('Chrome desc')).not.toBeInTheDocument();
    expect(screen.queryByText('pluginInstallPanel.readyTitle')).not.toBeInTheDocument();
  }, 12000);

  it.each([
    [0, 'readyTitle'], [2, 'memoryPartiallyFailed'], [122, 'memoryFailed'],
  ] as const)('shows organization outcomes for the whole connection with %i failures', async (failed, title) => {
    vi.spyOn(sourcesApi, 'getStatus')
      .mockResolvedValueOnce({
        sources: [
          {
            source_name: 'chrome_history',
            plugin_id: 'chrome-history', connection_id: 'chrome-history-connection',
            activation_flow: {
              enabled_key: 'sources.chrome_history.enabled',
              configured_key: 'sources.chrome_history.configured',
              fields: [],
              authorize_on_confirm: false,
            },
            last_success: null,
            last_result_count: 0,
          },
        ],
      } as any)
      .mockResolvedValue({
        sources: [
          {
            source_name: 'chrome_history',
            plugin_id: 'chrome-history', connection_id: 'chrome-history-connection',
            last_success: 'x',
            last_result_count: 12,
          },
        ],
      } as any);
    vi.spyOn(sourcesApi, 'requestSync').mockResolvedValue({
      queued: true, connection_id: 'chrome-history-connection',
      source_name: 'chrome_history',
    } as any);
    vi.spyOn(sourcesApi, 'getMemoryReadiness').mockResolvedValue({
      connection_id: 'chrome-history-connection',
      source_name: 'chrome_history',
      l1_event_count: 122,
      l2_ready: failed === 0,
      l2_total_count: 122,
      l2_processed_count: 122 - failed,
      l2_failed_count: failed,
      l2_remaining_count: 0,
    } as any);

    render(<PluginInstallPanel />);
    act(() => {
      usePluginInstallPanelStore.getState().openPanel('chrome-history');
    });

    await screen.findAllByText(`pluginInstallPanel.${title}`, undefined, { timeout: 8000 });
    const detail = failed ? 'pluginInstallPanel.memoryProgressWithFailures' : 'pluginInstallPanel.memoryProgress';
    expect(screen.getAllByText(detail)[0]).toBeVisible();
    expect(translate).toHaveBeenCalledWith(detail, { processed: 122 - failed, total: 122, failed, remaining: 0 });
    expect(screen.getByTestId('step-memory-status')).toHaveAttribute('data-status', failed ? 'error' : 'done');
    expect(screen.getByRole('button', { name: 'pluginInstallPanel.close' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: 'pluginInstallPanel.errorRetry' })).not.toBeInTheDocument();
  }, 12000);

  it('uses first-context copy when onboarding only prepares initial context', async () => {
    vi.spyOn(sourcesApi, 'getStatus')
      .mockResolvedValueOnce({
        sources: [
          {
            source_name: 'chrome_history',
            plugin_id: 'chrome-history', connection_id: 'chrome-history-connection',
            activation_flow: {
              enabled_key: 'sources.chrome_history.enabled',
              configured_key: 'sources.chrome_history.configured',
              fields: [],
              authorize_on_confirm: false,
            },
            last_success: null,
            last_result_count: 0,
          },
        ],
      } as any)
      .mockResolvedValue({
        sources: [
          {
            source_name: 'chrome_history',
            plugin_id: 'chrome-history', connection_id: 'chrome-history-connection',
            last_success: 'x',
            last_result_count: 125,
          },
        ],
      } as any);
    vi.spyOn(sourcesApi, 'requestSync').mockResolvedValue({
      queued: true, connection_id: 'chrome-history-connection',
      source_name: 'chrome_history',
    } as any);
    vi.spyOn(sourcesApi, 'getMemoryReadiness').mockResolvedValue({
      connection_id: 'chrome-history-connection',
      source_name: 'chrome_history',
      l1_event_count: 125,
      l2_ready: false,
      l2_total_count: 125,
      l2_processed_count: 101,
      l2_remaining_count: 24,
      l2_failed_count: 0,
    } as any);

    const onDone = vi.fn();
    render(<PluginInstallPanel />);
    act(() => {
      usePluginInstallPanelStore.getState().openPanel('chrome-history', {
        context: 'first_context',
        onDone,
      });
    });

    fireEvent.click(await screen.findByRole('button', { name: 'pluginInstallPanel.connect' }));

    await waitFor(
      () => {
        expect(screen.getByText('pluginInstallPanel.firstContextDescription')).toBeInTheDocument();
        expect(screen.getAllByText('pluginInstallPanel.firstContextReadyTitle').length).toBeGreaterThan(0);
        expect(screen.getAllByText('pluginInstallPanel.firstContextPrepared').length).toBeGreaterThan(0);
        expect(screen.getByText('pluginInstallPanel.firstContextBackfillHint')).toBeInTheDocument();
        expect(screen.queryByText('pluginInstallPanel.stepMemory')).not.toBeInTheDocument();
        expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
        expect(screen.queryByText('pluginInstallPanel.memoryReadying')).not.toBeInTheDocument();
      },
      { timeout: 8000 },
    );
    expect(onDone).toHaveBeenCalledWith({
      pluginId: 'chrome-history',
      connectionId: 'chrome-history-connection',
      sourceName: 'chrome_history',
      firstContextCount: 125,
    });
  }, 12000);

  it('explains raw history reads that produce no new memory input', async () => {
    vi.spyOn(sourcesApi, 'getStatus')
      .mockResolvedValueOnce({
        sources: [
          {
            source_name: 's',
            plugin_id: 'chrome-history', connection_id: 'chrome-history-connection',
            activation_flow: {
              enabled_key: 'sources.s.enabled',
              configured_key: 'sources.s.configured',
              fields: [],
              authorize_on_confirm: false,
            },
            last_success: null,
            last_result_count: 0,
            last_raw_result_count: 0,
          },
        ],
      } as any)
      .mockResolvedValue({
        sources: [
          {
            source_name: 's',
            plugin_id: 'chrome-history', connection_id: 'chrome-history-connection',
            last_success: 'x',
            last_result_count: 0,
            last_raw_result_count: 7,
          },
        ],
      } as any);
    vi.spyOn(sourcesApi, 'requestSync').mockResolvedValue({ queued: true, connection_id: 'chrome-history-connection', source_name: 's' } as any);
    vi.spyOn(sourcesApi, 'getMemoryReadiness').mockResolvedValue({
      connection_id: 'chrome-history-connection',
      source_name: 's',
      l1_event_count: 0,
      l2_ready: false,
      l2_total_count: 0,
      l2_processed_count: 0,
      l2_remaining_count: 0,
      l2_failed_count: 0,
    } as any);

    render(<PluginInstallPanel />);
    usePluginInstallPanelStore.getState().openPanel('chrome-history');

    await waitFor(
      () => {
        expect(screen.getAllByText('pluginInstallPanel.syncedRawOnly').length).toBeGreaterThan(0);
        expect(screen.getAllByText('pluginInstallPanel.memoryEmptyAfterRaw').length).toBeGreaterThan(0);
        expect(screen.getAllByText('pluginInstallPanel.memoryNoNewTitle').length).toBeGreaterThan(0);
        expect(screen.queryByText('pluginInstallPanel.memoryReadying')).not.toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'pluginInstallPanel.close' })).toBeInTheDocument();
      },
      { timeout: 8000 },
    );
  }, 12000);

  it('shows the capability consent before installing in install mode', async () => {
    vi.spyOn(pluginsApi, 'getRegistry').mockResolvedValue({
      plugins: [
        {
          protocol_version: 2, min_sdk_version: '0.2.0', execution_mode: 'trusted_process',
          settings_fields: [], settings_actions: [], settings_resources: [], settings_ui_blocks: [],
          plugin_id: 'netease-music', connection_id: 'netease-music-connection',
          name: 'NetEase',
          name_i18n: {},
          version: '0.1.2',
          official: true,
          icon: 'brand:neteasecloudmusic',
          capabilities: [{ capability: 'network', scope: ['ws.audioscrobbler.com'] }],
        },
      ],
      registry_version: '5',
      install_fingerprint: 'fingerprint-2',
    } as any);
    const installSpy = vi
      .spyOn(pluginsApi, 'installFromRegistryWithProgress')
      .mockResolvedValue({} as any);
    // After install the flow fetches status; no activation flow → it short-circuits.
    vi.spyOn(sourcesApi, 'getStatus').mockResolvedValue({
      sources: [{ source_name: 's', plugin_id: 'netease-music', connection_id: 'netease-music-connection', activation_flow: null }],
    } as any);

    render(<PluginInstallPanel />);
    usePluginInstallPanelStore.getState().openPanel('netease-music', { install: true });

    // Consent dialog appears and nothing is installed yet.
    await waitFor(() =>
      expect(
        screen.getByText(/settings\.marketplace\.plan\.title/),
      ).toBeInTheDocument(),
    );
    await waitFor(() => expect(screen.getByRole('button', { name: 'settings.marketplace.plan.confirm' })).toBeEnabled());
    expect(installSpy).not.toHaveBeenCalled();

    // Confirming consent proceeds to the install.
    fireEvent.click(
      screen.getByRole('button', { name: 'settings.marketplace.plan.confirm' }),
    );
    await waitFor(() =>
      expect(installSpy).toHaveBeenCalledWith(
        'netease-music',
        planFor('netease-music').fingerprint,
        expect.anything(),
      ),
    );
  });

  it('installs and enables a history importer without syncing a source', async () => {
    vi.spyOn(pluginsApi, 'getRegistry').mockResolvedValue({
      plugins: [
        {
          protocol_version: 2, min_sdk_version: '0.2.0', execution_mode: 'trusted_process',
          settings_fields: [], settings_actions: [], settings_resources: [], settings_ui_blocks: [],
          plugin_id: 'chatgpt-history', connection_id: 'chatgpt-history-connection',
          name: 'ChatGPT history',
          name_i18n: {},
          version: '0.1.0',
          official: true,
          icon: 'lucide:messages-square',
          capabilities: [],
        },
      ],
      registry_version: '5',
      install_fingerprint: 'history-import-fingerprint',
    } as any);
    const installSpy = vi
      .spyOn(pluginsApi, 'installFromRegistryWithProgress')
      .mockResolvedValue({} as any);
    const statusSpy = vi.spyOn(sourcesApi, 'getStatus');
    const connectionSpy = vi.mocked(pluginsApi.createConnection);
    const syncSpy = vi.spyOn(sourcesApi, 'requestSync');
    const onDone = vi.fn();

    render(<PluginInstallPanel />);
    act(() => {
      usePluginInstallPanelStore.getState().openPanel('chatgpt-history', {
        install: true,
        context: 'history_import',
        onDone,
      });
    });

    fireEvent.click(
      await screen.findByRole('button', {
        name: 'settings.marketplace.plan.confirm',
      }),
    );

    await waitFor(() => {
      expect(screen.getByText('pluginInstallPanel.importerInstalledDescription')).toBeInTheDocument();
      expect(onDone).toHaveBeenCalledTimes(1);
    });
    expect(installSpy).toHaveBeenCalledWith(
      'chatgpt-history',
      planFor('chatgpt-history').fingerprint,
      expect.anything(),
    );
    expect(statusSpy).not.toHaveBeenCalled();
    expect(connectionSpy).toHaveBeenCalledWith('chatgpt-history', expect.objectContaining({ enabled: true }));
    expect(onDone).toHaveBeenCalledWith(expect.objectContaining({ connectionId: 'chatgpt-history-connection' }));
    expect(syncSpy).not.toHaveBeenCalled();
  });

  it('retries connection creation after a history importer was installed successfully', async () => {
    vi.spyOn(pluginsApi, 'getRegistry').mockResolvedValue({
      plugins: [
        {
          protocol_version: 2, min_sdk_version: '0.2.0', execution_mode: 'trusted_process',
          settings_fields: [], settings_actions: [], settings_resources: [], settings_ui_blocks: [],
          plugin_id: 'platform-history', connection_id: 'platform-history-connection',
          name: 'Platform history',
          name_i18n: {},
          version: '0.1.0',
          official: true,
          icon: 'lucide:messages-square',
          capabilities: [],
        },
      ],
      registry_version: '5',
      install_fingerprint: 'history-import-fingerprint',
    } as any);
    const installSpy = vi
      .spyOn(pluginsApi, 'installFromRegistryWithProgress')
      .mockResolvedValue({} as any);
    const connectionSpy = vi
      .spyOn(pluginsApi, 'createConnection')
      .mockRejectedValueOnce(new Error('enable_failed'))
      .mockResolvedValueOnce({ connection_id: 'platform-history-connection', plugin_id: 'platform-history', enabled: true, revision: 1 } as any);
    const onDone = vi.fn();

    render(<PluginInstallPanel />);
    act(() => {
      usePluginInstallPanelStore.getState().openPanel('platform-history', {
        install: true,
        context: 'history_import',
        onDone,
      });
    });

    fireEvent.click(
      await screen.findByRole('button', {
        name: 'settings.marketplace.plan.confirm',
      }),
    );
    expect(await screen.findByText('enable_failed')).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole('button', { name: 'pluginInstallPanel.errorRetry' }),
    );

    await waitFor(() => expect(onDone).toHaveBeenCalledTimes(1));
    expect(installSpy).toHaveBeenCalledTimes(1);
    expect(connectionSpy).toHaveBeenCalledTimes(2);
  });

  it('does not allow consent when the requested plugin is absent from the registry', async () => {
    vi.mocked(pluginsApi.getInstallPlan).mockRejectedValue(new Error('Plugin not found'));
    const installSpy = vi
      .spyOn(pluginsApi, 'installFromRegistryWithProgress')
      .mockResolvedValue({} as any);

    render(<PluginInstallPanel />);
    act(() => {
      usePluginInstallPanelStore.getState().openPanel('missing-plugin', { install: true });
    });

    expect(
      await screen.findByText('settings.marketplace.plan.failed'),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'settings.marketplace.plan.confirm' }),
    ).toBeDisabled();

    fireEvent.click(
      screen.getByRole('button', { name: 'settings.marketplace.plan.confirm' }),
    );
    expect(installSpy).not.toHaveBeenCalled();
  });

  it('keeps consent disabled when the registry cannot be loaded', async () => {
    vi.mocked(pluginsApi.getInstallPlan).mockRejectedValue(new Error('offline'));
    const installSpy = vi
      .spyOn(pluginsApi, 'installFromRegistryWithProgress')
      .mockResolvedValue({} as any);

    render(<PluginInstallPanel />);
    act(() => {
      usePluginInstallPanelStore.getState().openPanel('missing-plugin', { install: true });
    });

    expect(
      await screen.findByText('settings.marketplace.plan.failed'),
    ).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'settings.marketplace.plan.confirm' }),
    ).toBeDisabled();
    expect(installSpy).not.toHaveBeenCalled();
  });

  it('shows the unsupported message when the source has no activation flow', async () => {
    vi.spyOn(sourcesApi, 'getStatus').mockResolvedValue({
      sources: [{ source_name: 's', plugin_id: 'weixin', connection_id: 'weixin-connection', activation_flow: null }],
    } as any);

    render(<PluginInstallPanel />);
    usePluginInstallPanelStore.getState().openPanel('weixin');

    await waitFor(() =>
      expect(screen.getByText('pluginInstallPanel.unsupported')).toBeInTheDocument(),
    );
  });

  it('wires Request access to sourcesApi.requestAuthorization on permission_required sync failure', async () => {
    let syncing = false;
    vi.spyOn(sourcesApi, 'getStatus').mockImplementation(async () => ({
      sources: [
        {
          source_name: 'calendar',
          plugin_id: 'calendar',
          connection_id: 'calendar-connection',
          description: 'Calendar desc',
          activation_flow: {
            enabled_key: 'sources.calendar.enabled',
            configured_key: 'sources.calendar.configured',
            fields: [],
            authorize_on_confirm: false,
          },
          last_success: null,
          last_error: syncing ? 'Calendar access denied' : null,
          last_result_count: 0,
          sync_activity: syncing
            ? {
                job_id: 'job-1',
                mode: 'latest',
                status: 'failed',
                error: 'Calendar access denied',
                failure: { code: 'permission_required', platform: 'darwin' },
              }
            : null,
        },
      ],
    }) as any);
    vi.spyOn(sourcesApi, 'requestSync').mockImplementation(async () => {
      syncing = true;
      return {
        queued: true,
        connection_id: 'calendar-connection',
        source_name: 'calendar',
      } as any;
    });
    const authorizeSpy = vi.spyOn(sourcesApi, 'requestAuthorization').mockResolvedValue({
      source_name: 'calendar',
      authorized: true,
      message: 'ok',
    } as any);

    render(<PluginInstallPanel />);
    act(() => {
      usePluginInstallPanelStore.getState().openPanel('calendar', { context: 'first_context' });
    });

    const connectButton = await screen.findByRole('button', { name: 'pluginInstallPanel.connect' });
    fireEvent.click(connectButton);

    const authorizeButton = await screen.findByRole(
      'button',
      { name: 'sourceRecovery.authorize' },
      { timeout: 6000 },
    );
    fireEvent.click(authorizeButton);

    await waitFor(() =>
      expect(authorizeSpy).toHaveBeenCalledWith('calendar', 'calendar-connection', {}),
    );
  }, 10000);
});
