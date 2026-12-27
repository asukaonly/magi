import { APP_EVENTS } from '@/constants/events';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router';
import { beforeEach, expect, it, vi } from 'vitest';
import { personalTasksApi } from '@/api/modules/personalTasks';
import { personalDetail } from './fixtures/personalTasks';
import { advanceBrowserContentGeneration } from '@/lib/browserContentGeneration';
import { api } from '@/api/client';
import { attentionWatchesApi, type AttentionWatch } from '@/api/modules/attentionWatches';
import { AttentionWatchesPage } from '@/pages/tasks-pages/AttentionWatchesPage';

vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (key: string) => key, i18n: { language: 'en' } }) }));
vi.mock('@/components/memory/evidence/MemoryEvidenceButton', () => ({ MemoryEvidenceButton: () => <button>Evidence</button> }));
const watch: AttentionWatch = { id: 'w1', title: 'Version release', condition: 'Tell me when version 2 ships', sources: ['chat'],
  expires_at: null, item_id: null, version: 1, status: 'active', created_at: 1, updated_at: 1,
  last_checked_at: null, has_backlog: false, check_status: 'waiting', result: null };
beforeEach(() => vi.restoreAllMocks());
function show(path = '/') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[path]}><AttentionWatchesPage /></MemoryRouter></QueryClientProvider>);
}

it('requires an explicit condition and source before creating a watch', async () => {
  vi.spyOn(attentionWatchesApi, 'list').mockResolvedValue({ items: [], sources: ['chat'], next_offset: null });
  vi.spyOn(attentionWatchesApi, 'get').mockResolvedValue(watch);
  const mutate = vi.spyOn(attentionWatchesApi, 'mutate').mockResolvedValue({ watch, replayed: false });
  show();
  await screen.findByText('attentionWatches.empty');
  fireEvent.click(screen.getByRole('button', { name: 'attentionWatches.create' }));
  expect(screen.getByRole('button', { name: 'attentionWatches.save' })).toBeDisabled();
  fireEvent.change(screen.getByLabelText('attentionWatches.fields.title'), { target: { value: watch.title } });
  fireEvent.change(screen.getByLabelText('attentionWatches.fields.condition'), { target: { value: watch.condition } });
  expect(screen.getByRole('button', { name: 'attentionWatches.save' })).toBeDisabled();
  fireEvent.click(screen.getByRole('checkbox'));
  fireEvent.click(screen.getByRole('button', { name: 'attentionWatches.save' }));
  await waitFor(() => expect(mutate).toHaveBeenCalledTimes(1));
  expect(mutate.mock.calls[0]?.[0]).toMatchObject({ action: 'create', expected_version: 0,
    fields: { title: watch.title, condition: watch.condition, sources: ['chat'], expires_at: null } });
  await screen.findByText(watch.title);
});

it('pauses the current version', async () => {
  const list = vi.spyOn(attentionWatchesApi, 'list').mockResolvedValue({ items: [watch], sources: ['chat'], next_offset: null });
  vi.spyOn(attentionWatchesApi, 'get').mockResolvedValue({ ...watch, status: 'paused', version: 2 });
  const mutate = vi.spyOn(attentionWatchesApi, 'mutate').mockImplementation(async () => {
    list.mockResolvedValue({ items: [{ ...watch, status: 'paused', version: 2 }], sources: ['chat'], next_offset: null });
    return { watch: { ...watch, status: 'paused', version: 2 }, replayed: false };
  });
  show();
  await screen.findByText(watch.title);
  fireEvent.click(screen.getByRole('button', { name: 'attentionWatches.pause' }));
  await screen.findByText('attentionWatches.statuses.paused');
  expect(mutate.mock.calls[0]?.[0]).toMatchObject({ action: 'pause', watch_id: 'w1', expected_version: 1 });
});

