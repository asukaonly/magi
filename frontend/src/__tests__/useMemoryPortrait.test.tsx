import { renderHook, waitFor, act } from '@testing-library/react';
import { describe, expect, it, beforeEach, afterEach, vi } from 'vitest';
import { APP_EVENTS } from '@/constants/events';
import { useMemoryPortrait } from '@/hooks/useMemoryPortrait';
import { memoryPortraitApi } from '@/api/modules/memoryPortrait';

vi.mock('@/api/modules/memoryPortrait', () => ({
  memoryPortraitApi: {
    get: vi.fn(),
  },
}));

describe('useMemoryPortrait', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.mocked(memoryPortraitApi.get).mockReset().mockResolvedValue({
      session_id: 's1',
      persona_id: 'p1',
      topic: 't',
      generated_at: 0,
      observations: [],
      is_cold_start: true,
      cold_start_line: 'hi',
      cold_start_reason: null,
      is_stale: false,
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('fetches on mount with session and user', async () => {
    renderHook(() => useMemoryPortrait({ sessionId: 's1', userId: 'u1', personaId: 'p1' }));
    await waitFor(() => {
      expect(memoryPortraitApi.get).toHaveBeenCalledWith('s1', 'u1', { force: false });
    });
  });

  it('refetches with force=true when persona changes', async () => {
    const { rerender } = renderHook(
      ({ personaId }) => useMemoryPortrait({ sessionId: 's1', userId: 'u1', personaId }),
      { initialProps: { personaId: 'p1' } },
    );
    await waitFor(() => expect(memoryPortraitApi.get).toHaveBeenCalledTimes(1));
    rerender({ personaId: 'p2' });
    await waitFor(() => {
      expect(memoryPortraitApi.get).toHaveBeenLastCalledWith('s1', 'u1', { force: true });
    });
  });

  it('throttles refresh within 5 minutes', async () => {
    const { result } = renderHook(() =>
      useMemoryPortrait({ sessionId: 's1', userId: 'u1', personaId: 'p1' }),
    );
    await waitFor(() => expect(memoryPortraitApi.get).toHaveBeenCalledTimes(1));
    act(() => {
      result.current.refresh();
    });
    expect(memoryPortraitApi.get).toHaveBeenCalledTimes(1);
    act(() => {
      vi.setSystemTime(Date.now() + 5 * 60 * 1000 + 1);
    });
    act(() => {
      result.current.refresh();
    });
    await waitFor(() => expect(memoryPortraitApi.get).toHaveBeenCalledTimes(2));
  });

  it('returns null payload when sessionId is empty', () => {
    const { result } = renderHook(() =>
      useMemoryPortrait({ sessionId: '', userId: 'u1', personaId: 'p1' }),
    );
    expect(result.current.payload).toBeNull();
    expect(memoryPortraitApi.get).not.toHaveBeenCalled();
  });

  it('never displays the previous session portrait while a new session is loading', async () => {
    const { result, rerender } = renderHook(
      ({ sessionId }) => useMemoryPortrait({ sessionId, userId: 'u1', personaId: 'p1' }),
      { initialProps: { sessionId: 's1' } },
    );
    await waitFor(() => expect(result.current.payload?.session_id).toBe('s1'));
    vi.mocked(memoryPortraitApi.get).mockImplementation(() => new Promise(() => {}));
    rerender({ sessionId: 's2' });
    expect(result.current.payload).toBeNull();
  });

  it('refreshes the portrait for a changed conversation language and polls the new version', async () => {
    const hook = renderHook(() => useMemoryPortrait({ sessionId: 's1', userId: 'u1', personaId: 'p1' }));
    await waitFor(() => expect(hook.result.current.payload?.cold_start_line).toBe('hi'));
    vi.mocked(memoryPortraitApi.get).mockResolvedValueOnce({
      session_id: 's1', persona_id: 'p1', topic: '', generated_at: 0,
      observations: [], is_cold_start: true, cold_start_line: '重新整理中',
      cold_start_reason: 'computing', is_stale: false,
    });
    await act(async () => {
      window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: { resource: 'config' } }));
      await vi.advanceTimersByTimeAsync(2500);
    });
    expect(hook.result.current.payload?.cold_start_line).toBe('重新整理中');
    await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
    expect(memoryPortraitApi.get).toHaveBeenCalledTimes(3);
    expect(memoryPortraitApi.get).toHaveBeenLastCalledWith('s1', 'u1', { force: false });
    hook.unmount();
  });

  it('polls again when backend reports cold_start_reason="computing"', async () => {
    vi.mocked(memoryPortraitApi.get)
      .mockResolvedValueOnce({
        session_id: 's1', persona_id: 'p1', topic: '', generated_at: 0,
        observations: [], is_cold_start: true,
        cold_start_line: 'computing', cold_start_reason: 'computing',
        is_stale: false,
      })
      .mockResolvedValueOnce({
        session_id: 's1', persona_id: 'p1', topic: 't', generated_at: 0,
        observations: [{ kind: 'reflection', text: 'x', basis_count: 1, basis_summary: '', basis_refs: [] }],
        is_cold_start: false, cold_start_line: null, cold_start_reason: null,
        is_stale: false,
      });

    renderHook(() =>
      useMemoryPortrait({ sessionId: 's1', userId: 'u1', personaId: 'p1' }),
    );
    await waitFor(() => expect(memoryPortraitApi.get).toHaveBeenCalledTimes(1));

    // Advance past the 10s poll interval; the hook should fetch again.
    act(() => {
      vi.advanceTimersByTime(10_000 + 100);
    });
    await waitFor(() => expect(memoryPortraitApi.get).toHaveBeenCalledTimes(2));
  });

  it('stops polling once payload is no longer "computing"', async () => {
    vi.mocked(memoryPortraitApi.get).mockResolvedValue({
      session_id: 's1', persona_id: 'p1', topic: 't', generated_at: 0,
      observations: [], is_cold_start: false,
      cold_start_line: null, cold_start_reason: null,
      is_stale: false,
    });

    renderHook(() =>
      useMemoryPortrait({ sessionId: 's1', userId: 'u1', personaId: 'p1' }),
    );
    await waitFor(() => expect(memoryPortraitApi.get).toHaveBeenCalledTimes(1));

    act(() => {
      vi.advanceTimersByTime(30_000);
    });
    // Still 1 — no polling triggered since first response was not "computing".
    expect(memoryPortraitApi.get).toHaveBeenCalledTimes(1);
  });
});
