import { StrictMode, useState } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { demoResponses, type DemoScale } from '@/runtime/demo/contracts';
import type { DemoClient } from '@/runtime/demo/client';
import { DemoTimeline } from '@/components/demo/DemoTimeline';
import { DemoChat } from '@/components/demo/DemoChat';
import { DemoWorkspace } from '@/components/demo/DemoWorkspace';
import { PreAppWindowFrame } from '@/components/layout/PreAppWindowFrame';
import { DemoSourceDetail } from '@/components/demo/DemoSourceDetail';
import { DemoSearch } from '@/components/demo/DemoSearch';
import { DemoExperiences } from '@/components/demo/DemoExperiences';
import { DemoMemories, DemoMemoryNavigation } from '@/components/demo/DemoMemories';
import type { MemorySection } from '@/components/demo/memoryNavigation';
import type { ReaderProps } from '@/components/demo/visit';
import manifest from '../../../demo-content/cheng/manifest.json';
import stories from '../../../demo-content/cheng/stories.json';
import { experiences } from './fixtures/demoExperiences';
import recaps from '../../../demo-content/cheng/recaps.json';
import records from '../../../demo-content/cheng/days/03.json';
import turns from '../../../demo-content/cheng/turns.json';
import memories from '../../../demo-content/cheng/memories.json';
import dialogues from '../../../demo-content/cheng/dialogues.json';

const reducedMotion = vi.hoisted(() => vi.fn(() => false));
vi.mock('framer-motion', async importOriginal => ({
  ...await importOriginal<typeof import('framer-motion')>(), useReducedMotion: reducedMotion,
}));

const revision = 'a'.repeat(32);
const day = '2025-11-24';
const first = manifest.begins;
const last = manifest.as_of.slice(0, 10);
const collection = demoResponses.experiences.parse({ revision, ...experiences });
const state = demoResponses.state.parse({
  revision, edition: manifest, stories, mode: 'offline_sample', answers: 'scripted', search: 'local_keyword',
  days: Array.from({ length: 90 }, (_, i) => ({
    date: new Date(Date.parse(first) + i * 86400000).toISOString().slice(0, 10), count: 0,
  })),
  transcript: [], prompts: [], decisions: {},
  actions: { pin: [{ to: 'accepted' }, { to: 'dismissed' }], tower: [{ to: 'accepted' }, { to: 'dismissed' }] },
});
const trainState = demoResponses.state.parse({
  ...state, transcript: [{ ...dialogues.find(row => row.id === 'train'), origin: 'scripted' }],
});

function timeline(date: string, scale: DemoScale) {
  const rows = records.find(row => row.date === date)?.records ?? [];
  const start = Date.parse(`${first}T00:00:00+08:00`) / 1000;
  return demoResponses.timeline.parse({
    revision, date, scale, recaps: [],
    records: rows.map(row => ({ ...row, refs: turns.find(turn => turn.reply === row.id)?.refs })),
    viewport: {
      viewport: { timezone: 'Asia/Shanghai', scale, start, end: start + 86400 },
      summary: { event_count: rows.length }, clusters: [], source_mix: [],
      period_review: scale === 'day' ? undefined : {
        reading: { stories: [] },
        periods: [{
          start, end: start + 86400, target_start: start - 6 * 86400, event_count: 1,
          scale: scale === 'month' ? 'week' : 'day', source_types: ['browser', 'music'],
          summary: '搜索「换鞋跟」 · 太聪明',
        }],
      },
    },
  });
}

function visit() {
  const query = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } });
  const client: DemoClient = {
    state: vi.fn(), thread: vi.fn(), search: vi.fn(), ask: vi.fn(),
    memories: vi.fn().mockResolvedValue(demoResponses.memories.parse({
      revision, origin: 'curated', items: [], entities: [], recaps,
    })),
    decide: vi.fn(), reset: vi.fn(), dispose: vi.fn(),
    timeline: vi.fn(async (date, scale) => timeline(date, scale)),
    experiences: vi.fn().mockResolvedValue(collection),
    evidence: vi.fn(async (ids: readonly string[]) => demoResponses.evidence.parse({
      revision, records: records.flatMap<{ id: string }>(row => row.records).filter(row => ids.includes(row.id)),
    })),
  };
  const props: ReaderProps = {
    client, state, busy: false, goFriday: vi.fn(), goStory: vi.fn(), goDay: vi.fn(), goExperience: vi.fn(),
    openEvidence: vi.fn(), openThread: vi.fn(), ask: vi.fn(), decide: vi.fn(),
  };
  const show = (content: React.ReactNode) => <QueryClientProvider client={query}>{content}</QueryClientProvider>;
  return { props, show };
}

function CalendarView({ day, ...props }: ReaderProps & { day: string; recordId?: string }) {
  const [period, setPeriod] = useState<{ day: string; scale?: DemoScale; readChapters?: boolean }>({ day });
  return <DemoTimeline {...props} {...period} onPeriodChange={setPeriod} />;
}

beforeEach(async () => { await i18n.changeLanguage('zh-CN'); });

