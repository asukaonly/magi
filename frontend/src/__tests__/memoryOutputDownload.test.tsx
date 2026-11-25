import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
const { invoke } = vi.hoisted(() => ({ invoke: vi.fn() }));
vi.mock('@tauri-apps/api/core', () => ({ invoke }));
vi.mock('@/runtime/config', () => ({ getRuntimeConfig: () => ({ profileId: 'center-profile' }), getRuntimeGeneration: () => 1 }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));
import { MemoryOutputDownload } from '@/components/settings/memory-data/MemoryOutputDownload';
beforeEach(() => vi.clearAllMocks());
it('saves by operation identity and allows retry after a failed transfer', async () => {
  invoke.mockRejectedValueOnce(new Error('Interrupted')).mockResolvedValueOnce('/client/backup.magibackup');
  render(<MemoryOutputDownload size={128} operationId="operation" />);
  fireEvent.click(screen.getByText('centerFiles.download'));
  expect(await screen.findByRole('alert')).toHaveTextContent('centerFiles.downloadFailed');
  fireEvent.click(screen.getByText('centerFiles.download'));
  expect(await screen.findByRole('status')).toHaveTextContent('centerFiles.downloadSaved');
  expect(invoke).toHaveBeenCalledWith('download_portability_file', { operationId: 'operation', profileId: 'center-profile' });
});
it('ignores completion belonging to a previous operation', async () => {
  let resolve!: (value: string) => void;
  invoke.mockReturnValue(new Promise(done => { resolve = done; }));
  const view = render(<MemoryOutputDownload size={128} operationId="old" />);
  fireEvent.click(screen.getByText('centerFiles.download'));
  await waitFor(() => expect(screen.getByRole('button')).toBeDisabled());
  view.rerender(<MemoryOutputDownload size={128} operationId="new" />);
  await act(async () => resolve('/client/old.magibackup'));
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  expect(screen.getByRole('button')).toBeEnabled();
});

it('shows where an oversized output was saved without offering an unavailable transfer', () => {
  render(<MemoryOutputDownload size={2 * 1024 ** 3 + 1} operationId="large" />);
  expect(screen.getByRole('status')).toHaveTextContent('settings.memory.dataManagement.operation.transferUnavailable');
  expect(screen.queryByRole('button')).toBeNull();
  expect(invoke).not.toHaveBeenCalled();
});
