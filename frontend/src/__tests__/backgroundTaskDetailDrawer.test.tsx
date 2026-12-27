import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import examples from '../../../contracts/api/frontend-events-examples.json';
import { validateBackgroundTaskView } from '@/api/generated/events-validators';
import { BackgroundTaskDetailDrawer } from '@/pages/tasks-pages/components/BackgroundTaskDetailDrawer';
import { useBackgroundTaskStore } from '@/stores/background-tasks';

const mocks = vi.hoisted(() => ({ get: vi.fn(), t: (key: string) => key }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: mocks.t }) }));
vi.mock('@/api', () => ({ backgroundTasksApi: { get: mocks.get } }));
vi.mock('@/hooks/useCenterRefresh', () => ({ useCenterRefresh: vi.fn() }));

describe('background task detail', () => {
  beforeEach(() => {
    useBackgroundTaskStore.getState().reset();
    mocks.get.mockReset();
  });

  it('presents the root allowance, known stop and effect counts from a typed receipt', async () => {
    const execution = {
      iterations: 33, call_usage: { charged: 34, limit: 60 },
      stop_reason: 'no_progress', effects: { applied: 4, failed_no_effect: 0, uncertain: 3 },
      tool_failures: 1, attachments: 0,
    };
    const task = { ...examples.task, status: 'partial', execution };
    expect(validateBackgroundTaskView(task)).toBe(true);
    expect(validateBackgroundTaskView({ ...task, execution: { ...execution, stop_reason: 'private reason' } })).toBe(false);
    expect(validateBackgroundTaskView({ ...task, execution: { ...execution, effects: { uncertain: 'true' } } })).toBe(false);
    mocks.get.mockResolvedValueOnce({ task, events: [] });
    render(
      <MemoryRouter>
        <BackgroundTaskDetailDrawer taskId={task.task_id} onClose={vi.fn()} onMutated={vi.fn()} />
      </MemoryRouter>,
    );
    expect(await screen.findByText('tasks.stops.no_progress')).toBeVisible();
    expect(screen.getByText('34 / 60')).toBeVisible();
    expect(screen.getByText('tasks.fields.applied')).toBeVisible();
    expect(screen.getByText('tasks.fields.uncertain')).toBeVisible();
    expect(screen.queryByText('tasks.fields.noEffect')).toBeNull();
  });

  it.each([false, true])('uses the server retry decision (%s) and renders counts', async (canRetry) => {
    mocks.get.mockResolvedValueOnce({
      task: {
        ...examples.task, status: 'failed', error: canRetry ? 'timeout' : 'uncertain',
        can_retry: canRetry,
        execution: {
          iterations: 23, tool_failures: 2, attachments: 1, stop_reason: null, call_usage: null, effects: null,
        },
      },
      events: [],
    });
    render(
      <MemoryRouter>
        <BackgroundTaskDetailDrawer taskId={examples.task.task_id} onClose={vi.fn()} onMutated={vi.fn()} />
      </MemoryRouter>,
    );
    await screen.findByText(canRetry ? 'tasks.problems.timeout' : 'tasks.problems.uncertain');
    expect(screen.getByText('23')).toBeVisible();
    expect(screen.getByText('tasks.fields.toolFailures')).toBeVisible();
    const retry = screen.queryByRole('button', { name: 'tasks.actions.retry' });
    if (canRetry) expect(retry).toBeEnabled();
    else expect(retry).toBeNull();
  });
});