it('guides a reader through existing pages without requiring a memory decision or replaying a turn', async ({ onTestFinished }) => {
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
  onTestFinished(() => { vi.unstubAllGlobals(); });
  const { props: { client }, show } = visit();
  const read = demoResponses.state.parse({
    ...trainState,
    transcript: [...trainState.transcript, { ...dialogues.find(row => row.id === 'weekend'), origin: 'scripted' }],
    actions: { camp: [{ to: 'clarified' }, { to: 'dismissed' }] },
  });
  vi.mocked(client.memories).mockResolvedValue(demoResponses.memories.parse({
    revision, origin: 'curated', items: memories, entities: [], recaps,
  }));
  const click = async (name: string) => fireEvent.click(await screen.findByRole('button', { name }));
  render(show(<PreAppWindowFrame>
    <DemoWorkspace session={{ client, state: read }} onExit={vi.fn()} restart={vi.fn()} />
  </PreAppWindowFrame>));
  expect(screen.queryByRole('note')).toBeNull();
  fireEvent.keyDown(screen.getByRole('button', { name: '更多操作' }), { key: 'Enter' });
  fireEvent.click(await screen.findByRole('menuitem', { name: '打开体验提示' }));
  expect(await screen.findByRole('note', { name: '体验提示' })).toBeVisible();
  const toggle = screen.getByRole('button', { name: i18n.t('chat.recalledMemories.summary', { ns: 'app', count: 4 }) });
  toggle.focus();
  fireEvent.click(toggle);
  expect(toggle).toHaveFocus();
  await click('去时间线看 11 月 24 日');
  expect(await screen.findByRole('button', { name: '21:16 的手记' })).toBeVisible();
  await click('25 天后，回到周五晚上');
  await click('去经历里翻翻三张照片');
  await click('去记忆里看看下午那杯咖啡');
  expect(await screen.findByText(memories.find(item => item.id === 'cup')!.history![0].text)).toBeVisible();
  await click('七号有件事想问问你');
  await click('先不答，去看看来源');
  await click('回到对话，自己逛逛');
  expect(await screen.findByText('花の塔 · さユり')).toBeVisible();
  expect(screen.queryByRole('note', { name: '体验提示' })).toBeNull();
  expect(client.ask).not.toHaveBeenCalled();
  expect(client.decide).not.toHaveBeenCalled();
  expect(client.reset).not.toHaveBeenCalled();
});

it.for([
  { decision: 'clarified', turns: ['help', 'camp-again', 'borrow'] },
  { decision: 'dismissed', turns: ['reject', 'erase'] },
])('keeps hints after follow-ups until destinations load ($decision)', async ({ decision, turns }, { onTestFinished }) => {
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
  onTestFinished(() => { vi.unstubAllGlobals(); });
  const { props: { client }, show } = visit();
  const read = demoResponses.state.parse({
    ...state,
    decisions: { camp: decision },
    transcript: ['train', 'count', 'weekend', 'plan', ...turns].map(id => ({
      ...dialogues.find(row => row.id === id), origin: 'scripted',
    })),
  });
  render(show(<PreAppWindowFrame>
    <DemoWorkspace session={{ client, state: read }} onExit={vi.fn()} restart={vi.fn()} />
  </PreAppWindowFrame>));
  const click = async (name: string) => fireEvent.click(await screen.findByRole('button', { name }));
  const switchChat = (name: string) => fireEvent.click(within(screen.getByRole('complementary')).getByRole('button', { name }));
  const enable = async () => {
    fireEvent.keyDown(screen.getByRole('button', { name: '更多操作' }), { key: 'Enter' });
    fireEvent.click(await screen.findByRole('menuitem', { name: '打开体验提示' }));
  };
  await enable();
  vi.mocked(client.timeline).mockRejectedValueOnce(new Error('Unavailable'));
  await click('看看那天的时间线');
  expect(await screen.findByRole('button', { name: '重试' })).toBeVisible();
  await click('返回上一页');
  await click('看看那天的时间线');
  expect(await screen.findByText('21:16 的手记')).toBeVisible();
  await click('返回上一页');
  expect(screen.queryByRole('note')).toBeNull();
  switchChat('周五下班后');
  expect(screen.queryByText('去那家书店看看')).toBeNull();
  await click('去经历里翻翻三张照片');
  expect(await screen.findByText('去记忆里看看下午那杯咖啡')).toBeVisible();
  await click('返回上一页');
  expect(screen.queryByRole('note')).toBeNull();
  switchChat('露营装备');
  await click('关闭体验提示');
  switchChat('周五下班后');
  switchChat('露营装备');
  expect(screen.queryByRole('note')).toBeNull();
  await enable();
  await click('看看记录从哪儿来');
  expect(await screen.findByText('回到对话，自己逛逛')).toBeVisible();
  await click('返回上一页');
  expect(screen.queryByRole('note')).toBeNull();
  expect(client.ask).not.toHaveBeenCalled();
  expect(client.decide).not.toHaveBeenCalled();
});

it.for([false, true])('keeps a detour before the train question and honors setup context (draft: %s)', async (draft, { onTestFinished }) => {
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
  onTestFinished(() => { vi.unstubAllGlobals(); });
  const { props: { client }, show } = visit();
  const exit = vi.fn();
  const read = demoResponses.state.parse({
    ...state, decisions: { camp: 'dismissed' },
    transcript: ['reject', 'erase'].map(id => ({ ...dialogues.find(row => row.id === id), origin: 'scripted' })),
    prompts: [{ id: 'train', user: trainState.transcript[0].user, after: null }],
  });
  render(show(<PreAppWindowFrame>
    <DemoWorkspace session={{ client, state: read }} returnToSetup={draft} onExit={exit} restart={vi.fn()} />
  </PreAppWindowFrame>));
  const click = async (name: string) => fireEvent.click(await screen.findByRole('button', { name }));
  await click('露营装备');
  fireEvent.keyDown(screen.getByRole('button', { name: '更多操作' }), { key: 'Enter' });
  fireEvent.click(await screen.findByRole('menuitem', { name: '打开体验提示' }));
  await click('看看记录从哪儿来');
  await click(draft ? '继续刚才的配置' : '开始配置');
  if (draft) {
    const confirm = await screen.findByRole('dialog');
    expect(exit).not.toHaveBeenCalled();
    fireEvent.keyDown(confirm, { key: 'Escape' });
    expect(exit).not.toHaveBeenCalled();
  } else {
    expect(exit).toHaveBeenCalledExactlyOnceWith('location');
  }
  await click('回到对话，自己逛逛');
  expect(screen.getByText(dialogues.find(row => row.id === 'erase')!.user)).toBeVisible();
  expect(screen.queryByRole('note')).toBeNull();
  expect(client.ask).not.toHaveBeenCalled();
  expect(client.decide).not.toHaveBeenCalled();
});

