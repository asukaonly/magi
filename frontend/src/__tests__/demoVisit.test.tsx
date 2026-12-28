import { StrictMode } from 'react';
import { onlineManager } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { ConnectionOnboarding } from '@/components/onboarding/ConnectionOnboarding';
import { SampleSetupScope } from '@/components/onboarding/SampleSetup';
import DemoVisit from '@/components/demo/DemoVisit';
import chineseSeven from '../../../backend/personalities/zh/qihao.json';
import englishSeven from '../../../backend/personalities/en/qihao.json';
import edition from '../../../demo-content/cheng/manifest.json';
import memories from '../../../demo-content/cheng/memories.json';
import stories from '../../../demo-content/cheng/stories.json';
import dialogues from '../../../demo-content/cheng/dialogues.json';
import september from '../../../demo-content/cheng/days/01.json';
import middle from '../../../demo-content/cheng/days/02.json';
import last from '../../../demo-content/cheng/days/03.json';

const { invoke, activate } = vi.hoisted(() => ({ invoke: vi.fn(), activate: vi.fn() }));
vi.mock('@tauri-apps/api/core', async importOriginal => ({
  ...await importOriginal<typeof import('@tauri-apps/api/core')>(), invoke,
}));
vi.mock('@/runtime/connections', async importOriginal => ({
  ...await importOriginal<typeof import('@/runtime/connections')>(),
  activateConnection: activate,
  listConnectionProfiles: async () => ({ supports_remote: true, state: { active_profile_id: null, profiles: [] } }),
}));

const artwork = import.meta.glob<string>('../../../backend/personalities/avatar/seven.svg', {
  eager: true, import: 'default',
});
function expectSpeaker(answer: HTMLElement, preset: { name: string; avatar: string }) {
  expect(within(answer).getByText(preset.name)).toBeVisible();
  const avatar = artwork[`../../../backend/personalities/avatar/${preset.avatar}`];
  expect(avatar).toBeTruthy();
  expect(answer.querySelector('img')).toHaveAttribute('src', avatar);
}

const launch = { baseUrl: 'http://127.0.0.1:58929/api', sessionToken: 'x'.repeat(43) };
const fetchSample = vi.fn<typeof fetch>();
const first = 'a'.repeat(32);
const second = 'b'.repeat(32);
const days = Array.from({ length: 90 }, (_, i) => ({
  date: new Date(Date.parse(edition.begins) + i * 86400000).toISOString().slice(0, 10), count: 0,
}));
function turn(id: string) {
  const row = dialogues.find(item => item.id === id);
  if (!row) throw new Error('Unknown scripted question');
  return { ...row, origin: 'scripted' };
}
const train = turn('train');
const originals = [...september, ...middle, ...last].flatMap<{ id: string }>(day => day.records);
function answerFor(row: ReturnType<typeof turn>, revision: string) {
  const ids = new Set(row.parts.flatMap(part => 'refs' in part ? part.refs ?? [] : []));
  return Response.json({ turn: row, revision, evidence: [...ids].map(id => originals.find(item => item.id === id)) });
}
const initial = {
  edition, days, stories, revision: first, mode: 'offline_sample', search: 'local_keyword', answers: 'scripted',
  actions: {}, decisions: {}, transcript: [], prompts: [],
};
const fresh = { ...initial, prompts: [{ id: train.id, user: train.user, after: null }] };
const sample = { ...initial, revision: second, transcript: [train] };
const evidence = last.find(day => day.date === '2025-11-24')?.records
  .filter(row => ['1124-0912', '1124-1019', '1124-1035', '1124-1126'].includes(row.id));
async function openTrainEvidence() {
  const toggle = await screen.findByRole('button', { name: i18n.t('chat.recalledMemories.summary', { ns: 'app', count: 4 }) });
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
  expect(screen.queryByText('11/24 10:35')).toBeNull();
  fireEvent.click(toggle);
}

async function skipToDraft() {
  fireEvent.click(await screen.findByRole('button', { name: '跳到今天' }));
  const send = screen.getByRole('button', { name: '发送' });
  expect(send).toHaveFocus();
  expect(send).toHaveAccessibleDescription(train.user);
  return send;
}

async function resetVisit() {
  fireEvent.keyDown(screen.getByRole('button', { name: '更多操作' }), { key: 'Enter' });
  fireEvent.click(await screen.findByRole('menuitem', { name: '从头体验' }));
  fireEvent.click(within(screen.getByRole('dialog')).getByText('从头体验'));
}

function delayed<T>() {
  let finish!: (value: T) => void;
  const pending = new Promise<T>(resolve => { finish = resolve; });
  return { pending, finish };
}

