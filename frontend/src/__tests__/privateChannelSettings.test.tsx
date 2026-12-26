import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { channelBindingsSchema, channelEndpointsApi } from '@/api/modules/channelEndpoints';
import { PrivateChannelSettings } from '@/components/settings/PrivateChannelSettings';
import zh from '@/i18n/locales/zh-CN/app.json';
import en from '@/i18n/locales/en/app.json';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key }) }));

const ref = 'b'.repeat(64);
const row = {owner_ref: ref, display_name: 'Jane', channel_type: 'account:tg', external_user_id: 'id-1', external_chat_id: 'id-1', external_thread_id: null};

afterEach(() => { vi.restoreAllMocks(); });

describe('Private channel verification', () => {
  it('offers eligible DMs only and keeps the toggle opt-in', async () => {
    vi.spyOn(channelEndpointsApi, 'bindings').mockResolvedValue([row]);
    const onChange = vi.fn();
    const { rerender } = render(<PrivateChannelSettings selected={[]} onChange={onChange} />);
    const control = await screen.findByRole('switch', { name: 'account:tg · id-1 · Jane' });
    expect(screen.getAllByRole('switch')).toHaveLength(1);
    expect(control.getAttribute('aria-checked')).toBe('false');
    expect(onChange).not.toHaveBeenCalled();
    fireEvent.click(control);
    expect(onChange).toHaveBeenLastCalledWith([ref]);
    rerender(<PrivateChannelSettings selected={[ref]} onChange={onChange} />);
    fireEvent.click(control);
    expect(onChange).toHaveBeenLastCalledWith([]);
  });

  it('permits revocation even if discovery fails and aborts on unmount', async () => {
    const spy = vi.spyOn(channelEndpointsApi, 'bindings').mockRejectedValueOnce(new Error('Offline')).mockResolvedValue([]);
    const onChange = vi.fn();
    const { unmount } = render(<PrivateChannelSettings selected={[ref]} onChange={onChange} />);
    await screen.findByRole('alert');
    fireEvent.click(screen.getByText('settings.memory.fields.private_channels.clear'));
    expect(onChange).toHaveBeenCalledWith([]);
    fireEvent.click(screen.getByText('settings.memory.fields.private_channels.retry'));
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
    unmount();
    expect(spy.mock.calls[1][0]?.aborted).toBe(true);
  });

  it('rejects invalid proofs and keeps both languages complete', () => {
    expect(channelBindingsSchema.safeParse({private_bindings: [row]}).success).toBe(true);
    expect(channelBindingsSchema.safeParse({private_bindings: [{...row, owner_ref:'*'}]}).success).toBe(false);
    expect(Object.keys(zh.settings.memory.fields.private_channels)).toEqual(Object.keys(en.settings.memory.fields.private_channels));
  });
});
