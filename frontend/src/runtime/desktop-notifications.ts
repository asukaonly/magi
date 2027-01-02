import { serverApi } from '@/api/modules/server';
import type { NotificationItem } from '@/api/modules/notifications';
import i18n from 'i18next';
import { centerLocalStorage } from './center-storage';
import { getCurrentWindow, UserAttentionType } from '@tauri-apps/api/window';
import {
  isPermissionGranted,
  requestPermission,
  sendNotification,
} from '@tauri-apps/plugin-notification';
import {
  captureBrowserContentGeneration,
  isBrowserContentGenerationCurrent,
} from '@/lib/browserContentGeneration';

type DesktopNotificationPreferences = {
  desktopNotificationsEnabled: boolean;
  desktopNotificationPreviewsEnabled: boolean;
};

export type DesktopInboxNotificationKind =
  | 'personal_task_reminder'
  | 'background_task_finished'
  | 'interaction_required';

export type UnreadChatNotificationRequest = DesktopNotificationPreferences & {
  sessionId: string;
  currentSessionId: string | null;
  title: string;
  body: string;
  dedupeId?: string | null;
};

export type InboxDesktopNotificationRequest = DesktopNotificationPreferences & {
  kind: DesktopInboxNotificationKind;
  title: string;
  body: string;
  dedupeId: string;
};

type RealtimeLikeMessage = {
  event?: string;
  type?: string;
  data?: unknown;
};

const PREFERENCES_STORAGE_KEY = 'magi.desktopNotifications.preferences.v1';
const DEDUPE_STORAGE_KEY = 'magi.desktopNotifications.sent.v1';
const MAX_DEDUPE_IDS = 80;
const INBOX_DESKTOP_ALERT_FRESHNESS_MS = 300_000;
const inFlightDedupeIds = new Set<string>();

const DEFAULT_PREFERENCES: DesktopNotificationPreferences = {
  desktopNotificationsEnabled: false,
  desktopNotificationPreviewsEnabled: true,
};

const isDesktopInboxNotificationKind = (
  kind: string,
): kind is DesktopInboxNotificationKind => (
  kind === 'personal_task_reminder'
  || kind === 'background_task_finished'
  || kind === 'interaction_required'
);

const canUseLocalStorage = (): boolean => (
  typeof window !== 'undefined' && typeof window.localStorage !== 'undefined'
);

const normalizeString = (value: unknown): string => String(value || '').trim();

const readJsonObject = (key: string): Record<string, unknown> => {
  if (!canUseLocalStorage()) {
    return {};
  }
  try {
    const raw = (key === DEDUPE_STORAGE_KEY ? centerLocalStorage() : window.localStorage).getItem(key);
    if (!raw) {
      return {};
    }
    const parsed: unknown = JSON.parse(raw);
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
      ? parsed as Record<string, unknown>
      : {};
  } catch {
    return {};
  }
};

export function syncDesktopNotificationPreferences(preferences: Partial<{
  desktop_notifications_enabled: boolean;
  desktop_notification_previews_enabled: boolean;
}> | null | undefined): void {
  if (!canUseLocalStorage()) {
    return;
  }
  const next: DesktopNotificationPreferences = {
    desktopNotificationsEnabled: Boolean(preferences?.desktop_notifications_enabled),
    desktopNotificationPreviewsEnabled: preferences?.desktop_notification_previews_enabled !== false,
  };
  try {
    window.localStorage.setItem(PREFERENCES_STORAGE_KEY, JSON.stringify(next));
  } catch {
    // Notification preferences are mirrored locally for realtime gating only.
  }
}

export function getDesktopNotificationPreferences(): DesktopNotificationPreferences {
  const raw = readJsonObject(PREFERENCES_STORAGE_KEY);
  return {
    desktopNotificationsEnabled: typeof raw.desktopNotificationsEnabled === 'boolean'
      ? raw.desktopNotificationsEnabled
      : DEFAULT_PREFERENCES.desktopNotificationsEnabled,
    desktopNotificationPreviewsEnabled: typeof raw.desktopNotificationPreviewsEnabled === 'boolean'
      ? raw.desktopNotificationPreviewsEnabled
      : DEFAULT_PREFERENCES.desktopNotificationPreviewsEnabled,
  };
}

const loadDedupeIds = (): string[] => {
  const raw = readJsonObject(DEDUPE_STORAGE_KEY);
  const ids = raw.ids;
  return Array.isArray(ids)
    ? ids.map((id) => normalizeString(id)).filter(Boolean)
    : [];
};

