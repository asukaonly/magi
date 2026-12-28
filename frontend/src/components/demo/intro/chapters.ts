import type { DemoClient } from '@/runtime/demo/client';
import type { DemoRecord } from '@/runtime/demo/contracts';

// Durations are reading time for each successive reveal, in milliseconds.
export const chapters = [
  { id: 'start', day: '2025-09-21', beats: [3900] },
  { id: 'hello', day: '2025-09-21', beats: [2300, 1900, 2100] },
  { id: 'walk', day: '2025-09-27', beats: [1800, 1200, 1200, 3900, 3100] },
  { id: 'sun', day: '2025-10-26', beats: [3400, 2800] },
  { id: 'camp', day: '2025-11-07', beats: [1800, 2700] },
  { id: 'train', day: '2025-11-24', beats: [1100, 1100, 1100, 4700, 2800] },
  { id: 'tea', day: '2025-12-03', beats: [1900, 3300, 3500] },
  { id: 'chair', day: '2025-12-06', beats: [2200, 1700, 3900] },
] as const;

export type Chapter = (typeof chapters)[number];
export const duration = (chapter: Chapter) => chapter.beats.reduce<number>((sum, beat) => sum + beat, 0);

export const windowPhotoId = '1124-1041';
const originals = [
  '0927-0920', '0927-0944', '0927-1137', '1026-1214',
  '1107-2011', '1107-2025',
  '1124-0912', '1124-1019', '1124-1035', '1124-1126', '1124-1038',
  '1110-1512', '1206-1531',
] as const;

export type Exchange = { user: string; reply: string };

// The story is read-only. Seven's lines come from the paired
// thread, not the evidence endpoint, and never enter the visit transcript.
export async function readScenes(client: Pick<DemoClient, 'thread' | 'evidence' | 'memories'>, signal: AbortSignal) {
  const [hello, books, traces, portrait] = await Promise.all([
    client.thread('hello', signal), client.thread('books', signal), client.evidence(originals, signal), client.memories(signal),
  ]);
  function exchange(messages: typeof hello.messages, thread: string, id: string): Exchange {
    const user = messages.find(row => row.id === id && row.thread === thread);
    const reply = messages.find(row => row.id === id + '.a' && row.thread === thread);
    if (user?.role !== 'user' || reply?.role !== 'assistant' || reply.reply_to !== user.id) {
      throw new Error('Missing sample conversation');
    }
    return { user: user.text, reply: reply.text };
  }
  function original<S extends DemoRecord['source']>(id: typeof originals[number], source: S) {
    const row = traces.records.find((item): item is Extract<typeof item, { source: S }> =>
      item.id === id && item.source === source);
    if (!row) throw new Error('Missing sample original');
    return row;
  }
  const september = original('0927-1137', 'photo');
  const october = original('1026-1214', 'photo');
  const december = original('1206-1531', 'photo');
  const cup = portrait.items.find(item => item.id === 'cup' && item.refs.includes('1203-1320'));
  const before = cup?.history?.find(item => item.refs.includes('0922-1423'));
  if (!cup || !before) throw new Error('Missing sample preference');
  return {
    hello: exchange(hello.messages, 'hello', '0921-2042'),
    walk: [original('0927-0920', 'browser'), original('0927-0944', 'music'), september],
    books: exchange(books.messages, 'books', '0927-1516'),
    sun: exchange(books.messages, 'books', '1026-1251'),
    // The browsing history survives both answers to the later camping question.
    camp: [original('1107-2011', 'browser'), original('1107-2025', 'browser')],
    train: [
      original('1124-0912', 'browser'), original('1124-1019', 'photo'),
      original('1124-1035', 'music'), original('1124-1126', 'photo'),
    ],
    message: original('1124-1038', 'chat'),
    tea: { before: before.text, change: original('1110-1512', 'chat'), current: cup.text },
    chair: exchange(books.messages, 'books', '1206-1604'),
    photos: { september, october, december },
  };
}

export type Scenes = Awaited<ReturnType<typeof readScenes>>;
