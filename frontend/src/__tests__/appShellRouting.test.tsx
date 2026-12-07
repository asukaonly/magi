import { dispatchAppEvent } from '@/constants/events';
import { centerStorageKey } from '@/runtime/center-storage';
import { Outlet, useNavigate } from 'react-router';
import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { getOnboardingStatusMock, getConfigMock } = vi.hoisted(() => ({
  getOnboardingStatusMock: vi.fn(),
  getConfigMock: vi.fn(),
}));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string) => key,
  }),
}));

vi.mock('../api/modules/config', async () => {
  const actual = await vi.importActual<typeof import('../api/modules/config')>('../api/modules/config');
  return {
    ...actual,
    configApi: {
      ...actual.configApi,
      getOnboardingStatus: getOnboardingStatusMock,
      get: getConfigMock,
    },
  };
});

vi.mock('../components/layout/MainLayout', () => ({
  default: () => (
    <div data-testid="main-layout">
      <Outlet />
    </div>
  ),
}));

vi.mock('../pages/Chat', () => ({
  ChatPage: () => <div data-testid="chat-page">chat-page</div>,
}));

vi.mock('../pages/Timeline', () => ({
  TimelinePage: () => <div data-testid="timeline-page">timeline-page</div>,
}));

vi.mock('../pages/Onboarding', () => {
  function OnboardingPageMock() {
    const navigate = useNavigate();
    return (
      <div data-testid="onboarding-page">
        onboarding-page
        <button type="button" onClick={() => navigate('/')}>
          finish-onboarding
        </button>
      </div>
    );
  }

  return { default: OnboardingPageMock };
});

vi.mock('../pages/memory-pages/MemorySourcesPage', () => ({
  default: () => <div data-testid="memory-sources-page">memory-sources-page</div>,
}));

vi.mock('../pages/memory-pages/MemorySourceDetailPage', () => ({
  default: () => <div data-testid="memory-source-detail-page">memory-source-detail-page</div>,
}));

vi.mock('../pages/memory-pages/MemoryOverviewPage', () => ({
  MemoryOverviewPage: () => <div data-testid="memory-overview-page">memory-overview-page</div>,
}));
vi.mock('../pages/memory-pages/MemoryPendingPage', () => ({
  MemoryPendingPage: () => <div data-testid="memory-pending-page">memory-pending-page</div>,
}));
vi.mock('../pages/memory-pages/MemoryEventsPage', () => ({
  MemoryEventsPage: () => <div data-testid="memory-events-page">memory-events-page</div>,
}));
vi.mock('../pages/memory-pages/MemoryKnowledgePage', () => ({
  MemoryKnowledgePage: () => <div data-testid="memory-knowledge-page">memory-knowledge-page</div>,
}));
vi.mock('../pages/memory-pages/MemorySkillsPage', () => ({
  MemorySkillsPage: () => <div data-testid="memory-skills-page">memory-skills-page</div>,
}));
vi.mock('../pages/memory-pages/MemoryStoryPage', () => ({
  MemoryStoryPage: () => <div data-testid="memory-story-page">memory-story-page</div>,
}));
vi.mock('../pages/memory-pages/MemoryEpisodesPage', () => ({
  MemoryEpisodesPage: () => <div data-testid="memory-episodes-page">memory-episodes-page</div>,
}));
vi.mock('../pages/memory-pages/MemoryPortraitPage', () => ({
  MemoryPortraitPage: () => <div data-testid="memory-portrait-page">memory-portrait-page</div>,
}));
vi.mock('../pages/memory-pages/MemoryRecallPage', () => ({
  MemoryRecallPage: () => <div data-testid="memory-recall-page">memory-recall-page</div>,
}));
vi.mock('../pages/memory-pages/MemoryGovernancePage', () => ({
  MemoryGovernancePage: () => <div data-testid="memory-governance-page">memory-governance-page</div>,
}));

vi.mock('../pages/Personality', () => ({
  PersonalityPage: () => <div data-testid="personality-page">personality-page</div>,
  default: () => <div data-testid="personality-page">personality-page</div>,
}));