it.each([false, true])('reveals the opening only once, with reduced motion set to %s', reduced => {
  const { props, show } = visit();
  const [train] = trainState.transcript;
  const count = dialogues.find(item => item.id === 'count')!;
  const first = { ...state, prompts: [{ id: train.id, user: train.user, after: null }] };
  const result = { ...trainState, prompts: [{ id: count.id, user: count.user, after: train.id }] };
  const chat = (data: ReaderProps['state']) => show(<StrictMode>
    <DemoChat {...props} state={data} opening storyId="sky" goMemory={vi.fn()} find={vi.fn()} />
  </StrictMode>);
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
  reducedMotion.mockReturnValue(reduced);
  vi.useFakeTimers();
  try {
    const view = render(chat(first));
    view.rerender(chat(result));
    expect(props.ask).toHaveBeenCalledExactlyOnceWith('train');
    if (!reduced) {
      expect(screen.queryByText(train.user)).toBeNull();
      expect(screen.queryByRole('textbox')).toBeNull();
      const skip = screen.getByRole('button', { name: '跳过演示' });
      act(() => vi.advanceTimersByTime(400));
      expect(screen.getByText(/^上回/)).toHaveAttribute('aria-hidden', 'true');
      expect(screen.queryByText(train.user)).toBeNull();
      act(() => vi.advanceTimersByTime(320));
      expect(screen.getByText(train.user)).toBeVisible();
      expect(screen.queryByText(train.parts[0].text)).toBeNull();
      expect(screen.getByRole('status')).toHaveTextContent('七号正在回复');
      act(() => vi.advanceTimersByTime(950));
      expect(screen.queryByRole('article')).toBeNull();
      act(() => vi.advanceTimersByTime(50));
      act(() => vi.advanceTimersByTime(180));
      expect(screen.getByRole('article')).toHaveAttribute('aria-busy', 'true');
      expect(screen.getByText(/^我猜/).parentElement).toHaveAttribute('aria-hidden', 'true');
      expect(screen.queryByText(train.parts[0].text)).toBeNull();
      act(() => vi.advanceTimersByTime(500));
      expect(screen.getByText(train.parts[0].text)).toBeVisible();
      expect(screen.queryByText(train.parts[1].text)).toBeNull();
      act(() => vi.advanceTimersByTime(1200));
      expect(screen.queryByText(train.parts[1].text)).toBeNull();
      expect(screen.queryByRole('button', { name: '4 条记忆引用' })).toBeNull();
      expect(screen.queryByText(count.user)).toBeNull();
      expect(skip).not.toHaveFocus();
      act(() => vi.advanceTimersByTime(1600));
    }
    expect(screen.queryByText('跳过演示')).toBeNull();
    expect(screen.getByText(train.parts[1].text)).toBeVisible();
    expect(screen.getByRole('button', { name: '4 条记忆引用' })).toHaveAttribute('aria-expanded', 'false');
    expect(screen.queryByText('去时间线看 11 月 24 日')).toBeNull();
    const followUp = screen.getByRole('button', { name: count.user });
    expect(followUp.closest('article')).toBeNull();
    expect(props.ask).toHaveBeenCalledTimes(1);
    followUp.focus();
    fireEvent.click(followUp);
    expect(props.ask).toHaveBeenLastCalledWith('count');
    const next = demoResponses.state.parse({
      ...result, transcript: [train, { ...count, origin: 'scripted' }], prompts: [],
    });
    view.rerender(chat(next));
    if (!reduced) {
      const showReply = screen.getByRole('button', { name: '直接看回复' });
      expect(showReply).toHaveFocus();
      act(() => vi.advanceTimersByTime(900));
      expect(screen.getAllByRole('article')).toHaveLength(1);
      act(() => vi.advanceTimersByTime(100));
      act(() => vi.advanceTimersByTime(300));
      expect(screen.getAllByRole('article')[1]).toHaveAttribute('aria-busy', 'true');
      expect(screen.queryByText(count.parts[0].text)).toBeNull();
      fireEvent.click(showReply);
      act(() => vi.advanceTimersByTime(5000));
    }
    expect(screen.queryByText('直接看回复')).toBeNull();
    expect(screen.getByText(count.parts[1].text).parentElement).toHaveFocus();
    expect(screen.getAllByRole('article')).toHaveLength(2);
    expect(props.ask).toHaveBeenCalledTimes(2);
    expect(props.client.search).not.toHaveBeenCalled();
    view.unmount();
  } finally {
    vi.useRealTimers();
    reducedMotion.mockReturnValue(false);
    vi.unstubAllGlobals();
  }
});