beforeEach(async () => {
  vi.clearAllMocks();
  vi.stubGlobal('ResizeObserver', class {
    observe() {}
    disconnect() {}
    unobserve() {}
  });
  vi.stubGlobal('fetch', fetchSample.mockReset());
  invoke.mockImplementation(async (cmd: string) => cmd === 'start_demo_visit' ? launch : undefined);
  await i18n.changeLanguage('zh-CN');
  localStorage.clear();
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('starts once on explicit opt-in, shows checked originals and waits for release before location', async () => {
  const stop = delayed<void>();
  invoke.mockImplementation((cmd: string) => cmd === 'start_demo_visit' ? Promise.resolve(launch) : stop.pending);
  fetchSample.mockResolvedValueOnce(Response.json(fresh))
    .mockResolvedValueOnce(Response.json({ turn: train, revision: second, evidence }))
    .mockResolvedValueOnce(Response.json(sample));
  render(<StrictMode><ConnectionOnboarding offerDemo /></StrictMode>);
  expect(screen.getByRole('heading')).toHaveTextContent('让时间沉淀为上下文');
  expect(invoke).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: '体验示例空间' }));
  const skip = await screen.findByRole('button', { name: '跳到今天' });
  expect(screen.queryByRole('article')).toBeNull();
  expect(screen.queryByText(/小澄和七号认识/)).toBeNull();
  expect(skip).not.toHaveFocus();
  const send = await skipToDraft();
  expect(fetchSample).toHaveBeenCalledTimes(1);
  fireEvent.click(send);
  fireEvent.click(screen.getByText('直接看回复'));
  await openTrainEvidence();
  expect(await screen.findByText('花の塔 · さユり')).toBeVisible();
  const hint = screen.getByRole('note', { name: '体验提示' });
  expect(within(hint).getByRole('button', { name: '去时间线看 11 月 24 日' })).toBeVisible();
  fireEvent.click(within(hint).getByRole('button', { name: '关闭体验提示' }));
  expect(hint).not.toBeInTheDocument();
  expect(screen.getByRole('main')).toHaveFocus();
  expect(screen.getByRole('button', { name: '去时间线看 11 月 24 日' })).toBeVisible();
  const answer = screen.getByRole('article');
  expectSpeaker(answer, chineseSeven);
  for (const time of ['09:12', '10:19', '10:35', '11:26']) {
    expect(screen.getByText('11/24 ' + time)).toBeVisible();
  }
  expect(screen.queryByText('11/24 10:38')).toBeNull();
  expect(screen.queryByRole('textbox')).toBeNull();
  expect(fetchSample.mock.calls.map(([url]) => url)).toEqual(['state', 'ask', 'state'].map(path => launch.baseUrl + '/demo/' + path));
  expect(JSON.parse(String(fetchSample.mock.calls[1][1]?.body))).toEqual({ id: 'train', revision: first });
  fireEvent.click(screen.getByRole('button', { name: '开始我的 Magi' }));
  const details = screen.getByRole('dialog');
  expect(details).toHaveTextContent('开始配置你的 Magi');
  expect(details).toHaveTextContent('API 密钥');
  expect(details).toHaveTextContent('本机运行');
  expect(details).toHaveTextContent('清空');
  fireEvent.click(within(details).getByText('继续体验'));
  expect(screen.getByText('11/24 10:35')).toBeVisible();
  expect(invoke).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('button', { name: '开始我的 Magi' }));
  fireEvent.click(within(screen.getByRole('dialog')).getByText('开始配置'));
  expect(screen.queryByRole('radio')).toBeNull();
  await act(async () => stop.finish());
  expect(await screen.findByText(/示例记录不会带过来/)).toBeVisible();
  expect(screen.getAllByRole('radio')).toHaveLength(2);
  expect(invoke.mock.calls.map(([cmd]) => cmd)).toEqual(['start_demo_visit', 'stop_demo_visit']);
  expect(invoke.mock.calls[1][1]).toEqual(invoke.mock.calls[0][1]);
  expect(activate).not.toHaveBeenCalled();
  expect(JSON.stringify(localStorage)).not.toContain('小澄');
  expect(JSON.stringify(localStorage)).not.toContain(launch.sessionToken);
});

it.each(['cancel', 'Escape'])('returns keyboard control to the paused story after setup %s', async mode => {
  fetchSample.mockResolvedValueOnce(Response.json(fresh));
  render(<StrictMode><ConnectionOnboarding offerDemo /></StrictMode>);
  fireEvent.click(screen.getByRole('button', { name: '体验示例空间' }));
  const player = await screen.findByRole('main', { name: '小澄的 90 天' });
  fireEvent.click(within(player).getByRole('button', { name: '暂停' }));
  const setup = screen.getByRole('button', { name: '开始我的 Magi' });
  setup.focus();
  fireEvent.click(setup);
  const dialog = await screen.findByRole('dialog');
  if (mode === 'cancel') fireEvent.click(within(dialog).getByText('继续体验'));
  else fireEvent.keyDown(dialog, { key: 'Escape' });
  await waitFor(() => expect(player).toHaveFocus());
  expect(within(player).getByRole('button', { name: '播放' })).toBeVisible();
  fireEvent.keyDown(player, { key: 'ArrowRight' });
  expect(within(player).getByText('2 / 8')).toBeVisible();
  await skipToDraft();
  expect(invoke.mock.calls.filter(([cmd]) => cmd === 'start_demo_visit')).toHaveLength(1);
});

