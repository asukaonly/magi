import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { historyImportsApi } from '@/api/modules/historyImports';
import { memoryApi, type L1Event } from '@/api/modules/memory';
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

vi.mock('@/api/modules/historyImports', () => ({ historyImportsApi: { getEvents: vi.fn() } }));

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

const previewEvent = (source: string, timestamp: number, connection?: string): L1Event => ({
  event_id: String(timestamp),
  source,
  timestamp,
  event_type: 'browsing',
  content: `Record ${timestamp}`,
  metadata_json: connection ? { source_connection_id: connection } : null,
  memory_domain: 'external_activity',
  retention_class: 'standard',
  importance_score: 0.5,
  cognition_eligible: true,
});

describe('OnboardingTracePreview via CompletionScreen', () => {
  beforeEach(() => {
    vi.mocked(memoryApi.getL1Events).mockReset();
    vi.mocked(historyImportsApi.getEvents).mockReset();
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
    expect(memoryApi.deleteL1Event).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('common.cancel'));
    expect(memoryApi.deleteL1Event).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'completionPreview.removeItem' }));
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'completionPreview.removeItem' }));
    await waitFor(() => {
      expect(memoryApi.deleteL1Event).toHaveBeenCalledWith('evt-1');
    });
    await waitFor(() => {
      expect(screen.queryByText('Visited TypeScript Handbook')).toBeNull();
    });
    expect(screen.queryByText('completionPreview.trySearch')).toBeNull();
    expect(await screen.findByText('completionPreview.empty')).toBeInTheDocument();
    expect(screen.queryByText(/completionPreview.visible/)).toBeNull();
  });

  it('previews imported records without querying or presenting unrelated sources', async () => {
    const record = {
      event_id: 'imported',
      source: 'history_import' as const,
      author_type: 'user',
      metadata_json: {},
      event_type: 'history_import.document',
      timestamp: 1_760_000_000,
      content: 'Train ticket from my journal',
      memory_domain: 'external_activity',
      retention_class: 'standard',
      importance_score: 0.5,
      cognition_eligible: true,
    };
    vi.mocked(historyImportsApi.getEvents).mockResolvedValue([record]);
    render(<CompletionScreen historyPreparedCount={1} historyJobId="chosen" />);
    expect(await screen.findByText(record.content)).toBeVisible();
    expect(historyImportsApi.getEvents).toHaveBeenCalledExactlyOnceWith('chosen');
    expect(memoryApi.getL1Events).not.toHaveBeenCalled();
  });

  it('never falls back to other imports when the chosen job is empty or unknown', async () => {
    vi.mocked(historyImportsApi.getEvents).mockResolvedValue([]);
    const view = render(<CompletionScreen historyPreparedCount={1} historyJobId="removed" />);
    expect(await screen.findByText('completionPreview.empty')).toBeVisible();
    expect(screen.queryByText('completionPreview.trySearch')).toBeNull();
    view.rerender(<CompletionScreen historyPreparedCount={1} />);
    expect(screen.queryByTestId('onboarding-trace-preview')).toBeNull();
    expect(memoryApi.getL1Events).not.toHaveBeenCalled();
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

  it('reads past three empty sources in bounded batches and keeps the scope stable across renders', async () => {
    const sources = ['one', 'two', 'three', 'four'].map((name) => ({
      pluginId: name, sourceName: name, syncedCount: name === 'four' ? 2 : 0,
    }));
    const page = { items: [], total: 0, limit: 3, offset: 0 };
    let release!: () => void;
    const pending = new Promise<void>(resolve => { release = resolve; });
    vi.mocked(memoryApi.getL1Events).mockImplementation(async params => {
      if (params?.source === 'one') await pending;
      if (params?.source === 'four') return { ...page, items: [previewEvent('four', 4), previewEvent('four', 5)], total: 2 };
      return page;
    });
    const { rerender } = render(<CompletionScreen connectedSources={sources} />);
    expect(memoryApi.getL1Events).toHaveBeenCalledTimes(3);
    release();
    expect(await screen.findByText('Record 5')).toBeVisible();
    expect(screen.getByText('Record 4')).toBeVisible();
    rerender(<CompletionScreen connectedSources={sources.map(source => ({ ...source }))} />);
    expect(memoryApi.getL1Events).toHaveBeenCalledTimes(4);
    fireEvent.click(screen.getByRole('button', { name: 'completionPreview.refresh' }));
    expect(await screen.findByText('Record 5')).toBeVisible();
    expect(memoryApi.getL1Events).toHaveBeenCalledTimes(8);
  });

  it('keeps the newest three records across sources when one fails and ignores other connections', async () => {
    const sources = ['one', 'two', 'three', 'four', 'five'].map((name) => ({
      pluginId: name, sourceName: name, syncedCount: 1, connectionId: 'selected',
    }));
    vi.mocked(memoryApi.getL1Events).mockImplementation(async params => {
      const name = params?.source ?? '';
      if (name === 'two') throw new Error('Source unavailable');
      const index = sources.findIndex(source => source.sourceName === name);
      return {
        items: [previewEvent(name, index + 1, 'selected'), previewEvent(name, 7, 'old'), previewEvent(name, 8)],
        total: 3, limit: 3, offset: 0,
      };
    });
    render(<CompletionScreen connectedSources={sources} />);
    expect(await screen.findByText('completionPreview.partial')).toBeVisible();
    expect(screen.getAllByText(/^Record /).map(item => item.textContent)).toEqual([
      'Record 5', 'Record 4', 'Record 3',
    ]);
  });

  it('looks beyond a first page from a different connection', async () => {
    vi.mocked(memoryApi.getL1Events)
      .mockResolvedValueOnce({ items: [4, 3, 2].map(n => previewEvent('git', n, 'old')), total: 4, limit: 3, offset: 0 })
      .mockResolvedValueOnce({ items: [previewEvent('git', 1, 'chosen')], total: 4, limit: 3, offset: 3 });
    render(<CompletionScreen connectedSources={[
      { pluginId: 'git', sourceName: 'git', syncedCount: 1, connectionId: 'chosen' },
    ]} />);
    expect(await screen.findByText('Record 1')).toBeVisible();
    expect(screen.queryByText('Record 4')).not.toBeInTheDocument();
    expect(memoryApi.getL1Events).toHaveBeenLastCalledWith({ source: 'git', limit: 3, offset: 3 });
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