const hasNotificationBeenSent = (dedupeId: string | null | undefined): boolean => {
  const normalized = normalizeString(dedupeId);
  if (!normalized) {
    return false;
  }
  return loadDedupeIds().includes(normalized);
};

const rememberNotificationSent = (dedupeId: string | null | undefined): void => {
  const normalized = normalizeString(dedupeId);
  if (!normalized || !canUseLocalStorage()) {
    return;
  }
  const ids = loadDedupeIds().filter((id) => id !== normalized);
  ids.unshift(normalized);
  try {
    centerLocalStorage().setItem(
      DEDUPE_STORAGE_KEY,
      JSON.stringify({ ids: ids.slice(0, MAX_DEDUPE_IDS) }),
    );
  } catch {
    // Best-effort duplicate suppression.
  }
};

export function clearDesktopNotificationContentState(): boolean {
  inFlightDedupeIds.clear();
  if (!canUseLocalStorage()) {
    return typeof window === 'undefined';
  }
  try {
    centerLocalStorage().removeItem(DEDUPE_STORAGE_KEY);
    return centerLocalStorage().getItem(DEDUPE_STORAGE_KEY) === null;
  } catch {
    return false;
  }
}

const ensureNotificationPermission = async (): Promise<boolean> => {
  try {
    if (await isPermissionGranted()) {
      return true;
    }
    return await requestPermission() === 'granted';
  } catch {
    return false;
  }
};

export async function requestDesktopNotificationPermission(): Promise<boolean> {
  return ensureNotificationPermission();
}

const notificationBody = (body: string, previewsEnabled: boolean): string => {
  if (!previewsEnabled) {
    return i18n.t('connections.notifications.newMessage', { ns: 'app' });
  }
  const normalized = normalizeString(body).replace(/\s+/g, ' ');
  if (!normalized) {
    return i18n.t('connections.notifications.newMessage', { ns: 'app' });
  }
  return normalized.length > 160 ? `${normalized.slice(0, 157)}...` : normalized;
};

const deliverDesktopNotification = async (
  dedupeId: string | null | undefined,
  title: string,
  body: string,
): Promise<boolean> => {
  const normalizedDedupeId = normalizeString(dedupeId);
  if (
    !normalizedDedupeId
    || hasNotificationBeenSent(normalizedDedupeId)
    || inFlightDedupeIds.has(normalizedDedupeId)
  ) {
    return false;
  }
  const contentGeneration = captureBrowserContentGeneration();
  inFlightDedupeIds.add(normalizedDedupeId);
  try {
    if (!await ensureNotificationPermission()) {
      return false;
    }
    if (!isBrowserContentGenerationCurrent(contentGeneration)) {
      return false;
    }
    if (!await serverApi.claimNotification(normalizedDedupeId)) {
      return false;
    }
    if (!isBrowserContentGenerationCurrent(contentGeneration)) {
      return false;
    }
    sendNotification({ title, body });
    rememberNotificationSent(normalizedDedupeId);
    try {
      await getCurrentWindow().requestUserAttention(UserAttentionType.Informational);
    } catch {
      // Attention hints are platform dependent.
    }
    return true;
  } catch {
    return false;
  } finally {
    inFlightDedupeIds.delete(normalizedDedupeId);
  }
};

export async function notifyForUnreadChatMessage(request: UnreadChatNotificationRequest): Promise<boolean> {
  const sessionId = normalizeString(request.sessionId);
  if (
    !request.desktopNotificationsEnabled
    || !sessionId
    || sessionId === normalizeString(request.currentSessionId)
  ) {
    return false;
  }
  return deliverDesktopNotification(
    request.dedupeId,
    normalizeString(request.title) || 'Magi',
    notificationBody(request.body, request.desktopNotificationPreviewsEnabled),
  );
}

const inboxNotificationDisplay = (
  request: InboxDesktopNotificationRequest,
): { title: string; body: string } => {
  if (!request.desktopNotificationPreviewsEnabled) {
    return {
      title: 'Magi',
      body: i18n.t(
        request.kind === 'personal_task_reminder'
          ? 'connections.notifications.newReminder'
          : 'connections.notifications.newNotification',
        { ns: 'app' },
      ),
    };
  }
  if (request.kind === 'personal_task_reminder') {
    const reminderBody = (normalizeString(request.body) || normalizeString(request.title)).replace(/\s+/g, ' ');
    return {
      title: i18n.t('connections.notifications.reminderTitle', { ns: 'app' }),
      body: reminderBody
        ? (reminderBody.length > 160 ? `${reminderBody.slice(0, 157)}...` : reminderBody)
        : i18n.t('connections.notifications.newReminder', { ns: 'app' }),
    };
  }
  const title = normalizeString(request.title) || 'Magi';
  const body = normalizeString(request.body).replace(/\s+/g, ' ');
  return {
    title,
    body: body
      ? (body.length > 160 ? `${body.slice(0, 157)}...` : body)
      : i18n.t('connections.notifications.newNotification', { ns: 'app' }),
  };
};