it('interrupts playback on a session switch without replaying the pending opening or moving focus', async () => {
  const answer = delayed<Response>();
  const next = turn('resume');
  const prompts = [next, turn('blue')].map(row => ({ id: row.id, user: row.user, after: null }));
  fetchSample.mockResolvedValueOnce(Response.json({ ...fresh, prompts: [...fresh.prompts, ...prompts] }))
    .mockReturnValueOnce(answer.pending)
    .mockResolvedValueOnce(Response.json({ ...sample, prompts }))
    .mockResolvedValueOnce(answerFor(next, 'c'.repeat(32)))
    .mockResolvedValueOnce(Response.json({ ...sample, revision: 'c'.repeat(32), transcript: [train, next] }));
  render(<StrictMode><DemoVisit onExit={vi.fn()} /></StrictMode>);
  fireEvent.click(await skipToDraft());
  const rail = within(screen.getByRole('complementary'));
  fireEvent.click(rail.getByRole('button', { name: '书店的白猫' }));
  fireEvent.click(rail.getByRole('button', { name: '摄影地图' }));
  expect(screen.queryByText('跳过演示')).toBeNull();
  const exit = screen.getByRole('button', { name: '退出示例' });
  exit.focus();
  await act(async () => answer.finish(Response.json({ turn: train, revision: second, evidence })));
  expect(exit).toHaveFocus();
  expect(screen.queryByText(train.parts[0].text)).toBeNull();
  fireEvent.click(rail.getByRole('button', { name: '电车上的歌' }));
  expect(screen.queryByText('跳过演示')).toBeNull();
  expect(screen.getByText(train.parts[1].text)).toBeVisible();
  fireEvent.click(rail.getByRole('button', { name: '摄影地图' }));
  expect(screen.getByText(next.parts[0].text)).toBeVisible();
  expect(fetchSample.mock.calls.filter(([url]) => String(url).endsWith('/ask'))
    .map(([, req]) => JSON.parse(String(req?.body)))).toEqual([
      { id: train.id, revision: first }, { id: next.id, revision: second },
    ]);
});

it('opens the other five stories once and never sends the train question on navigation', async () => {
  const rows = stories.map(story => turn(story.dialogues[0]));
  const prompts = rows.map(({ id, user }) => ({ id, user, after: null }));
  fetchSample.mockResolvedValueOnce(Response.json({ ...initial, prompts }));
  rows.slice(1).forEach((row, i) => {
    const revision = String(i + 1).repeat(32);
    fetchSample.mockResolvedValueOnce(answerFor(row, revision))
      .mockResolvedValueOnce(Response.json({ ...initial, revision, prompts, transcript: rows.slice(1, i + 2) }));
  });
  const onExit = vi.fn();
  render(<StrictMode><DemoVisit onExit={onExit} /></StrictMode>);
  await skipToDraft();
  const rail = within(await screen.findByRole('complementary'));
  for (const [index, story] of stories.entries()) {
    if (!index) continue;
    fireEvent.click(rail.getByRole('button', { name: story.short }));
    expect(screen.queryByText(story.hook)).toBeNull();
    expect(screen.queryByText('示例对话')).toBeNull();
    fireEvent.click(await screen.findByText('跳过演示'));
    expect(await screen.findByText(rows[index].parts[0].text)).toBeVisible();
    expect(screen.getAllByRole('article')).toHaveLength(1);
  }
  for (const [index, story] of stories.entries()) {
    fireEvent.click(rail.getByRole('button', { name: story.short }));
    expect(screen.queryByText('跳过演示')).toBeNull();
    expect(screen.getByText(rows[index].user)).toBeVisible();
  }
  expect(fetchSample.mock.calls.filter(([url]) => String(url).endsWith('/ask'))).toHaveLength(5);
  expect(screen.queryByRole('alert')).toBeNull();
  fireEvent.click(screen.getByText('退出示例'));
  expect(screen.queryByRole('dialog')).toBeNull();
  await waitFor(() => expect(onExit).toHaveBeenCalledWith('welcome'));
});

