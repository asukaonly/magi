import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { pluginsApi } from '@/api/modules/plugins';
import type { SourceStatusItem } from '@/api/modules/sources';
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
    vi.mocked(pluginsApi.list).mockResolvedValue({ plugins: [], total: 0 });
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
