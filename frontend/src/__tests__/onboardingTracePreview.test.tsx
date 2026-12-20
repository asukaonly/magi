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
    expect(memoryApi.getL1Events).toHaveBeenCalledWith({ source: 'chrome_history', limit: 3 });
    expect(screen.getByText('completionPreview.trySearch')).toBeInTheDocument();
    expect(screen.queryByText('Should be filtered out')).toBeNull();
    expect(screen.getByText(/summarySourcesWithCount/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'completionPreview.removeItem' }));
    await waitFor(() => {
      expect(memoryApi.deleteL1Event).toHaveBeenCalledWith('evt-1');
    });
    await waitFor(() => {
      expect(screen.queryByText('Visited TypeScript Handbook')).toBeNull();
    });
    expect(screen.queryByText('completionPreview.trySearch')).toBeNull();
    expect(screen.getByText('completionPreview.empty')).toBeInTheDocument();
  });

  it('previews imported records without querying or presenting unrelated sources', async () => {
    const record = {
      event_id: 'imported',
      source: 'history_import',
      event_type: 'history_import.document',
      timestamp: 1_760_000_000,
      content: 'Train ticket from my journal',
      memory_domain: 'external_activity',
      retention_class: 'standard',
      importance_score: 0.5,
      cognition_eligible: true,
    };
    vi.mocked(memoryApi.getL1Events).mockResolvedValue({
      items: [record, { ...record, event_id: 'other', source: 'photo_library', content: 'Unrelated photo' }],
      total: 2, limit: 3, offset: 0,
    });
    render(<CompletionScreen historyPreparedCount={1} />);
    expect(await screen.findByText(record.content)).toBeVisible();
    expect(memoryApi.getL1Events).toHaveBeenCalledExactlyOnceWith({ source: 'history_import', limit: 3 });
    expect(screen.queryByText('Unrelated photo')).toBeNull();
  });

  it('does not look up recent records when a source cannot identify its own records', () => {
    render(<CompletionScreen connectedSources={[{ pluginId: 'unknown', sourceName: null, syncedCount: null }]} />);
    expect(memoryApi.getL1Events).not.toHaveBeenCalled();
    expect(screen.queryByTestId('onboarding-trace-preview')).toBeNull();
    expect(screen.getByText('messages.completedNoteWithSources')).toBeVisible();
  });

  it('does not suggest searching for a record when the first read was empty', async () => {
    vi.mocked(memoryApi.getL1Events).mockResolvedValue({ items: [], total: 0, limit: 3, offset: 0 });
    render(<CompletionScreen connectedSources={[{ pluginId: 'git-activity', sourceName: 'git_activity', syncedCount: 0 }]} />);
    expect(await screen.findByText('completionPreview.empty')).toBeVisible();
    expect(screen.getByText(/summarySourcesZero/)).toBeVisible();
    expect(screen.queryByText('completionPreview.trySearch')).toBeNull();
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