it('waits for the authoritative turn after a skip and releases a failed request without resending it', () => {
  const { props, show } = visit();
  const [train] = trainState.transcript;
  const first = { ...state, prompts: [{ id: train.id, user: train.user, after: null }] };
  const chat = (data: ReaderProps['state'], busy: boolean) => show(
    <DemoChat {...props} state={data} busy={busy} opening storyId="sky" goMemory={vi.fn()} find={vi.fn()} />,
  );
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
  vi.useFakeTimers();
  try {
    const view = render(chat(first, false));
    view.rerender(chat(first, true));
    act(() => vi.advanceTimersByTime(7000));
    expect(screen.queryByRole('article')).toBeNull();
    expect(screen.getByText(train.user)).toBeVisible();
    fireEvent.click(screen.getByText('跳过演示'));
    expect(screen.getByRole('status')).toHaveTextContent('七号正在回复');
    expect(screen.queryByRole('button', { name: train.user })).toBeNull();
    view.rerender(chat({ ...first, transcript: [] }, false));
    expect(screen.queryByRole('status')).toBeNull();
    expect(props.ask).toHaveBeenCalledOnce();
    fireEvent.click(screen.getByRole('button', { name: '发送' }));
    view.rerender(chat(trainState, false));
    expect(props.ask).toHaveBeenCalledTimes(2);
    fireEvent.click(screen.getByText('直接看回复'));
    expect(screen.getByText(train.parts[1].text)).toBeVisible();
    view.unmount();
  } finally {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  }
});

it('explains the song using only its sources, then shows all manifest counts without connecting anything', async () => {
  const { props, show } = visit();
  vi.stubGlobal('ResizeObserver', class { observe() {} disconnect() {} });
  try {
    const find = vi.fn();
    render(show(<DemoChat {...props} state={trainState} storyId="sky" goMemory={vi.fn()} find={find} />));
    expect(props.client.evidence).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '4 条记忆引用' }));
    fireEvent.click(await screen.findByRole('button', { name: '去时间线看 11 月 24 日' }));
    expect(props.goDay).toHaveBeenCalledWith(day, '1124-1035');
    fireEvent.click(screen.getByRole('button', { name: '查这首歌的记录' }));
    expect(find).toHaveBeenCalledWith('花の塔', 'music');
    expect(props.ask).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: '这些记录是怎么留下来的？' }));
    const sheet = within(screen.getByRole('dialog'));
    expect(sheet.getByText(/配图仅作示意。示例离线运行，不会读取你的照片、应用或文件/)).toBeVisible();
    expect(sheet.getByText(/查看照片内容还需要单独授权/)).toBeVisible();
    expect(sheet.getByText(/已经同步的记录需要单独删除/)).toBeVisible();
    expect(sheet.getByText(/云端模型/)).toBeVisible();
    expect(sheet.getAllByRole('term').map(item => item.textContent)).toEqual(['浏览记录', '照片', '音乐']);
    fireEvent.click(sheet.getByRole('button', { name: '查看全部来源' }));
    for (const [kind, count] of Object.entries(manifest.sources)) {
      expect(sheet.getByText(kind === 'chat' ? `${count} 条消息` : `${count} 条`)).toBeVisible();
    }
    expect(sheet.getByText(/回复只用来还原当时的对话/)).toBeVisible();
    fireEvent.click(sheet.getByRole('button', { name: '收起全部来源' }));
    expect(sheet.queryByText('手记')).toBeNull();
    expect(props.client.evidence).toHaveBeenCalledOnce();
    expect(props.client.state).not.toHaveBeenCalled();
    expect(props.client.search).not.toHaveBeenCalled();
  } finally {
    vi.unstubAllGlobals();
  }
});

it('keeps the song answer evidence distinct from nearby highlights and their chapter sources', async () => {
  const { props, show } = visit();
  render(show(<CalendarView {...props} state={trainState} day={day} recordId="1124-1035" />));
  expect(await screen.findByText('当天精选 · 2 个片段')).toBeVisible();
  expect(screen.getByText('京都府·车厢内')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '找歌用到的 4 条记录' }));
  expect(props.openEvidence).toHaveBeenCalledWith(['1124-0912', '1124-1019', '1124-1035', '1124-1126'], '找歌用到的 4 条记录');
  fireEvent.click(screen.getByRole('button', { name: '21:16 的手记' }));
  expect(props.openEvidence).toHaveBeenLastCalledWith(['1124-2116'], '21:16 的手记');
  expect(props.goFriday).not.toHaveBeenCalled();
  fireEvent.click(screen.getAllByText('整章依据 · 4 条')[0]);
  expect(props.openEvidence).toHaveBeenLastCalledWith(['1124-1035', '1124-1038', '1124-1041', '1124-1126'], '「去宇治的电车」整章依据');
  fireEvent.click(screen.getByText('查看全天'));
  expect(screen.queryByText(/当天精选/)).toBeNull();
  expect(screen.getAllByRole('listitem')).toHaveLength(28);
});

