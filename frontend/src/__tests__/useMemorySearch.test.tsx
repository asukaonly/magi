import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { memoryApi, type MemorySearchResultPayload } from '@/api/modules/memory';
import { useMemory } from '@/hooks/useMemory';
import { useMemorySearch } from '@/hooks/useMemorySearch';
import { advanceBrowserContentGeneration } from '@/lib/browserContentGeneration';
import { APP_EVENTS } from '@/constants/events';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
vi.mock('sonner', () => ({ toast: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@/api/modules/memory', () => ({ memoryApi: { search: vi.fn(), previewSearch: vi.fn(), getStatistics: vi.fn() } }));

const empty: MemorySearchResultPayload = {
  l0_workbench: [], l1_events: [], l2_entity_cards: [], l2_relationships: [],
  l3_reflections: [], l4_procedures: [], trace: {},
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(memoryApi.previewSearch).mockResolvedValue({ l1_events: [] });
  vi.mocked(memoryApi.getStatistics).mockResolvedValue({
    l0: { active_sessions: 0, total_attention_items: 0 }, l1: { event_count: 0 },
    l2: { relation_count: 0, assertion_count: 0 }, l3: { summary_count: 0 },
    l4: { skill_count: 0, open_circuit_breakers: 0 },
  });
});

it('distinguishes failure from a successful empty result and permits retry', async () => {
  vi.mocked(memoryApi.search).mockRejectedValueOnce(new Error('Offline')).mockResolvedValueOnce(empty);
  const { result } = renderHook(() => useMemory({ initialLoadScope: 'overview' }));
  await waitFor(() => expect(result.current.loading).toBe(false));
  act(() => result.current.setSearchQuery('apricot'));
  await act(() => result.current.handleSearch());
  expect(result.current.searchError).toBe(true);
  expect(result.current.searching).toBe(false);
  await act(() => result.current.handleSearch());
  expect(result.current.searchError).toBe(false);
  expect(result.current.searchResults).toEqual(empty);
  expect(memoryApi.previewSearch).not.toHaveBeenCalled();
});

it('previews only an interactive first window, never a continuation or an explicit mode', async () => {
  vi.mocked(memoryApi.search).mockResolvedValue(empty);
  const { result } = renderHook(() => useMemorySearch(true));
  act(() => result.current.setSearchQuery(' ferry '));
  await act(() => result.current.handleSearch(undefined, 'B'.repeat(32)));
  await act(() => result.current.handleSearch('summary'));
  expect(memoryApi.previewSearch).not.toHaveBeenCalled();
  act(() => result.current.setIncludeConversation(true));
  let late!: (data: Pick<MemorySearchResultPayload, 'l1_events'>) => void;
  vi.mocked(memoryApi.previewSearch).mockImplementationOnce(() => new Promise(resolve => { late = resolve; }));
  await act(() => result.current.handleSearch());
  const signal = vi.mocked(memoryApi.previewSearch).mock.lastCall?.[1].signal;
  expect(memoryApi.previewSearch).toHaveBeenCalledWith('ferry', { include_conversation: true, signal });
  expect(signal?.aborted).toBe(true);
  await act(async () => late({ l1_events: [{ event_id: 'late', content: 'stale' }] }));
  expect(result.current.searchResults).toEqual(empty);
});

it('cancels both reads and ignores late results across every change of scope', async () => {
  const { result, unmount } = renderHook(() => useMemorySearch(true));
  act(() => result.current.setSearchQuery('ferry'));
  for (const interrupt of [
    () => result.current.setSearchQuery('tram'),
    () => result.current.setIncludeConversation(true),
    () => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: { resource: 'sources' } })),
    () => result.current.cancelSearch(),
    advanceBrowserContentGeneration,
    unmount,
  ]) {
    if (!result.current.searchQuery) act(() => result.current.setSearchQuery('new profile'));
    let finish!: (payload: MemorySearchResultPayload) => void;
    let preview!: (payload: MemorySearchResultPayload) => void;
    vi.mocked(memoryApi.search).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    vi.mocked(memoryApi.previewSearch).mockImplementationOnce(() => new Promise(resolve => { preview = resolve; }));
    let pending!: Promise<void>;
    act(() => { pending = result.current.handleSearch(); });
    await act(() => result.current.handleSearch());
    const mainSignal = vi.mocked(memoryApi.search).mock.lastCall?.[1]?.signal;
    const previewSignal = vi.mocked(memoryApi.previewSearch).mock.lastCall?.[1].signal;
    act(() => { interrupt(); });
    expect(mainSignal?.aborted).toBe(true);
    expect(previewSignal?.aborted).toBe(true);
    const stale = { ...empty, l1_events: [{ event_id: 'revoked', content: 'stale' }] };
    await act(async () => { preview(stale); finish(stale); await pending; });
    expect(result.current.searchResults.l1_events).toEqual([]);
    if (interrupt === advanceBrowserContentGeneration) {
      expect(result.current.searchQuery).toBe('');
      expect(result.current.includeConversation).toBe(false);
    }
  }
  expect(memoryApi.search).toHaveBeenCalledTimes(6);
  expect(memoryApi.previewSearch).toHaveBeenCalledTimes(6);
});

