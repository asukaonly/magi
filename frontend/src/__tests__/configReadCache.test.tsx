import { act, renderHook, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { configApi } from '@/api';
import { DEFAULT_SYSTEM_CONFIG } from '@/api/modules/config';
import { useDeveloperMode } from '@/hooks/useDeveloperMode';
import { resetRuntimeInitialization } from '@/runtime/config';
import { getCachedSystemConfig, seedSystemConfigCache } from '@/runtime/config-read-cache';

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
