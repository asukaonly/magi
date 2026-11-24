import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { personasApi, type PersonaRelationshipSummary } from '@/api/modules/personas';
import { PersonaRelationshipCard } from '@/components/personality/PersonaRelationshipCard';

vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (key: string, params?: Record<string, unknown>) => {
      if (key === 'personality.relationship.stats' && params) {
        return `stats:${String(params.interactions)}:${String(params.days)}`;
      }
      if (key === 'personality.relationship.deleteNorm' && params) {
        return `delete:${String(params.content)}`;
      }
      return key;
    },
  }),
}));

vi.mock('sonner', () => ({
  toast: { error: vi.fn(), success: vi.fn() },
}));

vi.mock('@/hooks/useCenterRefresh', () => ({
  useCenterRefresh: vi.fn(),
}));

function renderCard(personaId = 'persona-seven') {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <PersonaRelationshipCard personaId={personaId} />
    </QueryClientProvider>,
  );
}

describe('PersonaRelationshipCard', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('displays closeness stage, stats, turning point, and removes a shared norm', async () => {
    const user = userEvent.setup();
    const initialSummary: PersonaRelationshipSummary = {
      persona_id: 'persona-seven',
      stage: 'close',
      total_interactions: 42,
      active_days: 16,
      turning_point_reached: true,
      norms: [
        {
          norm_id: 'norm-1',
          category: 'style',
          content: 'Skip pleasantries when debugging together',
          evidence_text: 'Please skip pleasantries when we debug',
          confidence: 0.9,
          created_at: 100,
          updated_at: 100,
        },
        {
          norm_id: 'norm-2',
          category: 'boundary',
          content: 'Do not joke about sleep habits',
          evidence_text: '',
          confidence: 0.85,
          created_at: 101,
          updated_at: 101,
        },
      ],
    };
    const afterDelete: PersonaRelationshipSummary = {
      ...initialSummary,
      norms: [initialSummary.norms[1]],
    };

    const getSpy = vi
      .spyOn(personasApi, 'getRelationship')
      .mockResolvedValueOnce(initialSummary)
      .mockResolvedValueOnce(afterDelete);
    const deleteSpy = vi
      .spyOn(personasApi, 'deleteRelationshipNorm')
      .mockResolvedValue(true);

    renderCard('persona-seven');

    expect(await screen.findByText('personality.relationship.stages.close')).toBeInTheDocument();
    expect(screen.getByText('personality.relationship.turningPointReached')).toBeInTheDocument();
    expect(screen.getByText('stats:42:16')).toBeInTheDocument();
    expect(screen.getByText('personality.relationship.categories.style')).toBeInTheDocument();
    expect(screen.getByText('Skip pleasantries when debugging together')).toBeInTheDocument();
    expect(screen.getByText('personality.relationship.viewEvidence')).toBeInTheDocument();
    expect(screen.getByText('“Please skip pleasantries when we debug”')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'delete:Skip pleasantries when debugging together' }));

    await waitFor(() => expect(deleteSpy).toHaveBeenCalledWith('persona-seven', 'norm-1'));
    await waitFor(() => expect(getSpy).toHaveBeenCalledTimes(2));
    expect(screen.queryByText('Skip pleasantries when debugging together')).not.toBeInTheDocument();
    expect(screen.getByText('Do not joke about sleep habits')).toBeInTheDocument();
  });

  it('shows empty state when no shared norms are recorded yet', async () => {
    vi.spyOn(personasApi, 'getRelationship').mockResolvedValue({
      persona_id: 'persona-seven',
      stage: 'initial',
      total_interactions: 2,
      active_days: 1,
      turning_point_reached: false,
      norms: [],
    });

    renderCard('persona-seven');

    expect(await screen.findByText('personality.relationship.stages.initial')).toBeInTheDocument();
    expect(screen.getByText('personality.relationship.empty')).toBeInTheDocument();
  });

  it('renders retryable inline error when loading fails', async () => {
    const user = userEvent.setup();
    vi.spyOn(personasApi, 'getRelationship')
      .mockRejectedValueOnce(new Error('network down'))
      .mockResolvedValueOnce({
        persona_id: 'persona-seven',
        stage: 'familiar',
        total_interactions: 12,
        active_days: 4,
        turning_point_reached: false,
        norms: [],
      });

    renderCard('persona-seven');

    expect(await screen.findByText('personality.relationship.loadFailed')).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'common.retry' }));
    expect(await screen.findByText('personality.relationship.stages.familiar')).toBeInTheDocument();
  });
});