it('deduplicates submissions and ignores responses after the query changes or the view closes', async () => {
  let resolveOld!: (value: MemorySearchResultPayload) => void;
  let rejectNew!: (error: Error) => void;
  vi.mocked(memoryApi.search).mockImplementationOnce(() => new Promise((resolve) => { resolveOld = resolve; }))
    .mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectNew = reject; }));
  const { result, unmount } = renderHook(() => useMemory({ initialLoadScope: 'overview' }));
  await waitFor(() => expect(result.current.loading).toBe(false));
  act(() => result.current.setSearchQuery('old'));
  let pending!: Promise<void>;
  act(() => { pending = result.current.handleSearch(); });
  await act(() => result.current.handleSearch());
  expect(memoryApi.search).toHaveBeenCalledTimes(1);
  act(() => result.current.setSearchQuery('new'));
  await act(async () => { resolveOld({ ...empty, l1_events: [{ title: 'Old result' }] }); await pending; });
  expect(result.current.searchResults.l1_events).toEqual([]);
  act(() => { pending = result.current.handleSearch(); });
  unmount();
  await act(async () => { rejectNew(new Error('Late failure')); await pending; });
});


it('cancels stale continuations on revocation, scope changes and explicit cancellation', async () => {
  const { result } = renderHook(() => useMemory({ initialLoadScope: 'overview' }));
  await waitFor(() => expect(result.current.loading).toBe(false));
  act(() => result.current.setSearchQuery('ferry'));
  const cursor = 'A'.repeat(32);
  for (const interrupt of [
    () => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: { resource: 'memory' } })),
    () => result.current.setIncludeConversation(true),
    () => result.current.cancelSearch(),
  ]) {
    let resolveOld!: (value: MemorySearchResultPayload) => void;
    vi.mocked(memoryApi.search).mockImplementationOnce(() => new Promise((resolve) => { resolveOld = resolve; }));
    let pending!: Promise<void>;
    act(() => { pending = result.current.handleSearch(undefined, cursor); });
    const options = vi.mocked(memoryApi.search).mock.lastCall?.[1];
    expect(options?.archive_cursor).toBe(cursor);
    expect(options?.include_conversation).toBe(result.current.includeConversation);
    act(() => { interrupt(); });
    expect(options?.signal?.aborted).toBe(true);
    await act(async () => { resolveOld({ ...empty, l1_events: [{ title: 'Withdrawn' }] }); await pending; });
    expect(result.current.searchResults.l1_events).toEqual([]);
    expect(result.current.searchError).toBe(false);
  }
});
