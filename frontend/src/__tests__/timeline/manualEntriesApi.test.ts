import { afterEach, describe, expect, it, vi } from 'vitest';

import { api } from '@/api/client';
import { manualEntriesApi } from '@/api/modules/manualEntries';
import { APP_EVENTS } from '@/constants/events';

const entry = { entry_id: 'me-private', revision: 'a'.repeat(64) };
const create = { entry_id: entry.entry_id, body: 'Private note', exclude_from_llm: true };
const update = { expected_revision: entry.revision, exclude_from_llm: true };
const url = '/memory/manual-entries';

function receipt(excluded?: boolean) {
  const data = excluded === undefined ? entry : { ...entry, exclude_from_llm: excluded };
  return { success: true, message: '', data };
}

describe('manual entry model exclusion', () => {
  afterEach(() => vi.restoreAllMocks());

  it('preserves the choice on creation and omits it on unrelated edits', async () => {
    const post = vi.spyOn(api, 'post').mockResolvedValueOnce(receipt(true));
    const patch = vi.spyOn(api, 'patch').mockResolvedValueOnce(receipt(true));
    const saved = await manualEntriesApi.create(create);
    expect(post).toHaveBeenCalledWith(url, create);
    expect(saved.exclude_from_llm).toBe(true);
    const edit = { expected_revision: saved.revision, body: 'Revised note' };
    const edited = await manualEntriesApi.update(saved.entry_id, edit);
    expect(patch).toHaveBeenCalledWith(`${url}/${entry.entry_id}`, edit);
    expect(edited.exclude_from_llm).toBe(true);
  });

  it.each([false, undefined])('rejects an unconfirmed exclusion (%s)', async (flag) => {
    vi.spyOn(api, 'post').mockResolvedValueOnce(receipt(flag));
    vi.spyOn(api, 'patch').mockResolvedValueOnce(receipt(flag));
    await expect(manualEntriesApi.create(create)).rejects.toThrow('Invalid manual entry snapshot');
    await expect(manualEntriesApi.update(entry.entry_id, update)).rejects.toThrow('Invalid manual entry snapshot');
  });

  it('also requires confirmation when restoring model use', async () => {
    const patch = vi.spyOn(api, 'patch').mockResolvedValueOnce(receipt(true)).mockResolvedValueOnce(receipt(false));
    const allow = { ...update, exclude_from_llm: false };
    await expect(manualEntriesApi.update(entry.entry_id, allow)).rejects.toThrow('Invalid manual entry snapshot');
    await expect(manualEntriesApi.update(entry.entry_id, allow)).resolves.toMatchObject({ exclude_from_llm: false });
    expect(patch).toHaveBeenCalledWith(`${url}/${entry.entry_id}`, allow);
  });

  it('invalidates memory reads even if an exclusion was saved without a receipt', async () => {
    const changed = vi.fn();
    window.addEventListener(APP_EVENTS.CENTER_STATE_CHANGED, changed);
    try {
      vi.spyOn(api, 'patch').mockResolvedValueOnce(receipt(true)).mockRejectedValueOnce(new Error('Interrupted'));
      await manualEntriesApi.update(entry.entry_id, update);
      await expect(manualEntriesApi.update(entry.entry_id, update)).rejects.toThrow('Interrupted');
      expect(changed).toHaveBeenCalledTimes(2);
      for (const [event] of changed.mock.calls) expect(event.detail).toEqual({ resource: 'memory' });
    } finally {
      window.removeEventListener(APP_EVENTS.CENTER_STATE_CHANGED, changed);
    }
  });
});