it('offers the story once to a first-time visitor from a draft and restores the same form', async () => {
  fetchSample.mockResolvedValueOnce(Response.json(fresh)).mockResolvedValueOnce(Response.json(fresh));
  render(<StrictMode><SampleSetupScope>
    <ConnectionOnboarding offerDemo initialStep="location" />
  </SampleSetupScope></StrictMode>);
  const open = await screen.findByRole('button', { name: '查看示例' });
  fireEvent.click(open);
  expect(await screen.findByRole('button', { name: '跳到今天' })).toBeVisible();
  expect(screen.queryByRole('button', { name: '开始我的 Magi' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '返回配置' }));
  await waitFor(() => expect(open).toHaveFocus());
  fireEvent.click(open);
  expect(await screen.findByRole('button', { name: '发送' })).toHaveAccessibleDescription(train.user);
  expect(screen.queryByText('跳到今天')).toBeNull();
  fireEvent.keyDown(screen.getByRole('button', { name: '更多操作' }), { key: 'Enter' });
  expect(await screen.findByRole('menuitem', { name: '打开体验提示' })).toBeVisible();
  expect(fetchSample.mock.calls.map(([url]) => url)).toEqual(Array(2).fill(launch.baseUrl + '/demo/state'));
  expect(activate).not.toHaveBeenCalled();
});

it('returns to an in-memory pairing draft after an isolated visit without activating a center', async () => {
  fetchSample.mockResolvedValueOnce(Response.json(sample))
    .mockResolvedValueOnce(Response.json({ records: evidence, revision: second }))
    .mockResolvedValueOnce(Response.json(initial));
  render(<ConnectionOnboarding offerDemo initialStep="location" initialLocation="remote" />);
  await waitFor(() => expect(screen.getByRole('button', { name: '下一步' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: '下一步' }));
  const input = screen.getByLabelText(i18n.t('connections.pairingCode', { ns: 'app' }));
  fireEvent.change(input, { target: { value: 'private-code' } });
  const open = screen.getByRole('button', { name: '查看示例' });
  fireEvent.click(open);
  await openTrainEvidence();
  expect(await screen.findByText('11/24 10:35')).toBeVisible();
  expect(input).not.toBeVisible();
  expect(screen.queryByRole('button', { name: '开始我的 Magi' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '返回配置' }));
  expect(screen.queryByRole('dialog')).toBeNull();
  await waitFor(() => expect(open).toHaveFocus());
  expect(input).toBeVisible();
  expect(input).toHaveValue('private-code');
  fireEvent.click(open);
  expect(await screen.findByText('最近会话')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '返回配置' }));
  await waitFor(() => expect(open).toHaveFocus());
  expect(invoke.mock.calls.map(([cmd]) => cmd)).toEqual(['start_demo_visit', 'stop_demo_visit', 'start_demo_visit', 'stop_demo_visit']);
  expect(invoke.mock.calls[0][1]).not.toEqual(invoke.mock.calls[2][1]);
  expect(activate).not.toHaveBeenCalled();
  expect(JSON.stringify(localStorage)).not.toContain('private-code');
  expect(JSON.stringify(fetchSample.mock.calls)).not.toContain('private-code');
});

it('localizes the companion and offline artwork without changing the scripted story', async () => {
  fetchSample.mockResolvedValueOnce(Response.json(sample))
    .mockResolvedValueOnce(Response.json({ records: evidence, revision: second }));
  await i18n.changeLanguage('en');
  render(<DemoVisit onExit={vi.fn()} />);
  const answer = await screen.findByRole('article');
  expectSpeaker(answer, englishSeven);
  expect(screen.getByText('Sample · 90 days together')).toBeVisible();
  expect(screen.getByText(train.user)).toBeVisible();
  await openTrainEvidence();
  expect(await screen.findByText('花の塔 · さユり')).toBeVisible();
  await act(async () => { await i18n.changeLanguage('zh-CN'); });
  expectSpeaker(answer, chineseSeven);
  expect(fetchSample).toHaveBeenCalledTimes(2);
});

it('keeps the start setup shortcut and omits the sample outside device first use', async () => {
  render(<ConnectionOnboarding />);
  expect(screen.queryByText('体验示例空间')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '开始配置' }));
  await waitFor(() => expect(screen.getByRole('button', { name: '下一步' })).toBeEnabled());
  expect(invoke).not.toHaveBeenCalled();
  expect(fetchSample).not.toHaveBeenCalled();
});

it('keeps welcome in place without setup shortcuts until the sample has opened', async () => {
  const startup = delayed<typeof launch>();
  invoke.mockImplementation(async (cmd: string) => cmd === 'start_demo_visit' ? startup.pending : undefined);
  fetchSample.mockResolvedValueOnce(Response.json(initial));
  render(<ConnectionOnboarding offerDemo />);
  fireEvent.click(screen.getByRole('button', { name: '体验示例空间' }));
  await waitFor(() => expect(invoke).toHaveBeenCalledTimes(1));
  expect(screen.getByRole('heading')).toHaveTextContent('让时间沉淀为上下文');
  expect(screen.getByRole('status')).toHaveTextContent('正在打开示例空间');
  expect(screen.queryByRole('button', { name: /返回欢迎页|开始我的 Magi|体验示例空间|开始配置|取消/ })).toBeNull();
  expect(screen.queryByText('示例对话')).toBeNull();
  await act(async () => startup.finish(launch));
  expect(await screen.findByText('最近会话')).toBeVisible();
});

