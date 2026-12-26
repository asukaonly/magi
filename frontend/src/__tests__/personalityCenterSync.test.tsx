import { useEffect } from 'react';
import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  list: vi.fn(), get: vi.fn(), getActive: vi.fn(), update: vi.fn(), create: vi.fn(),
  refresh: new Set<() => Promise<void>>(), t: (key: string) => key,
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: mocks.t, i18n: { language: 'en' } }) }));
vi.mock('sonner', () => ({ toast: { error: vi.fn(), warning: vi.fn(), success: vi.fn() } }));
vi.mock('@/api/modules/personas', async original => ({
  ...await original<typeof import('@/api/modules/personas')>(), personasApi: mocks,
}));
vi.mock('@/hooks/useCenterRefresh', () => ({ useCenterRefresh: (read: () => Promise<void>) => {
  useEffect(() => { mocks.refresh.add(read); return () => { mocks.refresh.delete(read); }; }, [read]);
} }));

import { DEFAULT_PERSONALITY_CONFIG } from '@/api/modules/personas';
import { usePersonality } from '@/hooks/usePersonality';

function snapshot(id: string, revision: number, name = id) {
  const config = structuredClone(DEFAULT_PERSONALITY_CONFIG);
  config.name = name;
  config.identity_core = { identity_statement: 'Identity', values_loved: ['Care'], values_rejected: ['Harm'], attention_biases: [] };
  config.idiolect.sentence_style = 'Brief';
  config.registers.chat = { behavior: 'Listen', description: 'Chat', examples: [] };
  return { success: true, data: { persona_id: id, updated_at: revision, config,
    default_name: id, is_builtin: false, locale: 'en', has_translations: false } };
}
async function refresh() { await act(async () => { await Promise.all([...mocks.refresh].map(read => read())); }); }

beforeEach(() => {
  sessionStorage.clear();
  vi.resetAllMocks();
  mocks.refresh.clear();
  mocks.getActive.mockResolvedValue({ persona_id: 'a' });
  mocks.list.mockResolvedValue({ data: [{ persona_id: 'a', name: 'A' }, { persona_id: 'b', name: 'B' }] });
  mocks.get.mockImplementation(async (id: string) => snapshot(id, 1));
});

it('loads the requested persona and rejects a late previous selection', async () => {
  const { result } = renderHook(() => usePersonality({ initialPersonalityId: 'b' }));
  await waitFor(() => expect(result.current.config.name).toBe('b'));
  let finish: (value: unknown) => void = () => {};
  mocks.get.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  act(() => result.current.selectPersonality('a'));
  act(() => result.current.selectPersonality('b'));
  await waitFor(() => expect(result.current.loading).toBe(false));
  await act(async () => { finish(snapshot('a', 3, 'Late A')); });
  expect(result.current.selectedId).toBe('b');
  expect(result.current.config.name).toBe('b');
});

it('rejects an incomplete registry response instead of filling it with editor defaults', async () => {
  mocks.get.mockResolvedValueOnce({ success: true, data: { persona_id: 'a', updated_at: 1, config: { name: 'Partial' } } });
  const { result } = renderHook(() => usePersonality());
  await waitFor(() => expect(result.current.loadError).toBe(true));
  expect(result.current.detailReady).toBe(false);
  await act(() => result.current.retryLoad());
  expect(result.current.config.name).toBe('a');
});

it('commits an avatar without inventing missing registers', async () => {
  const original = snapshot('a', 1);
  original.data.config.registers = { chat: original.data.config.registers.chat };
  mocks.get.mockResolvedValueOnce(original);
  const { result } = renderHook(() => usePersonality());
  await waitFor(() => expect(result.current.config.name).toBe('a'));
  act(() => result.current.patch(draft => { draft.avatar = 'new.png'; }));
  const updated = structuredClone(original);
  updated.data.updated_at = 2;
  updated.data.config.avatar = 'new.png';
  mocks.update.mockResolvedValueOnce(updated);
  await act(() => result.current.save());
  expect(JSON.parse(mocks.update.mock.calls[0][1].config_json)).toEqual(updated.data.config);
  expect(result.current.canSavePersona).toBe(false);
  expect(result.current.conflict).toBe(false);
});

