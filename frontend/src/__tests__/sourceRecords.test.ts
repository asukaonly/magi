import { afterEach, describe, expect, it, vi } from 'vitest';

import { api } from '@/api/client';
import { memoryApi } from '@/api/modules/memory';

const image = {
  event_id: 'record-1', source: 'library', connection_id: 'home',
  asset_ref: `source-object://record-1.${'a'.repeat(64)}`,
};
const row = {
  event_id: 'record-1', source: 'library', event_type: 'SOURCE_EVENT', content: 'Kyoto', timestamp: 120,
  memory_domain: 'external_activity', retention_class: 'permanent', importance_score: 0.5,
  cognition_eligible: true, correction_status: 'uncorrected', metadata_json: { source_connection_id: 'home' },
  presentation: { kind: 'photo', location: 'Kyoto', image, photo_count: 1 },
};
const params = { source: 'library', source_connection_id: 'home' };
const page = { items: [row], next_cursor: null, partial: false };
const response = (data: unknown) => ({ success: true, data, message: 'ok' });

describe('governed source records', () => {
  afterEach(() => vi.restoreAllMocks());

  it('binds every calendar page to the same timezone as the displayed dates', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue(response(page));
    const dates = { ...params, start_date: '2026-03-08', end_date: '2026-03-08' };
    const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
    await memoryApi.getSourceRecords(dates);
    await memoryApi.getSourceRecords({ ...dates, cursor: 'next-page' });
    expect(get).toHaveBeenNthCalledWith(1, '/memory/l1/source-records', { params: { ...dates, timezone } });
    expect(get).toHaveBeenNthCalledWith(2, '/memory/l1/source-records', { params: { ...dates, timezone, cursor: 'next-page' } });
  });

  it('sends account filters and accepts only event-bound locators', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue(response(page));
    await expect(memoryApi.getSourceRecords(params)).resolves.toEqual(page);
    expect(get).toHaveBeenCalledWith('/memory/l1/source-records', { params });
    get.mockResolvedValueOnce(response({ ...page, items: [] }));
    await expect(memoryApi.getSourceRecords(params)).resolves.toEqual({ ...page, items: [] });
  });

  it.each([
    { source: 'other' }, { connection_id: 'work' }, { event_id: 'record-2' },
    { asset_ref: image.asset_ref.replace('record-1', 'record-2') }, { asset_ref: 'file:///private/a.png' },
    { asset_ref: 'https://external.example.com/photo' }, { path: 'file:///a' },
  ])('retains the original without a mismatched preview %j', async (change) => {
    const presentation = { ...row.presentation, image: { ...image, ...change } };
    vi.spyOn(api, 'get').mockResolvedValue(response({ ...page, items: [{ ...row, presentation }] }));
    const { items } = await memoryApi.getSourceRecords(params);
    expect(items).toEqual([{ ...row, presentation: null }]);
  });

  it('does not revive a superseded presentation or accept a malformed one', async () => {
    vi.spyOn(api, 'get').mockResolvedValue(response({
      ...page, items: [
        { ...row, correction_status: 'later_corrected' },
        { ...row, presentation: { kind: 'music', title: 'Song', image } },
        { ...row, presentation: { kind: 'music', title: 'Song', url: 'https://untrusted.invalid' } },
      ],
    }));
    const { items } = await memoryApi.getSourceRecords(params);
    expect(items.map((item) => item.presentation)).toEqual([null, { kind: 'music', title: 'Song', image }, null]);
  });

  it('permits only explicit same-domain browser links', async () => {
    const urls = [
      'https://www.example.com/reading', 'http://example.com/', 'https://example.com@other.com/',
      'https://other.com/', 'https://user:pw@example.com/', 'https://example.com\\@other.com/',
      'file:///path', 'javascript:alert(0)',
    ];
    const rows = urls.map((open_url) => ({ ...row, presentation: { kind: 'browser', domain: 'example.com', open_url } }));
    vi.spyOn(api, 'get').mockResolvedValue(response({ ...page, items: rows }));
    const { items } = await memoryApi.getSourceRecords(params);
    expect(items[0]?.presentation).toEqual(rows[0]?.presentation);
    expect(items.slice(1).every((item) => item.presentation === null)).toBe(true);
  });

  it('rejects pages outside the requested account and records that leak raw metadata', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue(response(page));
    await expect(memoryApi.getSourceRecords({ ...params, source: 'other' })).rejects.toThrow();
    await expect(memoryApi.getSourceRecords({ ...params, source_connection_id: 'work' })).rejects.toThrow();
    get.mockResolvedValueOnce(response({ ...page, items: [{ ...row, metadata_json: { source_object_id: 'private' } }] }));
    await expect(memoryApi.getSourceRecords(params)).rejects.toThrow();
    get.mockResolvedValueOnce(response({ ...page, items: [], next_cursor: 'stuck' }));
    await expect(memoryApi.getSourceRecords(params)).rejects.toThrow();
  });
});