it.each([false, true])('offers cancel for slow launches and ignores late announcements (in setup: %s)', async returnToSetup => {
  const startup = delayed<typeof launch>();
  invoke.mockImplementation(async (cmd: string) => cmd === 'start_demo_visit' ? startup.pending : undefined);
  const onExit = vi.fn();
  const onOpened = vi.fn();
  vi.useFakeTimers();
  try {
    render(<DemoVisit returnToSetup={returnToSetup} onExit={onExit} onOpened={onOpened} />);
    await act(async () => { await vi.advanceTimersByTimeAsync(2999); });
    expect(invoke).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('button')).toBeNull();
    act(() => { vi.advanceTimersByTime(1); });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: '取消' })); });
    expect(onExit).toHaveBeenCalledWith(returnToSetup ? 'location' : 'welcome');
    await act(async () => startup.finish(launch));
    expect(onOpened).not.toHaveBeenCalled();
    expect(invoke).toHaveBeenCalledWith('stop_demo_visit', invoke.mock.calls[0][1]);
    expect(fetchSample).not.toHaveBeenCalled();
  } finally {
    vi.useRealTimers();
  }
});

it('releases a failed launch and retries with a fresh visit id', async () => {
  invoke.mockRejectedValueOnce(new Error('Worker unavailable'));
  fetchSample.mockResolvedValueOnce(Response.json(initial));
  render(<DemoVisit onExit={vi.fn()} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('没能打开示例');
  expect(screen.getByRole('button', { name: '返回欢迎页' })).toBeEnabled();
  expect(screen.getByRole('button', { name: '开始我的 Magi' })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: '重试' }));
  expect(await screen.findByText('最近会话')).toBeVisible();
  expect(invoke.mock.calls.map(([cmd]) => cmd)).toEqual(['start_demo_visit', 'stop_demo_visit', 'start_demo_visit']);
  expect(invoke.mock.calls[0][1]).not.toEqual(invoke.mock.calls[2][1]);
});

it('reconciles an ambiguous write once and never resends the prompt', async () => {
  fetchSample.mockResolvedValueOnce(Response.json(fresh))
    .mockRejectedValueOnce(new Error('Connection lost after commit'))
    .mockResolvedValueOnce(Response.json(sample))
    .mockResolvedValueOnce(Response.json({ records: evidence, revision: second }));
  render(<DemoVisit onExit={vi.fn()} />);
  fireEvent.click(await skipToDraft());
  fireEvent.click(screen.getByText('直接看回复'));
  expect(await screen.findByText(/已重新读取示例/)).toBeVisible();
  await openTrainEvidence();
  expect(await screen.findByText('花の塔 · さユり')).toBeVisible();
  expect(fetchSample.mock.calls.filter(([url]) => String(url).endsWith('/ask'))).toHaveLength(1);
});

it('stops suggesting prompts after the quiet reply and discards the visit transcript on reset', async () => {
  const weekend = turn('weekend');
  const quiet = turn('quiet');
  const friday = {
    ...initial, transcript: [weekend], prompts: [{ ...quiet, after: 'weekend' }, { ...turn('full'), after: 'weekend' }],
  };
  fetchSample.mockResolvedValueOnce(Response.json(friday))
    .mockResolvedValueOnce(Response.json({ revision: second, turn: quiet, evidence: [] }))
    .mockResolvedValueOnce(Response.json({ ...friday, revision: second, transcript: [weekend, quiet] }))
    .mockResolvedValueOnce(Response.json(fresh))
    .mockResolvedValueOnce(Response.json({ revision: second, turn: train, evidence }))
    .mockResolvedValueOnce(Response.json(sample));
  render(<DemoVisit onExit={vi.fn()} />);
  fireEvent.click(within(await screen.findByRole('complementary')).getByRole('button', { name: '周五下班后' }));
  fireEvent.keyDown(screen.getByRole('button', { name: '更多操作' }), { key: 'Enter' });
  fireEvent.click(await screen.findByRole('menuitem', { name: '打开体验提示' }));
  expect(screen.getByText('去经历里翻翻三张照片')).toBeVisible();
  fireEvent.click(screen.getByText(quiet.user));
  fireEvent.click(screen.getByText('直接看回复'));
  expect(await screen.findByText('嗯，我在。')).toBeVisible();
  expect(screen.queryByRole('note')).toBeNull();
  expect(screen.queryByText('去那家书店看看')).toBeNull();
  expect(screen.queryByText(turn('full').user)).toBeNull();
  expect(screen.queryByText('再聊聊这个周末')).toBeNull();
  fireEvent.click(within(await screen.findByRole('complementary')).getByRole('button', { name: '电车上的歌' }));
  fireEvent.click(within(await screen.findByRole('complementary')).getByRole('button', { name: '周五下班后' }));
  expect(screen.queryByRole('note')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: '再聊聊这个周末' }));
  expect(screen.getByText(turn('full').user)).toBeVisible();
  await resetVisit();
  await skipToDraft();
  expect(await screen.findByText(train.user)).toBeVisible();
  expect(screen.queryByText(weekend.user)).toBeNull();
  expect(JSON.parse(String(fetchSample.mock.calls[3][1]?.body))).toEqual({ revision: second });
});

