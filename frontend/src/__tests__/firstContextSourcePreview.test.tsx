import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { memoryApi } from '@/api/modules/memory';
import { historyImportsApi } from '@/api/modules/historyImports';
import { FirstContextSourcePreview } from '@/components/chat/FirstContextSourcePreview';
import { APP_EVENTS } from '@/constants/events';

const navigateMock = vi.fn();

vi.mock('@/api/modules/historyImports', () => ({ historyImportsApi: { getEvents: vi.fn() } }));

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    i18n: { language: 'zh-CN' },
    t: (key: string, params?: Record<string, unknown>) =>
      params ? `${key}:${JSON.stringify(params)}` : key,
  }),
}));

vi.mock('@/hooks/useAppNavigate', () => ({
  useAppNavigate: () => navigateMock,
}));

vi.mock('@/api/modules/memory', () => ({
  memoryApi: {
    getL1Events: vi.fn(),
  },
}));

vi.mock('@/components/memory/evidence/MemoryEvidenceButton', () => ({
  MemoryEvidenceButton: ({ target }: { target: { recordRef?: { kind: string; id: string } } }) => (
    <button type="button" data-testid={`evidence-${target.recordRef?.id ?? 'unknown'}`}>
      evidence
    </button>
  ),
}));

describe('FirstContextSourcePreview', () => {
  beforeEach(() => {
    vi.mocked(memoryApi.getL1Events).mockReset();
    vi.mocked(historyImportsApi.getEvents).mockReset();
    navigateMock.mockReset();
  });

  afterEach(() => {
    cleanup();
  });

  it('passes only a record ID to recall and keeps chat drafts separate', async () => {
    vi.mocked(memoryApi.getL1Events).mockResolvedValue({
      items: [
        {
          event_id: 'evt-git-1',
          event_type: 'commit',
          source: 'git_activity',
          timestamp: 1_760_000_000,
          content: 'Refactored plugin registry v5 downloader',
          memory_domain: 'external_activity',
          retention_class: 'standard',
          importance_score: 0.7,
          cognition_eligible: true,
        },
        {
          event_id: 'evt-chat-1',
          event_type: 'chat',
          source: 'chat',
          timestamp: 1_760_000_200,
          content: 'Chat message should be excluded',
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

    const onAsk = vi.fn();
    const onDismiss = vi.fn();

    render(
      <FirstContextSourcePreview
        handoff={{
          kind: 'sources',
          sources: [{ pluginId: 'git-activity', sourceName: 'git_activity', syncedCount: 5 }],
          historyPreparedCount: 0,
          createdAt: 1_760_000_000_000,
        }}
        onAsk={onAsk}
        onDismiss={onDismiss}
      />,
    );

    expect(await screen.findByText('Refactored plugin registry v5 downloader')).toBeTruthy();
    expect(screen.queryByText('Chat message should be excluded')).toBeNull();
    expect(screen.getByTestId('evidence-evt-git-1')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'chat.firstContextSource.find' }));
    expect(navigateMock).toHaveBeenCalledWith('/memory/recall', { state: { recallEventId: 'evt-git-1' } });
    expect(onAsk).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: /firstContextSource.draft/ }));
    expect(onAsk).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: 'chat.firstContextSource.manageSources' }));
    expect(navigateMock).toHaveBeenCalledWith('/memory/sources');

    fireEvent.click(screen.getByRole('button', { name: 'chat.firstContextSource.dismiss' }));
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it('never falls back to unfiltered activity or offers a question without visible records', async () => {
    render(
      <FirstContextSourcePreview
        handoff={{
          kind: 'sources', sources: [{ pluginId: 'unknown', sourceName: null, syncedCount: 15 }],
          historyPreparedCount: 0, createdAt: Date.now(),
        }}
        onAsk={vi.fn()} onDismiss={vi.fn()}
      />,
    );
    expect(await screen.findByText('chat.firstContextSource.empty')).toBeInTheDocument();
    expect(memoryApi.getL1Events).not.toHaveBeenCalled();
    expect(screen.queryByText(/firstContextSource\.(draft|find)/)).not.toBeInTheDocument();
  });

  it('keeps only the chosen connection on partial failure and discards it when a clear starts', async () => {
    const row = {
      event_type: 'commit', source: 'git_activity', timestamp: 1_760_000_000, memory_domain: 'external_activity',
      retention_class: 'standard', importance_score: 0.7, cognition_eligible: true,
    };
    vi.mocked(memoryApi.getL1Events).mockResolvedValueOnce({
      items: [
        { ...row, event_id: '1', metadata_json: { source_connection_id: 'selected' }, content: 'picked' },
        { ...row, event_id: '2', metadata_json: { source_connection_id: 'other' }, content: 'unrelated' },
      ],
      total: 2, limit: 3, offset: 0,
    });
    vi.mocked(historyImportsApi.getEvents).mockRejectedValueOnce(new Error('offline'));
    render(
      <FirstContextSourcePreview
        handoff={{
          kind: 'mixed', sources: [{ pluginId: 'git', sourceName: 'git_activity', connectionId: 'selected', syncedCount: 1 }],
          historyPreparedCount: 4, historyJobId: 'job-4', createdAt: Date.now(),
        }}
        onAsk={vi.fn()} onDismiss={vi.fn()}
      />,
    );
    expect(await screen.findByText('picked')).toBeInTheDocument();
    expect(historyImportsApi.getEvents).toHaveBeenCalledWith('job-4');
    expect(memoryApi.getL1Events).toHaveBeenCalledTimes(1);
    expect(screen.queryByText('unrelated')).not.toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('chat.firstContextSource.partial');
    act(() => { window.dispatchEvent(new Event(APP_EVENTS.MEMORY_CLEAR_STARTED)); });
    expect(screen.queryByText('picked')).not.toBeInTheDocument();
  });

  it.each(['last event', 'entire job'])('collapses a withdrawn %s without substituting other imports', async reason => {
    const getEvents = vi.mocked(historyImportsApi.getEvents).mockResolvedValueOnce([{
      event_id: 'visible', event_type: 'history_import.document', source: 'history_import', metadata_json: {},
      timestamp: 1_760_000_000, author_type: 'user', content: 'A private journal',
    }]);
    if (reason === 'last event') getEvents.mockResolvedValueOnce([]);
    else getEvents.mockRejectedValueOnce({ status: 404, details: 'history_import_not_found' });
    render(<FirstContextSourcePreview handoff={{
      kind: 'history', sources: [], historyPreparedCount: 1, historyJobId: 'job-5', createdAt: Date.now(),
    }} onAsk={vi.fn()} onDismiss={vi.fn()} />);
    expect(await screen.findByText('A private journal')).toBeVisible();
    act(() => { window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: { resource: 'memory' } })); });
    await waitFor(() => expect(screen.queryByTestId('first-context-source-preview')).toBeNull());
    expect(historyImportsApi.getEvents).toHaveBeenLastCalledWith('job-5');
    expect(memoryApi.getL1Events).not.toHaveBeenCalled();
  });

  it('shows an honest error with retry when loading traces fails', async () => {
    vi.mocked(historyImportsApi.getEvents).mockRejectedValueOnce(new Error('offline'));

    render(
      <FirstContextSourcePreview
        handoff={{
          kind: 'history',
          sources: [],
          historyPreparedCount: 12,
          historyJobId: 'job-12',
          createdAt: 1_760_000_000_000,
        }}
        onAsk={vi.fn()}
        onDismiss={vi.fn()}
      />,
    );

    expect(await screen.findByRole('alert')).toBeTruthy();
    expect(screen.getByText('chat.firstContextSource.error')).toBeTruthy();
    expect(screen.getByText('chat.firstContextSource.titleHistory')).toBeTruthy();
  });
});