it('presents a matched result with evidence and a discussion action', async () => {
  vi.spyOn(attentionWatchesApi, 'list').mockResolvedValue({ items: [{ ...watch, status: 'matched', check_status: 'matched',
    result: { matched: true, summary: 'Version 2 has shipped.', next_step: '', citations: [{ event_id: 'e1', quote: 'shipped' }] } }], sources: ['chat'], next_offset: null });
  show();
  await screen.findByText('Version 2 has shipped.');
  expect(screen.getByRole('button', { name: 'Evidence' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'attentionWatches.discuss' })).toBeInTheDocument();
});

it('does not present read failures as an empty watch list', async () => {
  vi.spyOn(attentionWatchesApi, 'list').mockRejectedValue(new Error('offline'));
  show();
  await screen.findByText('attentionWatches.loadFailed');
  expect(screen.queryByText('attentionWatches.empty')).not.toBeInTheDocument();
});

it('withdraws the result badge and discussion action when supporting evidence changes', async () => {
  vi.spyOn(attentionWatchesApi, 'list').mockResolvedValue({ items: [{ ...watch, status: 'matched', check_status: 'invalidated' }], sources: ['chat'], next_offset: null });
  show();
  await screen.findByText('attentionWatches.statuses.withdrawn');
  expect(screen.queryByText('attentionWatches.statuses.matched')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'attentionWatches.discuss' })).not.toBeInTheDocument();
  expect(screen.getByText('attentionWatches.checks.withdrawn')).toBeInTheDocument();
});

it('lets the user replace a source that no longer has authorized material', async () => {
  vi.spyOn(attentionWatchesApi, 'list').mockResolvedValue({ items: [watch], sources: ['notes'], next_offset: null });
  show();
  await screen.findByText(watch.title);
  fireEvent.click(screen.getByRole('button', { name: 'attentionWatches.edit' }));
  expect(screen.getByText('attentionWatches.sourceUnavailable')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'common.save' })).toBeDisabled();
  fireEvent.click(screen.getByRole('checkbox', { name: 'chat' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'notes' }));
  expect(screen.queryByText('attentionWatches.sourceUnavailable')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'common.save' })).toBeEnabled();
});

it('rejects malformed records, wrong identities and empty mutation receipts', async () => {
  const get = vi.spyOn(api, 'get').mockResolvedValue({ success: true, message: '', data: { ...watch, id: 'other' } });
  await expect(attentionWatchesApi.get('w1')).rejects.toThrow('identity mismatch');
  get.mockResolvedValue({ success: true, message: '', data: { items: [{ ...watch, status: 'unknown' }], sources: ['chat'], next_offset: null } });
  await expect(attentionWatchesApi.list(0)).rejects.toThrow();
  vi.spyOn(api, 'post').mockResolvedValue({ success: true, message: '', data: { watch: null, replayed: false } });
  await expect(attentionWatchesApi.mutate({ request_id: 'a', action: 'create' })).rejects.toThrow('no result');
});

