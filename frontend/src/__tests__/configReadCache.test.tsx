import { act, renderHook, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { configApi } from '@/api';
import { DEFAULT_SYSTEM_CONFIG } from '@/api/modules/config';
import { useSettingsConfig } from '@/hooks/useSettingsConfig';
import { useDeveloperMode } from '@/hooks/useDeveloperMode';
import { resetRuntimeInitialization } from '@/runtime/config';
import { fetchSharedSystemConfig, getCachedSystemConfig, seedSystemConfigCache } from '@/runtime/config-read-cache';

it('shares a pending read across consumers and clears confirmation on a center switch', async () => {
  const config = structuredClone(DEFAULT_SYSTEM_CONFIG);
  config.preferences.developer_mode = true;
  const read = vi.spyOn(configApi, 'get').mockResolvedValue({ success: true, message: '', data: config });
  try {
    const first = renderHook(useDeveloperMode);
    const second = renderHook(useDeveloperMode);
    expect(read).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(first.result.current).toBe(true));
    expect(second.result.current).toBe(true);
    read.mockImplementation(() => new Promise(() => {}));
    act(resetRuntimeInitialization);
    expect(getCachedSystemConfig()).toBeNull();
    expect(first.result.current).toBeNull();
    expect(second.result.current).toBeNull();
    expect(read).toHaveBeenCalledTimes(2);
  } finally {
    read.mockRestore();
  }
});

it('supplies the guard with a confirmed value on its first render', () => {
  const config = structuredClone(DEFAULT_SYSTEM_CONFIG);
  config.preferences.developer_mode = true;
  seedSystemConfigCache(config);
  const seen: (boolean | null)[] = [];
  renderHook(() => { seen.push(useDeveloperMode()); });
  expect(seen).toEqual([true]);
});

function deferredConfig(revision: string) {
  const response = { success: true, message: '', data: { ...DEFAULT_SYSTEM_CONFIG, revision } };
  let finish!: (value: typeof response) => void;
  const promise = new Promise<typeof response>(resolve => { finish = resolve; });
  return { promise, finish: () => finish(response) };
}

it.each([true, false])('keeps the newer settings read regardless of completion order (old first: %s)', async oldFirst => {
  const older = deferredConfig('older');
  const newer = deferredConfig('newer');
  const early = fetchSharedSystemConfig(() => older.promise);
  const read = vi.spyOn(configApi, 'get').mockReturnValue(newer.promise);
  try {
    const hook = renderHook(() => useSettingsConfig({
      themeMode: 'system', setSavedThemeMode: vi.fn(), setDraftThemeMode: vi.fn(),
    }));
    let loading!: Promise<void>;
    act(() => { loading = hook.result.current.fetchConfig(); });
    expect(read).toHaveBeenCalledOnce();
    await act(async () => {
      if (oldFirst) older.finish();
      else newer.finish();
      await Promise.resolve();
      if (oldFirst) newer.finish();
      else older.finish();
      await loading;
    });
    expect((await early).data?.revision).toBe('newer');
    expect(hook.result.current.savedConfig.revision).toBe('newer');
    expect(getCachedSystemConfig()?.revision).toBe('newer');
  } finally {
    read.mockRestore();
  }
});

it('starts a new read for each refresh and preserves an intervening save receipt', async () => {
  const first = deferredConfig('before-event');
  const second = deferredConfig('after-event');
  const read = vi.fn().mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
  const firstRead = fetchSharedSystemConfig(read, true);
  const event = Symbol();
  const secondRead = fetchSharedSystemConfig(read, event);
  expect(fetchSharedSystemConfig(read, event)).toBe(secondRead);
  expect(read).toHaveBeenCalledTimes(2);
  seedSystemConfigCache({ ...DEFAULT_SYSTEM_CONFIG, revision: 'saved' });
  first.finish();
  second.finish();
  for (const response of await Promise.all([firstRead, secondRead])) expect(response.data?.revision).toBe('saved');
  expect(getCachedSystemConfig()?.revision).toBe('saved');
});
