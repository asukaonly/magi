import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { beforeEach, expect, it, vi } from 'vitest';
import type { ReactNode } from 'react';
import { advanceBrowserContentGeneration } from '@/lib/browserContentGeneration';
import { PersonalTasksPage } from '@/pages/tasks-pages/PersonalTasksPage';
import { PersonalTaskEditor } from '@/pages/tasks-pages/components/PersonalTaskEditor';
import { personalItem, personalDetail } from './fixtures/personalTasks';

const mocks = vi.hoisted(() => ({list: vi.fn(), review: vi.fn(), get: vi.fn(), mutate: vi.fn(), create: vi.fn(), session: vi.fn(), send: vi.fn(), navigate: vi.fn(), error: vi.fn(), warning: vi.fn(), t: (key: string, values?: {title?: string}) =>
  (key === 'personalTasks.completeItem' || key === 'personalTasks.reopenItem') ? key + ' ' + values?.title : key}));
vi.mock('react-i18next', () => ({useTranslation: () => ({t: mocks.t, i18n: {language: 'en'}})}));
vi.mock('@/api/modules/personalTasks', async (original) => ({...await original<object>(), personalTasksApi: {list: mocks.list, review: mocks.review, get: mocks.get, mutate: mocks.mutate}}));
vi.mock('@/api/modules/messages', () => ({messagesApi: {createNewSession: mocks.create, getSession: mocks.session, sendMessage: mocks.send}}));
vi.mock('@/hooks/useAppNavigate', () => ({useAppNavigate: () => mocks.navigate}));
vi.mock('@/runtime/config', async (original) => ({...await original<object>(), getRuntimeGeneration: () => 1}));
vi.mock('@/stores/conversation-store', () => ({useConversationStore: {getState: () => ({upsertSession: vi.fn(), setCurrentSessionId: vi.fn()})}}));
vi.mock('sonner', () => ({toast: {error: mocks.error, warning: mocks.warning}}));
vi.mock('@/components/ui/markdown-block', () => ({MarkdownBlock: ({children}: {children: ReactNode}) => <div>{children}</div>}));
vi.mock('@/components/memory/evidence/MemoryEvidenceButton', () => ({MemoryEvidenceButton: () => null}));

const page = (items = [personalItem()]) => ({items, total: items.length, next_offset: null, counts: {}});
const renderPage = (selected = true) => render(<MemoryRouter initialEntries={[selected ? '/tasks/personal?item=item-one' : '/tasks/personal']}><PersonalTasksPage /></MemoryRouter>);
beforeEach(() => {
  vi.clearAllMocks();
  mocks.review.mockResolvedValue({my_turn: [], waiting: [], changes: [], more: []});
  mocks.list.mockImplementation(async ({view}: {view: string}) => view === 'projects' ? page([]) : page());
  mocks.get.mockResolvedValue(personalDetail());
  mocks.mutate.mockResolvedValue({item: personalItem({version: 2}), deleted_ids: [], replayed: false, reminders_pending: false});
});

it('identifies the target of each task toggle and keeps the full search label', async () => {
  mocks.list.mockResolvedValue(page([personalItem(), personalItem({id: 'two', status: 'completed', title: 'Post invoice'})]));
  renderPage(false);
  expect(await screen.findByRole('button', {name: 'personalTasks.completeItem Prepare quote'})).toBeEnabled();
  expect(screen.getByRole('button', {name: 'personalTasks.reopenItem Post invoice'})).toBeEnabled();
  expect(screen.getByRole('textbox', {name: 'personalTasks.search'})).toHaveAttribute('placeholder', 'personalTasks.searchPlaceholder');
});

