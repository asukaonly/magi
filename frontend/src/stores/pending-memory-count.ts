import { create } from 'zustand';
import { entityIdentityApi } from '@/api/modules/entityIdentity';
import { memoryApi } from '@/api/modules/memory';
import { memoryStoriesApi } from '@/api/modules/memoryStories';
import { listNotifications } from '@/api/modules/notifications';
import { getRuntimeGeneration, subscribeRuntimeReset } from '@/runtime/config';

export type PendingMemorySection =
  | 'entities'
  | 'reviews'
  | 'assertions'
  | 'stories'
  | 'seeds'
  | 'conflicts';

const ALL_PENDING_SECTIONS: readonly PendingMemorySection[] = [
  'entities',
  'reviews',
  'assertions',
  'stories',
  'seeds',
  'conflicts',
];

let refreshRequestId = 0;

function deriveTotalCount(
  totals: Partial<Record<PendingMemorySection, number>>,
  failedSections: readonly PendingMemorySection[],
  loaded: boolean,
): number | null {
  if (!loaded) {
    return null;
  }
  const knownValues = ALL_PENDING_SECTIONS
    .map((section) => totals[section])
    .filter((value): value is number => typeof value === 'number' && Number.isFinite(value));
  if (knownValues.length === 0) {
    return null;
  }
  const sum = knownValues.reduce((acc, value) => acc + Math.max(0, value), 0);
  if (failedSections.length > 0 && sum === 0) {
    return null;
  }
  return sum;
}

interface PendingMemoryCountState {
  totals: Partial<Record<PendingMemorySection, number>>;
  failedSections: PendingMemorySection[];
  loaded: boolean;
  loading: boolean;
  totalCount: number | null;
  refresh: () => Promise<void>;
  syncFromPendingPage: (
    totals: Partial<Record<PendingMemorySection, number>>,
    failedSections: PendingMemorySection[],
  ) => void;
  reset: () => void;
}

export const usePendingMemoryCountStore = create<PendingMemoryCountState>((set) => ({
  totals: {},
  failedSections: [],
  loaded: false,
  loading: false,
  totalCount: null,

  refresh: async () => {
    const generation = getRuntimeGeneration();
    const requestId = ++refreshRequestId;
    set({ loading: true });

    const nextTotals: Partial<Record<PendingMemorySection, number>> = {};
    const nextFailed: PendingMemorySection[] = [];

    const readSection = async (
      section: PendingMemorySection,
      request: () => Promise<number>,
    ) => {
      try {
        const count = await request();
        nextTotals[section] = Math.max(0, Number.isFinite(count) ? count : 0);
      } catch {
        nextFailed.push(section);
      }
    };

    await Promise.all([
      readSection('entities', async () => (await entityIdentityApi.reviews(0)).total),
      readSection('reviews', async () => (await memoryApi.listPendingReviews(1, 0)).total),
      readSection(
        'assertions',
        async () => (await memoryApi.getDashboard({ pending_limit: 1, pending_offset: 0 })).pending_assertions.total,
      ),
      readSection(
        'stories',
        async () => (await memoryStoriesApi.list({
          limit: 1,
          offset: 0,
          surface: 'all',
          group: 'memory_update',
          review_state: 'pending_confirmation',
        })).total,
      ),
      readSection(
        'seeds',
        async () => (await memoryApi.listExperienceSeeds({ status: 'candidate', limit: 1, offset: 0 })).total,
      ),
      readSection(
        'conflicts',
        async () => {
          const payload = await listNotifications({
            limit: 25,
            offset: 0,
            profile_conflicts_only: true,
          });
          if (typeof payload.total === 'number' && payload.items.length < payload.total) {
            return payload.total;
          }
          return payload.items.filter(
            (item) =>
              item.payload?.conflict_type === 'profile_conflict'
              && (item.status === 'unread' || item.status === 'read'),
          ).length;
        },
      ),
    ]);

    if (requestId !== refreshRequestId || generation !== getRuntimeGeneration()) {
      return;
    }

    set((state) => {
      const mergedTotals: Partial<Record<PendingMemorySection, number>> = {
        ...state.totals,
        ...nextTotals,
      };
      for (const section of nextFailed) {
        if (!(section in state.totals)) {
          delete mergedTotals[section];
        }
      }
      const loaded = true;
      return {
        totals: mergedTotals,
        failedSections: nextFailed,
        loaded,
        loading: false,
        totalCount: deriveTotalCount(mergedTotals, nextFailed, loaded),
      };
    });
  },

  syncFromPendingPage: (totals, failedSections) => {
    refreshRequestId += 1;
    const nextTotals = { ...totals };
    const nextFailed = [...failedSections];
    set({
      totals: nextTotals,
      failedSections: nextFailed,
      loaded: true,
      loading: false,
      totalCount: deriveTotalCount(nextTotals, nextFailed, true),
    });
  },

  reset: () => {
    refreshRequestId += 1;
    set({
      totals: {},
      failedSections: [],
      loaded: false,
      loading: false,
      totalCount: null,
    });
  },
}));

subscribeRuntimeReset(() => {
  usePendingMemoryCountStore.getState().reset();
});
