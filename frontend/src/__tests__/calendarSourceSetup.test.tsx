import { renderWithConnectionSettings as render } from './helpers/connectionSettings';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, afterEach, expect, it, vi } from 'vitest';

import { pluginsApi, type PluginConnection } from '@/api/modules/plugins';
import { sourcesApi, type SourceStatusItem } from '@/api/modules/sources';
import { SourceConnectionEditor } from '@/components/sources/SourceConnectionEditor';

const { t } = vi.hoisted(() => ({ t: (key: string) => key }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t }) }));
vi.mock('@/hooks/useSourceSync', () => ({ useSourceSync: () => ({}) }));
vi.mock('@/hooks/useCenterRefresh', () => ({ useCenterRefresh: () => {} }));

const enabled = 'sources.calendar.enabled';
const configured = 'sources.calendar.authorization_configured';
const calendarIds = 'sources.calendar.selected_calendar_ids';
const makeSource = (authorized = false, selected: string[] = []): SourceStatusItem => ({
  source_name: 'calendar', connection_id: 'calendar-1', connection_display_name: 'Calendar',
  connection_revision: 1, plugin_id: 'calendar', contribution_id: 'calendar', display_name: 'Calendar',
  description: '', fields: [], enabled: selected.length > 0, sync_mode: 'interval',
  sync_interval_minutes: 30, storage_mode: 'events', fetch_page_content: false, edge_whitelist: [],
  current_settings: {
    [configured]: authorized, [enabled]: selected.length > 0, [calendarIds]: selected,
  },
  activation_flow: {
    title: 'Calendar setup', description: 'Grant access', fields: [], enabled_key: enabled,
    configured_key: configured, authorize_on_confirm: true, confirm_label: 'Authorize', cancel_label: 'Cancel',
  },
  settings_ui_blocks: [{
    block_id: 'selected_calendars', type: 'resource_picker', title: 'Calendars', description: '',
    resource_name: 'calendar_lists', value_key: calendarIds, presentation: 'calendar_list',
    depends_on_key: configured, depends_on_values: ['true'],
  }],
  supports_pull_sync: true, backfill_scopes: ['custom'],
});

const connection: PluginConnection = {
  connection_id: 'calendar-1', plugin_id: 'calendar', enabled: true, display_name: 'Calendar',
  settings: {}, credential_refs: {}, readiness: [], revision: 1,
};

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
  vi.spyOn(pluginsApi, 'getConnection').mockResolvedValue(connection);
  vi.spyOn(pluginsApi, 'updateConnection').mockImplementation(async (_id, _connection, updates) =>
    ({ ...connection, settings: updates.settings ?? {}, revision: 2 }));
  vi.spyOn(pluginsApi, 'getSettingsResource').mockResolvedValue({
    connection_id: 'calendar-1', plugin_id: 'calendar', resource_name: 'calendar_lists', resource_type: 'collection',
    data: { groups: [{ group_id: 'local', label: 'Local', items: [{ item_id: 'id-1', label: 'Work' }] }] },
  });
  vi.spyOn(sourcesApi, 'requestAuthorization').mockResolvedValue({
    authorized: true, requested_types: ['calendar'], granted_types: ['calendar'], denied_types: [],
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it('keeps collection off after OS permission and allows only selected IDs on save', async () => {
  const user = userEvent.setup();
  const refresh = vi.fn().mockResolvedValue(undefined);
  const editor = render(<SourceConnectionEditor source={makeSource()} onRefreshSources={refresh} />);
  expect(pluginsApi.getSettingsResource).not.toHaveBeenCalled();
  await user.click(screen.getByRole('switch'));
  await user.click(await screen.findByRole('button', { name: 'Authorize' }));
  await waitFor(() => expect(refresh).toHaveBeenCalledOnce());
  expect(pluginsApi.updateConnection).toHaveBeenCalledWith('calendar', 'calendar-1', expect.objectContaining({
    settings: { sources: { calendar: { authorization_configured: true, enabled: false, selected_calendar_ids: [] } } },
  }));
  editor.rerender(<SourceConnectionEditor source={makeSource(true)} onRefreshSources={refresh} />);
  expect(screen.getByRole('switch')).toBeDisabled();
  expect(screen.queryByText('settings.timeline.actions.syncNow')).toBeNull();
  expect(screen.queryByText('settings.timeline.actions.backfill')).toBeNull();
  await user.click(await screen.findByRole('checkbox', { name: 'Work' }));
  expect(screen.getByRole('switch')).not.toBeChecked();
  await user.click(screen.getByRole('switch'));
  await user.click(screen.getByRole('button', { name: 'Save settings' }));
  await waitFor(() => expect(pluginsApi.updateConnection).toHaveBeenLastCalledWith('calendar', 'calendar-1',
    expect.objectContaining({ settings: { sources: { calendar: { selected_calendar_ids: ['id-1'], enabled: true } } } })));
});

it('turns sync off together with removing the last authorized calendar', async () => {
  const user = userEvent.setup();
  render(<SourceConnectionEditor source={makeSource(true, ['id-1'])} onRefreshSources={vi.fn()} />);
  expect(screen.getByRole('switch')).toBeChecked();
  await user.click(await screen.findByRole('checkbox', { name: 'Work' }));
  expect(screen.getByRole('switch')).not.toBeChecked();
  expect(screen.getByRole('switch')).toBeDisabled();
  await user.click(screen.getByRole('button', { name: 'Save settings' }));
  await waitFor(() => expect(pluginsApi.updateConnection).toHaveBeenCalledWith('calendar', 'calendar-1',
    expect.objectContaining({ settings: { sources: { calendar: { selected_calendar_ids: [], enabled: false } } } })));
});
