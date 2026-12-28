import { StrictMode } from 'react';
import { act, cleanup, fireEvent, render, renderHook, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { OpeningStory } from '@/components/demo/intro/OpeningStory';
import { chapters, duration, readScenes, windowPhotoId } from '@/components/demo/intro/chapters';
import { useStoryClock } from '@/components/demo/intro/useStoryClock';
import type { DemoClient } from '@/runtime/demo/client';
import { demoResponses } from '@/runtime/demo/contracts';
import first from '../../../demo-content/cheng/days/01.json';
import second from '../../../demo-content/cheng/days/02.json';
import third from '../../../demo-content/cheng/days/03.json';
import turns from '../../../demo-content/cheng/turns.json';
import memories from '../../../demo-content/cheng/memories.json';
import dialogues from '../../../demo-content/cheng/dialogues.json';

const reduced = vi.hoisted(() => vi.fn(() => false));
vi.mock('framer-motion', async importOriginal => ({
  ...await importOriginal<typeof import('framer-motion')>(), useReducedMotion: reduced,
}));

const revision = 'a'.repeat(32);
const days = [...first, ...second, ...third];
const rows = days.flatMap<{ id: string; source: string; thread?: string; at: string }>(day => day.records);
function visit() {
  const client: DemoClient = {
    ask: vi.fn(), state: vi.fn(), search: vi.fn(), timeline: vi.fn(), experiences: vi.fn(),
    decide: vi.fn(), reset: vi.fn(), dispose: vi.fn(),
    memories: vi.fn(async () => demoResponses.memories.parse({
      revision, items: memories, origin: 'curated', entities: [], recaps: [],
    })),
    thread: vi.fn(async (id: string) => demoResponses.thread.parse({
      revision, messages: rows.filter(row => row.thread === id)
        .map(row => ({ ...row, refs: turns.find(turn => turn.reply === row.id)?.refs })),
    })),
    evidence: vi.fn(async (ids: readonly string[]) => demoResponses.evidence.parse({
      revision, records: ids.map(id => rows.find(item => item.id === id)),
    })),
  };
  const finish = vi.fn();
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  const screenFor = (suspended = false) => <StrictMode>
    <QueryClientProvider client={cache}>
      <OpeningStory client={client} revision={revision} suspended={suspended} onFinish={finish} />
    </QueryClientProvider>
  </StrictMode>;
  return { client, screenFor, finish };
}

const button = (name: string) => screen.getByRole('button', { name });
beforeEach(async () => { await i18n.changeLanguage('zh-CN'); });
afterEach(() => { cleanup(); reduced.mockReturnValue(false); vi.useRealTimers(); vi.restoreAllMocks(); });

it('keeps the rehearsal tied to the same photos, conversation pairs, preference and four song originals', async () => {
  const { client } = visit();
  const scenes = await readScenes(client, new AbortController().signal);
  const parts = dialogues.find(t => t.id === 'train')?.parts ?? [];
  const refs = new Set(parts.flatMap(part => 'refs' in part ? part.refs : []));
  expect(scenes.train.map(r => r.id)).toEqual([...refs]);
  expect(scenes.message.id).toBe('1124-1038');
  expect(rows.find(row => row.id === windowPhotoId)).toMatchObject({ source: 'photo', at: '2025-11-24T10:41:00+09:00' });
  expect(scenes.tea.current).toBe(memories.find(m => m.id === 'cup')?.text);
  expect(Object.values(scenes.photos).map(photo => photo.id)).toEqual(['0927-1137', '1026-1214', '1206-1531']);
  expect(scenes.chair.reply).toContain('那只白猫');
  expect(scenes.books.reply).toContain('房客');
  const camping = memories.find(item => item.id === 'camp')!;
  expect(camping.state).toBe('pending');
  expect(scenes.camp.map(row => row.id)).toEqual(camping.refs.filter(id => id.startsWith('1107-')));
  expect(client.evidence).toHaveBeenCalledOnce();
  const unpaired = await client.thread('hello');
  vi.mocked(client.thread).mockResolvedValueOnce({ ...unpaired, messages: unpaired.messages.filter(m => m.id !== '0921-2042.a') });
  await expect(readScenes(client, new AbortController().signal)).rejects.toThrow('Missing sample conversation');
});

it('reads the same traces after the reader has answered the camping question', async () => {
  const { client } = visit();
  const signal = new AbortController().signal;
  const before = await readScenes(client, signal);
  const portrait = await client.memories(signal);
  vi.mocked(client.memories).mockResolvedValue({ ...portrait, items: portrait.items.filter(item => item.id !== 'camp') });
  expect(await readScenes(client, signal)).toEqual(before);
  const [ids] = vi.mocked(client.evidence).mock.calls[0];
  const originals = await client.evidence(ids, signal);
  vi.mocked(client.evidence).mockResolvedValueOnce({
    ...originals, records: originals.records.filter(row => row.id !== '1107-2025'),
  });
  await expect(readScenes(client, signal)).rejects.toThrow('Missing sample original');
  expect(client.ask).not.toHaveBeenCalled();
  expect(client.decide).not.toHaveBeenCalled();
});

it('starts reduced-motion visits in manual mode, reveals full scenes and keeps the song a question', async () => {
  reduced.mockReturnValue(true);
  const { client, screenFor, finish } = visit();
  render(screenFor());
  expect(button('播放')).toBeVisible();
  expect(screen.getByRole('main')).toHaveFocus();
  fireEvent.keyDown(screen.getByRole('main'), { key: 'ArrowRight' });
  expect(await screen.findByText(/小澄，晚上好/)).toBeVisible();
  for (const chapter of chapters.slice(2)) {
    fireEvent.click(button('下一幕'));
    expect(screen.getByRole('heading')).toHaveTextContent(i18n.t('intro.scenes.' + chapter.id, { ns: 'demo' }));
    expect(screen.queryByText(/花の塔/)).toBeNull();
    if (chapter.id === 'walk') {
      expect(screen.getByText(/拱宸桥西/)).toBeVisible();
      expect(screen.getByText(/房客/)).toBeVisible();
      expect(screen.getAllByRole('img')).toHaveLength(1);
    }
    if (chapter.id === 'camp') {
      expect(screen.getByText('20:11')).toHaveAttribute('datetime', '2025-11-07T20:11:00+08:00');
      expect(screen.getByText(/租帐篷带不带防潮垫和地钉/)).toBeVisible();
      expect(screen.queryByText(/阿禾|喜欢露营|买了|预订/)).toBeNull();
      expect(screen.queryByRole('img')).toBeNull();
    }
    if (chapter.id === 'train') expect(screen.getByText(/日语歌副歌一起/)).toBeVisible();
    if (chapter.id === 'tea') {
      expect(screen.getByText('你早上在家手冲咖啡，下午在公司泡茶。')).toBeVisible();
      expect(screen.getByText('11月10日')).toHaveAttribute('datetime', '2025-11-10T15:12:00+08:00');
      expect(screen.getByText('12月3日')).toHaveAttribute('datetime', '2025-12-03');
    }
  }
  expect(screen.getByText(/那只白猫？/)).toBeVisible();
  expect(screen.getAllByRole('img')).toHaveLength(3);
  fireEvent.click(button('上一幕'));
  fireEvent.click(button('第一次和七号聊天'));
  expect(screen.getByText(/小澄，晚上好/)).toBeVisible();
  fireEvent.click(button('跳到今天'));
  expect(finish).toHaveBeenCalledExactlyOnceWith(false);
  expect(client.ask).not.toHaveBeenCalled();
  expect(client.decide).not.toHaveBeenCalled();
  expect(client.evidence).toHaveBeenCalledOnce();
});

it('lets readers pause by clicking the scene and clears stale reveals on replay', async () => {
  const { screenFor } = visit();
  render(screenFor());
  const player = screen.getByRole('main');
  fireEvent.click(screen.getByRole('heading'));
  expect(button('播放')).toBeVisible();
  fireEvent.keyDown(player, { key: ' ', repeat: true });
  expect(button('播放')).toBeVisible();
  const next = button('下一幕');
  next.focus();
  fireEvent.click(next, { detail: 1 });
  expect(player).toHaveFocus();
  const reply = await screen.findByText(/小澄，晚上好/);
  expect(reply.closest('[aria-hidden]')).toHaveAttribute('aria-hidden', 'false');
  fireEvent.keyDown(player, { key: ' ' });
  expect(button('暂停')).toBeVisible();
  const chapter = button('第一次和七号聊天');
  chapter.focus();
  fireEvent.keyDown(chapter, { key: ' ' });
  fireEvent.click(chapter);
  expect(chapter).toHaveFocus();
  expect(button('暂停')).toBeVisible();
  expect(reply).not.toBeInTheDocument();
  expect(screen.getByText(/小澄，晚上好/).closest('[aria-hidden]')).toHaveAttribute('aria-hidden', 'true');
  fireEvent.click(screen.getByRole('heading'));
  expect(button('播放')).toBeVisible();
});

it('resumes a page opened while paused with the full reading time and restarts an active scene', () => {
  vi.useFakeTimers();
  const finish = vi.fn();
  const { result } = renderHook(() => useStoryClock(true, false, finish), { wrapper: StrictMode });
  const tick = (ms: number) => act(() => vi.advanceTimersByTime(ms));
  act(() => result.current.toggle());
  act(() => result.current.seek(1));
  const { replay } = result.current;
  tick(30000);
  expect(result.current.beat).toBe(chapters[1].beats.length - 1);
  act(() => result.current.toggle());
  tick(duration(chapters[1]) - 1);
  expect(result.current).toMatchObject({ index: 1, beat: chapters[1].beats.length - 1 });
  tick(1);
  expect(result.current).toMatchObject({ index: 2, beat: 0 });
  tick(chapters[2].beats[0]);
  expect(result.current.beat).toBe(1);
  act(() => result.current.seek(2));
  expect(result.current).toMatchObject({ index: 2, beat: 0, replay: replay + 1 });
  expect(finish).not.toHaveBeenCalled();
});

it('can skip a failed read or retry without a mutation', async () => {
  const { client, screenFor, finish } = visit();
  vi.mocked(client.evidence).mockRejectedValueOnce(new Error('Offline'));
  render(screenFor());
  fireEvent.click(button('下一幕'));
  fireEvent.click(await screen.findByRole('button', { name: '重试' }));
  expect(await screen.findByText(/你好七号/)).toBeVisible();
  expect(button('暂停')).toBeVisible();
  fireEvent.click(button('跳到今天'));
  expect(finish).toHaveBeenCalledOnce();
  expect(client.ask).not.toHaveBeenCalled();
});

it('preserves the remaining reading time while paused, hidden, awaiting records or confirming setup', () => {
  vi.useFakeTimers();
  const finish = vi.fn();
  const clock = renderHook(({ ready, suspended }) => useStoryClock(ready, suspended, finish),
    { initialProps: { ready: false, suspended: false }, wrapper: StrictMode });
  const tick = (ms: number) => act(() => vi.advanceTimersByTime(ms));
  tick(1600);
  act(() => clock.result.current.toggle());
  tick(50000);
  act(() => clock.result.current.toggle());
  tick(duration(chapters[0]) - 1601);
  expect(clock.result.current.index).toBe(0);
  tick(1);
  tick(100000);
  expect(clock.result.current.index).toBe(1);
  clock.rerender({ ready: true, suspended: false });
  tick(600);
  clock.rerender({ ready: true, suspended: true });
  tick(50000);
  clock.rerender({ ready: true, suspended: false });
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
  fireEvent(document, new Event('visibilitychange'));
  tick(50000);
  hidden.mockReturnValue(false);
  fireEvent(document, new Event('visibilitychange'));
  tick(chapters[1].beats[0] - 601);
  expect(clock.result.current.beat).toBe(0);
  tick(1);
  expect(clock.result.current.beat).toBe(1);
  expect(finish).not.toHaveBeenCalled();
  for (const [index, chapter] of chapters.entries()) {
    if (index < 1) continue;
    for (const beat of chapter.beats.slice(index === 1 ? 1 : 0)) tick(beat);
  }
  expect(finish).toHaveBeenCalledExactlyOnceWith();
  const total = chapters.reduce((ms, chapter) => ms + duration(chapter), 0);
  expect(total).toBeGreaterThanOrEqual(45000);
  expect(total).toBeLessThanOrEqual(60000);
  clock.unmount();
  tick(100000);
  expect(finish).toHaveBeenCalledOnce();
});
