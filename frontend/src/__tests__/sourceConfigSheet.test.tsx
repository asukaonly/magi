import { SourceBackfillDialog, sourceRangeStart } from '@/components/sources/SourceBackfillDialog';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { pluginsApi } from '@/api/modules/plugins';
import { sourcesApi, type SourceStatusItem } from '@/api/modules/sources';
import { AddSourceSheet } from '@/components/sources/AddSourceSheet';
import { SourceConfigSheet } from '@/components/sources/SourceConfigSheet';
import { usePluginInstallPanelStore } from '@/stores/pluginInstallPanel';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, params?: Record<string, unknown>) =>
      params && typeof params.source === 'string' ? `${key}:${params.source}` : key,
    i18n: { language: 'en', resolvedLanguage: 'en' },
  }),
}));

vi.mock('sonner', () => ({
  toast: {
    success: vi.fn(),
    error: vi.fn(),
  },
}));

vi.mock('@/api/modules/plugins', async () => {
  const actual = await vi.importActual<typeof import('@/api/modules/plugins')>('@/api/modules/plugins');
  return {
    ...actual,
    pluginsApi: {
      ...actual.pluginsApi,
      list: vi.fn(),
      getSourceCatalog: vi.fn(),
      getConnection: vi.fn(),
      updateConnection: vi.fn(),
      startSettingsAction: vi.fn(),
    },
  };
});

const chromePersonal: SourceStatusItem = {
  source_name: 'chrome_history',
  plugin_id: 'chrome-history',
  connection_id: 'chrome-personal',
  connection_display_name: 'Personal Chrome',
  connection_revision: 2,
  contribution_id: 'timeline.chrome_history',
  display_name: 'Chrome History',
  description: 'Browser browsing history.',
  capability_id: 'chrome_history',
  capability_display_name: 'Chrome History',
  fields: [
    {
      key: 'sources.chrome_history.enabled',
      type: 'switch',
      label: 'Enable Chrome History',
      description: 'Sync Chrome browsing history',
      default: true,
      required: false,
      options: [],
      section: 'general',
      surface: 'timeline',
      order: 1,
    },
    {
      key: 'sources.chrome_history.fetch_page_content',
      type: 'switch',
      label: 'Fetch Page Content',
      description: 'Download visited page text',
      default: false,
      required: false,
      options: [],
      section: 'general',
      surface: 'timeline',
      order: 2,
    },
  ],
  current_settings: {
    'sources.chrome_history.enabled': true,
    'sources.chrome_history.fetch_page_content': false,
  },
  enabled: true,
  sync_mode: 'interval',
  sync_interval_minutes: 30,
  storage_mode: 'managed',
  fetch_page_content: false,
  edge_whitelist: [],
  supports_pull_sync: true,
  backfill_timezone: 'Asia/Shanghai',
  backfill_scopes: ['last_7_days', 'last_30_days', 'custom', 'full'],
  status: 'healthy',
};

const chromeWork: SourceStatusItem = {
  ...chromePersonal,
  connection_id: 'chrome-work',
  connection_display_name: 'Work Chrome',
  connection_revision: 5,
  current_settings: {
    'sources.chrome_history.enabled': true,
    'sources.chrome_history.fetch_page_content': false,
  },
};

