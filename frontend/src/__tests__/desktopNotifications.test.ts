import { beforeEach, describe, expect, it, vi } from 'vitest';
import { dispatchAppEvent } from '@/constants/events';

const {
  isPermissionGrantedMock,
  requestPermissionMock,
  sendNotificationMock,
  requestUserAttentionMock,
  setBadgeCountMock,
  claimNotification,
} = vi.hoisted(() => ({
  isPermissionGrantedMock: vi.fn(),
  requestPermissionMock: vi.fn(),
  sendNotificationMock: vi.fn(),
  requestUserAttentionMock: vi.fn(),
  setBadgeCountMock: vi.fn(),
  claimNotification: vi.fn(),
}));

vi.mock('i18next', () => ({
  default: {
    t: (key: string) => (key === 'connections.notifications.newMessage' ? 'Magi 有一条新消息' : key),
  },
}));
vi.mock('@/api/modules/server', () => ({ serverApi: { claimNotification } }));
vi.mock('@tauri-apps/plugin-notification', () => ({
  isPermissionGranted: isPermissionGrantedMock,
  requestPermission: requestPermissionMock,
  sendNotification: sendNotificationMock,
}));

vi.mock('@tauri-apps/api/window', () => ({
  getCurrentWindow: () => ({
    requestUserAttention: requestUserAttentionMock,
    setBadgeCount: setBadgeCountMock,
  }),
  UserAttentionType: {
    Informational: 2,
  },
}));

describe('desktop chat notifications', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    claimNotification.mockResolvedValue(true);
    window.localStorage.clear();
    isPermissionGrantedMock.mockResolvedValue(true);
    requestPermissionMock.mockResolvedValue('granted');
  });

  it('does not notify when desktop notifications are disabled', async () => {
    const { notifyForUnreadChatMessage } = await import('@/runtime/desktop-notifications');

    const sent = await notifyForUnreadChatMessage({
      sessionId: 'session-b',
      currentSessionId: 'session-a',
      title: 'Session B',
      body: 'done',
      desktopNotificationsEnabled: false,
      desktopNotificationPreviewsEnabled: true,
    });

    expect(sent).toBe(false);
    expect(sendNotificationMock).not.toHaveBeenCalled();
  });

  it('does not notify for the active chat session', async () => {
    const { notifyForUnreadChatMessage } = await import('@/runtime/desktop-notifications');

    const sent = await notifyForUnreadChatMessage({
      sessionId: 'session-a',
      currentSessionId: 'session-a',
      title: 'Session A',
      body: 'visible',
      desktopNotificationsEnabled: true,
      desktopNotificationPreviewsEnabled: true,
    });

    expect(sent).toBe(false);
    expect(sendNotificationMock).not.toHaveBeenCalled();
  });

  it('requests notification permission before the first notification is needed', async () => {
    isPermissionGrantedMock.mockResolvedValueOnce(false);
    const { requestDesktopNotificationPermission } = await import('@/runtime/desktop-notifications');

    const granted = await requestDesktopNotificationPermission();

    expect(granted).toBe(true);
    expect(requestPermissionMock).toHaveBeenCalledTimes(1);
  });

  it('sends a notification for unread content in another chat session', async () => {
    const { notifyForUnreadChatMessage } = await import('@/runtime/desktop-notifications');

    const sent = await notifyForUnreadChatMessage({
      sessionId: 'session-b',
      currentSessionId: 'session-a',
      title: 'Session B',
      body: 'the report is ready',
      dedupeId: 'report-message',
      desktopNotificationsEnabled: true,
      desktopNotificationPreviewsEnabled: true,
    });

    expect(sent).toBe(true);
    expect(sendNotificationMock).toHaveBeenCalledWith({
      title: 'Session B',
      body: 'the report is ready',
    });
    expect(requestUserAttentionMock).toHaveBeenCalledWith(2);
  });

  it('hides message body when notification previews are disabled', async () => {
    const { notifyForUnreadChatMessage } = await import('@/runtime/desktop-notifications');

    await notifyForUnreadChatMessage({
      sessionId: 'session-b',
      currentSessionId: 'session-a',
      title: 'Session B',
      body: 'secret details',
      dedupeId: 'secret-message',
      desktopNotificationsEnabled: true,
      desktopNotificationPreviewsEnabled: false,
    });

    expect(sendNotificationMock).toHaveBeenCalledWith({
      title: 'Session B',
      body: 'Magi 有一条新消息',
    });
  });

  it('syncs app badge count and clears it at zero', async () => {
    const { syncUnreadBadgeCount } = await import('@/runtime/desktop-notifications');

    await syncUnreadBadgeCount(5);
    await syncUnreadBadgeCount(0);

    expect(setBadgeCountMock).toHaveBeenNthCalledWith(1, 5);
    expect(setBadgeCountMock).toHaveBeenNthCalledWith(2, undefined);
  });

  it('clears notification content dedupe while preserving preferences', async () => {
    const {
      clearDesktopNotificationContentState,
      notifyForUnreadChatMessage,
      syncDesktopNotificationPreferences,
    } = await import('@/runtime/desktop-notifications');
    syncDesktopNotificationPreferences({
      desktop_notifications_enabled: true,
      desktop_notification_previews_enabled: false,
    });
    await notifyForUnreadChatMessage({
      sessionId: 'session-b',
      currentSessionId: 'session-a',
      title: 'Session B',
      body: 'private body',
      dedupeId: 'private-message-id',
      desktopNotificationsEnabled: true,
      desktopNotificationPreviewsEnabled: false,
    });

    expect(clearDesktopNotificationContentState()).toBe(true);

    expect(window.localStorage.getItem('magi.desktopNotifications.sent.v1')).toBeNull();
    expect(window.localStorage.getItem('magi.desktopNotifications.preferences.v1')).not.toBeNull();
  });

  it('drops a notification that finishes permission checks after a full clear', async () => {
    let resolvePermission: ((value: string) => void) | undefined;
    isPermissionGrantedMock.mockResolvedValueOnce(false);
    requestPermissionMock.mockImplementationOnce(() => new Promise((resolve) => {
      resolvePermission = resolve;
    }));
    const {
      clearDesktopNotificationContentState,
      notifyForUnreadChatMessage,
    } = await import('@/runtime/desktop-notifications');

    const pending = notifyForUnreadChatMessage({
      sessionId: 'session-before-clear',
      currentSessionId: 'session-a',
      title: 'Old session',
      body: 'old private body',
      dedupeId: 'old-private-message-id',
      desktopNotificationsEnabled: true,
      desktopNotificationPreviewsEnabled: true,
    });
    await vi.waitFor(() => {
      expect(requestPermissionMock).toHaveBeenCalledTimes(1);
    });

    dispatchAppEvent.memoryClearStarted();
    expect(clearDesktopNotificationContentState()).toBe(true);
    resolvePermission?.('granted');

    await expect(pending).resolves.toBe(false);
    expect(sendNotificationMock).not.toHaveBeenCalled();
    expect(window.localStorage.getItem('magi.desktopNotifications.sent.v1')).toBeNull();
  });
});


