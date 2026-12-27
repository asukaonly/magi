import { useState } from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ComposerRecordControl } from '@/components/chat/ComposerRecordControl';
import { dayBoundary, localDay, savedSourceOptions } from '@/domain/chat/saved-sources';
import type { RecordSelection } from '@/domain/chat/record-selection';

const getStatus = vi.hoisted(() => vi.fn());
vi.mock('@/api/modules/sources', () => ({ sourcesApi: { getStatus } }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

const mail = { connection_id: 'team', source_name: 'mail', connection_revision: 0 };
const item = { ...mail, display_name: 'Mail', display_name_translated: '邮件',
  connection_display_name: 'Work account', enabled: true };
const choices = { sources: [
  item, { ...item, connection_id: 'home', connection_display_name: 'Home account' },
  { ...item, connection_id: 'other', enabled: false },
  { ...item, connection_id: 'pending', activation_required: true },
  { ...item, connection_id: 'unavailable', available: false },
] };

function Harness({ initial = null }: { initial?: RecordSelection | null }) {
  const [value, setValue] = useState(initial);
  return <><ComposerRecordControl value={value} onChange={setValue} />
    <output data-testid="selection">{JSON.stringify(value)}</output></>;
}

const trigger = () => screen.getByRole('button', { name: 'chat.records.title' });
const apply = () => screen.getByRole('button', { name: 'chat.records.apply' });
const selection = () => screen.getByTestId('selection').textContent;

describe('saved records for one private turn', () => {
  beforeEach(() => getStatus.mockReset().mockResolvedValue(choices));

  it('consults the catalog on demand and submits only the selected identity and local day bounds', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    expect(getStatus).not.toHaveBeenCalled();
    await user.click(trigger());
    expect(await screen.findByLabelText(/Work account/)).toBeInTheDocument();
    expect(screen.getAllByRole('checkbox')).toHaveLength(3);
    await user.click(screen.getByLabelText('chat.records.chat'));
    expect(apply()).toBeDisabled();
    await user.click(screen.getByLabelText(/Work account/));
    for (const field of ['from', 'through']) {
      await user.click(screen.getByRole('button', { name: 'chat.records.' + field }));
      const input = screen.getByLabelText('controls.date');
      if (field === 'through') {
        fireEvent.change(input, { target: { value: '2026-03-07' } });
        expect(screen.getByRole('button', { name: 'controls.apply' })).toBeDisabled();
      }
      fireEvent.change(input, { target: { value: '2026-03-08' } });
      await user.click(screen.getByRole('button', { name: 'controls.apply' }));
    }
    await user.click(apply());
    expect(selection()).toBe(JSON.stringify({ include_chat: false, sources: [mail],
      start: new Date(2026, 2, 8).getTime() / 1000, end: new Date(2026, 2, 9).getTime() / 1000 }));
    expect(trigger()).toHaveAttribute('aria-pressed', 'true');
    await user.click(trigger());
    expect(await screen.findByLabelText(/Work account/)).toBeChecked();
    expect(screen.getByLabelText('chat.records.through')).toHaveTextContent('2026-03-08');
    await user.click(screen.getByText('chat.records.reset'));
    expect(selection()).toBe('null');
  });

  it('never replaces an earlier revision on refresh', async () => {
    const user = userEvent.setup();
    const initial = { include_chat: false, sources: [{ ...mail, connection_revision: 1 }] };
    render(<Harness initial={initial} />);
    await user.click(trigger());
    expect(await screen.findByLabelText(/Work account/)).not.toBeChecked();
    expect(screen.getByLabelText(/chat.records.unavailable/)).toBeChecked();
    expect(apply()).toBeDisabled();
    await user.keyboard('{Escape}');
    expect(selection()).toBe(JSON.stringify(initial));
  });

  it('allows a chat-only lookup after a failed load and rejects malformed status', async () => {
    const user = userEvent.setup();
    getStatus.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({ sources: [{ ...item, enabled: 'yes' }] });
    render(<Harness />);
    await user.click(trigger());
    await user.click(await screen.findByText('chat.records.retry'));
    await waitFor(() => expect(getStatus).toHaveBeenCalledTimes(2));
    expect(await screen.findByText('chat.records.retry')).toBeInTheDocument();
    await user.click(apply());
    expect(selection()).toBe(JSON.stringify({ include_chat: true, sources: [] }));
  });

  it('does not offer private selections for extra reply destinations', () => {
    render(<ComposerRecordControl value={null} onChange={vi.fn()} hasExtraRecipients />);
    expect(screen.getByRole('button', { name: 'chat.records.privateOnly' })).toBeDisabled();
    expect(getStatus).not.toHaveBeenCalled();
  });

  it('disambiguates matching display names and rejects ambiguous connection identity', () => {
    const other = { ...item, connection_id: 'home' };
    expect(savedSourceOptions({ sources: [item, other] }).map(option => option.account))
      .toEqual(['Work account · team · mail', 'Work account · home · mail']);
    expect(() => savedSourceOptions({ sources: [item, { ...item, connection_revision: 2 }] })).toThrow();
  });

  it('round trips an inclusive day without assuming it lasts 24 hours', () => {
    for (const date of ['2026-03-08', '2026-11-01', '2024-02-29', '2025-12-31']) {
      expect(localDay(dayBoundary(date))).toBe(date);
      expect(localDay(dayBoundary(date, true), true)).toBe(date);
    }
    expect(dayBoundary('2025-02-29')).toBeNaN();
  });
});
