import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { createDemoClient, DemoError } from '@/runtime/demo/client';
import edition from '../../../demo-content/cheng/manifest.json';
import stories from '../../../demo-content/cheng/stories.json';
import dialogues from '../../../demo-content/cheng/dialogues.json';
import first from '../../../demo-content/cheng/days/01.json';
import middle from '../../../demo-content/cheng/days/02.json';
import last from '../../../demo-content/cheng/days/03.json';

const launch = { baseUrl: 'http://127.0.0.1:12345/api', sessionToken: 'a'.repeat(43) };
const revision = 'a'.repeat(32);
const song = {
  id: '1124-1035', at: '2025-11-24T10:35:00+09:00', source: 'music',
  artist: 'さユり', title: '花の塔', kind: 'latest_track_update',
};
const turn = {
  id: 'train', user: 'Which song?', origin: 'scripted',
  parts: [{ kind: 'likely', text: 'This one.', refs: [song.id] }],
};
const request = vi.fn<typeof fetch>();

beforeEach(() => { vi.stubGlobal('fetch', request.mockReset()); });
afterEach(() => { vi.unstubAllGlobals(); });

describe('dedicated offline visit', () => {
  it('checks the edition identity and offline guarantees before opening a visit', async () => {
    const client = createDemoClient(launch);
    const days = [...first, ...middle, ...last].map(({ date, records }) => ({ date, count: records.length }));
    const state = {
      revision, edition, days, stories, mode: 'offline_sample', search: 'local_keyword', answers: 'scripted',
      actions: {}, decisions: {}, transcript: [], prompts: [{ id: 'train', user: turn.user, after: null }],
    };
    request.mockResolvedValueOnce(Response.json(state));
    const sample = await client.state();
    expect(sample.days).toEqual(days);
    expect(sample.edition).not.toHaveProperty('editorial');
    expect(sample.stories).toHaveLength(stories.length);
    sample.stories.forEach(story => expect(story).not.toHaveProperty('boundary'));
    for (const change of [
      { edition: { ...edition, fictional: false } }, { answers: 'chat' }, { search: 'cloud' }, { days: [] },
      { edition: { ...edition, cast: { ...edition.cast, zh: { ...edition.cast.zh, seed: 'other' } } } },
    ]) {
      request.mockResolvedValueOnce(Response.json({ ...state, ...change }));
      await expect(client.state()).rejects.toMatchObject({ status: 502 });
    }
  });

  it('resolves the bundled dialogues against the originals in the full 90-day edition', async () => {
    const client = createDemoClient(launch);
    const days = [...first, ...middle, ...last];
    const records = new Map(days.flatMap(day => day.records.map(record => [record.id, record] as const)));
    for (const { id, user, parts } of dialogues) {
      const refs = [...new Set(parts.flatMap(part => 'refs' in part ? part.refs ?? [] : []))];
      const evidence = refs.map(ref => records.get(ref));
      request.mockResolvedValueOnce(Response.json({
        revision, turn: { id, user, parts, origin: 'scripted' }, evidence,
      }));
      const result = await client.ask(id, revision);
      expect(result.turn.id).toBe(id);
      expect(result.evidence.map(record => record.id)).toEqual(refs);
    }
    expect(request).toHaveBeenCalledTimes(dialogues.length);
  });

  it('only accepts the native loopback announcement and never a deployment profile', () => {
    for (const baseUrl of [
      'https://remote.example/api', 'http://localhost:12345/api', 'http://127.1:12345/api',
      'http://127.0.0.1:65536/api', 'http://127.0.0.1:0/api', 'http://token@127.0.0.1:12345/api',
      launch.baseUrl + '/..', launch.baseUrl + '#fragment', launch.baseUrl + '?query=x',
    ]) {
      expect(() => createDemoClient({ ...launch, baseUrl })).toThrow(DemoError);
    }
    expect(() => createDemoClient({ ...launch, sessionToken: '' })).toThrow(DemoError);
    expect(() => createDemoClient({ ...launch, profileId: 'personal' })).toThrow(DemoError);
    expect(request).not.toHaveBeenCalled();
  });

  it('keeps the token in a header and search text in a local, noncached body', async () => {
    const client = createDemoClient(launch);
    const params = { query: '花の塔', source: 'music' as const, end: '2025-11-24' };
    const data = { revision, records: [song], next_cursor: null, partial: false };
    request.mockResolvedValueOnce(Response.json(data));
    await expect(client.search(params)).resolves.toEqual(data);
    const [url, init] = request.mock.calls[0];
    expect(url).toBe(launch.baseUrl + '/demo/search');
    expect(init).toMatchObject({
      method: 'POST', body: JSON.stringify(params), credentials: 'omit', redirect: 'error',
      cache: 'no-store', referrerPolicy: 'no-referrer',
    });
    const headers = new Headers(init?.headers);
    expect(headers.get('X-Magi-Session-Token')).toBe(launch.sessionToken);
    expect(headers.get('Content-Type')).toBe('application/json');
  });

  it('does not route free text, unrelated paths, oversized reads or invalid revisions', async () => {
    const client = createDemoClient(launch);
    await expect(client.thread('../messages')).rejects.toMatchObject({ status: 422 });
    await expect(client.timeline('2025-02-30', 'day')).rejects.toMatchObject({ status: 422 });
    await expect(client.ask('Remember me?', revision)).rejects.toMatchObject({ status: 422 });
    await expect(client.reset('stale')).rejects.toMatchObject({ status: 422 });
    await expect(client.evidence(Array(101).fill(song.id))).rejects.toMatchObject({ status: 422 });
    const search = { query: 'song', session_id: 'private' };
    await expect(client.search(search)).rejects.toMatchObject({ status: 422 });
    expect(request).not.toHaveBeenCalled();
  });

  it('submits a selected dialogue by id and requires scripted turns with matching originals', async () => {
    const client = createDemoClient(launch);
    const answer = { revision, turn, evidence: [song] };
    request.mockResolvedValueOnce(Response.json(answer));
    await expect(client.ask('train', revision)).resolves.toEqual(answer);
    expect(request.mock.calls[0]).toMatchObject([
      launch.baseUrl + '/demo/ask', { method: 'POST', body: JSON.stringify({ id: 'train', revision }) },
    ]);
    for (const invalid of [
      { ...answer, turn: { ...turn, origin: 'model' } },
      { ...answer, evidence: [] },
      { ...answer, evidence: [{ ...song, id: '1124-1038' }] },
      { ...answer, evidence: [{ ...song, kind: 'play' }] },
    ]) {
      request.mockResolvedValueOnce(Response.json(invalid));
      await expect(client.ask('train', revision)).rejects.toMatchObject({ status: 502 });
    }
  });

  it('permits replies in threads but rejects them as evidence and ignores extra media fields', async () => {
    const client = createDemoClient(launch);
    const reply = {
      id: '1124-1038.a', at: song.at, source: 'chat', role: 'assistant', thread: 'trip',
      text: 'OK', reply_to: '1124-1038', refs: [song.id],
    };
    const photo = { id: '1124-1039', at: song.at, source: 'photo' };
    request
      .mockResolvedValueOnce(Response.json({ revision, messages: [reply] }))
      .mockResolvedValueOnce(Response.json({ revision, records: [reply] }))
      .mockResolvedValueOnce(Response.json({ revision, records: [song] }))
      .mockResolvedValueOnce(Response.json({ revision, records: [{ ...photo, shot: 'hidden' }] }));
    await expect(client.thread('trip')).resolves.toEqual({ revision, messages: [reply] });
    await expect(client.evidence([song.id])).rejects.toMatchObject({ status: 502 });
    await expect(client.evidence([photo.id])).rejects.toMatchObject({ status: 502 });
    await expect(client.evidence([photo.id, photo.id])).resolves.toEqual({ revision, records: [photo] });
  });

  it('neither renews a rejected visit nor retries a conflicting or failed mutation', async () => {
    const client = createDemoClient(launch);
    request
      .mockResolvedValueOnce(Response.json({ error_code: 'client_auth_required' }, { status: 401 }))
      .mockResolvedValueOnce(Response.json({ detail: 'private' }, { status: 409 }))
      .mockRejectedValueOnce(new Error('private transport error'));
    await expect(client.state()).rejects.toMatchObject({ status: 401 });
    await expect(client.decide('pin', 'accepted', revision)).rejects.toMatchObject({
      status: 409, message: 'Demo request failed',
    });
    await expect(client.reset(revision)).rejects.toMatchObject({ status: 0, message: 'Demo request failed' });
    expect(request).toHaveBeenCalledTimes(3);
    expect(request.mock.calls.map(([url]) => url)).toEqual(
      ['state', 'decide', 'reset'].map(path => launch.baseUrl + '/demo/' + path),
    );
  });

  it('invalidates a late body on caller cancellation without cancelling the entire visit', async () => {
    const client = createDemoClient(launch);
    const read = new AbortController();
    const response = Response.json({ revision, records: [song] });
    const json = response.json.bind(response);
    vi.spyOn(response, 'json').mockImplementation(async () => {
      read.abort();
      return json();
    });
    request.mockResolvedValueOnce(response).mockResolvedValueOnce(Response.json({ revision, records: [song] }));
    await expect(client.evidence([song.id], read.signal)).rejects.toMatchObject({ name: 'AbortError' });
    await expect(client.evidence([song.id])).resolves.toMatchObject({ records: [song] });
  });

  it('disposes only its own pending request and never sends using a dead visit', async () => {
    const first = createDemoClient(launch);
    const secondToken = 'b'.repeat(43);
    const second = createDemoClient({ baseUrl: 'http://127.0.0.1:54321/api', sessionToken: secondToken });
    request.mockImplementationOnce(async () => {
      first.dispose();
      return Response.json({ revision, records: [song] });
    }).mockResolvedValueOnce(Response.json({ revision, records: [song] }));
    await expect(first.evidence([song.id])).rejects.toMatchObject({ name: 'AbortError' });
    expect(request.mock.calls[0][1]?.signal?.aborted).toBe(true);
    await expect(first.state()).rejects.toMatchObject({ name: 'AbortError' });
    await expect(second.evidence([song.id])).resolves.toMatchObject({ records: [song] });
    expect(request).toHaveBeenCalledTimes(2);
    expect(new Headers(request.mock.calls[1][1]?.headers).get('X-Magi-Session-Token')).toBe(secondToken);
    expect(launch.sessionToken).toBe('a'.repeat(43));
  });
});