it.each([[1, 'Edited'], [2, 'Another edit']] as const)(
  'preserves the draft when the center acknowledges version %i with %s', async (revision, name) => {
    const first = renderHook(() => usePersonality());
    await waitFor(() => expect(first.result.current.config.name).toBe('a'));
    act(() => first.result.current.patch(draft => { draft.name = 'Edited'; }));
    mocks.update.mockResolvedValueOnce(snapshot('a', revision, name));
    await act(() => first.result.current.save());
    expect(first.result.current.conflict).toBe(true);
    expect(first.result.current.config.name).toBe('Edited');
    first.unmount();
    const next = renderHook(() => usePersonality());
    await waitFor(() => expect(next.result.current.config.name).toBe('Edited'));
  },
);

it('preserves a dirty editor and its original revision until explicit reload', async () => {
  const { result } = renderHook(() => usePersonality({ authoringLocale: 'en' }));
  await waitFor(() => expect(result.current.config.name).toBe('a'));
  act(() => result.current.patch(draft => { draft.name = 'My draft'; }));
  mocks.get.mockResolvedValue(snapshot('a', 2, 'Other device'));
  await refresh();
  expect(result.current.config.name).toBe('My draft');
  mocks.update.mockRejectedValue({ status: 409 });
  await act(() => result.current.save());
  expect(mocks.update).toHaveBeenCalledWith('a', expect.objectContaining({ expected_updated_at: 1 }));
  expect(result.current.conflict).toBe(true);
  expect(result.current.config.name).toBe('My draft');
  await act(() => result.current.reload());
  expect(result.current.conflict).toBe(false);
  expect(result.current.config.name).toBe('Other device');
});

it('keeps separate unsaved edits and versions across selection and remount', async () => {
  const first = renderHook(() => usePersonality({ authoringLocale: 'en' }));
  await waitFor(() => expect(first.result.current.config.name).toBe('a'));
  act(() => first.result.current.patch(draft => { draft.description = '留给 A'; }));
  act(() => first.result.current.selectPersonality('b'));
  await waitFor(() => expect(first.result.current.config.name).toBe('b'));
  expect(first.result.current.config.description).not.toBe('留给 A');
  act(() => first.result.current.patch(draft => { draft.description = 'Only B'; }));
  act(() => first.result.current.selectPersonality('a'));
  await waitFor(() => expect(first.result.current.config.description).toBe('留给 A'));
  first.unmount();

  mocks.get.mockImplementation(async (id: string) => snapshot(id, 2));
  const next = renderHook(() => usePersonality({ authoringLocale: 'en' }));
  await waitFor(() => expect(next.result.current.config.description).toBe('留给 A'));
  expect(next.result.current.conflict).toBe(true);
  await act(() => next.result.current.save());
  expect(mocks.update).not.toHaveBeenCalled();
  await act(() => next.result.current.reload());
  expect(next.result.current.conflict).toBe(false);
  expect(next.result.current.config.description).not.toBe('留给 A');
  act(() => next.result.current.selectPersonality('b'));
  await waitFor(() => expect(next.result.current.config.description).toBe('Only B'));
  expect(next.result.current.conflict).toBe(true);
});

it('clears a saved edit and an explicitly abandoned new description', async () => {
  const { result, unmount } = renderHook(() => usePersonality({ authoringLocale: 'en' }));
  await waitFor(() => expect(result.current.config.name).toBe('a'));
  act(() => result.current.patch(draft => { draft.name = 'Saved change'; }));
  mocks.update.mockResolvedValue(snapshot('a', 2, 'Saved change'));
  await act(() => result.current.save());
  act(() => result.current.startNewPersonality());
  const initial = result.current.creation!.draft.creation;
  act(() => result.current.creation!.onCreationDraftChange({ ...initial, description: 'Unrelated draft' }));
  act(() => result.current.cancelNewPersonality());
  await waitFor(() => expect(result.current.config.name).toBe('a'));
  act(() => result.current.startNewPersonality());
  expect(result.current.creation?.draft.creation.description).toBe('');
  expect(result.current.creation?.draft.creation.personaId).not.toBe(initial.personaId);
  unmount();
  const restored = renderHook(() => usePersonality({ authoringLocale: 'en' }));
  await waitFor(() => expect(restored.result.current.config.name).toBe('a'));
  expect(restored.result.current.canSavePersona).toBe(false);
});

it('advances only its own receipt while preserving edits made during save', async () => {
  const { result } = renderHook(() => usePersonality({ authoringLocale: 'en' }));
  await waitFor(() => expect(result.current.config.name).toBe('a'));
  act(() => result.current.patch(draft => { draft.name = 'Submitted'; }));
  let finish: (value: unknown) => void = () => {};
  mocks.update.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  let pending = Promise.resolve();
  act(() => { pending = result.current.save(); });
  act(() => result.current.patch(draft => { draft.name = 'New edit'; }));
  await act(async () => { finish(snapshot('a', 2, 'Submitted')); await pending; });
  expect(result.current.config.name).toBe('New edit');
  mocks.update.mockResolvedValue(snapshot('a', 3, 'New edit'));
  await act(() => result.current.save());
  expect(mocks.update).toHaveBeenLastCalledWith('a', expect.objectContaining({ expected_updated_at: 2 }));
});

