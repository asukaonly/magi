import { afterEach, describe, expect, it, vi } from 'vitest';
import { DEFAULT_PERSONALITY_CONFIG, personasApi } from '@/api/modules/personas';
import { persistCustomPersona } from '@/components/personality/authoring/persistCustomPersona';

const config = { ...DEFAULT_PERSONALITY_CONFIG, name: 'Aster' };
const saved = { updatedAt: 10, revision: 1 };
const draft = { personaId: 'p1', config, revision: 2, locale: 'en' as const, saved };
const snapshot = {
  default_name: 'Aster', has_translations: false,
  persona_id: 'p1', locale: 'en', is_builtin: false, name: 'Aster', avatar_path: '',
  slug: 'aster', group_name: '', sort_order: 1, seed_slug: null,
  config, updated_at: 11, created_at: 10,
};
const response = { success: true, data: snapshot, message: '' };

describe('custom persona save points', () => {
  afterEach(() => vi.restoreAllMocks());

  it('does not overwrite a concurrent edit or accept an earlier version', async () => {
    const conflict = { status: 409 };
    const update = vi.spyOn(personasApi, 'update').mockRejectedValue(conflict);
    vi.spyOn(personasApi, 'get').mockResolvedValue({
      ...response, data: { ...snapshot, config: { ...config, description: 'edited elsewhere' } },
    });
    await expect(persistCustomPersona(draft)).rejects.toBe(conflict);
    expect(update).toHaveBeenCalledTimes(1);
  });

  it('acknowledges only the exact draft on retry after losing the response', async () => {
    vi.spyOn(personasApi, 'update').mockRejectedValue({ status: 409 });
    const get = vi.spyOn(personasApi, 'get').mockResolvedValue(response);
    await expect(persistCustomPersona(draft)).resolves.toEqual(snapshot);
    expect(get).toHaveBeenCalledWith('p1');
  });

  it('recovers a committed create after a dropped acknowledgement without a second write', async () => {
    const create = vi.spyOn(personasApi, 'create').mockRejectedValueOnce({ kind: 'network' });
    const get = vi.spyOn(personasApi, 'get').mockResolvedValueOnce(response);
    await expect(persistCustomPersona({ ...draft, saved: undefined })).resolves.toEqual(snapshot);
    expect(create).toHaveBeenCalledTimes(1);
    expect(get).toHaveBeenCalledWith('p1');
  });

  it('does not recover with a stale revision, a changed language or a missing acknowledgement', async () => {
    const lost = { kind: 'network' };
    vi.spyOn(personasApi, 'update').mockRejectedValue(lost);
    const get = vi.spyOn(personasApi, 'get');
    for (const changes of [{ locale: 'zh' }, { updated_at: 10 }, { is_builtin: true }]) {
      get.mockResolvedValueOnce({ ...response, data: { ...snapshot, ...changes } });
      await expect(persistCustomPersona(draft)).rejects.toBe(lost);
    }
    get.mockRejectedValueOnce(new Error('Still offline'));
    await expect(persistCustomPersona(draft)).rejects.toBe(lost);
  });

  it('leaves a cancelled center request alone', async () => {
    const cancelled = { kind: 'cancelled' };
    vi.spyOn(personasApi, 'update').mockRejectedValueOnce(cancelled);
    const get = vi.spyOn(personasApi, 'get');
    await expect(persistCustomPersona(draft)).rejects.toBe(cancelled);
    expect(get).not.toHaveBeenCalled();
  });

  it('rejects an old create response even if it carries the expected id', async () => {
    vi.spyOn(personasApi, 'create').mockResolvedValue({
      ...response, data: { ...snapshot, config: { ...config, name: 'Previous' } },
    });
    await expect(persistCustomPersona({ ...draft, saved: undefined })).rejects.toMatchObject({ status: 409 });
  });

  it('accepts registry defaults and cleaned interim lines but still detects changed content', async () => {
    const proposed = {
      ...config, idiolect: { ...config.idiolect, chattiness: undefined },
      bootstrap: { style_instruction: '', opening_line: 'Hello', max_rounds: 3 },
      interim_lines: { waiting: [' Hold on ', ''], unused: [] },
    };
    const stored = {
      ...config, bootstrap: { ...proposed.bootstrap, opening_examples: [] },
      interim_lines: { waiting: ['Hold on'] },
    };
    const create = vi.spyOn(personasApi, 'create').mockResolvedValue({
      ...response, data: { ...snapshot, config: stored },
    });
    const submitted = { ...draft, config: proposed, saved: undefined };
    await expect(persistCustomPersona(submitted)).resolves.toMatchObject({ config: stored });
    for (const changed of [
      { ...stored, interim_lines: { waiting: ['Wait'] } },
      { ...stored, idiolect: { ...stored.idiolect, chattiness: 0 } },
      { ...stored, bootstrap: { ...stored.bootstrap, opening_examples: ['Another'] } },
    ]) {
      create.mockResolvedValueOnce({ ...response, data: { ...snapshot, config: changed } });
      await expect(persistCustomPersona(submitted)).rejects.toMatchObject({ status: 409 });
    }
  });

  it('rejects a malformed saved revision before writing', async () => {
    const update = vi.spyOn(personasApi, 'update');
    await expect(persistCustomPersona({ ...draft, saved: { ...saved, updatedAt: NaN } })).rejects.toThrow('save point');
    expect(update).not.toHaveBeenCalled();
  });
});
