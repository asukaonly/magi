import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ActivityDetailDrawer } from '@/pages/tasks-pages/components/ActivityDetailDrawer';
import { ScheduleActivityPage } from '@/pages/tasks-pages';
import type { ScheduleActivityDTO } from '@/api';

const {
  schedulesListMock,
  schedulesListActivityMock,
  translateMock,
} = vi.hoisted(() => ({
  schedulesListMock: vi.fn(),
  schedulesListActivityMock: vi.fn(),
  translateMock: (k: string, opts?: { defaultValue?: string }) => opts?.defaultValue ?? k,
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({ t: translateMock }),
}));
vi.mock('sonner', () => ({ toast: { error: vi.fn(), success: vi.fn() } }));

vi.mock('@/api/modules/schedules', () => ({
  schedulesApi: {
    list: schedulesListMock,
    listActivity: schedulesListActivityMock,
    run: vi.fn(),
    update: vi.fn(),
    remove: vi.fn(),
    create: vi.fn(),
    cancelActivity: vi.fn(),
  },
}));

const makeActivity = (overrides: Partial<ScheduleActivityDTO> = {}): ScheduleActivityDTO => ({
  activity_id: 'execution:1',
  schedule_id: 'sched-1',
  title: 'Test activity',
  target_type: 'user_agent_task',
  target_key: 'sched-1',
  status: 'succeeded',
  planned_at: 1710000000,
  started_at: 1710000000,
  finished_at: 1710000005,
  duration_ms: 5000,
  cancellable: false,
  cancel_kind: null,
  error: null,
  background_task_id: null,
  ...overrides,
});

describe('ScheduleActivityPage', () => {
  beforeEach(() => {
    schedulesListMock.mockReset();
    schedulesListActivityMock.mockReset();
    schedulesListMock.mockResolvedValue({ schedules: [] });
    schedulesListActivityMock.mockResolvedValue({ activities: [makeActivity()] });
  });

  it('changes the time window by keyboard without changing the category group', async () => {
    const user = userEvent.setup();
    render(<MemoryRouter><ScheduleActivityPage /></MemoryRouter>);
    await screen.findByText('Test activity');
    const today = screen.getByRole('radio', { name: 'tasks.scheduled.filters.window.today' });
    const all = screen.getByRole('radio', { name: /tasks.scheduled.categories.all/ });
    expect(today).toBeChecked();
    expect(all).toBeChecked();
    today.focus();
    await user.keyboard('{ArrowRight}');
    expect(screen.getByRole('radio', { name: 'tasks.scheduled.filters.window.last24h' })).toBeChecked();
    expect(all).toBeChecked();
    const sinceSeconds = schedulesListActivityMock.mock.calls.at(-1)?.[0].sinceSeconds;
    expect(Math.abs(Date.now() / 1000 - sinceSeconds - 86400)).toBeLessThan(3);
  });

  it('shows a read failure instead of an empty activity list and recovers on retry', async () => {
    const user = userEvent.setup();
    schedulesListActivityMock.mockRejectedValueOnce(new TypeError('Offline'));
    render(<MemoryRouter><ScheduleActivityPage /></MemoryRouter>);
    expect(await screen.findByRole('alert')).toHaveTextContent('tasks.scheduled.feedback.loadFailed');
    expect(screen.queryByText('tasks.scheduled.empty.activity')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'common.retry' }));
    await screen.findByText('Test activity');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('keeps loaded activities visible when refreshing fails', async () => {
    const user = userEvent.setup();
    render(<MemoryRouter><ScheduleActivityPage /></MemoryRouter>);
    await screen.findByText('Test activity');
    schedulesListActivityMock.mockRejectedValueOnce(new TypeError('Offline'));
    await user.click(screen.getByRole('button', { name: 'tasks.page.refresh' }));
    await screen.findByRole('alert');
    expect(screen.getByText('Test activity')).toBeInTheDocument();
  });

  it('renders activity rows from the API and calls listActivity with sinceSeconds', async () => {
    render(<MemoryRouter><ScheduleActivityPage /></MemoryRouter>);
    await screen.findByText('Test activity');
    expect(screen.getByText('tasks.scheduled.columns.executedAt')).toBeInTheDocument();
    expect(screen.queryByText('tasks.scheduled.columns.plannedAt')).not.toBeInTheDocument();
    expect(screen.queryByText('tasks.scheduled.columns.startedAt')).not.toBeInTheDocument();
    await waitFor(() => {
      expect(schedulesListActivityMock).toHaveBeenCalled();
    });
    const call = schedulesListActivityMock.mock.calls[0];
    expect(call?.[0]).toEqual(expect.objectContaining({
      sinceSeconds: expect.any(Number),
      limit: 50,
      offset: 0,
    }));
  });

  it('filters activities with the compact status control', async () => {
    const user = userEvent.setup();
    render(<MemoryRouter><ScheduleActivityPage /></MemoryRouter>);
    await screen.findByText('Test activity');

    await user.click(screen.getByRole('combobox', { name: 'tasks.scheduled.columns.status' }));
    await user.click(await screen.findByRole('option', { name: /tasks.scheduled.activityStatus.failed/ }));

    await waitFor(() => {
      expect(schedulesListActivityMock).toHaveBeenLastCalledWith(expect.objectContaining({
        statuses: ['failed'],
        offset: 0,
      }));
    });
  });

  it('shows empty state message when activities is []', async () => {
    schedulesListActivityMock.mockResolvedValue({ activities: [] });
    render(<MemoryRouter><ScheduleActivityPage /></MemoryRouter>);
    await screen.findByText('tasks.scheduled.empty.activity');
  });
});

