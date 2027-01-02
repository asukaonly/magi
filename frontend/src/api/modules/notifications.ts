/**
 * Notification center API client.
 *
 * Wraps the durable notification endpoints:
 * - `GET /notifications` — list the user's notifications + unread count.
 * - `POST /notifications/mark-read` — mark specific ids (or `{ all: true }`) read.
 * - `POST /notifications/{id}/dismiss` — dismiss a single notification.
 * - `POST /notifications/{id}/action` — record that the user acted on it.
 *
 * Mirrors {@link ../modules/systemSuggestions} — `api.*` + `unwrapGatewayPayload`,
 * with hand-written local TS interfaces.
 */
import { api, unwrapGatewayPayload } from '../client';
import type { SuggestionPlugin } from './systemSuggestions';
import { enqueueNotificationRead } from '@/runtime/background-delivery';

export type NotificationKind =
  | 'suggestion'
  | 'personal_task_reminder'
  | 'attention_watch'
  | 'background_task_finished'
  | 'interaction_required';
export type NotificationStatus = 'unread' | 'read' | 'actioned' | 'dismissed';

export interface NotificationItem {
  id: number;
  kind: NotificationKind;
  dedupe_key: string;
  title: string;
  body: string;
  payload: {
    watch_id?: string;
    personal_item_id?: string;
    delivery?: 'notify' | 'chat';
    session_id?: string;
    schedule_id?: string;
    reason_code?: string;
    category?: string;
    plugins?: SuggestionPlugin[];
    conflict_type?: 'profile_conflict';
    shadow_id?: string;
    authoritative_id?: string;
    private?: boolean;
  };
  status: NotificationStatus;
  created_at_ms: number;
  read_at_ms: number | null;
}

export async function listNotifications(params?: { limit?: number; offset?: number; profile_conflicts_only?: boolean; deferred?: boolean }): Promise<{ items: NotificationItem[]; unread_count: number; total: number }> {
  const r = await api.get<{ items: NotificationItem[]; unread_count: number; total: number }>('/notifications', { params });
  const page = unwrapGatewayPayload(r);
  if (!Array.isArray(page.items) || !Number.isSafeInteger(page.total) || page.total < 0 ||
    !Number.isSafeInteger(page.unread_count) || page.unread_count < 0) {
    throw new Error('Invalid notification page');
  }
  if (params?.profile_conflicts_only && page.items.some((item) =>
    item.payload?.conflict_type !== 'profile_conflict' || typeof item.payload.private !== 'boolean' ||
    !item.payload.authoritative_id || !item.payload.shadow_id || !Number.isSafeInteger(item.id) ||
    typeof item.body !== 'string' || !item.body.trim() ||
    (params.deferred ? item.status !== 'dismissed' : !['unread', 'read'].includes(item.status))
  )) {
    throw new Error('Invalid pending profile conflict');
  }
  return page;
}
export async function markRead(ids: number[]): Promise<void> {
  await enqueueNotificationRead(ids);
}
export async function markAllRead(): Promise<void> {
  await api.post('/notifications/mark-read', { all: true });
}
export async function dismissNotification(id: number): Promise<void> {
  await api.post(`/notifications/${id}/dismiss`, {});
}
export async function dismissAllNotifications(): Promise<void> {
  await api.post('/notifications/dismiss-all', {});
}
export async function actionNotification(id: number): Promise<void> {
  await api.post(`/notifications/${id}/action`, {});
}
export async function resolveConflict(id: number, action: 'confirm' | 'reject' | 'restore'): Promise<void> {
  await api.post(`/notifications/${id}/resolve-conflict`, { action });
}