it('does not let an earlier read replace a confirmed receipt', async () => {
  const { result } = renderHook(() => usePersonality({ authoringLocale: 'en' }));
  await waitFor(() => expect(result.current.config.name).toBe('a'));
  let finish: (value: unknown) => void = () => {};
  mocks.get.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  let pending = Promise.resolve();
  act(() => { pending = Promise.all([...mocks.refresh].map(read => read())).then(() => {}); });
  act(() => result.current.patch(draft => { draft.name = 'Saved'; }));
  mocks.update.mockResolvedValue(snapshot('a', 2, 'Saved'));
  await act(() => result.current.save());
  await act(async () => { finish(snapshot('a', 1)); await pending; });
  expect(result.current.config.name).toBe('Saved');
  mocks.list.mockRejectedValue(new Error('Offline'));
  mocks.get.mockRejectedValue(new Error('Offline'));
  await refresh();
  expect(result.current.list).toHaveLength(2);
  expect(result.current.config.name).toBe('Saved');
});

it('recognizes a committed update when a retry sees the changed revision', async () => {
  const { result } = renderHook(() => usePersonality());
  await waitFor(() => expect(result.current.config.name).toBe('a'));
  act(() => result.current.patch(draft => { draft.name = 'My change'; }));
  mocks.update.mockRejectedValueOnce({ status: 409 });
  mocks.get.mockResolvedValueOnce(snapshot('a', 2, 'My change'));
  await act(() => result.current.save());
  expect(result.current.canSavePersona).toBe(false);
  expect(result.current.conflict).toBe(false);
  expect(result.current.config.name).toBe('My change');
  expect(mocks.update).toHaveBeenCalledTimes(1);
});

it('keeps the create identity after a lost response', async () => {
  const { result } = renderHook(() => usePersonality({ authoringLocale: 'en' }));
  await waitFor(() => expect(result.current.config.name).toBe('a'));
  act(() => { result.current.startNewPersonality(); result.current.patch(draft => Object.assign(draft, snapshot('new', 1).data.config)); });
  mocks.create.mockRejectedValueOnce(new Error('Disconnected'));
  await act(() => result.current.save());
  const submitted = mocks.create.mock.calls[0][0];
  mocks.create.mockResolvedValue({
    success: true,
    data: { ...snapshot(submitted.persona_id, 1, 'new').data, is_builtin: false, locale: 'en' },
  });
  await act(() => result.current.save());
  expect(mocks.create.mock.calls[1][0].persona_id).toBe(submitted.persona_id);
  expect(result.current.isNewMode).toBe(false);
});

it.each(['list', 'getActive', 'get'] as const)('exposes a failed %s read and retries all required data', async (resource) => {
  const implementation = mocks[resource].getMockImplementation();
  mocks[resource].mockRejectedValue(new TypeError('Offline'));
  const { result } = renderHook(() => usePersonality({ authoringLocale: 'en' }));
  await waitFor(() => expect(result.current.loadError).toBe(true));
  await waitFor(() => expect(result.current.retrying).toBe(false));
  if (resource !== 'list') expect(result.current.detailReady).toBe(false);
  mocks[resource].mockImplementation(implementation!);
  await act(() => result.current.retryLoad());
  expect(result.current.loadError).toBe(false);
  expect(result.current.detailReady).toBe(true);
  expect(result.current.config.name).toBe('a');
  expect(result.current.list).toHaveLength(2);
});

it('recovers the registry automatically after initial connection failure', async () => {
  mocks.getActive.mockRejectedValueOnce(new TypeError('Offline'));
  mocks.list.mockRejectedValueOnce(new TypeError('Offline'));
  const { result } = renderHook(() => usePersonality({ authoringLocale: 'en' }));
  await waitFor(() => expect(result.current.loadError).toBe(true));
  await waitFor(() => expect(result.current.retrying).toBe(false));
  await refresh();
  expect(result.current.loadError).toBe(false);
  expect(result.current.selectedId).toBe('a');
  expect(result.current.detailReady).toBe(true);
});