describe('In-place source management sheets', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    usePluginInstallPanelStore.getState().closePanel();
    vi.mocked(pluginsApi.getSourceCatalog).mockResolvedValue({
      catalog_mode: 'full',
      items: [
        {
          plugin_id: 'calendar',
          name: 'Calendar',
          name_i18n: { en: 'Calendar', zh: '日历' },
          description: 'macOS Calendar events',
          description_i18n: { en: 'macOS Calendar events', zh: 'macOS 日历日程' },
          icon: 'calendar',
          installed: false,
          scope: { mode: 'local' },
          status: 'available',
        },
        {
          plugin_id: 'chrome-history',
          name: 'Chrome History',
          name_i18n: { en: 'Chrome History', zh: 'Chrome 历史' },
          description: 'Browser history',
          description_i18n: { en: 'Browser history', zh: '浏览器记录' },
          icon: 'globe',
          installed: true,
          scope: null,
          status: 'connected',
        },
        {
          plugin_id: 'custom-rss',
          name: 'Custom RSS',
          name_i18n: { en: 'Custom RSS', zh: '自定义 RSS' },
          description: 'Requires manual configuration',
          description_i18n: {},
          icon: 'rss',
          installed: false,
          scope: null,
          status: 'setup_in_settings',
        },
        {
          plugin_id: 'screen-time',
          name: 'Screen Time',
          name_i18n: { en: 'Screen Time', zh: '屏幕使用时间' },
          description: 'macOS only',
          description_i18n: {},
          icon: 'clock',
          installed: false,
          scope: null,
          status: 'unsupported_platform',
        },
      ],
    });
    vi.mocked(pluginsApi.getConnection).mockImplementation(async (_pluginId, connectionId) => ({
      connection_id: connectionId,
      plugin_id: 'chrome-history',
      display_name: connectionId === 'chrome-work' ? 'Work Chrome' : 'Personal Chrome',
      enabled: true,
      revision: connectionId === 'chrome-work' ? 5 : 2,
      settings: { sources: { chrome_history: { enabled: true } } },
    }) as never);
    vi.mocked(pluginsApi.updateConnection).mockImplementation(async (_pluginId, connectionId) => ({
      connection_id: connectionId,
      plugin_id: 'chrome-history',
      display_name: connectionId === 'chrome-work' ? 'Work Chrome' : 'Personal Chrome',
      enabled: true,
      revision: connectionId === 'chrome-work' ? 6 : 3,
      settings: { sources: { chrome_history: { enabled: true, fetch_page_content: true } } },
    }) as never);
  });

  it('AddSourceSheet renders full source catalog statuses and routes each action appropriately', async () => {
    const user = userEvent.setup();
    const onOpenChange = vi.fn();
    const onOpenFullMarketplace = vi.fn();

    render(
      <AddSourceSheet
        open
        onOpenChange={onOpenChange}
        onOpenFullMarketplace={onOpenFullMarketplace}
      />,
    );

    const calendarRow = await screen.findByTestId('add-source-item-calendar');
    expect(calendarRow).toHaveAttribute('data-source-status', 'available');

    const manualRow = screen.getByTestId('add-source-item-custom-rss');
    expect(manualRow).toHaveAttribute('data-source-status', 'setup_in_settings');
    expect(manualRow).toHaveTextContent('memory.sourcesPage.addSheet.statuses.setup_in_settings');

    const unsupportedRow = screen.getByTestId('add-source-item-screen-time');
    expect(unsupportedRow).toHaveAttribute('data-source-status', 'unsupported_platform');
    expect(within(unsupportedRow).getByRole('button', { name: 'memory.sourcesPage.addSheet.unavailableAction' })).toBeDisabled();

    await user.click(
      within(calendarRow).getByRole('button', { name: 'memory.sourcesPage.addSheet.installAndConnect' }),
    );
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(usePluginInstallPanelStore.getState()).toMatchObject({
      open: true,
      pluginId: 'calendar',
      installMode: true,
      context: 'source_marketplace',
      sourceScope: { mode: 'local' },
    });

    await user.click(
      within(manualRow).getByRole('button', { name: 'memory.sourcesPage.addSheet.manualSetup' }),
    );
    expect(usePluginInstallPanelStore.getState()).toMatchObject({
      open: true, pluginId: 'custom-rss', installMode: true, context: 'manual_source',
    });
    expect(onOpenFullMarketplace).not.toHaveBeenCalled();
  });

  it('opens setup for the installed browser chosen beside an already connected browser', async () => {
    const user = userEvent.setup();
    const browser = {
      name_i18n: {}, description: '', description_i18n: {}, icon: 'globe', installed: true, scope: { mode: 'local' },
    };
    vi.mocked(pluginsApi.getSourceCatalog).mockResolvedValueOnce({
      catalog_mode: 'full',
      items: [
        { ...browser, plugin_id: 'chrome-history', name: 'Chrome', status: 'connected' },
        { ...browser, plugin_id: 'safari-history', name: 'Safari', status: 'available' },
      ],
    });

    render(<AddSourceSheet open onOpenChange={vi.fn()} />);
    const safari = await screen.findByTestId('add-source-item-safari-history');
    expect(within(screen.getByTestId('add-source-item-chrome-history')).getByRole('button', {
      name: 'memory.sourcesPage.addSheet.addAnother',
    })).toBeEnabled();
    await user.click(within(safari).getByRole('button', { name: 'memory.sourcesPage.addSheet.connect' }));

    expect(usePluginInstallPanelStore.getState()).toMatchObject({
      open: true, pluginId: 'safari-history', installMode: false, context: 'source_marketplace',
    });
    expect(pluginsApi.updateConnection).not.toHaveBeenCalled();
  });

  it('SourceConfigSheet targets the exact selected connection when multiple accounts exist', async () => {
    const user = userEvent.setup();
    const onRefreshSources = vi.fn().mockResolvedValue(undefined);

    render(
      <SourceConfigSheet
        open
        onOpenChange={vi.fn()}
        sourceLabel="Chrome History · Work Chrome"
        selectedSourceName="chrome_history"
        selectedConnectionId="chrome-work"
        statuses={[chromePersonal, chromeWork]}
        onRefreshSources={onRefreshSources}
      />,
    );

    expect(await screen.findByTestId('memory-source-config-sheet')).toBeInTheDocument();
    const fetchSwitch = await screen.findByRole('switch', { name: 'Fetch Page Content' });
    await user.click(fetchSwitch);

    const saveButton = screen.getByRole('button', { name: 'settings.actions.save' });
    expect(saveButton).toBeEnabled();
    await user.click(saveButton);

    await waitFor(() =>
      expect(pluginsApi.updateConnection).toHaveBeenCalledWith(
        'chrome-history',
        'chrome-work',
        expect.objectContaining({
          expected_revision: 5,
          settings: expect.objectContaining({
            sources: expect.objectContaining({
              chrome_history: expect.objectContaining({ fetch_page_content: true }),
            }),
          }),
        }),
      ),
    );
    expect(pluginsApi.updateConnection).toHaveBeenCalledTimes(1);
    expect(onRefreshSources).toHaveBeenCalled();
    expect(pluginsApi.list).not.toHaveBeenCalled();
  });

  it('authorizes only the selected account and sends activation secrets as credentials', async () => {
    const user = userEvent.setup();
    const enabledKey = 'sources.chrome_history.enabled';
    const configuredKey = 'sources.chrome_history.configured';
    const secretKey = 'sources.chrome_history.access_key';
    const source: SourceStatusItem = {
      ...chromeWork, enabled: false,
      current_settings: { [enabledKey]: false, [configuredKey]: false },
      activation_flow: {
        title: 'Connect browser', description: 'Authorize this account', confirm_label: 'Authorize', cancel_label: 'Cancel',
        enabled_key: enabledKey, configured_key: configuredKey, authorize_on_confirm: true,
        fields: [{ ...chromeWork.fields[0], key: secretKey, type: 'secret', label: 'Access key', default: '', section: 'connection' }],
      },
    };
    const authorize = vi.spyOn(sourcesApi, 'requestAuthorization').mockResolvedValue({
      authorized: true, requested_types: [], granted_types: [], denied_types: [],
    });
    render(<SourceConfigSheet open onOpenChange={vi.fn()} sourceLabel="Work Chrome"
      selectedSourceName={source.source_name} selectedConnectionId={source.connection_id}
      statuses={[chromePersonal, source]} onRefreshSources={vi.fn()} />);

    await user.click(screen.getByRole('switch', { name: 'settings.timeline.fields.enabled' }));
    await user.type(await screen.findByLabelText('Access key'), 'sample-key');
    await user.click(screen.getByRole('button', { name: 'Authorize' }));

    expect(authorize).toHaveBeenCalledExactlyOnceWith('chrome_history', 'chrome-work', { [secretKey]: 'sample-key' });
    await waitFor(() => expect(pluginsApi.updateConnection).toHaveBeenCalledExactlyOnceWith('chrome-history', 'chrome-work', {
      expected_revision: 5, settings: { sources: { chrome_history: { enabled: true, configured: true } } },
      credentials: { [secretKey]: 'sample-key' },
    }));
    expect(pluginsApi.list).not.toHaveBeenCalled();
  });

  it('saves a plugin action result for the selected account even when its setting has no form field', async () => {
    const user = userEvent.setup();
    const source: SourceStatusItem = {
      ...chromeWork,
      settings_actions: [{
        action_id: 'connect', label: 'Account setup', description: '', button_label: 'Connect account',
        presentation: 'inline', surface: 'timeline', contribution_id: chromeWork.contribution_id,
        order: 1, destructive: false, requires_enabled: false, poll_interval_ms: 1000, timeout_ms: 1000,
        persist_settings_on_success: false,
      }],
    };
    vi.mocked(pluginsApi.startSettingsAction).mockResolvedValue({
      action_id: 'connect', session_id: 'run', plugin_id: source.plugin_id, connection_id: source.connection_id,
      status: 'succeeded', message: 'Connected', data: {}, settings_updates: { 'account.email': 'work@example.test' },
    });
    render(<SourceConfigSheet open onOpenChange={vi.fn()} sourceLabel="Work Chrome"
      selectedSourceName={source.source_name} selectedConnectionId={source.connection_id}
      statuses={[chromePersonal, source]} onRefreshSources={vi.fn()} />);

    await user.click(screen.getByRole('button', { name: 'Connect account' }));
    expect(pluginsApi.startSettingsAction).toHaveBeenCalledWith('chrome-work', 'connect', expect.any(Object));
    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));
    await waitFor(() => expect(pluginsApi.updateConnection).toHaveBeenCalledExactlyOnceWith('chrome-history', 'chrome-work', {
      expected_revision: 5, settings: { sources: { chrome_history: { enabled: true } }, account: { email: 'work@example.test' } },
      credentials: {},
    }));
    expect(pluginsApi.list).not.toHaveBeenCalled();
  });

  it('does not offer history for a live-only pull connection', () => {
    const source = { ...chromeWork, backfill_scopes: [] };
    render(<SourceConfigSheet open onOpenChange={vi.fn()} sourceLabel="Live"
      selectedSourceName={source.source_name} selectedConnectionId={source.connection_id}
      statuses={[source]} onRefreshSources={vi.fn()} />);
    expect(screen.getByRole('button', { name: 'settings.timeline.actions.syncNow' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'settings.timeline.actions.backfill' })).not.toBeInTheDocument();
  });

  it('requires a clean draft for sync work and submits flush and backfill for the selected account', async () => {
    const user = userEvent.setup();
    const source = { ...chromeWork, supports_state_flush: true };
    const flush = vi.spyOn(sourcesApi, 'requestStateFlush').mockResolvedValue({ queued: true, source_name: source.source_name });
    const sync = vi.spyOn(sourcesApi, 'requestSync').mockResolvedValue({
      queued: true, source_name: source.source_name, connection_id: source.connection_id,
    });
    render(<SourceConfigSheet open onOpenChange={vi.fn()} sourceLabel="Work Chrome"
      selectedSourceName={source.source_name} selectedConnectionId={source.connection_id}
      statuses={[chromePersonal, source]} onRefreshSources={vi.fn()} />);

    const flushButton = screen.getByRole('button', { name: 'settings.timeline.actions.flushStateNow' });
    const backfillButton = screen.getByRole('button', { name: 'settings.timeline.actions.backfill' });
    await user.click(screen.getByRole('switch', { name: 'Fetch Page Content' }));
    expect(flushButton).toBeDisabled();
    expect(backfillButton).toBeDisabled();
    expect(screen.getByRole('button', { name: 'settings.timeline.actions.syncNow' })).toBeDisabled();
    await user.click(screen.getByRole('button', { name: 'settings.actions.discard' }));
    await user.click(flushButton);
    expect(flush).toHaveBeenCalledExactlyOnceWith('chrome_history', 'chrome-work');
    await user.click(backfillButton);
    expect(screen.getByText(/Asia\/Shanghai/)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'sourceBackfill.submit' }));
    expect(sync).toHaveBeenCalledExactlyOnceWith('chrome_history', 'chrome-work',
      expect.objectContaining({ mode: 'backfill', backfillScope: 'last_30_days' }));
    expect(pluginsApi.list).not.toHaveBeenCalled();
  });

  it('removes editing controls when the requested connection disappears', async () => {
    const user = userEvent.setup();
    const props = {
      open: true, sourceLabel: 'Work Chrome', selectedSourceName: 'chrome_history',
      selectedConnectionId: 'chrome-work', onOpenChange: vi.fn(), onRefreshSources: vi.fn(),
    };
    const view = render(<SourceConfigSheet {...props} statuses={[chromePersonal, chromeWork]} />);
    await user.click(await screen.findByRole('switch', { name: 'Fetch Page Content' }));
    view.rerender(<SourceConfigSheet {...props} statuses={[chromePersonal]} />);
    expect(await screen.findByText('memory.sourcesPage.configSheet.connectionUnavailable')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'settings.actions.save' })).not.toBeInTheDocument();
    expect(screen.queryByRole('switch')).not.toBeInTheDocument();
    expect(pluginsApi.updateConnection).not.toHaveBeenCalled();
  });

  it('keeps only shared tag drafts across tabs and isolates plugin and account changes', async () => {
    const user = userEvent.setup();
    const control = 'sources.chrome_history.mode';
    const common = {
      key: 'sources.chrome_history.excluded', label: 'Excluded domains', type: 'tags',
      default: [], description: '', required: false, options: [], section: 'general', surface: 'timeline', order: 1,
    } satisfies SourceStatusItem['fields'][number];
    const source: SourceStatusItem = {
      ...chromeWork,
      fields: [
        common,
        { ...common, key: 'workOnly', label: 'Only in work', depends_on_key: control, depends_on_values: ['work'] },
        { ...common, key: 'token', type: 'secret', default: '', label: 'Token' },
      ],
      current_settings: { [control]: 'work' },
      settings_layout: {
        kind: 'tabs', controller_key: control,
        tabs: [{ tab_id: 'work', value: 'work', label: 'Work' }, { tab_id: 'home', value: 'home', label: 'Home' }],
      },
    };
    const sheet = (status: SourceStatusItem) => (
      <SourceConfigSheet open onOpenChange={vi.fn()} sourceLabel="Browser" onRefreshSources={vi.fn()}
        selectedSourceName={status.source_name} selectedConnectionId={status.connection_id} statuses={[status]} />
    );
    const view = render(sheet(source));
    const input = () => screen.getByRole('textbox', { name: 'Excluded domains' });
    await user.type(input(), 'shared');
    await user.type(screen.getByLabelText('Only in work'), 'private');
    await user.click(screen.getByRole('button', { name: 'settings.showSensitiveValue' }));
    expect(screen.getByLabelText('Token')).toHaveAttribute('type', 'text');
    await user.click(screen.getByRole('tab', { name: 'Home' }));
    expect(input()).toHaveValue('shared');
    expect(screen.queryByLabelText('Only in work')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Token')).toHaveAttribute('type', 'password');
    await user.click(screen.getByRole('tab', { name: 'Work' }));
    expect(screen.getByLabelText('Only in work')).toHaveValue('');
    expect(input()).toHaveValue('shared');
    await user.type(input(), '{Enter}next');
    expect(screen.getByText('shared')).toBeInTheDocument();
    view.rerender(sheet({ ...source, plugin_id: 'other-plugin' }));
    expect(input()).toHaveValue('');
    expect(screen.queryByText('shared')).not.toBeInTheDocument();
    await user.type(input(), 'another');
    view.rerender(sheet({ ...source, plugin_id: 'other-plugin', connection_id: 'other-account' }));
    expect(input()).toHaveValue('');
    expect(pluginsApi.updateConnection).not.toHaveBeenCalled();
  });

  it('discards only on explicit confirmation and returns to the draft on cancellation', async () => {
    const user = userEvent.setup();
    const onOpenChange = vi.fn();
    render(<SourceConfigSheet open onOpenChange={onOpenChange} sourceLabel="Work Chrome"
      selectedSourceName="chrome_history" selectedConnectionId="chrome-work" statuses={[chromeWork]}
      onRefreshSources={vi.fn()} />);
    const editing = await screen.findByRole('switch', { name: 'Fetch Page Content' });
    await user.click(editing);
    await user.keyboard('{Escape}');
    await user.click(screen.getByRole('button', { name: 'memory.sourcesPage.configSheet.keepEditing' }));
    await waitFor(() => expect(editing).toHaveFocus());
    expect(onOpenChange).not.toHaveBeenCalled();
    await user.keyboard('{Escape}');
    await user.click(screen.getByRole('button', { name: 'memory.sourcesPage.configSheet.discardAndClose' }));
    expect(onOpenChange).toHaveBeenCalledExactlyOnceWith(false);
    expect(pluginsApi.updateConnection).not.toHaveBeenCalled();
  });

  it('SourceConfigSheet confirms discarding unsaved edits and offers reload on revision conflict', async () => {
    const user = userEvent.setup();
    const onOpenChange = vi.fn();
    const onRefreshSources = vi.fn().mockResolvedValue(undefined);

    vi.mocked(pluginsApi.getConnection).mockResolvedValueOnce({
      connection_id: 'chrome-personal',
      plugin_id: 'chrome-history',
      display_name: 'Personal Chrome',
      enabled: true,
      revision: 99,
      settings: { sources: { chrome_history: { enabled: true } } },
    } as never);

    render(
      <SourceConfigSheet
        open
        onOpenChange={onOpenChange}
        sourceLabel="Chrome History"
        selectedSourceName="chrome_history"
        selectedConnectionId="chrome-personal"
        statuses={[chromePersonal]}
        onRefreshSources={onRefreshSources}
      />,
    );

    const fetchSwitch = await screen.findByRole('switch', { name: 'Fetch Page Content' });
    await user.click(fetchSwitch);

    // Attempt to close with Escape while dirty -> should ask for confirmation instead of closing.
    await user.keyboard('{Escape}');
    expect(await screen.findByTestId('source-config-discard-confirm')).toBeInTheDocument();
    expect(onOpenChange).not.toHaveBeenCalledWith(false);

    await user.keyboard('{Escape}');
    expect(onOpenChange).not.toHaveBeenCalledWith(false);
    expect(fetchSwitch).toHaveAttribute('aria-checked', 'true');
    expect(screen.queryByTestId('source-config-discard-confirm')).not.toBeInTheDocument();

    // Trigger revision conflict on save -> should offer reload latest action.
    await user.click(screen.getByRole('button', { name: 'settings.actions.save' }));
    const reloadButton = await screen.findByRole('button', { name: 'memory.sourcesPage.configSheet.reloadLatest' });
    await user.click(reloadButton);
    await waitFor(() => expect(onRefreshSources).toHaveBeenCalled());
  });
});