it('retires a failed generation without offering edits or silently starting over', async () => {
  fetchSample.mockResolvedValueOnce(Response.json(fresh)).mockResolvedValueOnce(new Response(null, { status: 503 }));
  render(<DemoVisit onExit={vi.fn()} />);
  fireEvent.click(await skipToDraft());
  expect(await screen.findByText(/示例空间已断开/)).toBeVisible();
  expect(screen.queryByRole('menuitem', { name: '从头体验' })).toBeNull();
  expect(screen.queryByRole('navigation')).toBeNull();
  expect(screen.getByText('重新打开示例')).toBeVisible();
  expect(fetchSample).toHaveBeenCalledTimes(2);
  expect(invoke).toHaveBeenCalledTimes(1);
});

it('does not enter setup while a failed native close is unresolved', async () => {
  fetchSample.mockResolvedValueOnce(Response.json(initial));
  const onExit = vi.fn();
  render(<DemoVisit onExit={onExit} />);
  await screen.findByText('最近会话');
  invoke.mockRejectedValueOnce(new Error('Close timed out'));
  fireEvent.click(screen.getByText('开始我的 Magi'));
  fireEvent.click(within(screen.getByRole('dialog')).getByText('开始配置'));
  expect(await screen.findByText(/还没能关闭示例空间/)).toBeVisible();
  expect(onExit).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('开始我的 Magi'));
  await waitFor(() => expect(onExit).toHaveBeenCalledWith('location'));
  expect(invoke.mock.calls[2]).toEqual(invoke.mock.calls[1]);
});

it('can still read local records when the system reports no internet connection', async () => {
  fetchSample.mockResolvedValueOnce(Response.json(initial))
    .mockResolvedValueOnce(Response.json({ revision: first, origin: 'curated', items: [], recaps: [], entities: [] }))
    .mockResolvedValueOnce(Response.json({ revision: first, records: evidence, partial: false, next_cursor: null }));
  const online = onlineManager.isOnline();
  onlineManager.setOnline(false);
  try {
    render(<DemoVisit onExit={vi.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: '记忆' }));
    fireEvent.click(await screen.findByRole('button', { name: '找记忆' }));
    expect(await screen.findByText('花の塔 · さユり')).toBeVisible();
    expect(fetchSample.mock.calls[2][0]).toBe(launch.baseUrl + '/demo/search');
    expect(onlineManager.isOnline()).toBe(false);
  } finally {
    cleanup();
    onlineManager.setOnline(online);
  }
});

it('retains expanded originals across a follow-up but reads them afresh after reset', async () => {
  const weekend = turn('weekend');
  const quiet = turn('quiet');
  const prompts = [{ ...quiet, after: 'weekend' }];
  const friday = { ...initial, transcript: [weekend], prompts };
  const refs = [...new Set(weekend.parts.flatMap(part => 'refs' in part ? part.refs : []))];
  const all = [...september, ...last].flatMap<{ id: string }>(day => day.records);
  const records = refs.map(id => all.find(record => record.id === id));
  fetchSample.mockResolvedValueOnce(Response.json(friday))
    .mockResolvedValueOnce(Response.json({ revision: first, records }))
    .mockResolvedValueOnce(Response.json({ revision: second, turn: quiet, evidence: [] }))
    .mockResolvedValueOnce(Response.json({ ...friday, revision: second, transcript: [weekend, quiet] }))
    .mockResolvedValueOnce(Response.json({ ...initial, prompts: [...initial.prompts, { ...weekend, after: null }] }))
    .mockRejectedValueOnce(new Error('Lost answer'))
    .mockResolvedValueOnce(Response.json({ ...friday, revision: second }))
    .mockResolvedValueOnce(Response.json({ revision: second, records }));
  render(<DemoVisit onExit={vi.fn()} />);
  fireEvent.click(within(await screen.findByRole('complementary')).getByRole('button', { name: '周五下班后' }));
  fireEvent.click(screen.getByText(/条记忆引用/));
  const original = await screen.findByText('11/24 21:16');
  fireEvent.click(screen.getByText(quiet.user));
  fireEvent.click(screen.getByText('直接看回复'));
  expect(await screen.findByText('嗯，我在。')).toBeVisible();
  expect(original).toBeInTheDocument();
  expect(fetchSample).toHaveBeenCalledTimes(4);
  await resetVisit();
  await waitFor(() => expect(original).not.toBeInTheDocument());
  fireEvent.click(within(await screen.findByRole('complementary')).getByRole('button', { name: '周五下班后' }));
  fireEvent.click(screen.getByText('跳过演示'));
  fireEvent.click(await screen.findByText(/条记忆引用/));
  expect(await screen.findByText('11/24 21:16')).toBeVisible();
  expect(fetchSample).toHaveBeenCalledTimes(8);
});

