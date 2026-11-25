import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { memoryApi } from '@/api/modules/memory';
import { CompletionScreen } from '@/components/onboarding/CompletionScreen';
import { EmptyStateAvailableSources } from '@/components/empty-state/EmptyStateAvailableSources';
import {
  clearFirstChatSourceHandoff,
  clearFirstContextContinuationSelections,
  loadFirstChatSourceHandoff,
  saveFirstChatSourceHandoff,
} from '@/domain/chat/first-context';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, params?: Record<string, unknown>) =>
      params ? `${key}:${JSON.stringify(params)}` : key,
    i18n: { language: 'zh-CN', resolvedLanguage: 'zh-CN' },
  }),
}));

vi.mock('sonner', () => ({
  toast: {
    error: vi.fn(),
  },
}));

vi.mock('@/api/modules/memory', () => ({
  memoryApi: {
    getL1Events: vi.fn(),
    deleteL1Event: vi.fn(),
  },
}));

vi.mock('@/runtime/config', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/runtime/config')>();
  return {
    ...actual,
    getRuntimeConfig: vi.fn(() => ({
      ...actual.getRuntimeConfig(),
      mode: 'local' as const,
      apiBaseUrl: 'http://127.0.0.1:8000/api',
    })),
  };
});

describe('OnboardingTracePreview via CompletionScreen', () => {
  beforeEach(() => {
    vi.mocked(memoryApi.getL1Events).mockReset();
    vi.mocked(memoryApi.deleteL1Event).mockReset();
  });

  afterEach(() => {
    cleanup();
    clearFirstChatSourceHandoff();
  });

  it('shows synced summary, real L1 traces, and supports removing an event', async () => {
    vi.mocked(memoryApi.getL1Events).mockResolvedValue({
      items: [
        {
          event_id: 'evt-1',
          event_type: 'browsing',
          source: 'chrome_history',
          timestamp: 1_760_000_000,
          content: 'Visited TypeScript Handbook',
          memory_domain: 'external_activity',
          retention_class: 'standard',
          importance_score: 0.5,
          cognition_eligible: true,
        },
        {
          event_id: 'evt-2',
          event_type: 'chat',
          source: 'chat',
          timestamp: 1_760_000_100,
          content: 'Should be filtered out',
          memory_domain: 'conversation',
          retention_class: 'standard',
          importance_score: 0.5,
          cognition_eligible: true,
        },
      ],
      total: 2,
      limit: 3,
      offset: 0,
    });
    vi.mocked(memoryApi.deleteL1Event).mockResolvedValue({
      event_id: 'evt-1',
      deleted: true,
      deletion_scope: 'source_event',
    });

    render(
      <CompletionScreen
        connectedSourceCount={1}
        connectedSources={[{ pluginId: 'chrome-history', sourceName: 'chrome_history', syncedCount: 12 }]}
        historyPreparedCount={0}
      />,
    );

    expect(await screen.findByText('Visited TypeScript Handbook')).toBeTruthy();
    expect(screen.queryByText('Should be filtered out')).toBeNull();
    expect(screen.getByText(/summarySourcesWithCount/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'completionPreview.removeItem' }));
    await waitFor(() => {
      expect(memoryApi.deleteL1Event).toHaveBeenCalledWith('evt-1');
    });
    await waitFor(() => {
      expect(screen.queryByText('Visited TypeScript Handbook')).toBeNull();
    });
  });

  it('shows an honest error with retry when preview events fail to load', async () => {
    vi.mocked(memoryApi.getL1Events).mockRejectedValueOnce(new Error('network error'));

    render(
      <CompletionScreen
        connectedSourceCount={1}
        connectedSources={[{ pluginId: 'git-activity', sourceName: 'git_activity', syncedCount: null }]}
      />,
    );

    expect(await screen.findByRole('alert')).toBeTruthy();
    expect(screen.getByText('completionPreview.loadFailed')).toBeTruthy();
  });
});

describe('FirstContext offline recovery pivots', () => {
  afterEach(() => {
    cleanup();
  });

  it('offers switch-to-question and switch-to-history buttons when marketplace is unavailable', () => {
    const onSwitchToQuestion = vi.fn();
    const onSwitchToHistory = vi.fn();
    const onRetry = vi.fn();

    render(
      <EmptyStateAvailableSources
        variant="first_context"
        showBrowseAll={false}
        installableItems={[]}
        installableCatalogMode="installed_only"
        installableLoading={false}
        installableError={null}
        onRetryInstallable={onRetry}
        onSwitchToQuestion={onSwitchToQuestion}
        onSwitchToHistory={onSwitchToHistory}
      />,
    );

    fireEvent.click(screen.getByTestId('empty-state-switch-question'));
    fireEvent.click(screen.getByTestId('empty-state-switch-history'));
    fireEvent.click(screen.getByTestId('empty-state-retry'));

    expect(onSwitchToQuestion).toHaveBeenCalledTimes(1);
    expect(onSwitchToHistory).toHaveBeenCalledTimes(1);
    expect(onRetry).toHaveBeenCalledTimes(1);
  });
});

describe('FirstChatSourceHandoff storage lifecycle', () => {
  afterEach(() => {
    clearFirstChatSourceHandoff();
  });

  it('round-trips handoff state and clears it on memory clear cleanup', () => {
    saveFirstChatSourceHandoff({
      kind: 'sources',
      sources: [{ pluginId: 'chrome-history', sourceName: 'chrome_history', syncedCount: 18 }],
      historyPreparedCount: 0,
      createdAt: 1_760_000_000_000,
    });

    const loaded = loadFirstChatSourceHandoff();
    expect(loaded).toEqual({
      kind: 'sources',
      sources: [{ pluginId: 'chrome-history', sourceName: 'chrome_history', syncedCount: 18 }],
      historyPreparedCount: 0,
      createdAt: 1_760_000_000_000,
    });

    expect(clearFirstContextContinuationSelections()).toBe(true);
    expect(loadFirstChatSourceHandoff()).toBeNull();
  });
});