it('anchors history to the service date including a DST change', () => {
  const at = new Date('2026-03-10T02:00:00Z');
  expect(sourceRangeStart(at, 'America/New_York', 7)).toBe('2026-03-03');
  expect(sourceRangeStart(at, 'Asia/Shanghai', 7)).toBe('2026-03-04');
});

it('locks every dismissal path only while the backfill request is being accepted', async () => {
  const user = userEvent.setup();
  const onOpenChange = vi.fn();
  const onConfirm = vi.fn();
  const dialog = (busy: boolean) => <SourceBackfillDialog open sourceLabel="Calendar"
    scopes={['last_7_days']} isSubmitting={busy} onOpenChange={onOpenChange} onConfirm={onConfirm} />;
  const view = render(dialog(true));
  expect(screen.getByRole('button', { name: 'sourceBackfill.cancel' })).toBeDisabled();
  expect(screen.queryByRole('button', { name: 'common.close' })).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'sourceBackfill.submit' }));
  await user.keyboard('{Escape}');
  fireEvent.pointerDown(document.body);
  expect(onOpenChange).not.toHaveBeenCalled();
  expect(onConfirm).not.toHaveBeenCalled();
  view.rerender(dialog(false));
  fireEvent.pointerDown(document.body);
  expect(onOpenChange).toHaveBeenCalledExactlyOnceWith(false);
  await user.keyboard('{Escape}');
  expect(onOpenChange).toHaveBeenCalledTimes(2);
});
