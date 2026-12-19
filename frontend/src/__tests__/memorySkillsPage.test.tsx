import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { expect, it, vi } from 'vitest';
import { MemorySkillsPage } from '@/pages/memory-pages/MemorySkillsPage';

vi.mock('react-i18next', () => ({useTranslation: () => ({t: (key: string) => key})}));
vi.mock('@/hooks/useMemory', () => ({
  useMemory: () => ({
    loading: false,
    stats: {l4: {skill_count: 2, open_circuit_breakers: 1}},
    l4Total: 2,
    l4Skills: ['open', 'closed'].map(state => ({
      skill_id: state, skill_name: `Skill ${state}`, skill_category: 'Examples',
      proficiency: 0.5, success_rate: 0.5, total_attempts: 2, success_count: 1, failure_count: 1,
      circuit_breaker_state: state, last_used_at: null,
    })),
  }),
}));

it('filters skills by circuit breaker state and restores the full list', async () => {
  const user = userEvent.setup();
  render(<MemoryRouter><MemorySkillsPage /></MemoryRouter>);
  const trigger = screen.getByRole('combobox', {name:'memory.filters.breakerLabel'});
  await user.click(trigger);
  await user.click(screen.getByRole('option', {name:'memory.filters.open'}));
  expect(screen.getByText('Skill open')).toBeVisible();
  expect(screen.queryByText('Skill closed')).toBeNull();
  await user.click(trigger);
  await user.click(screen.getByRole('option', {name:'memory.filters.all'}));
  expect(screen.getByText('Skill closed')).toBeVisible();
});