it('opens the latest permitted question after adding a chapter directly from Experiences', async () => {
  const prompts = [turn('resume'), turn('album-after')].map(row => ({ id: row.id, user: row.user, after: row.after ?? null }));
  fetchSample.mockResolvedValueOnce(Response.json({ ...initial, prompts, decisions: { pin: 'accepted' } }))
    .mockReturnValueOnce(delayed<Response>().pending);
  render(<DemoVisit onExit={vi.fn()} />);
  fireEvent.click(within(await screen.findByRole('complementary')).getByRole('button', { name: '摄影地图' }));
  fireEvent.click(screen.getByText('跳过演示'));
  expect(screen.getByText(turn('album-after').user)).toBeVisible();
  expect(screen.queryByText(turn('resume').user)).toBeNull();
});

it.each([
  ['waiting', '把几次听歌放在一起看'],
  ['accepted', '查看已保存的听歌经历'],
  ['dismissed', '查看三天的原曲记录'],
])('offers the correct song destination after %s', async (decision, label) => {
  const actions = decision === 'waiting' ? { tower: [{ to: 'accepted' }, { to: 'dismissed' }] } : {};
  const decisions = decision === 'waiting' ? {} : { tower: decision };
  fetchSample.mockResolvedValueOnce(Response.json({ ...sample, actions, decisions, transcript: [train, turn('count')] }))
    .mockResolvedValueOnce(Response.json({ revision: second, records: evidence }));
  render(<DemoVisit onExit={vi.fn()} />);
  const link = await screen.findByRole('button', { name: label });
  await openTrainEvidence();
  await screen.findByText('11/24 09:12');
  if (decision === 'dismissed') {
    const tracks = last.flatMap<{ id: string }>(day => day.records).filter(row => ['1124-1035', '1203-0817', '1210-1814'].includes(row.id));
    fetchSample.mockResolvedValueOnce(Response.json({ revision: second, records: tracks }));
    fireEvent.click(link);
    const originals = within(await screen.findByRole('dialog'));
    expect(await originals.findAllByText('花の塔 · さユり')).toHaveLength(3);
    expect(fetchSample.mock.calls[2][0]).toBe(launch.baseUrl + '/demo/evidence');
  }
});

it('keeps weekend as an open question and ties the correction and its next step to camping', async () => {
  const actions = { camp: [{ to: 'dismissed', title: 'internal action' }, { to: 'clarified' }] };
  const list = { revision: first, origin: 'curated', items: memories, recaps: [], entities: [] };
  const after = { ...initial, revision: second, decisions: { camp: 'dismissed' }, prompts: [{ ...turn('reject'), after: 'gear' }] };
  const third = 'c'.repeat(32);
  const resolved = { ...list, items: memories.filter(item => item.id !== 'camp') };
  fetchSample.mockResolvedValueOnce(Response.json({ ...initial, actions }))
    .mockResolvedValueOnce(Response.json(list))
    .mockResolvedValueOnce(Response.json({ revision: second, id: 'camp', decision: 'dismissed', effect: 'internal effect' }))
    .mockResolvedValueOnce(Response.json(after))
    .mockResolvedValueOnce(Response.json({ ...resolved, revision: second }))
    .mockResolvedValueOnce(Response.json({ turn: turn('reject'), revision: third, evidence: [] }))
    .mockResolvedValueOnce(Response.json({ ...after, revision: third, transcript: [turn('reject')] }))
    .mockResolvedValueOnce(Response.json({ ...resolved, revision: third }));
  render(<DemoVisit onExit={vi.fn()} />);
  fireEvent.click(await screen.findByRole('button', { name: '记忆' }));
  expect(await screen.findByText('这 90 天的记忆')).toBeVisible();
  expect(screen.getByRole('button', { name: '待确认' })).toHaveTextContent('待确认1');
  fireEvent.click(screen.getByRole('button', { name: '关于你' }));
  expect(await screen.findByText('周末的安排')).toBeVisible();
  expect(screen.getByText('还没定下来的事')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '七号有件事想问问你' }));
  expect(screen.getByRole('heading', { name: '露营装备' })).toHaveFocus();
  expect(screen.queryByText('周末的安排')).toBeNull();
  expect(screen.getByText(/你自己想去露营吗/)).toBeVisible();
  fireEvent.click(screen.getByText('这条猜错了'));
  const outcome = await screen.findByText(/8 条浏览记录都还在/);
  expect(outcome).toBeVisible();
  expect(screen.getByRole('button', { name: '待确认' })).toHaveTextContent(/^待确认$/);
  expect(screen.queryByText('internal effect')).toBeNull();
  expect(screen.queryByText('这条猜错了')).toBeNull();
  const ask = screen.getByRole('button', { name: '问七号「现在你觉得我喜欢露营吗？」' });
  expect(ask).toHaveFocus();
  expect(screen.getByRole('button', { name: '看 8 条原始记录' })).toBeVisible();
  fireEvent.click(ask);
  fireEvent.click(screen.getByText('直接看回复'));
  expect(await screen.findByText(turn('reject').parts[0].text)).toBeVisible();
  expect(fetchSample.mock.calls.filter(([url]) => String(url).endsWith('/ask'))).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: '返回上一页' }));
  expect(await screen.findByRole('button', { name: '待确认' })).toHaveAttribute('aria-current', 'page');
  expect(await screen.findByRole('button', { name: '看看七号后来怎么回答的' })).toHaveFocus();
  expect(screen.getByText(/8 条浏览记录都还在/)).toBeVisible();
});