vi.mock('../pages/tasks-pages/BackgroundTasksPage', () => ({
  BackgroundTasksPage: () => <div data-testid="background-tasks-page">background-tasks-page</div>,
}));
vi.mock('../pages/tasks-pages/ScheduleConfigPage', () => ({
  ScheduleConfigPage: () => <div data-testid="schedule-config-page">schedule-config-page</div>,
}));
vi.mock('../pages/tasks-pages/ScheduleActivityPage', () => ({
  ScheduleActivityPage: () => <div data-testid="schedule-activity-page">schedule-activity-page</div>,
}));

vi.mock('../pages/tasks-pages/PersonalTasksPage', () => ({
  PersonalTasksPage: () => <div data-testid="personal-tasks-page">personal-tasks-page</div>,
}));

vi.mock('../pages/tasks-pages/AttentionWatchesPage', () => ({
  AttentionWatchesPage: () => <div data-testid="attention-watches-page">attention-watches-page</div>,
}));

describe('app shell routing', () => {
  beforeEach(() => {
    localStorage.clear();
    getConfigMock.mockReset();
    getConfigMock.mockResolvedValue({ data: { preferences: { developer_mode: false } } });
    getOnboardingStatusMock.mockReset();
    getOnboardingStatusMock.mockResolvedValue({ data: { completed: true } });
    window.history.replaceState({}, '', '/chat');
  });

  it('shows the route status for an unknown path instead of stringifying the response object', async () => {
    window.history.replaceState({}, '', '/missing-page');
    vi.resetModules();
    const { default: AppRouter } = await import('@/router');
    await act(async () => { render(<AppRouter />); });
    expect(await screen.findByText('404 Not Found')).toBeInTheDocument();
    expect(screen.queryByText('[object Object]')).not.toBeInTheDocument();
  });

  it('renders memory routes and personality as dedicated routes instead of through the chat page', async () => {
    window.history.replaceState({}, '', '/memory/overview');
    vi.resetModules();
    const { default: AppRouter } = await import('@/router');
    let unmount!: () => void;
    await act(async () => {
      ({ unmount } = render(<AppRouter />));
    });

    expect(await screen.findByTestId('memory-overview-page')).toBeInTheDocument();
    expect(screen.queryByTestId('chat-page')).not.toBeInTheDocument();

    unmount();
    window.history.replaceState({}, '', '/memory/pending');
    vi.resetModules();
    const pendingRouter = await import('@/router');
    await act(async () => {
      ({ unmount } = render(<pendingRouter.default />));
    });

    expect(await screen.findByTestId('memory-pending-page')).toBeInTheDocument();
    expect(window.location.pathname).toBe('/memory/pending');
    expect(window.location.search).toBe('');
    expect(screen.queryByTestId('chat-page')).not.toBeInTheDocument();

    unmount();
    window.history.replaceState({}, '', '/personality');
    vi.resetModules();
    const nextRouter = await import('@/router');
    await act(async () => {
      render(<nextRouter.default />);
    });

    expect(await screen.findByTestId('personality-page')).toBeInTheDocument();
    expect(screen.queryByTestId('chat-page')).not.toBeInTheDocument();
  });

  it.each(['/memory/governance', '/memory/events', '/memory/knowledge', '/memory/skills'])(
    'redirects quick mode away from the direct operator route %s', async (path) => {
      window.history.replaceState({}, '', path);
      vi.resetModules();
      const { default: AppRouter } = await import('@/router');
      await act(async () => { render(<AppRouter />); });
      expect(await screen.findByTestId('memory-overview-page')).toBeInTheDocument();
      expect(window.location.pathname).toBe('/memory/overview');
    },
  );

  it.each(['/tasks/background', '/tasks/schedules', '/tasks/schedules/activity'])(
    'redirects standard mode away from developer task route %s', async (path) => {
      window.history.replaceState({}, '', path);
      vi.resetModules();
      const { default: AppRouter } = await import('@/router');
      await act(async () => { render(<AppRouter />); });
      expect(await screen.findByTestId('personal-tasks-page')).toBeInTheDocument();
      expect(window.location.pathname).toBe('/tasks/personal');
    },
  );

  it('permits developer tools, retains them across transient same-center refresh errors, and leaves when disabled', async () => {
    getConfigMock.mockResolvedValue({ data: { preferences: { developer_mode: true } } });
    window.history.replaceState({}, '', '/memory/governance');
    vi.resetModules();
    const { default: AppRouter } = await import('@/router');
    await act(async () => { render(<AppRouter />); });
    expect(await screen.findByTestId('memory-governance-page')).toBeInTheDocument();

    // Transient refresh failure on the same center must not unmount or redirect.
    getConfigMock.mockRejectedValueOnce(new Error('temporary glitch'));
    await act(async () => { dispatchAppEvent.settingsSaved(); });
    expect(screen.getByTestId('memory-governance-page')).toBeInTheDocument();
    expect(window.location.pathname).toBe('/memory/governance');

    // Explicit disable on save redirects back to overview.
    getConfigMock.mockResolvedValue({ data: { preferences: { developer_mode: false } } });
    act(() => { dispatchAppEvent.settingsSaved(); });
    expect(await screen.findByTestId('memory-overview-page')).toBeInTheDocument();
  });

  it('stops on a retryable error when onboarding status cannot be read', async () => {
    const user = userEvent.setup();
    getOnboardingStatusMock
      .mockRejectedValueOnce(new Error('backend unavailable'))
      .mockResolvedValueOnce({ data: { completed: true } });
    vi.resetModules();
    const { default: AppRouter } = await import('@/router');

    await act(async () => {
      render(<AppRouter />);
    });

    expect(await screen.findByText('shell.onboardingStatusErrorTitle')).toBeInTheDocument();
    expect(screen.queryByTestId('onboarding-page')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'shell.retryOnboardingStatus' }));

    expect(await screen.findByTestId('chat-page')).toBeInTheDocument();
  });

  it('routes incomplete installations to onboarding', async () => {
    getOnboardingStatusMock.mockResolvedValue({ data: { completed: false } });
    vi.resetModules();
    const { default: AppRouter } = await import('@/router');

    await act(async () => {
      render(<AppRouter />);
    });

    expect(await screen.findByTestId('onboarding-page')).toBeInTheDocument();
    expect(screen.queryByTestId('main-layout')).not.toBeInTheDocument();
  });

  it('redirects completed installations away from onboarding', async () => {
    window.history.replaceState({}, '', '/onboarding');
    vi.resetModules();
    const { default: AppRouter } = await import('@/router');

    await act(async () => {
      render(<AppRouter />);
    });

    expect(await screen.findByTestId('chat-page')).toBeInTheDocument();
    expect(screen.queryByTestId('onboarding-page')).not.toBeInTheDocument();
  });

  it('removes legacy onboarding credentials before opening a completed installation', async () => {
    localStorage.setItem(centerStorageKey('magi_onboarding_state'), JSON.stringify({
      version: 1,
      current: 3,
      values: {
        preferences: { language: 'en' },
        llm: {
          providers: {
            openai: { api_key: 'sk-legacy-secret' },
          },
        },
      },
      apiKey: 'sk-root-secret',
    }));
    vi.resetModules();
    const { default: AppRouter } = await import('@/router');

    await act(async () => {
      render(<AppRouter />);
    });

    expect(await screen.findByTestId('chat-page')).toBeInTheDocument();
    const stored = localStorage.getItem(centerStorageKey('magi_onboarding_state')) || '';
    expect(stored).not.toContain('sk-legacy-secret');
    expect(stored).not.toContain('sk-root-secret');
    expect(stored).not.toContain('api_key');
    expect(JSON.parse(stored).values).toEqual({
      preferences: { language: 'en' },
    });
  });

  it('rechecks completion when leaving onboarding for the main app', async () => {
    const user = userEvent.setup();
    getOnboardingStatusMock.mockResolvedValueOnce({ data: { completed: false } });
    window.history.replaceState({}, '', '/onboarding');
    vi.resetModules();
    const { default: AppRouter } = await import('@/router');

    await act(async () => {
      render(<AppRouter />);
    });

    expect(await screen.findByTestId('onboarding-page')).toBeInTheDocument();
    getOnboardingStatusMock.mockResolvedValue({ data: { completed: true } });
    await user.click(screen.getByRole('button', { name: 'finish-onboarding' }));

    expect(await screen.findByTestId('chat-page')).toBeInTheDocument();
    expect(getOnboardingStatusMock).toHaveBeenCalledTimes(2);
  });
});
