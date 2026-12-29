import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { readReflections, writeReflection } from '@/api/modules/timelineReflections';
import { ReflectionAction } from '@/components/timeline/album/Reflections';

const transport = vi.hoisted(() => ({ post: vi.fn() }));
vi.mock('@/api/client', async original => ({ ...await original<typeof import('@/api/client')>(), api: transport }));
const link = {
  entry_id: 'me-reflect', original_id: 'old', note_id: 'today', original_at: 123, note_at: 456, comment: 'Now I remember.',
};
const empty = { items: [], partial: false };
const ready = { entry_id: link.entry_id, event_at: link.note_at, memory_status: 'ready' };
const page = { items: [link], partial: false };
const button = (name: string | RegExp) => screen.getByRole('button', { name });
beforeEach(async () => {
  vi.resetAllMocks();
  await i18n.changeLanguage('en');
});

it('loads only on demand, keeps a collapsed draft and retries with the same entry ID', async () => {
  const user = userEvent.setup();
  transport.post.mockResolvedValueOnce(empty).mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(empty)
    .mockImplementationOnce(async (_, body) => ({ ...ready, entry_id: body.entry_id })).mockResolvedValueOnce(page);
  const navigate = vi.fn();
  render(<ReflectionAction anchor="old" onOriginal={navigate}/>);
  expect(transport.post).not.toHaveBeenCalled();
  await user.click(button(/Add a note today/));
  const text = await screen.findByRole('textbox');
  expect(text).toHaveValue('');
  expect(button('Save to today')).toBeDisabled();
  await user.type(text, link.comment);
  await user.click(button('Keep draft on this page'));
  await user.click(button('Continue writing'));
  expect(screen.getByRole('textbox')).toHaveValue(link.comment);
  await user.click(button('Save to today'));
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not confirm');
  await user.click(button('Save to today'));
  expect(await screen.findByRole('status')).toHaveTextContent('Saved to today');
  expect(screen.getByRole('textbox')).toHaveValue('');
  expect(transport.post.mock.calls[1]).toEqual(['/timeline/reflections', {
    event_id:'old', text:link.comment, entry_id:expect.stringMatching(/^me-/),
  }]);
  expect(transport.post.mock.calls[3]).toEqual(transport.post.mock.calls[1]);
  await user.click(button(/Note from/));
  expect(navigate).toHaveBeenCalledWith('today');
});

it('opens an original from today, confirms unlink and never sends a note deletion', async () => {
  transport.post.mockResolvedValueOnce({ ...page, items: [{ ...link, comment: null }] })
    .mockResolvedValueOnce({ ok:true }).mockResolvedValueOnce(empty);
  const navigate = vi.fn();
  render(<ReflectionAction anchor="today" onOriginal={navigate}/>);
  await userEvent.click(button(/Add a note today/));
  await userEvent.click(await screen.findByRole('button', { name: /Original from/ }));
  expect(navigate).toHaveBeenCalledWith('old');
  await userEvent.click(button('Remove link'));
  expect(transport.post).toHaveBeenCalledOnce();
  await userEvent.click(button('Remove link and keep both records'));
  expect(await screen.findByRole('status')).toHaveTextContent('Link removed');
  expect(transport.post).toHaveBeenCalledWith('/timeline/reflections/unlink', { entry_id:link.entry_id, event_id:'old' });
  expect(screen.queryByRole('button', { name:/Original from/ })).toBeNull();
});

it('rejects unassociated, reversed or duplicated links, bad receipts and stale data', async () => {
  for (const items of [[link,link],[{...link,note_id:'old'}],[{...link,original_id:'other'}]]) {
    transport.post.mockResolvedValueOnce({items,partial:false});
    await expect(readReflections('old')).rejects.toThrow();
  }
  transport.post.mockResolvedValueOnce(page).mockResolvedValueOnce(ready);
  await expect(readReflections('today')).rejects.toThrow();
  await expect(writeReflection('old','me-else','test')).rejects.toThrow();
  let finish!: (p:typeof page) => void;
  transport.post.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  const view = render(<ReflectionAction key="old" anchor="old" onOriginal={vi.fn()}/>);
  fireEvent.click(button(/Add a note today/));
  await waitFor(() => expect(finish).toBeDefined());
  view.rerender(<ReflectionAction key="other" anchor="other" onOriginal={vi.fn()}/>);
  await act(async () => finish(page));
  expect(screen.queryByText(link.comment)).toBeNull();
});