it('surfaces a genuine review, keeps the clarification outside the profile and lets the reader ask again', async () => {
  const { props, show } = visit();
  const followUp = dialogues.find(row => row.id === 'camp-again')!;
  const updated = { ...state, revision: 'b'.repeat(32), decisions: { camp: 'clarified' },
    prompts: [{ id: followUp.id, user: followUp.user, after: 'help' }] };
  vi.mocked(props.client.memories)
    .mockResolvedValueOnce(demoResponses.memories.parse({ revision, origin: 'curated', items: memories, entities: [], recaps: [] }))
    .mockResolvedValueOnce(demoResponses.memories.parse({
      revision: updated.revision, origin: 'curated', items: memories.filter(item => item.id !== 'camp'), entities: [], recaps: [],
    }));
  function Profile({ state }: Pick<ReaderProps, 'state'>) {
    const [section, setSection] = useState<MemorySection>('portrait');
    return <>
      <DemoMemoryNavigation section={section} pendingCount={state.actions.camp?.length ? 1 : 0} onSectionChange={setSection} onSearch={vi.fn()} />
      <DemoMemories {...props} state={state} section={section} browse={vi.fn()} onSectionChange={setSection} />
    </>;
  }
  const view = render(show(<Profile state={{ ...state, actions: { camp: [{ to: 'clarified' }] } }} />));
  fireEvent.click(await screen.findByRole('button', { name: '七号有件事想问问你' }));
  expect(screen.getByRole('button', { name: '待确认' })).toHaveAttribute('aria-current', 'page');
  expect(screen.queryByText('这条猜错了')).toBeNull();
  fireEvent.click(screen.getByText('补一句，帮阿禾查的'));
  expect(props.decide).toHaveBeenCalledWith('camp', 'clarified');
  view.rerender(show(<Profile state={updated} />));
  expect(await screen.findByText(/这几次是帮阿禾查的/)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '关于你' }));
  expect(screen.queryByText('七号有件事想问问你')).toBeNull();
  expect(screen.getByRole('status')).toHaveTextContent('8 条浏览记录都还在，没把露营算作你的爱好。');
  expect(screen.getByRole('status').closest('li')).toBeNull();
  fireEvent.click(screen.getByText('看 8 条原始记录'));
  expect(props.openEvidence).toHaveBeenCalledWith(memories.find(row => row.id === 'camp')!.refs);
  fireEvent.click(screen.getByText('问七号「现在你觉得我喜欢露营吗？」'));
  expect(props.ask).toHaveBeenCalledWith('camp-again');
  expect(props.goStory).toHaveBeenCalledWith('gear');
  const revisited = demoResponses.state.parse({
    ...updated, transcript: dialogues.filter(row => ['help', 'camp-again'].includes(row.id)).map(row => ({ ...row, origin: 'scripted' })),
  });
  view.rerender(show(<Profile state={revisited} />));
  expect(screen.queryByText('问七号「现在你觉得我喜欢露营吗？」')).toBeNull();
  fireEvent.click(screen.getByText('看看七号后来怎么回答的'));
  expect(props.goStory).toHaveBeenCalledTimes(2);
  expect(props.ask).toHaveBeenCalledOnce();
});

it('pairs the train and river chapters with the old conversation without using replies as evidence', async () => {
  const { props, show } = visit();
  render(show(<CalendarView {...props} day={day} recordId="1124-1035" />));
  expect(await screen.findByText('去宇治的电车')).toBeVisible();
  expect(screen.queryByText(/找歌用到的/)).toBeNull();
  expect(screen.getByText('在宇治川边过了一下午')).toBeVisible();
  expect(screen.getByText(/花の塔 · さユり/)).toBeVisible();
  expect(screen.getByText(/我没去伏见稻荷/)).toBeVisible();
  expect(screen.getByText(/鸟肯走了吗/)).toBeVisible();
  expect(screen.queryByText(/宇治市の天気/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByText(/这条消息就当那一张/));
  expect(props.openThread).toHaveBeenCalledWith('trip', '1124-1038.a');
  fireEvent.click(screen.getAllByText('整章依据 · 4 条')[0]);
  expect(props.openEvidence).toHaveBeenCalledWith(['1124-1035', '1124-1038', '1124-1041', '1124-1126'], '「去宇治的电车」整章依据');
  fireEvent.click(screen.getByText('25 天后，回到周五晚上'));
  expect(props.goFriday).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByText('查看全天'));
  expect(screen.getByText(/宇治市の天気/)).toBeVisible();
  expect(screen.getAllByRole('listitem')).toHaveLength(28);
  fireEvent.click(screen.getByText('25 天后，回到周五晚上'));
  expect(props.goFriday).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByText('读一读当天的两章'));
  expect(screen.getByText('在宇治川边过了一下午')).toBeVisible();
  fireEvent.click(screen.getByRole('radio', { name: '周' }));
  expect(screen.queryByText('25 天后，回到周五晚上')).not.toBeInTheDocument();
  expect(screen.queryByText('21:16 的手记')).toBeNull();
});

it('continues to Friday from the train song results only during its story', async () => {
  const { props, show } = visit();
  const song = timeline(day, 'day').records.find(row => row.id === '1124-1035');
  vi.mocked(props.client.search).mockResolvedValue(demoResponses.search.parse({
    revision, records: [song], partial: false, next_cursor: null,
  }));
  const search = (continuing: boolean, query = '花の塔') =>
    show(<DemoSearch {...props} continueFriday={continuing} query={query} source="music" search={vi.fn()} />);
  const view = render(search(true));
  fireEvent.click(await screen.findByRole('button', { name: '回到周五晚上' }));
  expect(props.goFriday).toHaveBeenCalledOnce();
  view.rerender(search(false));
  expect(screen.queryByText('回到周五晚上')).not.toBeInTheDocument();
  view.rerender(search(true, ''));
  expect(await screen.findByText('花の塔 · さユり')).toBeVisible();
  expect(screen.queryByText('回到周五晚上')).not.toBeInTheDocument();
});

it('offers original wording after a miss and keeps the selected source when trying or clearing a keyword', async () => {
  const { props, show } = visit();
  const search = vi.fn();
  const miss = { revision, records: [], partial: false, next_cursor: null };
  vi.mocked(props.client.search).mockResolvedValue(miss);
  const view = render(show(<DemoSearch {...props} query="电车上那首歌" search={search} />));
  fireEvent.click(await screen.findByRole('button', { name: '一大片天' }));
  expect(search).toHaveBeenCalledWith('一大片天', undefined, undefined);
  expect(screen.getByRole('textbox')).toHaveValue('一大片天');
  view.rerender(show(<DemoSearch {...props} query="一大片天" source="music" search={search} />));
  fireEvent.click(await screen.findByRole('button', { name: '花の塔' }));
  expect(search).toHaveBeenCalledWith('花の塔', 'music', undefined);
  expect(screen.queryByRole('button', { name: '一大片天' })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '清空关键词' }));
  expect(search).toHaveBeenLastCalledWith('', 'music', undefined);
  expect(screen.getByRole('textbox')).toHaveValue('');
  vi.mocked(props.client.search).mockResolvedValueOnce({ ...miss, partial: true });
  view.rerender(show(<DemoSearch {...props} query="宇治站" source="photo" search={search} />));
  expect(await screen.findByText('只查到了部分结果。')).toBeVisible();
  expect(screen.queryByText('清空关键词')).not.toBeInTheDocument();
});