it('shows an inline list failure with retry instead of a successful empty list', async () => {
  mocks.list.mockImplementation(async ({view}: {view: string}) => {
    if (view === 'projects') return page([]);
    throw new TypeError('Offline');
  });
  renderPage(false);
  expect(await screen.findByRole('alert')).toHaveTextContent('personalTasks.loadFailed');
  expect(screen.queryByText('personalTasks.empty')).not.toBeInTheDocument();
  mocks.list.mockResolvedValue(page());
  fireEvent.click(screen.getByRole('button', {name: 'common.retry'}));
  await screen.findByText('Prepare quote');
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

it('records progress with the current version and resulting state', async () => {
  renderPage();
  await screen.findByRole('heading', {name: 'Prepare quote'});
  fireEvent.change(screen.getByRole('textbox', {name: 'personalTasks.progress'}), {target: {value: 'Draft prepared; waiting for review'}});
  fireEvent.click(screen.getByRole('button', {name: 'personalTasks.recordProgress'}));
  await waitFor(() => expect(mocks.mutate).toHaveBeenCalledWith(expect.objectContaining({action: 'progress', item_id: 'item-one', expected_version: 1, fields: {status: 'active'}, note: 'Draft prepared; waiting for review'})));
});

it('requires a visible delete choice and removes the selected item after its receipt', async () => {
  renderPage();
  const detail = await screen.findByRole('dialog', {name: 'Prepare quote'});
  fireEvent.click(within(detail).getByRole('button', {name: 'personalTasks.delete'}));
  expect(mocks.mutate).not.toHaveBeenCalled();
  const confirmation = await screen.findByRole('dialog', {name: 'personalTasks.deleteTitle'});
  mocks.mutate.mockResolvedValue({item: null, deleted_ids: ['item-one'], replayed: false, reminders_pending: false});
  mocks.list.mockResolvedValue(page([]));
  fireEvent.click(within(confirmation).getByRole('button', {name: 'personalTasks.delete'}));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  expect(mocks.mutate).toHaveBeenCalledWith(expect.objectContaining({action: 'delete', item_id: 'item-one', expected_version: 1}));
  expect(await screen.findByText('personalTasks.empty')).toBeInTheDocument();
});

it('opens delete from a focused row and restores focus on cancellation', async () => {
  const user = userEvent.setup();
  renderPage(false);
  const row = await screen.findByRole('listitem');
  const trigger = within(row).getByRole('button', {name: 'personalTasks.deleteItem'});
  within(row).getByRole('button', {name: /^Prepare quote/}).focus();
  await user.tab();
  expect(trigger).toHaveFocus();
  await user.keyboard('{Enter}');
  const dialog = await screen.findByRole('dialog', {name: 'personalTasks.deleteTitle'});
  expect(mocks.get).not.toHaveBeenCalled();
  await user.click(within(dialog).getByRole('button', {name: 'common.cancel'}));
  await waitFor(() => expect(trigger).toHaveFocus());
  expect(mocks.mutate).not.toHaveBeenCalled();

  await user.click(trigger);
  mocks.list.mockResolvedValue(page([]));
  mocks.mutate.mockResolvedValue({item: null, deleted_ids: ['item-one'], reminders_pending: false});
  await user.click(within(screen.getByRole('dialog')).getByRole('button', {name: 'personalTasks.delete'}));
  expect(mocks.mutate).toHaveBeenCalledWith(expect.objectContaining({action: 'delete', item_id: 'item-one', expected_version: 1}));
  await screen.findByText('personalTasks.empty');
  await waitFor(() => expect(screen.getByRole('textbox', {name: 'personalTasks.search'})).toHaveFocus());
});

it('passes the exact selected item to ordinary chat and handles a rejected send', async () => {
  mocks.create.mockResolvedValue({success: true, session_id: 'session'});
  mocks.session.mockResolvedValue({session_id: 'session'});
  mocks.send.mockResolvedValue({success: false});
  renderPage();
  fireEvent.click(await screen.findByRole('button', {name: 'personalTasks.continue'}));
  await waitFor(() => expect(mocks.send).toHaveBeenCalledWith(expect.objectContaining({personal_task_id: 'item-one', session_id: 'session'})));
  await waitFor(() => expect(mocks.error).toHaveBeenCalled());
  expect(mocks.navigate).not.toHaveBeenCalled();
  const creationId = mocks.create.mock.calls[0][1];
  mocks.send.mockResolvedValue({success: true});
  fireEvent.click(screen.getByRole('button', {name: 'personalTasks.continue'}));
  await waitFor(() => expect(mocks.navigate).toHaveBeenCalledWith('/'));
  expect(mocks.create.mock.calls[1][1]).toBe(creationId);
});

it('ignores stale search results after the user changes the query', async () => {
  let resolveOld!: (value: ReturnType<typeof page>) => void;
  mocks.list.mockImplementation(({view, search}: {view: string; search: string}) => {
    if (view === 'projects') return Promise.resolve(page([]));
    if (search === 'old') return new Promise((resolve) => {resolveOld = resolve;});
    return Promise.resolve(page([personalItem({title: search === 'new' ? 'New match' : 'Initial'})]));
  });
  renderPage(false);
  const input = screen.getByRole('textbox', {name: 'personalTasks.search'});
  fireEvent.change(input, {target: {value: 'old'}});
  await waitFor(() => expect(resolveOld).toBeDefined());
  fireEvent.change(input, {target: {value: 'new'}});
  await screen.findByText('New match');
  await act(async () => resolveOld(page([personalItem({title: 'Stale match'})])));
  expect(screen.queryByText('Stale match')).not.toBeInTheDocument();
});

it('keeps the draft on a version conflict and reuses the request ID for a retry', async () => {
  const saved = vi.fn();
  mocks.mutate.mockRejectedValueOnce({status: 409}).mockResolvedValue({item: personalItem({version: 2}), deleted_ids: [], replayed: true, reminders_pending: false});
  render(<PersonalTaskEditor item={personalItem({parent_id: 'closed-project'})} projectRevision={0} onSaved={saved} onClose={vi.fn()} />);
  fireEvent.change(screen.getByRole('textbox', {name: 'personalTasks.title'}), {target: {value: 'My edit'}});
  fireEvent.click(screen.getByRole('button', {name: 'personalTasks.save'}));
  await screen.findByRole('alert');
  expect(screen.getByRole('textbox', {name: 'personalTasks.title'})).toHaveValue('My edit');
  expect(screen.getByRole('button', {name: 'personalTasks.project', expanded: false})).toHaveTextContent('personalTasks.currentProject');
  expect(mocks.mutate.mock.calls[0][0].fields.parent_id).toBe('closed-project');
  fireEvent.click(screen.getByRole('button', {name: 'personalTasks.save'}));
  await waitFor(() => expect(saved).toHaveBeenCalled());
  expect(mocks.mutate.mock.calls[1][0].request_id).toBe(mocks.mutate.mock.calls[0][0].request_id);
});

it('does not apply a saved draft after the editor has unmounted', async () => {
  let resolveSave!: (value: unknown) => void;
  mocks.mutate.mockImplementation(() => new Promise((resolve) => {resolveSave = resolve;}));
  const saved = vi.fn();
  const view = render(<PersonalTaskEditor item={personalItem()} projectRevision={0} onSaved={saved} onClose={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', {name: 'personalTasks.save'}));
  view.unmount();
  await act(async () => resolveSave({item: personalItem(), deleted_ids: [], replayed: false, reminders_pending: false}));
  expect(saved).not.toHaveBeenCalled();
});

it('uses the device timezone when assigning the first date to an undated item', async () => {
  const currentOptions = new Intl.DateTimeFormat().resolvedOptions();
  const options = vi.spyOn(Intl.DateTimeFormat.prototype, 'resolvedOptions').mockReturnValue({...currentOptions, timeZone: 'Asia/Shanghai'});
  try {
    render(<PersonalTaskEditor item={personalItem({due: null, timezone: 'UTC'})} projectRevision={0} onSaved={vi.fn()} onClose={vi.fn()} />);
    fireEvent.click(screen.getByLabelText('personalTasks.defer'));
    fireEvent.change(screen.getByLabelText('controls.date'), {target: {value: '2030-01-05'}});
    fireEvent.click(screen.getByRole('button', {name: 'controls.apply'}));
    fireEvent.click(screen.getByRole('button', {name: 'personalTasks.save'}));
    await waitFor(() => expect(mocks.mutate).toHaveBeenCalledWith(expect.objectContaining({fields: expect.objectContaining({defer_until: '2030-01-05', timezone: 'Asia/Shanghai'})})));
  } finally { options.mockRestore(); }
});

it('keeps secondary views selectable and resets the picker when returning to a primary view', async () => {
  const user = userEvent.setup();
  renderPage(false);
  const picker = screen.getByRole('button', {name: 'personalTasks.moreViews'});
  picker.focus();
  await user.keyboard('{Enter}');
  for (const view of ['waiting', 'someday', 'all', 'completed', 'cancelled']) {
    const name = `personalTasks.views.${view}`;
    await user.click(screen.getByRole('menuitemradio', {name}));
    await waitFor(() => expect(mocks.list).toHaveBeenCalledWith({view, search: '', offset: 0}, expect.any(AbortSignal)));
    expect(picker).toHaveAccessibleName(name);
    await user.click(picker);
    expect(screen.getByRole('menuitemradio', {name})).toHaveAttribute('aria-checked', 'true');
  }
  await user.keyboard('{Escape}');
  expect(picker).toHaveFocus();
  await user.click(screen.getByRole('button', {name: 'personalTasks.views.next'}));
  expect(picker).toHaveAccessibleName('personalTasks.moreViews');
});

it('keeps edited fields through Escape, cancel and close until explicitly discarded', async () => {
  const user = userEvent.setup();
  const onClose = vi.fn();
  render(<PersonalTaskEditor item={null} projectRevision={0} onSaved={vi.fn()} onClose={onClose} />);
  const title = screen.getByRole('textbox', {name: 'personalTasks.title'});
  await user.type(title, 'My draft');
  await user.click(screen.getByRole('button', {name: 'personalTasks.reminder'}));
  await user.keyboard('{Escape}');
  expect(screen.queryByText('controls.discardTitle')).not.toBeInTheDocument();
  expect(title).toHaveValue('My draft');
  for (const dismiss of [
    () => user.keyboard('{Escape}'),
    () => user.click(screen.getByRole('button', {name: 'common.cancel'})),
    () => user.click(screen.getByRole('button', {name: 'common.close'})),
  ]) {
    await dismiss();
    await user.click(await screen.findByRole('button', {name: 'controls.keepEditing'}));
    expect(onClose).not.toHaveBeenCalled();
    expect(title).toHaveValue('My draft');
  }
  await user.keyboard('{Escape}');
  await user.click(screen.getByRole('button', {name: 'controls.discard'}));
  await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
  expect(mocks.mutate).not.toHaveBeenCalled();
});

it('retains a separate reminder when changing only the due day and clearing the project', async () => {
  const user = userEvent.setup();
  const item = personalItem({parent_id: 'archived', remind_at: '2030-05-01T01:37:42Z'});
  render(<PersonalTaskEditor item={item} projectRevision={0} onSaved={vi.fn()} onClose={vi.fn()} />);
  await user.click(screen.getByRole('button', {name:'personalTasks.project', expanded: false}));
  await user.click(await screen.findByRole('button', {name: 'personalTasks.noProject'}));
  await user.click(screen.getByLabelText('personalTasks.due'));
  fireEvent.change(screen.getByLabelText('controls.date'), {target:{value: '2030-04-12'}});
  await user.click(screen.getByRole('button', {name: 'controls.apply'}));
  await user.click(screen.getByRole('button', {name: 'personalTasks.save'}));
  expect(mocks.mutate).toHaveBeenCalledWith(expect.objectContaining({fields: expect.objectContaining({
    parent_id: null, due: '2030-04-12', remind_at: item.remind_at,
  })}));
});

it('fetches project pages only for the action editor and searches beyond the first page', async () => {
  const user = userEvent.setup();
  const first = personalItem({id: 'project-1', kind: 'project', title: 'First'});
  const later = personalItem({id: 'project-2', kind: 'project', title: 'Second'});
  mocks.list.mockImplementation(async ({view, offset}) => view !== 'projects' ? page()
    : offset === 0 ? {...page([first]), next_offset: 1} : page([later]));
  renderPage(false);
  await screen.findByText('Prepare quote');
  expect(mocks.list.mock.calls.filter(([args]) => args.view === 'projects')).toHaveLength(0);
  await user.click(screen.getByRole('button', {name: 'personalTasks.create'}));
  await user.click(screen.getByRole('button', {name: 'personalTasks.project', expanded: false}));
  await user.type(screen.getByRole('textbox', {name: 'personalTasks.projectSearch'}), 'cond');
  expect(screen.queryByRole('button', {name: 'First'})).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', {name: 'Second'}));
  await user.type(screen.getByRole('textbox', {name: 'personalTasks.title'}), 'Action');
  await user.click(screen.getByRole('button', {name: 'personalTasks.save'}));
  expect(mocks.mutate).toHaveBeenCalledWith(expect.objectContaining({fields: expect.objectContaining({parent_id: later.id})}));
});

it('retains the project while its options load and allows unrelated fields to be saved', async () => {
  const user = userEvent.setup();
  mocks.list.mockReturnValueOnce(new Promise(() => {}));
  render(<PersonalTaskEditor item={personalItem({parent_id: 'linked'})} projectRevision={0} onSaved={vi.fn()} onClose={vi.fn()} />);
  const picker = screen.getByRole('button', {name: 'personalTasks.project'});
  expect(picker).toBeDisabled();
  await user.click(picker);
  expect(screen.queryByRole('button', {name: 'personalTasks.loading'})).not.toBeInTheDocument();
  await user.type(screen.getByRole('textbox', {name: 'personalTasks.title'}), ' updated');
  await user.click(screen.getByRole('button', {name: 'personalTasks.save'}));
  expect(mocks.mutate).toHaveBeenCalledWith(expect.objectContaining({fields: expect.objectContaining({parent_id: 'linked'})}));
});

it('navigates only real project matches and returns focus on cancellation', async () => {
  const user = userEvent.setup();
  mocks.list.mockResolvedValueOnce(page([personalItem({kind:'project', id:'p', title:'春节草稿'})]))
    .mockReturnValueOnce(new Promise(() => {}));
  const editor = (revision: number) => <PersonalTaskEditor item={personalItem({parent_id:'linked'})}
    projectRevision={revision} onSaved={vi.fn()} onClose={vi.fn()} />;
  const view = render(editor(0));
  const picker = screen.getByRole('button', {name: 'personalTasks.project'});
  await waitFor(() => expect(picker).toBeEnabled());
  await user.click(picker);
  await user.type(screen.getByRole('textbox', {name: 'personalTasks.projectSearch'}), 'no match');
  await user.keyboard('{ArrowDown}{Enter}');
  expect(screen.queryByRole('button', {name: 'personalTasks.noProject'})).not.toBeInTheDocument();
  expect(mocks.mutate).not.toHaveBeenCalled();
  await user.keyboard('{Escape}');
  expect(picker).toHaveFocus();
  expect(picker).toHaveTextContent('personalTasks.currentProject');
  await user.tab();
  expect(screen.getByRole('button', {name: 'personalTasks.defer'})).toHaveFocus();
  await user.click(picker);
  await user.type(screen.getByRole('textbox', {name: 'personalTasks.projectSearch'}), '春节');
  view.rerender(editor(1));
  expect(screen.getByRole('textbox', {name: 'personalTasks.projectSearch'})).toHaveValue('春节');
  await user.keyboard('{ArrowDown}');
  expect(screen.getByRole('button', {name: '春节草稿'})).toHaveFocus();
  await user.keyboard('{Enter}');
  await user.click(screen.getByRole('button', {name: 'personalTasks.save'}));
  expect(mocks.mutate).toHaveBeenCalledWith(expect.objectContaining({fields: expect.objectContaining({parent_id: 'p'})}));
});

it('can retry a failed project lookup without replacing the selected project or saving the draft', async () => {
  const user = userEvent.setup();
  mocks.list.mockRejectedValueOnce(new Error('offline')).mockResolvedValue(page([personalItem({kind:'project', id:'p', title:'Project'})]));
  render(<PersonalTaskEditor item={personalItem({parent_id:'p'})} projectRevision={0} onSaved={vi.fn()} onClose={vi.fn()} />);
  await screen.findByText('personalTasks.projectsFailed');
  expect(screen.getByRole('button', {name:'personalTasks.project', expanded: false})).toHaveTextContent('personalTasks.currentProject');
  await user.click(screen.getByRole('button', {name:'common.retry'}));
  await screen.findByText('Project');
  expect(mocks.mutate).not.toHaveBeenCalled();
});

it('keeps progress separate from status changes and clears only the saved note', async () => {
  const user = userEvent.setup();
  renderPage();
  const input = await screen.findByRole('textbox', {name: 'personalTasks.progress'});
  fireEvent.change(input, {target: {value: 'Private draft'}});
  await user.click(screen.getByRole('button', {name: 'personalTasks.statuses.waiting'}));
  expect(mocks.mutate.mock.calls[0][0]).toMatchObject({action: 'update', fields: {status: 'waiting'}});
  expect(mocks.mutate.mock.calls[0][0].note).toBeUndefined();
  expect(input).toHaveValue('Private draft');
  mocks.mutate.mockRejectedValueOnce(new Error('Offline'));
  const save = screen.getByRole('button', {name: 'personalTasks.recordProgress'});
  await user.click(save);
  expect(mocks.error).toHaveBeenCalledWith('personalTasks.changeFailed');
  expect(input).toHaveValue('Private draft');
  await user.click(save);
  await waitFor(() => expect(input).toHaveValue(''));
});

it('keeps a progress draft editable while a detail refresh fails, then records against the recovered version', async () => {
  const user = userEvent.setup();
  mocks.get.mockResolvedValueOnce(personalDetail()).mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValue(personalDetail(personalItem({version: 3, status: 'completed'})));
  renderPage();
  const input = await screen.findByRole('textbox', {name: 'personalTasks.progress'});
  await user.type(input, 'First part');
  await user.click(screen.getByRole('button', {name: 'personalTasks.complete'}));
  expect(await screen.findByRole('alert')).toHaveTextContent('personalTasks.detailFailed');
  expect(screen.getByRole('button', {name: 'personalTasks.edit'})).toBeDisabled();
  const record = screen.getByRole('button', {name: 'personalTasks.recordProgress'});
  expect(record).toBeDisabled();
  await user.keyboard('{Escape}');
  await user.click(await screen.findByRole('button', {name: 'controls.keepEditing'}));
  expect(input).toHaveValue('First part');
  await user.type(input, ' and second');
  await user.click(screen.getByRole('button', {name: 'common.retry'}));
  await waitFor(() => expect(record).toBeEnabled());
  expect(mocks.mutate).toHaveBeenCalledTimes(1);
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  await user.click(record);
  await waitFor(() => expect(input).toHaveValue(''));
  expect(mocks.mutate).toHaveBeenCalledTimes(2);
  expect(mocks.mutate).toHaveBeenLastCalledWith(expect.objectContaining({
    action: 'progress', item_id: 'item-one', expected_version: 3, note: 'First part and second',
  }));
});

it.each([403, 404, 410])('drops detail and draft when the item becomes unavailable (%s)', async (status) => {
  const user = userEvent.setup();
  mocks.get.mockResolvedValueOnce(personalDetail()).mockRejectedValueOnce({status});
  renderPage();
  const input = await screen.findByRole('textbox', {name: 'personalTasks.progress'});
  fireEvent.change(input, {target: {value: 'Private draft'}});
  await user.click(screen.getByRole('button', {name: 'personalTasks.complete'}));
  await screen.findByText('personalTasks.detailFailed');
  expect(input).not.toBeInTheDocument();
  expect(screen.queryByRole('heading', {name: 'Prepare quote'})).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', {name: 'common.retry'}));
  expect(await screen.findByRole('textbox', {name: 'personalTasks.progress'})).toHaveValue('');
});

it('guards progress through dismissal, linked navigation and selecting a different item', async () => {
  const user = userEvent.setup();
  const child = personalItem({id: 'child', title: 'Follow up'});
  mocks.get.mockResolvedValueOnce({...personalDetail(personalItem({kind: 'project'})), children: [child]})
    .mockResolvedValue(personalDetail(child));
  renderPage();
  const input = await screen.findByRole('textbox', {name: 'personalTasks.progress'});
  fireEvent.change(input, {target: {value: 'Project only'}});
  await user.keyboard('{Escape}');
  await user.click(await screen.findByRole('button', {name: 'controls.keepEditing'}));
  expect(input).toHaveValue('Project only');
  await user.click(screen.getByRole('button', {name: 'attentionWatches.watchItem'}));
  expect(mocks.navigate).not.toHaveBeenCalled();
  await user.click(screen.getByRole('button', {name: 'controls.keepEditing'}));
  await user.click(screen.getByRole('button', {name: 'personalTasks.continue'}));
  expect(mocks.create).not.toHaveBeenCalled();
  await user.click(screen.getByRole('button', {name: 'controls.keepEditing'}));
  await user.click(screen.getByRole('button', {name: 'Follow up'}));
  expect(mocks.get).toHaveBeenCalledTimes(1);
  await user.click(screen.getByRole('button', {name: 'controls.discard'}));
  await screen.findByRole('heading', {name: 'Follow up'});
  expect(screen.getByRole('textbox', {name: 'personalTasks.progress'})).toHaveValue('');
  expect(mocks.mutate).not.toHaveBeenCalled();
});

it('drops private progress, detail and pending dismissal immediately on content reset', async () => {
  const user = userEvent.setup();
  renderPage();
  const input = await screen.findByRole('textbox', {name: 'personalTasks.progress'});
  fireEvent.change(input, {target: {value: 'Private draft'}});
  await user.keyboard('{Escape}');
  await screen.findByText('controls.discardTitle');
  mocks.get.mockResolvedValue(personalDetail(personalItem({title: 'New content'})));
  act(() => { advanceBrowserContentGeneration(); });
  expect(screen.queryByText('controls.discardTitle')).not.toBeInTheDocument();
  expect(input).not.toBeInTheDocument();
  await screen.findByRole('heading', {name: 'New content'});
  expect(screen.getByRole('textbox', {name: 'personalTasks.progress'})).toHaveValue('');
});

it('keeps progress when editing the same item and drops it on confirmed dismissal', async () => {
  const user = userEvent.setup();
  renderPage();
  const progress = () => screen.findByRole('textbox', {name: 'personalTasks.progress'});
  fireEvent.change(await progress(), {target: {value: 'For the same item'}});
  await user.click(screen.getByRole('button', {name: 'personalTasks.edit'}));
  await user.click(await screen.findByRole('button', {name: 'personalTasks.save'}));
  expect(await progress()).toHaveValue('For the same item');
  expect(mocks.mutate.mock.calls[0][0].note).toBeUndefined();
  await user.keyboard('{Escape}');
  await user.click(await screen.findByRole('button', {name: 'controls.discard'}));
  await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  await user.click(screen.getByRole('button', {name: /^Prepare quote/}));
  expect(await progress()).toHaveValue('');
});

it('supports keyboard task type changes and preserves fields while switching back', async () => {
  const user = userEvent.setup();
  const close = vi.fn();
  render(<PersonalTaskEditor item={personalItem()} projectRevision={0} onSaved={vi.fn()} onClose={close} />);
  const group = screen.getByRole('radiogroup', {name: 'personalTasks.kind'});
  const action = within(group).getByRole('radio', {name: 'personalTasks.action'});
  action.focus();
  await user.keyboard('{ArrowRight}');
  expect(within(group).getByRole('radio', {name: 'personalTasks.project'})).toBeChecked();
  expect(screen.queryByRole('button', {name: 'personalTasks.project'})).not.toBeInTheDocument();
  await user.keyboard('{ArrowLeft}');
  expect(action).toBeChecked();
  await user.keyboard('{Escape}');
  await waitFor(() => expect(close).toHaveBeenCalledOnce());
  expect(mocks.mutate).not.toHaveBeenCalled();
});

it('loads the review only on demand and opens original items and confirmed watches', async () => {
  const user = userEvent.setup();
  mocks.review.mockResolvedValue({
    my_turn: [{id: 'item-one', version: 1, title: 'Reserve table'}],
    waiting: [{id: 'item-two', version: 2, title: 'Waiting for reply'}],
    changes: [{id: 'release/3', version: 3, title: 'Launch', summary: 'Version 3 is available'}],
    more: ['next'],
  });
  renderPage(false);
  expect(mocks.review).not.toHaveBeenCalled();
  await user.click(await screen.findByRole('button', {name: 'personalTasks.views.review'}));
  expect(await screen.findByText('Waiting for reply')).toBeVisible();
  await user.click(screen.getByRole('button', {name: /Version 3 is available/}));
  expect(mocks.navigate).toHaveBeenCalledWith('/tasks/watches?watch=release%2F3');
  await user.click(screen.getByRole('button', {name: 'Reserve table'}));
  await waitFor(() => expect(mocks.get).toHaveBeenCalledWith('item-one', expect.any(AbortSignal)));
});

it('clears stale reviews after a view change and separates loading errors from no confirmed results', async () => {
  const user = userEvent.setup();
  let complete!: (value: unknown) => void;
  mocks.review.mockImplementationOnce(() => new Promise(resolve => { complete = resolve; }))
    .mockRejectedValueOnce(new Error('unavailable'));
  renderPage(false);
  await user.click(await screen.findByRole('button', {name: 'personalTasks.views.review'}));
  await user.click(screen.getByRole('button', {name: 'personalTasks.views.next'}));
  expect(mocks.review.mock.calls[0][0].aborted).toBe(true);
  await act(async () => complete({my_turn: [], waiting: [], changes: [{id: 'old', title: 'Removed'}], more: []}));
  await user.click(screen.getByRole('button', {name: 'personalTasks.views.review'}));
  expect(await screen.findByText('personalTasks.brief.failed')).toBeVisible();
  expect(screen.queryByText('personalTasks.brief.unconfirmed')).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', {name: 'common.retry'}));
  expect(await screen.findByText('personalTasks.brief.unconfirmed')).toBeVisible();
  expect(screen.queryByText('Removed')).not.toBeInTheDocument();
});

it('shows and submits reminder delivery only when a reminder is active and renders it in detail', async () => {
  const user = userEvent.setup();
  const withoutReminder = render(
    <PersonalTaskEditor item={personalItem({remind_at: null})} projectRevision={0} onSaved={vi.fn()} onClose={vi.fn()} />,
  );
  expect(screen.queryByRole('radiogroup', {name: 'personalTasks.reminderDelivery'})).not.toBeInTheDocument();
  withoutReminder.unmount();

  const withReminder = personalItem({remind_at: '2030-05-01T01:37:42Z', reminder_delivery: 'notify'});
  const editorView = render(
    <PersonalTaskEditor item={withReminder} projectRevision={0} onSaved={vi.fn()} onClose={vi.fn()} />,
  );
  const group = screen.getByRole('radiogroup', {name: 'personalTasks.reminderDelivery'});
  expect(within(group).getByRole('radio', {name: 'personalTasks.reminderDeliveries.notify'})).toBeChecked();
  await user.click(within(group).getByRole('radio', {name: 'personalTasks.reminderDeliveries.chat'}));
  await user.click(screen.getByRole('button', {name: 'personalTasks.save'}));
  expect(mocks.mutate).toHaveBeenCalledWith(expect.objectContaining({
    fields: expect.objectContaining({
      remind_at: withReminder.remind_at,
      reminder_delivery: 'chat',
    }),
  }));
  editorView.unmount();

  mocks.get.mockResolvedValue({
    ...personalDetail(personalItem({remind_at: '2030-05-01T01:37:42Z', reminder_delivery: 'chat'})),
    changes: [{
      id: 1,
      item_id: 'item-one',
      action: 'update',
      actor: 'user',
      version: 2,
      note: '',
      changes: {reminder_delivery: {before: 'notify', after: 'chat'}},
      references: [],
      created_at: 200,
    }],
  });
  renderPage();
  expect(await screen.findByText('personalTasks.fields.reminder_delivery')).toBeVisible();
  expect(screen.getByText('personalTasks.reminderDeliveries.chat')).toBeVisible();
  expect(screen.getByText('personalTasks.fields.reminder_delivery: personalTasks.reminderDeliveries.chat')).toBeVisible();
});
