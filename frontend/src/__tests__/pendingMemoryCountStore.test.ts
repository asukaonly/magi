import { beforeEach, describe, expect, it, vi } from 'vitest';

import { memoryApi } from '@/api/modules/memory';
import { memoryStoriesApi } from '@/api/modules/memoryStories';
import { listNotifications } from '@/api/modules/notifications';
import { usePendingMemoryCountStore } from '@/stores/pending-memory-count';

vi.mock('@/api/modules/memory', () => ({
  memoryApi: {
    listPendingReviews: vi.fn(),
    getL2Assertions: vi.fn(),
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

  it('counts decisions only and avoids optional queues for badge refresh', async () => {
    vi.mocked(memoryApi.listPendingReviews).mockResolvedValue({ items: [], total: 3 });
    vi.mocked(memoryApi.getL2Assertions).mockResolvedValue({ items: [], total: 1 } as never);
    vi.mocked(memoryStoriesApi.list).mockResolvedValue({ items: [], total: 1 } as never);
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
    expect(state.totalCount).toBe(2);
    expect(memoryApi.getL2Assertions).toHaveBeenCalledWith({ pending_group: 'decision', limit: 1 });
    expect(memoryStoriesApi.list).not.toHaveBeenCalled();
    expect(memoryApi.listPendingReviews).not.toHaveBeenCalled();
  });

  it('never reports 0 when pending section fetches fail', async () => {
    vi.mocked(memoryApi.listPendingReviews).mockRejectedValue(new Error('offline'));
    vi.mocked(memoryApi.getL2Assertions).mockRejectedValue(new Error('offline'));
    vi.mocked(memoryStoriesApi.list).mockRejectedValue(new Error('offline'));
    vi.mocked(listNotifications).mockRejectedValue(new Error('offline'));

    await usePendingMemoryCountStore.getState().refresh();

    const state = usePendingMemoryCountStore.getState();
    expect(state.loaded).toBe(true);
    expect(state.failedSections).toHaveLength(2);
    expect(state.totalCount).toBeNull();
  });

  it('preserves counts from a page action when an older refresh finishes', async () => {
    let finish!: (value: { items: []; total: number }) => void;
    vi.mocked(memoryApi.getL2Assertions).mockReturnValueOnce(new Promise<{ items: []; total: number }>((resolve) => { finish = resolve; }) as never);
    const store = usePendingMemoryCountStore.getState();
    const refresh = store.refresh();
    store.syncFromPendingPage({ assertions: 0, conflicts: 0 }, []);
    finish({ items: [], total: 3 });
    await refresh;
    expect(usePendingMemoryCountStore.getState()).toMatchObject({ totals: { assertions: 0, conflicts: 0 }, totalCount: 0, loading: false });
  });

  it('updates total immediately when Pending page resolves an item', () => {
    usePendingMemoryCountStore.getState().syncFromPendingPage(
      { reviews: 2, assertions: 1, stories: 1, conflicts: 2, observations: 40, deferred: 7 },
      [],
    );
    expect(usePendingMemoryCountStore.getState().totalCount).toBe(3);

    usePendingMemoryCountStore.getState().syncFromPendingPage(
      { reviews: 1, assertions: 1, stories: 1, conflicts: 1 },
      [],
    );
    expect(usePendingMemoryCountStore.getState().totalCount).toBe(2);
  });
});