it('suppresses system alerts when another device owns the claim or the center is offline', async () => {
  const { notifyForUnreadChatMessage } = await import('@/runtime/desktop-notifications');
  const request = { sessionId: 'b', currentSessionId: 'a', title: 'Magi', body: 'ready', dedupeId: 'device-claim', desktopNotificationsEnabled: true, desktopNotificationPreviewsEnabled: true };
  sendNotificationMock.mockClear();
  isPermissionGrantedMock.mockResolvedValue(true);
  claimNotification.mockResolvedValueOnce(false).mockRejectedValueOnce(new Error('Offline'));
  expect(await notifyForUnreadChatMessage(request)).toBe(false);
  expect(await notifyForUnreadChatMessage(request)).toBe(false);
  expect(sendNotificationMock).not.toHaveBeenCalled();
});

describe('desktop inbox notifications', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    claimNotification.mockResolvedValue(true);
    window.localStorage.clear();
    isPermissionGrantedMock.mockResolvedValue(true);
    requestPermissionMock.mockResolvedValue('granted');
  });

  it('sends an OS notification for a due personal task reminder and respects preview privacy', async () => {
    const { notifyForInboxNotification } = await import('@/runtime/desktop-notifications');

    const sentWithPreview = await notifyForInboxNotification({
      kind: 'personal_task_reminder',
      title: '喝水',
      body: '喝水',
      dedupeId: 'personal-task:item-1:1',
      desktopNotificationsEnabled: true,
      desktopNotificationPreviewsEnabled: true,
    });
    expect(sentWithPreview).toBe(true);
    expect(sendNotificationMock).toHaveBeenCalledWith({
      title: 'connections.notifications.reminderTitle',
      body: '喝水',
    });

    const sentWithoutPreview = await notifyForInboxNotification({
      kind: 'personal_task_reminder',
      title: 'Private medical appointment',
      body: 'Private medical appointment',
      dedupeId: 'personal-task:item-2:1',
      desktopNotificationsEnabled: true,
      desktopNotificationPreviewsEnabled: false,
    });
    expect(sentWithoutPreview).toBe(true);
    expect(sendNotificationMock).toHaveBeenLastCalledWith({
      title: 'Magi',
      body: 'connections.notifications.newReminder',
    });
  });

  it('selects only fresh unread eligible inbox notifications', async () => {
    const { buildInboxNotificationRequests } = await import('@/runtime/desktop-notifications');
    const now = 1_700_000_000_000;
    const requests = buildInboxNotificationRequests([
      {
        id: 1,
        kind: 'personal_task_reminder',
        dedupe_key: 'personal-task:item-1:2',
        title: 'Drink water',
        body: 'Drink water',
        payload: { personal_item_id: 'item-1', delivery: 'chat' },
        status: 'unread',
        created_at_ms: now - 5_000,
        read_at_ms: null,
      },
      {
        id: 2,
        kind: 'personal_task_reminder',
        dedupe_key: 'personal-task:item-stale:1',
        title: 'Stale reminder',
        body: 'Stale reminder',
        payload: { personal_item_id: 'item-stale' },
        status: 'unread',
        created_at_ms: now - 400_000,
        read_at_ms: null,
      },
      {
        id: 3,
        kind: 'suggestion',
        dedupe_key: 'chrome-history',
        title: 'Connect Chrome',
        body: 'Connect Chrome',
        payload: {},
        status: 'unread',
        created_at_ms: now - 1_000,
        read_at_ms: null,
      },
      {
        id: 4,
        kind: 'background_task_finished',
        dedupe_key: 'scheduled-dispatch-failed:s1:1',
        title: 'Scheduled task could not run',
        body: 'Workspace missing',
        payload: { schedule_id: 's1' },
        status: 'read',
        created_at_ms: now - 1_000,
        read_at_ms: now - 500,
      },
      {
        id: 5,
        kind: 'background_task_finished',
        dedupe_key: 'scheduled-dispatch-failed:s2:1',
        title: 'Scheduled task could not run',
        body: 'Workspace missing',
        payload: { schedule_id: 's2' },
        status: 'unread',
        created_at_ms: now - 2_000,
        read_at_ms: null,
      },
    ], now);

    expect(requests).toEqual([
      {
        kind: 'personal_task_reminder',
        title: 'Drink water',
        body: 'Drink water',
        dedupeId: 'personal-task:item-1:2',
      },
      {
        kind: 'background_task_finished',
        title: 'Scheduled task could not run',
        body: 'Workspace missing',
        dedupeId: 'inbox:background_task_finished:scheduled-dispatch-failed:s2:1',
      },
    ]);
  });

  it('deduplicates a chat outreach reminder message against its inbox reminder alert', async () => {
    const {
      buildUnreadChatNotificationRequest,
      notifyForInboxNotification,
      notifyForUnreadChatMessage,
    } = await import('@/runtime/desktop-notifications');

    const inboxSent = await notifyForInboxNotification({
      kind: 'personal_task_reminder',
      title: '喝水',
      body: '喝水',
      dedupeId: 'personal-task:item-water:3',
      desktopNotificationsEnabled: true,
      desktopNotificationPreviewsEnabled: true,
    });
    expect(inboxSent).toBe(true);

    const chatRequest = buildUnreadChatNotificationRequest({
      event: 'chat_message_upserted',
      data: {
        session_id: 'session-water',
        session_summary: { title: '喝水' },
        message: {
          message_id: 'msg-outreach-1',
          role: 'assistant',
          kind: 'assistant_final',
          content: '该喝水啦',
          payload: {
            personal_item_id: 'item-water',
            reminder_revision: 3,
          },
        },
      },
    }, 'session-other');
    expect(chatRequest?.dedupeId).toBe('personal-task:item-water:3');

    const chatSent = await notifyForUnreadChatMessage({
      ...chatRequest!,
      desktopNotificationsEnabled: true,
      desktopNotificationPreviewsEnabled: true,
    });
    expect(chatSent).toBe(false);
    expect(sendNotificationMock).toHaveBeenCalledTimes(1);
    expect(claimNotification).toHaveBeenCalledTimes(1);
  });
});
