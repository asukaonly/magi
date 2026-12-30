import { act, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';
import { APP_EVENTS } from '@/constants/events';
import { useBackgroundTaskStore } from '@/stores/background-tasks';
import { BackgroundTasksPage } from '@/pages/tasks-pages/BackgroundTasksPage';
import examples from '../../../contracts/api/frontend-events-examples.json';

const mocks = vi.hoisted(() => ({ list: vi.fn(), detail: vi.fn(), t: (key: string) => key }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: mocks.t }) }));
vi.mock('@/api/client', () => ({ api: { get: (url: string) =>
  url.startsWith('/background-tasks?') ? mocks.list(url) : mocks.detail(url),
} }));
vi.mock('@/api', () => import('@/api/modules/backgroundTasks'));
vi.mock('@/pages/tasks-pages/TasksPageFrame', () => ({ TasksPageFrame: ({ children }: { children: ReactNode }) => <div>{children}</div> }));
vi.mock('@/pages/tasks-pages/components/TasksPaginationBar', () => ({
  TasksPaginationBar: ({ total, onPageChange }: { total: number; onPageChange: (offset: number) => void }) => <div>
    <span data-testid="total">{total}</span>
    <button onClick={() => onPageChange(20)}>Next</button>
    <button onClick={() => onPageChange(0)}>First</button>
  </div>,
}));
const snapshot = (total: number) => ({ tasks: [], active_count: 0, total });
beforeEach(() => { mocks.list.mockReset(); mocks.detail.mockReset(); useBackgroundTaskStore.getState().reset(); });

it('keeps a waiting task outside the current page separate from the count and page refresh', async () => {
  const task = examples.task;
  const page = { ...snapshot(25), active_count: 1 };
  mocks.list.mockResolvedValue(page);
  mocks.detail.mockResolvedValue({ task, events: [] });
  render(<MemoryRouter initialEntries={['/?taskId=' + task.task_id]}><BackgroundTasksPage /></MemoryRouter>);
  await screen.findAllByText('tasks.status.suspended_waiting_user');
  expect(useBackgroundTaskStore.getState().activeCount).toBe(1);
  expect(useBackgroundTaskStore.getState().orderedIds).toEqual([]);

  let complete!: (response: typeof page) => void;
  mocks.list.mockReturnValueOnce(new Promise((resolve) => { complete = resolve; }));
  act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, {
    detail: { resource: 'background-tasks' },
  })));
  await waitFor(() => expect(mocks.detail).toHaveBeenCalledTimes(2));
  await act(async () => complete({ ...page, total: 26 }));
  expect(screen.getByTestId('total')).toHaveTextContent('26');
  expect(screen.getByText('tasks.status.suspended_waiting_user')).toBeVisible();
  expect(useBackgroundTaskStore.getState().activeCount).toBe(1);
});

it('rejects a late page response after moving away and back to that page', async () => {
  let resolveFirst!: (value: ReturnType<typeof snapshot>) => void;
  mocks.list.mockReturnValueOnce(new Promise((resolve) => { resolveFirst = resolve; }))
    .mockResolvedValueOnce(snapshot(42)).mockResolvedValue(snapshot(77));
  render(<MemoryRouter><BackgroundTasksPage /></MemoryRouter>);
  await waitFor(() => expect(mocks.list).toHaveBeenCalledTimes(1));
  act(() => screen.getByText('Next').click());
  await waitFor(() => expect(screen.getByTestId('total')).toHaveTextContent('42'));
  act(() => screen.getByText('First').click());
  await waitFor(() => expect(screen.getByTestId('total')).toHaveTextContent('77'));
  await act(async () => resolveFirst(snapshot(999)));
  expect(screen.getByTestId('total')).toHaveTextContent('77');
});

it('reconciles the current page after a center hint and retains it on read failure', async () => {
  mocks.list.mockResolvedValue(snapshot(42));
  render(<MemoryRouter><BackgroundTasksPage /></MemoryRouter>);
  await waitFor(() => expect(screen.getByTestId('total')).toHaveTextContent('42'));
  act(() => screen.getByText('Next').click());
  await waitFor(() => expect(mocks.list).toHaveBeenCalledTimes(2));
  mocks.list.mockResolvedValue(snapshot(57));
  act(() => window.dispatchEvent(new Event(APP_EVENTS.CENTER_STATE_CHANGED)));
  await waitFor(() => expect(screen.getByTestId('total')).toHaveTextContent('57'), { timeout: 3000 });
  expect(mocks.list).toHaveBeenLastCalledWith(expect.stringContaining('offset=20'));
  mocks.list.mockRejectedValue(new Error('Disconnected'));
  act(() => window.dispatchEvent(new Event('focus')));
  await waitFor(() => expect(mocks.list).toHaveBeenCalledTimes(4), { timeout: 3000 });
  expect(screen.getByTestId('total')).toHaveTextContent('57');
});