describe('Task detail sheet lifecycle', () => {
  function withExitAnimation() {
    // JSDOM does not update a computed style object when the data-state attribute changes.
    const computed = window.getComputedStyle.bind(window);
    vi.spyOn(window, 'getComputedStyle').mockImplementation((element, ...args) => {
      const style = computed(element, ...args);
      if (element.classList.contains('magi-sheet')) {
        Object.defineProperty(style, 'animationName', {
          get: () => element.getAttribute('data-state') === 'closed' ? 'slideOut' : 'slideIn',
        });
      }
      return style;
    });
    vi.stubGlobal('CSS', { ...globalThis.CSS, escape: (name: string) => name });
  }
  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('retains the detail until exit completes and releases the selection once', async () => {
    withExitAnimation();
    const onClose = vi.fn();
    render(<ActivityDetailDrawer activity={makeActivity()} schedulesById={{}} onClose={onClose} />);
    const dialog = screen.getByRole('dialog');
    fireEvent.click(screen.getByRole('button', {name: 'common.close'}));
    expect(dialog).toHaveAttribute('data-state', 'closed');
    expect(dialog).toHaveTextContent('Test activity');
    expect(dialog).toHaveTextContent('tasks.scheduled.fields.scheduleId');
    expect(dialog).toHaveTextContent('tasks.scheduled.fields.executionId');
    expect(onClose).not.toHaveBeenCalled();
    const end = new Event('animationend', { bubbles: true });
    Object.defineProperty(end, 'animationName', { value: 'slideOut' });
    fireEvent(dialog, end);
    await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(dialog).not.toBeInTheDocument();
  });

  it('interrupts an exit immediately if a different activity replaces the selected record', async () => {
    withExitAnimation();
    const onClose = vi.fn();
    const show = (id: string) => <ActivityDetailDrawer activity={makeActivity({activity_id: id})}
      schedulesById={{}} onClose={onClose} />;
    const { rerender } = render(show('previous'));
    const outgoing = screen.getByRole('dialog');
    fireEvent.click(screen.getByRole('button', {name: 'common.close'}));
    expect(outgoing).toHaveAttribute('data-state', 'closed');
    rerender(show('current'));
    expect(outgoing).not.toBeInTheDocument();
    expect(screen.getByRole('dialog')).toHaveAttribute('data-state', 'open');
    expect(onClose).not.toHaveBeenCalled();
  });
});
