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
  disk: { ...examples.memoryStorage.disk, active: null, active_pages: null, archive_pages: null, semantic: null },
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
  expect(screen.queryByText('Semantic index size')).toBeNull();
  await user.click(screen.getByRole('button', { name: 'Inspect database indexes' }));
  expect(read).toHaveBeenLastCalledWith('/memory/storage', expect.objectContaining({ params: { inspect_pages: true } }));
  expect(await screen.findByRole('table')).toHaveTextContent('Vectors and chunks');
  expect(screen.getByText('64 KiB')).toBeVisible();
  expect(screen.getByText('Active · 3 originals · 2 with chunks · 3 chunks')).toBeVisible();
  expect(screen.getByText('Archives · 0 originals · 0 with vectors · 0 vector chunks')).toBeVisible();
  await user.click(screen.getByText('Estimated vector values · 8 KiB'));
  expect(screen.getByText(/4 minimum active chunks .* 512 local model dimensions/)).toBeVisible();
  await user.click(screen.getByRole('button', { name: 'Clear search cache' }));
  expect(clear).toHaveBeenCalledWith('/memory/history-cache');
  expect(await screen.findByText('0 B / 160 MiB')).toBeVisible();
  expect(screen.getByText('64 KiB')).toBeVisible();
  expect(screen.getByRole('table')).toBeVisible();
});

it('retains physical counts without inferring an embedding dimension or availability', async () => {
  await i18n.changeLanguage('zh-CN');
  const user = userEvent.setup();
  const { disk } = examples.memoryStorage;
  const semantic = {
    ...disk.semantic, dimension: null, estimated_vector_bytes: null,
    archived_events: 7, archived_vector_events: 4, archived_chunks: 6,
  };
  vi.spyOn(api, 'get').mockResolvedValueOnce(response(summary)).mockResolvedValueOnce(response({
    ...examples.memoryStorage, disk: { ...disk, semantic },
  }));
  render(<StorageUsageSection />);
  await user.click(screen.getByRole('button', { name: '查看占用' }));
  await user.click(await screen.findByRole('button', { name: '分析库内索引' }));
  expect(await screen.findByText(/归档库.*原件 7 · 含向量原件 4 · 向量分块 6/)).toBeVisible();
  expect(screen.getByText(/向量数值估算.*未知/)).toBeVisible();
  expect(screen.getByText(/实际可检索范围还受授权和纠正状态影响/)).toBeVisible();
});

it('rejects unexpected deep data and a byte estimate unsupported by its inputs', async () => {
  const { disk } = examples.memoryStorage;
  vi.spyOn(api, 'get').mockResolvedValueOnce(response({
    ...summary, disk: { ...summary.disk, semantic: disk.semantic },
  })).mockResolvedValueOnce(response({
    ...examples.memoryStorage, disk: { ...disk, semantic: { ...disk.semantic, estimated_vector_bytes: 1 } },
  }));
  const signal = new AbortController().signal;
  await expect(getStorageReport(false, signal)).rejects.toThrow();
  await expect(getStorageReport(true, signal)).rejects.toThrow();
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
