import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { memoryApi } from '@/api/modules/memory';
import { FirstContextSourcePreview } from '@/components/chat/FirstContextSourcePreview';

const navigateMock = vi.fn();

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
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
    navigateMock.mockReset();
  });

  afterEach(() => {
    cleanup();
  });

  it('renders synced non-chat traces with evidence buttons and clickable grounded starter chips', async () => {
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

    fireEvent.click(screen.getByRole('button', { name: /starterWithTrace/ }));
    expect(onAsk).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: 'chat.firstContextSource.manageSources' }));
    expect(navigateMock).toHaveBeenCalledWith('/memory/sources');

    fireEvent.click(screen.getByRole('button', { name: 'chat.firstContextSource.dismiss' }));
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it('shows an honest error with retry when loading traces fails', async () => {
    vi.mocked(memoryApi.getL1Events).mockRejectedValueOnce(new Error('offline'));

    render(
      <FirstContextSourcePreview
        handoff={{
          kind: 'history',
          sources: [],
          historyPreparedCount: 12,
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
