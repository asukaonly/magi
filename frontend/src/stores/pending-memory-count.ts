import { create } from 'zustand';
import { memoryApi } from '@/api/modules/memory';
import { listNotifications } from '@/api/modules/notifications';
import { getRuntimeGeneration, subscribeRuntimeReset } from '@/runtime/config';

export type PendingMemorySection =
  | 'reviews'
  | 'assertions'
  | 'stories'
  | 'conflicts'
  | 'deferred'
  | 'observations';

const DECISION_SECTIONS: readonly PendingMemorySection[] = ['assertions', 'conflicts'];

let refreshRequestId = 0;

function deriveTotalCount(
  totals: Partial<Record<PendingMemorySection, number>>,
  failedSections: readonly PendingMemorySection[],
  loaded: boolean,
): number | null {
  if (!loaded) {
    return null;
  }
  const knownValues = DECISION_SECTIONS
    .map((section) => totals[section])
    .filter((value): value is number => typeof value === 'number' && Number.isFinite(value));
  if (knownValues.length === 0) {
    return null;
  }
  const sum = knownValues.reduce((acc, value) => acc + Math.max(0, value), 0);
  if (failedSections.some((key) => DECISION_SECTIONS.includes(key)) && sum === 0) {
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
      readSection('assertions', async () => (
        await memoryApi.getL2Assertions({ pending_group: 'decision', limit: 1 })
      ).total),
      readSection('conflicts', async () => (
        await listNotifications({ profile_conflicts_only: true, limit: 1 })
      ).total),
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