it('can cancel deletion after opening the watch actions menu', async () => {
  vi.spyOn(attentionWatchesApi, 'list').mockResolvedValue({ items: [watch], sources: ['chat'], next_offset: null });
  const mutate = vi.spyOn(attentionWatchesApi, 'mutate');
  show();
  const user = userEvent.setup();
  const trigger = await screen.findByRole('button', { name: 'attentionWatches.moreActions' });
  await user.click(trigger);
  await user.click(screen.getByRole('menuitem', { name: 'attentionWatches.delete' }));
  await user.click(screen.getByRole('button', { name: 'common.cancel' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  await waitFor(() => expect(trigger).toHaveFocus());
  expect(mutate).not.toHaveBeenCalled();
});

it('returns to the correct actions trigger when escaping deletion from the keyboard', async () => {
  vi.spyOn(attentionWatchesApi, 'list').mockResolvedValue({
    items: [watch, {...watch, id: 'w2', title: 'Second'}], sources: ['chat'], next_offset: null,
  });
  show();
  const user = userEvent.setup();
  const trigger = (await screen.findAllByRole('button', {name: 'attentionWatches.moreActions'}))[1];
  trigger.focus();
  await user.keyboard('{Enter}{End}{Enter}');
  await screen.findByRole('dialog');
  await user.keyboard('{Escape}');
  await waitFor(() => expect(trigger).toHaveFocus());
});

it('keeps a failed removal open and focuses Create once the last row is removed', async () => {
  const list = vi.spyOn(attentionWatchesApi, 'list').mockResolvedValue({items: [watch], sources: ['chat'], next_offset: null});
  const mutate = vi.spyOn(attentionWatchesApi, 'mutate').mockRejectedValueOnce(new Error('offline'))
    .mockImplementation(async () => {
      list.mockResolvedValue({items: [], sources: ['chat'], next_offset: null});
      return {watch: null, replayed: false};
    });
  show();
  const user = userEvent.setup();
  await user.click(await screen.findByRole('button', { name: 'attentionWatches.moreActions' }));
  await user.click(screen.getByRole('menuitem', { name: 'attentionWatches.delete' }));
  const confirm = screen.getByRole('button', { name: 'attentionWatches.delete' });
  await user.click(confirm);
  await waitFor(() => expect(confirm).toBeEnabled());
  await user.click(confirm);
  await screen.findByText('attentionWatches.empty');
  await waitFor(() => expect(screen.getByRole('button', { name: 'attentionWatches.create' })).toHaveFocus());
  expect(mutate).toHaveBeenCalledTimes(2);
});

it('preserves the original expiration instant when only the title changes', async () => {
  const original = { ...watch, expires_at: Date.parse('2030-11-03T09:30:35.125Z') / 1000 };
  vi.spyOn(attentionWatchesApi, 'list').mockResolvedValue({ items: [original], sources: ['chat'], next_offset: null });
  vi.spyOn(attentionWatchesApi, 'get').mockResolvedValue(original);
  const mutate = vi.spyOn(attentionWatchesApi, 'mutate').mockResolvedValue({ watch: original, replayed: false });
  show();
  fireEvent.click(await screen.findByRole('button', { name: 'attentionWatches.edit' }));
  fireEvent.change(screen.getByLabelText('attentionWatches.fields.title'), { target: { value: 'Only title' } });
  fireEvent.click(screen.getByRole('button', { name: 'common.save' }));
  expect(mutate).toHaveBeenCalledWith(expect.objectContaining({
    fields: expect.objectContaining({ title: 'Only title', expires_at: original.expires_at }),
  }));
});

it('refreshes remote watch changes using the resource emitted for the actual API path', async () => {
  const list = vi.spyOn(attentionWatchesApi, 'list').mockResolvedValue({items: [watch], sources: ['chat'], next_offset: null});
  const post = vi.spyOn(api, 'post').mockResolvedValue({success: true, message: '', data: {watch, replayed: false}});
  show();
  await screen.findByText(watch.title);
  await attentionWatchesApi.mutate({request_id: 'remote', watch_id: watch.id, action: 'pause', expected_version: 1});
  const path = post.mock.calls[0][0];
  expect(path).toBe('/personal-tasks/watch-mutations');
  list.mockResolvedValue({items: [{...watch, status: 'paused'}], sources: ['chat'], next_offset: null});
  window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, {detail: {resource: path.split('/')[1]}}));
  await screen.findByText('attentionWatches.statuses.paused');
  expect(list).toHaveBeenCalledTimes(2);
});

it('guards unsaved watch changes, but ignores reordering the same source set', async () => {
  const user = userEvent.setup();
  const sources = ['chat', 'notes'];
  vi.spyOn(attentionWatchesApi, 'list').mockResolvedValue({ items: [{...watch, sources}], sources, next_offset: null });
  const mutate = vi.spyOn(attentionWatchesApi, 'mutate');
  show();
  await user.click(await screen.findByRole('button', { name: 'attentionWatches.edit' }));
  const chat = screen.getByRole('checkbox', { name: 'chat' });
  await user.click(chat);
  await user.keyboard('{Escape}');
  await user.click(screen.getByRole('button', { name: 'controls.keepEditing' }));
  expect(chat).not.toBeChecked();
  await user.click(chat);
  await user.click(screen.getByRole('button', { name: 'common.cancel' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

  await user.click(screen.getByRole('button', { name: 'attentionWatches.edit' }));
  const input = screen.getByLabelText('attentionWatches.fields.condition');
  fireEvent.change(input, { target: { value: 'Private criteria' } });
  await user.click(screen.getByRole('button', { name: 'common.cancel' }));
  await user.click(screen.getByRole('button', { name: 'controls.keepEditing' }));
  expect(input).toHaveValue('Private criteria');
  await user.keyboard('{Escape}');
  await user.click(screen.getByRole('button', { name: 'controls.discard' }));
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(mutate).not.toHaveBeenCalled();
});

it('does not overwrite a manually opened draft when linked item details arrive late', async () => {
  vi.spyOn(attentionWatchesApi, 'list').mockResolvedValue({ items: [], sources: ['chat'], next_offset: null });
  let resolve!: (detail: ReturnType<typeof personalDetail>) => void;
  const get = vi.spyOn(personalTasksApi, 'get').mockImplementation(() => new Promise(done => { resolve = done; }));
  show('/tasks/watches?item=item-one');
  await screen.findByText('attentionWatches.empty');
  fireEvent.click(screen.getByRole('button', { name: 'attentionWatches.create' }));
  const input = screen.getByLabelText('attentionWatches.fields.title');
  fireEvent.change(input, { target: { value: 'My own draft' } });
  await act(async () => { resolve(personalDetail()); });
  expect(input).toHaveValue('My own draft');
  expect(get).toHaveBeenCalledTimes(1);
});

it('locks a pending save, preserves failed edits and clears them on content reset', async () => {
  const list = vi.spyOn(attentionWatchesApi, 'list').mockResolvedValue({ items: [watch], sources: ['chat'], next_offset: null });
  let reject!: (reason: Error) => void;
  vi.spyOn(attentionWatchesApi, 'mutate').mockImplementation(() => new Promise((_resolve, fail) => { reject = fail; }));
  const user = userEvent.setup();
  show();
  await user.click(await screen.findByRole('button', { name: 'attentionWatches.edit' }));
  const input = screen.getByLabelText('attentionWatches.fields.title');
  fireEvent.change(input, { target: { value: 'Private criteria' } });
  await user.click(screen.getByRole('button', { name: 'common.save' }));
  await user.keyboard('{Escape}');
  expect(input).toBeDisabled();
  expect(screen.queryByText('controls.discardTitle')).not.toBeInTheDocument();
  await act(async () => { reject(new Error('Offline')); });
  await waitFor(() => expect(input).toBeEnabled());
  expect(input).toHaveValue('Private criteria');
  list.mockResolvedValue({ items: [], sources: [], next_offset: null });
  act(() => { advanceBrowserContentGeneration(); });
  expect(input).not.toBeInTheDocument();
  expect(screen.queryByText(watch.title)).not.toBeInTheDocument();
  await screen.findByText('attentionWatches.empty');
});

it.each([
  ['no_match', 'backlog'], ['checking', 'checking'], ['deferred', 'deferred'],
  ['source_unavailable', 'source_unavailable'], ['needs_review', 'needs_review'], ['invalidated', 'invalidated'],
] as const)('shows incomplete watch coverage for %s', async (state, notice) => {
  const item = { ...watch, has_backlog: true, check_status: state };
  vi.spyOn(attentionWatchesApi, 'list').mockResolvedValue({ items: [item], sources: ['chat'], next_offset: null });
  show();
  expect(await screen.findByText(`attentionWatches.checks.${notice}`)).toBeInTheDocument();
});