it('limits period navigation to the edition and drills through its home calendar even in another device timezone', async () => {
  const { props, show } = visit();
  const view = render(show(<CalendarView {...props} day={first} />));
  expect(screen.getByRole('button', { name: '前一天' })).toBeDisabled();
  fireEvent.click(screen.getByRole('radio', { name: '月' }));
  fireEvent.click(await screen.findByText('换了鞋底'));
  expect(screen.getByRole('button', { name: '上一周' })).toBeDisabled();
  fireEvent.click(await screen.findByText('换了鞋底'));
  expect(props.client.timeline).toHaveBeenLastCalledWith(first, 'day', expect.any(AbortSignal));
  expect(props.client.memories).toHaveBeenCalledOnce();
  view.rerender(show(<CalendarView key="last" {...props} day={last} />));
  expect(screen.getByRole('button', { name: '后一天' })).toBeDisabled();
  fireEvent.click(screen.getByRole('radio', { name: '月' }));
  expect(screen.getByRole('button', { name: '下个月' })).toBeDisabled();
});

it('only labels a period with an exact recap and otherwise uses its real sources and count', async () => {
  const { props, show } = visit();
  const month = timeline(first, 'month');
  const periods = month.viewport.period_review!.periods;
  const monday = periods[0].end;
  const next = monday + 7 * 86400;
  periods.push(
    { ...periods[0], start: monday, end: next, target_start: monday, event_count: 37 },
    { ...periods[0], start: next, end: next + 2 * 86400, target_start: next, event_count: 8 },
  );
  vi.mocked(props.client.timeline).mockResolvedValueOnce(month);
  render(show(<DemoTimeline {...props} day={first} scale="month" onPeriodChange={vi.fn()} />));
  expect(await screen.findByText('想按地点整理照片')).toBeVisible();
  expect(screen.queryByText('开始做摄影地图')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: /浏览记录 · 音乐.*8 条记录/ })).toBeVisible();
  expect(screen.queryByText(/太聪明/)).not.toBeInTheDocument();
  expect(demoResponses.timeline.safeParse({
    ...month, viewport: {
      ...month.viewport, period_review: { ...month.viewport.period_review, periods: [{ ...periods[0], source_types: ['unknown'] }] },
    },
  }).success).toBe(false);
});

it('cancels the old date on navigation and leaves the quiet day blank', async () => {
  const { props, show } = visit();
  vi.mocked(props.client.timeline).mockImplementationOnce(() => new Promise(() => {}));
  render(show(<CalendarView {...props} day="2025-11-29" />));
  const signal = vi.mocked(props.client.timeline).mock.calls[0][2];
  fireEvent.click(screen.getByRole('button', { name: '后一天' }));
  expect(signal?.aborted).toBe(true);
  expect(await screen.findByText('这一天没有留下记录。')).toBeVisible();
  expect(screen.queryByRole('listitem')).not.toBeInTheDocument();
});

it('opens originals and the Uji chapter route from the saved journey', async () => {
  const { props, show } = visit();
  const view = render(show(<DemoExperiences {...props} />));
  fireEvent.click(await screen.findByText('京都五天'));
  expect(view.container.querySelectorAll('img')).toHaveLength(4);
  expect(props.goExperience).toHaveBeenCalledWith('journey');
  view.rerender(show(<DemoExperiences {...props} experienceId="journey" />));
  const header = screen.getByTestId('experience-cover-hero');
  expect(header.querySelector('[data-cover-layout="banner"] [data-demo-cover="1123-0844"] img')).toBeVisible();
  expect(header.querySelector('time')).toHaveTextContent('11月22日');
  expect(header.querySelector('time')).toHaveTextContent('11月26日');
  expect(within(header).getByText('已结束')).toBeVisible();
  expect(view.container.querySelectorAll('img')).toHaveLength(5);
  const train = screen.getByRole('heading', { name: '去宇治的电车' }).closest('section')!;
  const contents = screen.getByRole('navigation', { name: '阶段目录' });
  expect(within(contents).getAllByRole('button')).toHaveLength(6);
  fireEvent.click(within(contents).getByRole('button', { name: /去宇治的电车/ }));
  expect(train).toHaveFocus();
  expect(train.querySelector('time')).toHaveTextContent('11月24日');
  expect(props.client.evidence).not.toHaveBeenCalled();
  expect(Array.from(train.querySelectorAll('[data-demo-photo]'), image => image.getAttribute('data-demo-photo')))
    .toEqual(['1124-1041', '1124-1126']);
  fireEvent.click(screen.getAllByText('看 4 条原始记录')[0]);
  expect(props.openEvidence).toHaveBeenCalledWith(collection.saved[0].chapters[0].refs);
  fireEvent.click(screen.getByText('回到去宇治的那天'));
  expect(props.goDay).toHaveBeenCalledWith(day, '1124-1035');
});

it('opens only the cited member behind a cover and drops it if the bundled asset fails', async () => {
  const { props, show } = visit();
  const view = render(show(<DemoExperiences {...props} experienceId="seat" />));
  const header = await screen.findByTestId('experience-cover-hero');
  const cover = header.querySelector('img')!;
  expect(cover).toHaveStyle({ objectPosition: '50% 63%' });
  fireEvent.click(within(header).getByRole('button'));
  const dialog = await screen.findByRole('dialog');
  expect(props.client.evidence).toHaveBeenCalledWith(['1026-1214'], expect.any(AbortSignal));
  fireEvent.click(within(dialog).getByRole('button', { name: '查看原始记录' }));
  expect(props.openEvidence).toHaveBeenCalledWith(['1026-1214']);
  fireEvent.error(cover);
  expect(header.querySelector('[data-cover-layout]')).toBeNull();
  view.rerender(show(<DemoExperiences {...props} experienceId="tin" />));
  expect(view.container.querySelector('[data-cover-layout="side"] [data-demo-cover="1119-2048"]')).toBeVisible();
});

