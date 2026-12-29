import { render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import fixtures from '../../../contracts/api/frontend-config-examples.json';
import { apiClient } from '@/api/client';
import { hooksApi } from '@/api/modules/hooks';
import { HooksSection } from '@/components/settings/HooksSection';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

afterEach(() => vi.restoreAllMocks());

it('renders the service inventory using the published events and source labels', async () => {
  const load = vi.spyOn(apiClient, 'get').mockResolvedValue({ data: fixtures.hooks });
  render(<HooksSection />);
  expect(await screen.findByText('UserPromptSubmit')).toBeInTheDocument();
  expect(screen.getByText('hooks.json:PreToolUse')).toBeInTheDocument();
  expect(screen.getByText('plugin:sample:demo')).toBeInTheDocument();
  expect(load).toHaveBeenCalledWith('/hooks');
});

it('rejects missing fields, inconsistent counts and unsupported events', async () => {
  const get = vi.spyOn(apiClient, 'get');
  const entry = fixtures.hooks.entries[0];
  for (const data of [
    { ...fixtures.hooks, total: 0 },
    { total: 1, entries: [{ event_type: 'UserPromptSubmit' }] },
    { total: 1, entries: [{ ...entry, event_type: 'Stop' }] },
    { total: 1, entries: [{ ...entry, event_type: 'constructor' }] },
  ]) {
    get.mockResolvedValue({ data });
    await expect(hooksApi.list()).rejects.toThrow('Invalid hooks response');
  }
});
