import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi, beforeEach } from 'vitest';
import { NotificationCenter } from '@/components/notifications/NotificationCenter';
import * as api from '@/api/modules/notifications';
import * as suggestionsApi from '@/api/modules/systemSuggestions';
import { sourcesApi } from '@/api/modules/sources';
import { usePluginInstallPanelStore } from '@/stores/pluginInstallPanel';
import { useNotificationStore } from '@/stores/notifications';

const navigate = vi.hoisted(() => vi.fn());
vi.mock('@/hooks/useAppNavigate', () => ({useAppNavigate: () => navigate}));

// `t` is mocked to echo the key, so composed titles render as their key
// (e.g. 'notifications.suggestionTitle'). Rows are selected by test id.
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (k: string) => k, i18n: { language: 'zh-CN' } }) }));

describe('NotificationCenter', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    navigate.mockClear();
    usePluginInstallPanelStore.getState().closePanel();
    useNotificationStore.setState({ items: [], unreadCount: 0, loading: false });
    vi.spyOn(api, 'listNotifications').mockResolvedValue({
      items: [{ id: 1, kind: 'suggestion', dedupe_key: 'browser_history', title: '看浏览器历史', body: '看浏览器历史',
        payload: { plugins: [{ plugin_id: 'chrome-history', name: 'Chrome History', name_i18n: { 'zh-CN': 'Chrome 浏览器历史' }, icon: 'brand:googlechrome', installed: true }] }, status: 'unread', created_at_ms: 1, read_at_ms: null }],
      total: 1, unread_count: 1,
    });
    vi.spyOn(api, 'markRead').mockResolvedValue();
    vi.spyOn(api, 'markAllRead').mockResolvedValue();
    vi.spyOn(api, 'dismissNotification').mockResolvedValue();
    vi.spyOn(api, 'dismissAllNotifications').mockResolvedValue();
    vi.spyOn(sourcesApi, 'getStatus').mockResolvedValue({ sources: [
      { plugin_id: 'chrome-history', source_name: 'chrome', activation_flow: { enabled_key: 'enabled', configured_key: 'configured', authorize_on_confirm: false, fields: [] } },
    ] } as any);
    vi.spyOn(suggestionsApi, 'listDismissals').mockResolvedValue([
      { dedupe_key: 'music', dismissed_at: new Date().toISOString(), kind: 'explicit' },
    ]);
    vi.spyOn(suggestionsApi, 'clearDismissal').mockResolvedValue();
  });

  it('opens the exact personal item linked by a reminder', async () => {
    vi.mocked(api.listNotifications).mockResolvedValue({items: [{id: 7, kind: 'personal_task_reminder',
      dedupe_key: 'personal-task:item-one:1', title: 'Call customer', body: 'Call customer',
      payload: {personal_item_id: 'item-one'}, status: 'unread', created_at_ms: 1, read_at_ms: null}],
      total: 1, unread_count: 1});
    render(<NotificationCenter />);
    const row = await screen.findByTestId('notification-row');
    await userEvent.click(within(row).getByText('Call customer'));
    await userEvent.click(await screen.findByRole('button', {name: 'personalTasks.openReminder'}));
    expect(navigate).toHaveBeenCalledWith('/tasks/personal?item=item-one');
  });

  it('opens schedules for a failed scheduled task notification', async () => {
    vi.mocked(api.listNotifications).mockResolvedValue({
      items: [{
        id: 9,
        kind: 'background_task_finished',
        dedupe_key: 'scheduled-dispatch-failed:agent-task:review:1',
        title: 'Scheduled task could not run',
        body: 'Project review: The bound workspace folder is no longer available.',
        payload: { schedule_id: 'agent-task:review', session_id: 'session-1', reason_code: 'workspace_unavailable' },
        status: 'unread',
        created_at_ms: 1,
        read_at_ms: null,
      }],
      total: 1,
      unread_count: 1,
    });
    render(<NotificationCenter />);
    const row = await screen.findByTestId('notification-row');
    await userEvent.click(within(row).getByText('Scheduled task could not run'));
    expect(within(row).getByText('Project review: The bound workspace folder is no longer available.')).toBeInTheDocument();
    await userEvent.click(await screen.findByRole('button', { name: 'notifications.openSchedules' }));
    expect(navigate).toHaveBeenCalledWith('/tasks/schedules');
  });

  it('marks a row read on expand', async () => {
    render(<NotificationCenter />);
    const row = await screen.findByTestId('notification-row');
    await userEvent.click(within(row).getByText('notifications.suggestionTitle'));
    await waitFor(() => expect(api.markRead).toHaveBeenCalledWith([1]));
  });

  it('localizes a watch notice and opens its exact result', async () => {
    vi.mocked(api.listNotifications).mockResolvedValue({ items: [{ id: 8, kind: 'attention_watch',
      dedupe_key: 'watch-one:1', title: 'Attention watch result', body: '', payload: { watch_id: 'watch-one' },
      status: 'unread', created_at_ms: 1, read_at_ms: null }], total: 1, unread_count: 1 });
    render(<NotificationCenter />);
    await userEvent.click(await screen.findByText('attentionWatches.notificationTitle'));
    await userEvent.click(await screen.findByRole('button', { name: 'attentionWatches.openResult' }));
    expect(navigate).toHaveBeenCalledWith('/tasks/watches?watch=watch-one');
    expect(screen.queryByText('Attention watch result')).not.toBeInTheDocument();
  });

  it('mark-all-read button calls markAllRead', async () => {
    render(<NotificationCenter />);
    await screen.findByTestId('notification-row');
    await userEvent.click(screen.getByRole('button', { name: 'notifications.markAllRead' }));
    expect(api.markAllRead).toHaveBeenCalled();
  });

  it('clear-all button calls dismissAllNotifications', async () => {
    render(<NotificationCenter />);
    await screen.findByTestId('notification-row');
    await userEvent.click(screen.getByRole('button', { name: 'notifications.clearAll' }));
    await waitFor(() => expect(api.dismissAllNotifications).toHaveBeenCalled());
  });

  it('per-row dismiss (x) calls dismissNotification', async () => {
    render(<NotificationCenter />);
    await screen.findByTestId('notification-row');
    await userEvent.click(screen.getByRole('button', { name: 'notifications.dismissAria' }));
    await waitFor(() => expect(api.dismissNotification).toHaveBeenCalledWith(1));
  });

  it('connect button opens the shared install panel (with an onDone to mark acted)', async () => {
    render(<NotificationCenter />);
    const row = await screen.findByTestId('notification-row');
    await userEvent.click(within(row).getByText('notifications.suggestionTitle'));
    await userEvent.click(await screen.findByTestId('notification-connect-chrome-history'));
    await waitFor(() => {
      const s = usePluginInstallPanelStore.getState();
      expect(s.open).toBe(true);
      expect(s.pluginId).toBe('chrome-history');
      expect(s.pluginName).toBe('Chrome 浏览器历史');
      expect(s.pluginIcon).toBe('brand:googlechrome');
      expect(s.installMode).toBe(false);
      expect(typeof s.onDone).toBe('function');
    });
  });

  it('shows dismissed footer and restores', async () => {
    render(<NotificationCenter />);
    // expand the 已忽略 footer
    await userEvent.click(await screen.findByRole('button', { name: /notifications.dismissedTitle/ }));
    await userEvent.click(await screen.findByRole('button', { name: 'notifications.restore' }));
    await waitFor(() => expect(suggestionsApi.clearDismissal).toHaveBeenCalledWith('music'));
  });

  it('labels a dismissed row with its stored localized title (not humanized key)', async () => {
    vi.spyOn(suggestionsApi, 'listDismissals').mockResolvedValue([
      { dedupe_key: 'browser_history', dismissed_at: new Date().toISOString(),
        kind: 'explicit', title: '看看你的浏览器历史' },
    ]);
    render(<NotificationCenter />);
    await userEvent.click(await screen.findByRole('button', { name: /notifications.dismissedTitle/ }));
    // Shows the localized title the user saw, not the humanized "Browser History".
    expect(await screen.findByText('看看你的浏览器历史')).toBeInTheDocument();
    expect(screen.queryByText('Browser History')).not.toBeInTheDocument();
  });

  it('falls back to humanized dedupe_key when a dismissal has no title', async () => {
    render(<NotificationCenter />);  // default mock: { dedupe_key: 'music' } (no title)
    await userEvent.click(await screen.findByRole('button', { name: /notifications.dismissedTitle/ }));
    expect(await screen.findByText('Music')).toBeInTheDocument();
  });
});