it('keeps saved content and unsaved edits while retrying a failed registry read', async () => {
  const { result } = renderHook(() => usePersonality({ authoringLocale: 'en' }));
  await waitFor(() => expect(result.current.config.name).toBe('a'));
  act(() => result.current.patch(draft => { draft.name = 'Unsaved name'; }));
  mocks.list.mockRejectedValueOnce(new TypeError('Offline'));
  await refresh();
  expect(result.current.loadError).toBe(true);
  expect(result.current.list).toHaveLength(2);
  mocks.get.mockResolvedValue(snapshot('a', 2, 'Changed remotely'));
  await act(() => result.current.retryLoad());
  expect(result.current.loadError).toBe(false);
  expect(result.current.config.name).toBe('Unsaved name');
  act(() => { result.current.startNewPersonality(); result.current.patch(draft => { draft.name = 'New draft'; }); });
  await act(() => result.current.retryLoad());
  expect(result.current.isNewMode).toBe(true);
  expect(result.current.config.name).toBe('New draft');
});

it('ignores a failed detail read from a previous selection', async () => {
  const { result } = renderHook(() => usePersonality({ authoringLocale: 'en' }));
  await waitFor(() => expect(result.current.config.name).toBe('a'));
  let rejectRead: (error: Error) => void = () => {};
  mocks.get.mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectRead = reject; }));
  act(() => result.current.selectPersonality('a'));
  act(() => result.current.selectPersonality('b'));
  await waitFor(() => expect(result.current.config.name).toBe('b'));
  await act(async () => { rejectRead(new TypeError('Offline')); });
  expect(result.current.loadError).toBe(false);
  expect(result.current.detailReady).toBe(true);
});

it('retries the same draft and revision after live refresh fails', async () => {
  const { result } = renderHook(() => usePersonality({ authoringLocale: 'en' }));
  await waitFor(() => expect(result.current.config.name).toBe('a'));
  act(() => result.current.patch(draft => { draft.name = 'My edit'; }));

  mocks.update.mockRejectedValueOnce({ status: 503 });
  await act(() => result.current.save());
  expect(result.current.config.name).toBe('My edit');
  expect(result.current.conflict).toBe(false);

  mocks.update.mockResolvedValueOnce(snapshot('a', 2, 'My edit'));
  await act(() => result.current.save());
  expect(mocks.update.mock.calls[1]).toEqual(mocks.update.mock.calls[0]);
  expect(mocks.update).toHaveBeenCalledWith('a', expect.objectContaining({
    expected_updated_at: 1, name: 'My edit',
  }));
  expect(result.current.config.name).toBe('My edit');
});

it('pins the edited presentation, rebinds only self names and verifies the returned locale', async () => {
  const original = snapshot('a', 1, '七号');
  Object.assign(original.data, { default_name: '七号', is_builtin: true, locale: 'zh', has_translations: true });
  original.data.config.identity_core.identity_statement = '七号爱听七号乐队。';
  original.data.config.bootstrap = { style_instruction: 'Casual', opening_line: '我是七号。', max_rounds: 1 };
  mocks.get.mockResolvedValueOnce(original);
  const first = renderHook(() => usePersonality({ authoringLocale: 'en' }));
  await waitFor(() => expect(first.result.current.config.name).toBe('七号'));
  for (const name of ['八', '', '小', '小七']) {
    act(() => first.result.current.patch(draft => { draft.name = name; }));
  }
  const next = first.result.current.config;
  expect(next.identity_core.identity_statement).toBe('小七爱听七号乐队。');
  expect(next.bootstrap?.opening_line).toBe('我是小七。');
  first.unmount();
  const second = renderHook(() => usePersonality({ authoringLocale: 'en' }));
  await waitFor(() => expect(second.result.current.config.name).toBe('小七'));
  expect(second.result.current.baseline?.presentation.default_name).toBe('七号');
  mocks.update.mockResolvedValueOnce({ success: true, data: { ...original.data, config: next, updated_at: 2, locale: 'en' } });
  await act(() => second.result.current.save());
  expect(mocks.update).toHaveBeenCalledWith('a', expect.objectContaining({ presentation_locale: 'zh' }));
  expect(second.result.current.conflict).toBe(true);
  expect(second.result.current.config).toEqual(next);
});

it('rejects malformed presentation metadata before exposing edit actions', async () => {
  const original = snapshot('a', 1);
  mocks.get.mockResolvedValueOnce({ success: true, data: { ...original.data, default_name: [], locale: 'bad' } });
  const { result } = renderHook(() => usePersonality());
  await waitFor(() => expect(result.current.loadError).toBe(true));
  expect(result.current.detailReady).toBe(false);
});