export async function notifyForInboxNotification(
  request: InboxDesktopNotificationRequest,
): Promise<boolean> {
  if (!request.desktopNotificationsEnabled) {
    return false;
  }
  const { title, body } = inboxNotificationDisplay(request);
  return deliverDesktopNotification(request.dedupeId, title, body);
}

export function buildInboxNotificationRequests(
  items: readonly NotificationItem[],
  nowMs = Date.now(),
): Omit<InboxDesktopNotificationRequest, keyof DesktopNotificationPreferences>[] {
  const requests: Omit<InboxDesktopNotificationRequest, keyof DesktopNotificationPreferences>[] = [];
  for (const item of items) {
    if (item.status !== 'unread' || !isDesktopInboxNotificationKind(item.kind)) {
      continue;
    }
    if (!Number.isFinite(item.created_at_ms) || nowMs - item.created_at_ms > INBOX_DESKTOP_ALERT_FRESHNESS_MS) {
      continue;
    }
    const rawDedupeKey = normalizeString(item.dedupe_key);
    const dedupeId = item.kind === 'personal_task_reminder' && rawDedupeKey
      ? rawDedupeKey
      : `inbox:${item.kind}:${rawDedupeKey || String(item.id)}`;
    requests.push({
      kind: item.kind,
      title: normalizeString(item.title),
      body: normalizeString(item.body),
      dedupeId,
    });
  }
  return requests;
}

export async function syncUnreadBadgeCount(count: number): Promise<void> {
  const normalizedCount = Number.isFinite(count) && count > 0 ? Math.trunc(count) : undefined;
  try {
    await getCurrentWindow().setBadgeCount(normalizedCount);
  } catch {
    // Unsupported on Windows; macOS handles the dock badge here.
  }
}

export function buildUnreadChatNotificationRequest(
  message: RealtimeLikeMessage,
  currentSessionId: string | null,
): Omit<UnreadChatNotificationRequest, keyof DesktopNotificationPreferences> | null {
  const eventName = normalizeString(message.event || message.type);
  const data = message.data && typeof message.data === 'object'
    ? message.data as Record<string, unknown>
    : null;
  if (!data) {
    return null;
  }

  if (eventName === 'agent_response') {
    const sessionId = normalizeString(data.session_id);
    if (!sessionId || sessionId === normalizeString(currentSessionId)) {
      return null;
    }
    return {
      sessionId,
      currentSessionId,
      title: 'Magi',
      body: normalizeString(data.content),
      dedupeId: normalizeString(data.message_id) || normalizeString(data.turn_id) || null,
    };
  }

  if (eventName !== 'chat_message_upserted') {
    return null;
  }

  const sessionId = normalizeString(data.session_id);
  if (!sessionId || sessionId === normalizeString(currentSessionId)) {
    return null;
  }
  const rawMessage = data.message && typeof data.message === 'object'
    ? data.message as Record<string, unknown>
    : null;
  if (!rawMessage) {
    return null;
  }
  if (normalizeString(rawMessage.role) === 'user' || normalizeString(rawMessage.kind) === 'status') {
    return null;
  }
  const rawSummary = data.session_summary && typeof data.session_summary === 'object'
    ? data.session_summary as Record<string, unknown>
    : null;
  const rawPayload = rawMessage.payload && typeof rawMessage.payload === 'object'
    ? rawMessage.payload as Record<string, unknown>
    : null;
  const reminderItemId = normalizeString(rawPayload?.personal_item_id);
  const reminderRevision = typeof rawPayload?.reminder_revision === 'number'
    && Number.isInteger(rawPayload.reminder_revision)
    ? rawPayload.reminder_revision
    : null;
  const dedupeId = reminderItemId && reminderRevision !== null
    ? `personal-task:${reminderItemId}:${reminderRevision}`
    : (normalizeString(rawMessage.message_id) || null);
  return {
    sessionId,
    currentSessionId,
    title: normalizeString(rawSummary?.title) || 'Magi',
    body: normalizeString(rawMessage.content),
    dedupeId,
  };
}