it('rejects missing and reversed chapter ranges before rendering', () => {
  for (const start of [undefined, '2025-12-01']) {
    const [album] = collection.saved;
    const saved = [{ ...album, chapters: [{ ...album.chapters[0], start }] }];
    expect(demoResponses.experiences.safeParse({ ...collection, saved }).success).toBe(false);
  }
});

it('keeps the chapter text and all citations when a saved experience has no photos', async () => {
  const { props, show } = visit();
  const release = collection.saved.find(item => item.id === 'release')!;
  const { container } = render(show(<DemoExperiences {...props} experienceId={release.id} />));
  expect(await screen.findByRole('heading', { level: 1, name: release.title })).toBeVisible();
  expect(container.querySelector('img')).toBeNull();
  expect(container.querySelector('[data-cover-layout]')).toBeNull();
  for (const chapter of release.chapters) {
    expect(screen.getByText(chapter.text)).toBeVisible();
    const section = screen.getByRole('heading', { name: chapter.title }).closest('section')!;
    fireEvent.click(within(section).getByRole('button', { name: /原始记录/ }));
    expect(props.openEvidence).toHaveBeenLastCalledWith(chapter.refs);
  }
  expect(props.client.evidence).not.toHaveBeenCalled();
});

it.each([
  { id: 'pin', ids: ['1217-2156', '1218-2237'], action: '续写这一章' },
  { id: 'tower', ids: ['1124-1035', '1203-0817', '1210-1814'], action: '留作一段经历' },
])('presents only the proposed originals and waits for the $id decision', async ({ id, ids, action }) => {
  const { props, show } = visit();
  const view = render(show(<DemoExperiences {...props} experienceId={id} />));
  expect(await screen.findAllByRole('listitem')).toHaveLength(ids.length);
  expect(props.client.evidence).toHaveBeenCalledWith(ids, expect.any(AbortSignal));
  expect(props.decide).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText(action));
  expect(props.decide).toHaveBeenCalledWith(id, 'accepted');
  view.rerender(show(<DemoExperiences {...props} busy experienceId={id} />));
  expect(screen.getByText(action)).toBeDisabled();
  expect(screen.getByText('这次先不')).toBeDisabled();
});

it('reads the saved suggestion again after the server revision changes', async () => {
  const { props, show } = visit();
  const view = render(show(<DemoExperiences {...props} experienceId="tower" />));
  fireEvent.click(await screen.findByText('这次先不'));
  expect(props.decide).toHaveBeenCalledWith('tower', 'dismissed');
  const updated = { ...state, revision: 'b'.repeat(32), decisions: { tower: 'dismissed' } };
  vi.mocked(props.client.experiences).mockResolvedValue({ ...collection, revision: updated.revision, suggestions: [] });
  view.rerender(show(<DemoExperiences {...props} state={updated} experienceId="tower" />));
  expect(await screen.findByText('这次先放一放，原始记录都还在。')).toBeVisible();
  expect(screen.queryByText('留作一段经历')).not.toBeInTheDocument();
});

it('reopens the confirmed map chapter with its two commits and a way back to the conversation', async () => {
  const { props, show } = visit();
  const view = render(show(<DemoExperiences {...props} experienceId="pin" />));
  fireEvent.click(await screen.findByText('续写这一章'));
  const updated = { ...state, revision: 'c'.repeat(32), decisions: { pin: 'accepted' } };
  const chapter = { title: '保存和撤回', text: '', refs: ['1217-2156', '1218-2237'], start: '2025-12-17', end: '2025-12-18' };
  const saved = collection.saved.map(item => item.id === 'atlas'
    ? { ...item, chapters: [...item.chapters, chapter] } : item);
  vi.mocked(props.client.experiences).mockResolvedValue({ saved, revision: updated.revision, suggestions: [] });
  view.rerender(show(<DemoExperiences {...props} state={updated} experienceId="pin" />));
  expect(await screen.findByText(chapter.title)).toBeVisible();
  expect(await screen.findAllByRole('listitem')).toHaveLength(2);
  expect(screen.queryByText('续写这一章')).not.toBeInTheDocument();
  fireEvent.click(screen.getByText('和七号接着聊摄影地图'));
  expect(props.goStory).toHaveBeenCalledWith('return');
});

it('restores the regular day on back and marks the selected original in English', async () => {
  await i18n.changeLanguage('en');
  const { props, show } = visit();
  const change = vi.fn();
  render(show(<DemoTimeline {...props} day={day} recordId="1124-2116" readChapters={false} onPeriodChange={change} />));
  const note = await screen.findByText(/本来只给宇治留了两个多小时/);
  expect(note.closest('li')).toHaveAttribute('aria-current', 'true');
  fireEvent.click(note);
  expect(props.openEvidence).toHaveBeenCalledWith(['1124-2116']);
  fireEvent.click(screen.getByText('Read the two chapters from this day'));
  expect(change).toHaveBeenCalledWith({ day, scale: 'day', readChapters: true });
});

