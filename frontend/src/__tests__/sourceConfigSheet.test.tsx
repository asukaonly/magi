import { beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { pluginsApi } from '@/api/modules/plugins';
import type { SourceStatusItem } from '@/api/modules/sources';
import { listInstallable } from '@/api/modules/systemSuggestions';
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

vi.mock('@/api/modules/systemSuggestions', async () => {
  const actual = await vi.importActual<typeof import('@/api/modules/systemSuggestions')>(
    '@/api/modules/systemSuggestions',
  );
  return {
    ...actual,
    listInstallable: vi.fn(),
  };
});

vi.mock('@/api/modules/plugins', async () => {
  const actual = await vi.importActual<typeof import('@/api/modules/plugins')>('@/api/modules/plugins');
  return {
    ...actual,
    pluginsApi: {
      ...actual.pluginsApi,
      list: vi.fn(),
      getConnection: vi.fn(),
      updateConnection: vi.fn(),
    },
  };
});

const chromeSource: SourceStatusItem = {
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

describe('In-place source management sheets', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    usePluginInstallPanelStore.getState().closePanel();
    vi.mocked(listInstallable).mockResolvedValue({
      catalog_mode: 'full',
      items: [
        {
          plugin_id: 'calendar',
          name: 'Calendar',
          name_i18n: { en: 'Calendar', zh: '日历' },
          description: 'macOS Calendar events',
          description_i18n: { en: 'macOS Calendar events', zh: 'macOS 日历日程' },
          icon: 'calendar',
          category: 'calendar',
          installed: false,
          setup_time_estimate_seconds: 30,
          surfaces: {},
        },
        {
          plugin_id: 'chrome-history',
          name: 'Chrome History',
          name_i18n: { en: 'Chrome History', zh: 'Chrome 历史' },
          description: 'Browser history',
          description_i18n: { en: 'Browser history', zh: '浏览器记录' },
          icon: 'globe',
          category: 'browser_history',
          installed: true,
          setup_time_estimate_seconds: 20,
          surfaces: {},
        },
      ] as never,
    });
    vi.mocked(pluginsApi.list).mockResolvedValue({ plugins: [], total: 0 });
    vi.mocked(pluginsApi.getConnection).mockResolvedValue({
      connection_id: 'chrome-personal',
      plugin_id: 'chrome-history',
      display_name: 'Personal Chrome',
      enabled: true,
      revision: 2,
      settings: { sources: { chrome_history: { enabled: true } } },
    } as never);
    vi.mocked(pluginsApi.updateConnection).mockResolvedValue({
      connection_id: 'chrome-personal',
      plugin_id: 'chrome-history',
      display_name: 'Personal Chrome',
      enabled: true,
      revision: 3,
      settings: { sources: { chrome_history: { enabled: false } } },
    } as never);
  });

  it('AddSourceSheet launches PluginInstallPanel in place without opening Settings', async () => {
    const user = userEvent.setup();
    const onOpenChange = vi.fn();
    const onOpenFullMarketplace = vi.fn();

    render(
      <AddSourceSheet
        open
        onOpenChange={onOpenChange}
        connectedPluginIds={['chrome-history']}
        onOpenFullMarketplace={onOpenFullMarketplace}
      />,
    );

    const calendarRow = await screen.findByTestId('add-source-item-calendar');
    expect(calendarRow).toHaveTextContent('Calendar');
    await user.click(
      screen.getByRole('button', { name: 'memory.sourcesPage.addSheet.installAndConnect' }),
    );

    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(usePluginInstallPanelStore.getState()).toMatchObject({
      open: true,
      pluginId: 'calendar',
      installMode: true,
      context: 'source_marketplace',
    });
  });

  it('SourceConfigSheet edits and saves a source connection in place', async () => {
    const user = userEvent.setup();
    const onRefreshSources = vi.fn().mockResolvedValue(undefined);

    render(
      <SourceConfigSheet
        open
        onOpenChange={vi.fn()}
        sourceLabel="Chrome History"
        selectedSourceName="chrome_history"
        statuses={[chromeSource]}
        onRefreshSources={onRefreshSources}
      />,
    );

    expect(await screen.findByTestId('memory-source-config-sheet')).toBeInTheDocument();
    const saveButton = screen.getByRole('button', { name: 'settings.actions.save' });
    expect(saveButton).toBeDisabled();

    const fetchSwitch = await screen.findByRole('switch', { name: 'Fetch Page Content' });
    await user.click(fetchSwitch);
    expect(saveButton).toBeEnabled();

    await user.click(saveButton);

    await waitFor(() =>
      expect(pluginsApi.updateConnection).toHaveBeenCalledWith(
        'chrome-history',
        'chrome-personal',
        expect.objectContaining({
          expected_revision: 2,
          settings: expect.objectContaining({
            sources: expect.objectContaining({
              chrome_history: expect.objectContaining({ fetch_page_content: true }),
            }),
          }),
        }),
      ),
    );
    expect(onRefreshSources).toHaveBeenCalled();
  });
});
