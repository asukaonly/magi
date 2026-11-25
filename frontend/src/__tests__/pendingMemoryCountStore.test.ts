import { beforeEach, describe, expect, it, vi } from 'vitest';

import { entityIdentityApi } from '@/api/modules/entityIdentity';
import { memoryApi } from '@/api/modules/memory';
import { memoryStoriesApi } from '@/api/modules/memoryStories';
import { listNotifications } from '@/api/modules/notifications';
import { usePendingMemoryCountStore } from '@/stores/pending-memory-count';

vi.mock('@/api/modules/entityIdentity', () => ({
  entityIdentityApi: { reviews: vi.fn() },
}));

vi.mock('@/api/modules/memory', () => ({
  memoryApi: {
    listPendingReviews: vi.fn(),
    getDashboard: vi.fn(),
    listExperienceSeeds: vi.fn(),
  },
}));

vi.mock('@/api/modules/memoryStories', () => ({
  memoryStoriesApi: { list: vi.fn() },
}));

vi.mock('@/api/modules/notifications', () => ({
  listNotifications: vi.fn(),
}));

describe('usePendingMemoryCountStore', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    usePendingMemoryCountStore.getState().reset();
  });

  it('aggregates all six pending categories into one shared total', async () => {
    vi.mocked(entityIdentityApi.reviews).mockResolvedValue({ items: [], total: 2 } as never);
    vi.mocked(memoryApi.listPendingReviews).mockResolvedValue({ items: [], total: 3 });
    vi.mocked(memoryApi.getDashboard).mockResolvedValue({ pending_assertions: { items: [], total: 1 } } as never);
    vi.mocked(memoryStoriesApi.list).mockResolvedValue({ items: [], total: 1 } as never);
    vi.mocked(memoryApi.listExperienceSeeds).mockResolvedValue({ items: [], total: 2 } as never);
    vi.mocked(listNotifications).mockResolvedValue({
      items: [
        {
          id: 1,
          kind: 'suggestion',
          dedupe_key: 'profile_conflict:1',
          title: 'Conflict',
          body: 'Body',
          payload: { conflict_type: 'profile_conflict' },
          status: 'unread',
          created_at_ms: 1,
          read_at_ms: null,
        },
      ],
      unread_count: 1,
      total: 1,
    });

    await usePendingMemoryCountStore.getState().refresh();

    const state = usePendingMemoryCountStore.getState();
    expect(state.loaded).toBe(true);
    expect(state.failedSections).toEqual([]);
    expect(state.totalCount).toBe(10);
  });

  it('never reports 0 when pending section fetches fail', async () => {
    vi.mocked(entityIdentityApi.reviews).mockRejectedValue(new Error('offline'));
    vi.mocked(memoryApi.listPendingReviews).mockRejectedValue(new Error('offline'));
    vi.mocked(memoryApi.getDashboard).mockRejectedValue(new Error('offline'));
    vi.mocked(memoryStoriesApi.list).mockRejectedValue(new Error('offline'));
    vi.mocked(memoryApi.listExperienceSeeds).mockRejectedValue(new Error('offline'));
    vi.mocked(listNotifications).mockRejectedValue(new Error('offline'));

    await usePendingMemoryCountStore.getState().refresh();

    const state = usePendingMemoryCountStore.getState();
    expect(state.loaded).toBe(true);
    expect(state.failedSections).toHaveLength(6);
    expect(state.totalCount).toBeNull();
  });

  it('preserves counts from a page action when an older refresh finishes', async () => {
    let finish!: (value: { items: []; total: number }) => void;
    vi.mocked(memoryApi.listPendingReviews).mockReturnValueOnce(new Promise((resolve) => { finish = resolve; }));
    const store = usePendingMemoryCountStore.getState();
    const refresh = store.refresh();
    store.syncFromPendingPage({ reviews: 0 }, []);
    finish({ items: [], total: 3 });
    await refresh;
    expect(usePendingMemoryCountStore.getState()).toMatchObject({ totals: { reviews: 0 }, totalCount: 0, loading: false });
  });

  it('updates total immediately when Pending page resolves an item', () => {
    usePendingMemoryCountStore.getState().syncFromPendingPage(
      { entities: 1, reviews: 2, assertions: 0, stories: 1, seeds: 0, conflicts: 0 },
      [],
    );
    expect(usePendingMemoryCountStore.getState().totalCount).toBe(4);

    usePendingMemoryCountStore.getState().syncFromPendingPage(
      { entities: 1, reviews: 1, assertions: 0, stories: 1, seeds: 0, conflicts: 0 },
      [],
    );
    expect(usePendingMemoryCountStore.getState().totalCount).toBe(3);
  });
});
