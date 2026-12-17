import type { L2PendingReview } from '@/api/modules/memory';
import type { StoryItem } from '@/api/modules/memoryStories';
import type { NotificationItem } from '@/api/modules/notifications';

export type PendingAction = 'confirmed' | 'rejected';
export type ConflictAction = 'confirm' | 'reject' | 'defer' | 'restore';
export type PendingFilter = 'memory' | 'observations' | 'deferred';
export type PendingReviewAction = 'confirm' | 'reject' | 'edit';

export interface PendingFilterOption {
  key: PendingFilter;
  labelKey: string;
  count: number;
}

export const buildPendingFilterOptions = ({
  deferredCount,
  memoryCount,
  observationCount,
}: {
  deferredCount: number;
  memoryCount: number;
  observationCount: number;
}): PendingFilterOption[] => [
  {
    key: 'memory',
    labelKey: 'memory.pending.filters.memory',
    count: memoryCount,
  },
  {
    key: 'observations',
    labelKey: 'memory.pending.filters.observations',
    count: observationCount,
  },
  {
    key: 'deferred',
    labelKey: 'memory.pending.filters.deferred',
    count: deferredCount,
  },
];

export const storyTitle = (story: StoryItem, fallback: string): string => (
  String(story.title || story.preview_text || '').trim() || fallback
);

export const conflictTitle = (notification: NotificationItem, fallback: string): string => (
  String(notification.title || '').trim() || fallback
);

export const conflictBody = (notification: NotificationItem): string => (
  String(notification.body || '').trim()
);

export const isCurrentPlanReview = (review: L2PendingReview): boolean => (
  review.kind === 'goal_currentness'
);

export const isOpenProfileConflict = (notification: NotificationItem): boolean => (
  notification.payload?.conflict_type === 'profile_conflict' &&
  (notification.status === 'unread' || notification.status === 'read')
);