describe('NotificationCenter — profile_conflict branch', () => {
  const CONFLICT_NOTIFICATION = {
    id: 42,
    kind: 'suggestion' as const,
    dedupe_key: 'profile_conflict:42',
    title: '个人信息存在冲突',
    body: '你自陈「职业」为「工程师」，但 magi 推断为「研究员」。',
    payload: {
      conflict_type: 'profile_conflict' as const,
      shadow_id: 'shadow-1',
      authoritative_id: 'auth-1',
      trait_name: '职业',
      authoritative_value: '工程师',
      inferred_value: '研究员',
      entity_id: 'entity-1',
    },
    status: 'unread' as const,
    created_at_ms: 2,
    read_at_ms: null,
  };

  beforeEach(() => {
    vi.restoreAllMocks();
    // Reset the zustand singleton so stale items from other describe blocks don't bleed in.
    useNotificationStore.setState({ items: [], unreadCount: 0, loading: false });
    vi.spyOn(api, 'listNotifications').mockResolvedValue({
      items: [CONFLICT_NOTIFICATION],
      total: 1, unread_count: 1,
    });
    vi.spyOn(api, 'markRead').mockResolvedValue();
    vi.spyOn(api, 'markAllRead').mockResolvedValue();
    vi.spyOn(api, 'dismissNotification').mockResolvedValue();
    vi.spyOn(api, 'dismissAllNotifications').mockResolvedValue();
    vi.spyOn(api, 'actionNotification').mockResolvedValue();
    vi.spyOn(api, 'resolveConflict').mockResolvedValue();
    vi.spyOn(suggestionsApi, 'listDismissals').mockResolvedValue([]);
  });

  it('routes conflicts to Pending without exposing or resolving either value', async () => {
    render(<NotificationCenter />);
    const row = await screen.findByTestId('notification-row');
    await userEvent.click(within(row).getByText('notifications.conflictTitle'));
    expect(row).not.toHaveTextContent('工程师');
    expect(row).not.toHaveTextContent('研究员');
    expect(within(row).getByText('notifications.conflictHint')).toBeInTheDocument();
    await userEvent.click(within(row).getByRole('button', { name: 'notifications.reviewConflict' }));
    expect(navigate).toHaveBeenCalledWith('/memory/pending');
    expect(api.actionNotification).not.toHaveBeenCalled();
    expect(api.resolveConflict).not.toHaveBeenCalled();
  });

  it('defers a conflict without rejecting the new claim', async () => {
    render(<NotificationCenter />);
    const row = await screen.findByTestId('notification-row');
    await userEvent.click(within(row).getByRole('button', { name: 'memory.pending.actions.defer' }));
    expect(api.dismissNotification).toHaveBeenCalledWith(42);
    expect(api.resolveConflict).not.toHaveBeenCalled();
  });

  it('does NOT render conflict buttons for a suggestion notification', async () => {
    vi.spyOn(api, 'listNotifications').mockResolvedValue({
      items: [{ id: 1, kind: 'suggestion', dedupe_key: 'browser_history', title: '看浏览器历史', body: '看浏览器历史',
        payload: { plugins: [{ plugin_id: 'chrome-history', name: 'Chrome History', name_i18n: {}, icon: 'brand:googlechrome', installed: true }] }, status: 'unread', created_at_ms: 1, read_at_ms: null }],
      total: 1, unread_count: 1,
    });
    render(<NotificationCenter />);
    const row = await screen.findByTestId('notification-row');
    await userEvent.click(within(row).getByText('notifications.suggestionTitle'));
    await screen.findByTestId('notification-connect-chrome-history');
    expect(screen.queryByTestId('notification-conflict-confirm')).not.toBeInTheDocument();
    expect(screen.queryByTestId('notification-conflict-reject')).not.toBeInTheDocument();
  });
});