it('only discards a started visit when leaving is confirmed', async () => {
  fetchSample.mockResolvedValueOnce(Response.json({ ...sample, decisions: { pin: 'accepted' } }))
    .mockResolvedValueOnce(Response.json({ revision: second, records: evidence }));
  const onExit = vi.fn();
  render(<DemoVisit onExit={onExit} />);
  await openTrainEvidence();
  await screen.findByText('11/24 10:35');
  fireEvent.click(screen.getByText('退出示例'));
  expect(onExit).not.toHaveBeenCalled();
  fireEvent.click(within(screen.getByRole('dialog')).getByText('取消'));
  expect(screen.getByText('11/24 10:35')).toBeVisible();
  fireEvent.click(screen.getByText('退出示例'));
  fireEvent.click(within(screen.getByRole('dialog')).getByText('退出示例'));
  await waitFor(() => expect(onExit).toHaveBeenCalledWith('welcome'));
  expect(invoke.mock.calls.map(([cmd]) => cmd)).toEqual(['start_demo_visit', 'stop_demo_visit']);
});

it('keeps one bookshop link with the latest nickname answer and starts keyboard navigation there', async () => {
  const blue = turn('blue');
  const tenant = turn('tenant');
  fetchSample.mockResolvedValueOnce(Response.json({ ...initial, transcript: [blue, tenant] }));
  render(<DemoVisit onExit={vi.fn()} />);
  fireEvent.click(within(await screen.findByRole('complementary')).getByRole('button', { name: '书店的白猫' }));
  expect(document.activeElement).toHaveTextContent(tenant.parts[0].text);
  const link = screen.getByRole('button', { name: '翻到第一次见它的对话' });
  expect(link.closest('footer')).toBeVisible();
  expect(link.closest('article')).toBeNull();
});

it('restores the original link, offset and disclosure when returning to an earlier reply', async () => {
  fetchSample.mockResolvedValueOnce(Response.json({ ...sample, transcript: [train, turn('count')] }))
    .mockResolvedValueOnce(Response.json({ revision: second, records: evidence }))
    .mockImplementationOnce(() => delayed<Response>().pending);
  render(<DemoVisit onExit={vi.fn()} />);
  await openTrainEvidence();
  await screen.findByText('11/24 10:35');
  const button = () => screen.getByRole('button', { name: i18n.t('chat.trainDay', { ns: 'demo' }) });
  const viewport = () => button().closest<HTMLElement>('.overflow-y-auto')!;
  viewport().scrollTop = 42;
  fireEvent.click(button());
  fireEvent.click(screen.getByRole('button', { name: '返回上一页' }));
  expect(button()).toHaveFocus();
  expect(viewport().scrollTop).toBe(42);
  expect(screen.getByRole('button', { name: '4 条记忆引用' })).toHaveAttribute('aria-expanded', 'true');
  expect(screen.getByText('11/24 10:35')).toBeVisible();
});

it('keeps a reader who scrolled up in place when another reply arrives', async () => {
  const count = turn('count');
  const after = { ...sample, prompts: [{ ...count, after: 'train' }] };
  const revision = 'c'.repeat(32);
  fetchSample.mockResolvedValueOnce(Response.json(after))
    .mockResolvedValueOnce(Response.json({ revision: second, records: evidence }))
    .mockResolvedValueOnce(Response.json({ revision, turn: count, evidence: [] }))
    .mockResolvedValueOnce(Response.json({ ...after, revision, transcript: [train, count] }));
  render(<DemoVisit onExit={vi.fn()} />);
  await openTrainEvidence();
  const record = await screen.findByText('11/24 10:35');
  const viewport = record.closest<HTMLElement>('.overflow-y-auto')!;
  Object.defineProperties(viewport, { scrollHeight: { value: 850 }, clientHeight: { value: 250 } });
  viewport.scrollTop = 120;
  fireEvent.scroll(viewport);
  fireEvent.click(screen.getByText(count.user));
  fireEvent.click(screen.getByText('直接看回复'));
  await screen.findByText(count.parts[0].text);
  expect(viewport.scrollTop).toBe(120);
});