it('allows a failed day to be retried without changing the date', async () => {
  const { props, show } = visit();
  vi.mocked(props.client.timeline).mockRejectedValueOnce(new Error('offline'));
  render(show(<CalendarView {...props} day={day} />));
  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent('没能读到这部分记录');
  fireEvent.click(screen.getByRole('button', { name: '重试' }));
  expect(await screen.findByText(/宇治市の天気/)).toBeVisible();
  expect(props.client.timeline).toHaveBeenCalledTimes(2);
  expect(props.client.timeline).toHaveBeenLastCalledWith(day, 'day', expect.any(AbortSignal));
});

it('keeps each current and historical observation tied to its own originals on the read-only portrait', async () => {
  const { props, show } = visit();
  vi.mocked(props.client.memories).mockResolvedValue(demoResponses.memories.parse({
    revision, origin: 'curated', items: memories, recaps: [], entities: [],
  }));
  const state = { ...props.state, actions: { camp: [{ to: 'clarified' }] } };
  render(show(<DemoMemories {...props} state={state} section="portrait" onSectionChange={vi.fn()} browse={vi.fn()} />));
  expect(await screen.findByRole('heading', { name: '小澄' })).toBeVisible();
  expect(screen.getByTestId('portrait-world-groups')).toBeVisible();
  expect(screen.queryByRole('heading', { name: '露营装备' })).toBeNull();
  expect(screen.queryByText(/条原始记录/)).toBeNull();
  expect(screen.queryByRole('textbox')).toBeNull();
  for (const memory of memories.filter(item => item.id !== 'camp')) {
    const row = within(screen.getByRole('heading', { name: memory.label }).closest('li')!);
    const trigger = row.getByRole('button', { name: `查看「${memory.label}」的依据` });
    expect(trigger).toHaveAttribute('title');
    fireEvent.click(trigger);
    expect(props.openEvidence).toHaveBeenLastCalledWith(memory.refs);
    if (!memory.history) continue;
    const toggle = row.getByRole('button', { name: '查看变化' });
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(row.queryByText(memory.history[0].text)).toBeNull();
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    for (const entry of memory.history) {
      fireEvent.click(row.getByRole('button', { name: `查看「${entry.text}」的依据` }));
      expect(props.openEvidence).toHaveBeenLastCalledWith(entry.refs);
    }
  }
  expect(props.decide).not.toHaveBeenCalled();
  expect(props.client.search).not.toHaveBeenCalled();
});

it('keeps all archived conversations under the empty chat filter only', async () => {
  const { props, show } = visit();
  vi.mocked(props.client.search).mockResolvedValue({ revision, records: [], partial: false, next_cursor: null });
  const display = (query: string, source?: 'chat' | 'music') =>
    show(<DemoSearch {...props} query={query} source={source} search={vi.fn()} />);
  const view = render(display('', 'chat'));
  const toggle = screen.getByRole('button', { name: '过去的对话' });
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
  fireEvent.click(toggle);
  for (const [id, title] of Object.entries(manifest.threads)) {
    fireEvent.click(screen.getByRole('button', { name: title }));
    expect(props.openThread).toHaveBeenLastCalledWith(id);
  }
  for (const next of [display('问候', 'chat'), display('', 'music'), display('')]) {
    view.rerender(next);
    expect(screen.queryByRole('button', { name: '过去的对话' })).toBeNull();
    expect(screen.queryByText(manifest.threads.hello)).toBeNull();
  }
});

it('restores loaded source pages, scroll and keyboard focus across an automatic answer', async () => {
  const { props, show } = visit();
  const source = 'browser';
  const position = {};
  const original = { at: '2025-12-03T10:10:00+08:00', source, site: 'example.org' };
  const page = (id: string, next: string | null) => demoResponses.search.parse({
    revision, records: [{ ...original, id, title: id }], next_cursor: next, partial: false,
  });
  vi.mocked(props.client.search).mockResolvedValueOnce(page('first', 'page-two')).mockResolvedValueOnce(page('older', null));
  const browse = (version: string) => show(<DemoSourceDetail {...props} position={position}
    state={{ ...state, revision: version }} source={source} onBack={vi.fn()} onSearch={vi.fn()} onChange={vi.fn()} />);
  const view = render(browse(revision));
  fireEvent.click(await screen.findByRole('button', { name: i18n.t('app:memory.sourcesPage.detail.loadMore') }));
  const row = await screen.findByRole('button', { name: /older/ });
  row.focus();
  screen.getByTestId('memory-theme-root').scrollTop = 1500;
  view.rerender(show(null));
  view.rerender(browse('b'.repeat(32)));
  expect(screen.getByRole('button', { name: /older/ })).toHaveFocus();
  expect(screen.getByTestId('memory-theme-root').scrollTop).toBe(1500);
  expect(props.client.search).toHaveBeenCalledTimes(2);
});

it('keeps the source calendar window until the reader explicitly expands the search', async () => {
  const { props, show } = visit();
  const dates = { start: '2025-12-13', end: last };
  const search = vi.fn();
  vi.mocked(props.client.search).mockResolvedValue({ revision, records: [], partial: false, next_cursor: null });
  const result = (window?: typeof dates) => show(<DemoSearch {...props} query="花の塔"
    source="music" dates={window} search={search} />);
  const view = render(result(dates));
  await screen.findByText(dates.start + ' – ' + last);
  expect(props.client.search).toHaveBeenCalledWith(expect.objectContaining({ ...dates, source: 'music' }), expect.anything());
  fireEvent.click(screen.getByRole('button', { name: '查找' }));
  expect(search).toHaveBeenCalledWith('花の塔', 'music', dates);
  fireEvent.click(screen.getByRole('button', { name: '查全部 90 天' }));
  expect(search).toHaveBeenLastCalledWith('花の塔', 'music');
  view.rerender(result());
  expect(vi.mocked(props.client.search).mock.lastCall?.[0]).not.toHaveProperty('start');
  expect(props.client.search).toHaveBeenCalledTimes(2);
});
