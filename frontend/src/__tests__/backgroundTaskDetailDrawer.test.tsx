import { render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import examples from '../../../contracts/api/frontend-events-examples.json';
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

  it.each([false, true])('uses the server retry decision (%s) and renders counts', async (canRetry) => {
    mocks.get.mockResolvedValueOnce({
      task: {
        ...examples.task, status: 'failed', error: canRetry ? 'timeout' : 'uncertain',
        can_retry: canRetry, execution: { iterations: 23, tool_failures: 2, attachments: 1 },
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
