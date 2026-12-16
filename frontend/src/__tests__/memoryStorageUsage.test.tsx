import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import examples from '../../../contracts/api/frontend-lifecycle-examples.json';
import { api, type ApiResponse } from '@/api/client';
import { clearHistoryCache, getStorageReport } from '@/api/modules/memory/storage';
import { StorageUsageSection } from '@/components/settings/memory-data/StorageUsageSection';
import { formatBytes } from '@/pages/memory-pages/overview/overviewModel';
import i18n from '@/i18n';

const response = (data: unknown): ApiResponse<unknown> => ({ success: true, message: 'OK', data });
const summary = {
  ...examples.memoryStorage,
  inspected: false,
  disk: { ...examples.memoryStorage.disk, active: null, active_pages: null, archive_pages: null },
};

beforeEach(async () => { await i18n.changeLanguage('en'); });
afterEach(() => { vi.restoreAllMocks(); });

it('inspects indexes only on request and clears only the history cache', async () => {
  const user = userEvent.setup();
  const read = vi.spyOn(api, 'get').mockResolvedValueOnce(response(summary)).mockResolvedValueOnce(response(examples.memoryStorage));
  const clear = vi.spyOn(api, 'delete').mockResolvedValueOnce(response(examples.historyCache));
  render(<StorageUsageSection />);
  expect(read).not.toHaveBeenCalled();
  expect(screen.queryByRole('table')).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Check usage' }));
  expect(read).toHaveBeenCalledWith('/memory/storage', expect.objectContaining({ params: { inspect_pages: false } }));
  expect(await screen.findByText('Unknown')).toBeVisible();
  expect(screen.getByText('8 KiB / 160 MiB')).toBeVisible();
  expect(screen.queryByRole('table')).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Inspect database indexes' }));
  expect(read).toHaveBeenLastCalledWith('/memory/storage', expect.objectContaining({ params: { inspect_pages: true } }));
  expect(await screen.findByRole('table')).toHaveTextContent('Vectors and chunks');
  expect(screen.getByText('64 KiB')).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Clear search cache' }));
  expect(clear).toHaveBeenCalledWith('/memory/history-cache');
  expect(await screen.findByText('0 B / 160 MiB')).toBeVisible();
  expect(screen.getByText('64 KiB')).toBeVisible();
  expect(screen.getByRole('table')).toBeVisible();
});

it('rejects invalid measurements and unconfirmed releases without presenting zero', async () => {
  expect(formatBytes(null)).toBe('—');
  expect(formatBytes(0)).toBe('0 B');
  vi.spyOn(api, 'get').mockResolvedValueOnce(response(summary)).mockResolvedValueOnce(response({
    ...summary, disk: { ...summary.disk, resources: -1 },
  }));
  const signal = new AbortController().signal;
  await expect(getStorageReport(true, signal)).rejects.toThrow();
  await expect(getStorageReport(false, signal)).rejects.toThrow();
  vi.spyOn(api, 'delete').mockResolvedValueOnce(response(examples.memoryStorage.cache))
    .mockResolvedValueOnce({ success: false, message: 'failed', data: examples.historyCache });
  await expect(clearHistoryCache()).rejects.toThrow();
  await expect(clearHistoryCache()).rejects.toThrow();
});

it('retires stale disk readings on failure and stops an unmounted inspection', async () => {
  const user = userEvent.setup();
  let finish!: (value: ApiResponse<unknown>) => void;
  const read = vi.spyOn(api, 'get').mockResolvedValueOnce(response(summary)).mockRejectedValueOnce(new Error('offline'))
    .mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  const view = render(<StorageUsageSection />);
  await user.click(screen.getByRole('button', { name: 'Check usage' }));
  expect(await screen.findByText('8 KiB / 160 MiB')).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Check usage' }));
  expect(await screen.findByRole('alert')).toBeVisible();
  expect(screen.queryByText('8 KiB / 160 MiB')).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Check usage' }));
  expect(screen.getByRole('button', { name: 'Check usage' })).toBeDisabled();
  view.unmount();
  expect(read.mock.calls[2][1]?.signal).toMatchObject({ aborted: true });
  await act(async () => { finish(response(summary)); });
});
