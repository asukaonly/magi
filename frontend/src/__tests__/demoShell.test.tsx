import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { PreAppWindowFrame } from '@/components/layout/PreAppWindowFrame';
import { DemoWorkspace } from '@/components/demo/DemoWorkspace';
import { demoResponses } from '@/runtime/demo/contracts';
import type { DemoClient } from '@/runtime/demo/client';
import edition from '../../../demo-content/cheng/manifest.json';
import memories from '../../../demo-content/cheng/memories.json';
import recaps from '../../../demo-content/cheng/recaps.json';
import stories from '../../../demo-content/cheng/stories.json';
import dialogues from '../../../demo-content/cheng/dialogues.json';

const revision = 'a'.repeat(32);
const state = demoResponses.state.parse({
  revision, edition, stories, mode: 'offline_sample', search: 'local_keyword', answers: 'scripted',
  days: Array.from({ length: 90 }, (_, i) => ({
    date: new Date(Date.parse(edition.begins) + i * 86400000).toISOString().slice(0, 10), count: 0,
  })),
  transcript: [{ ...dialogues.find(turn => turn.id === 'train'), origin: 'scripted' }],
  prompts: [], actions: {}, decisions: {},
});

function workspace() {
  const client: DemoClient = {
    ask: vi.fn(), decide: vi.fn(), dispose: vi.fn(), evidence: vi.fn(), reset: vi.fn(),
    thread: vi.fn(), state: vi.fn(),
    memories: vi.fn().mockResolvedValue({ revision, items: memories.filter(row => row.id !== 'camp'), recaps }),
    search: vi.fn().mockResolvedValue({ revision, records: [], next_cursor: null }),
    timeline: vi.fn().mockReturnValue(new Promise(() => {})),
    experiences: vi.fn().mockResolvedValue({ revision, saved: [], suggestions: [] }),
  };
  const exit = vi.fn();
  const cache = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } });
  render(<PreAppWindowFrame>
    <QueryClientProvider client={cache}>
      <DemoWorkspace session={{ state, client }} onExit={exit} restart={vi.fn()} />
    </QueryClientProvider>
  </PreAppWindowFrame>);
  return { client, exit, user: userEvent.setup(), button: (name: string) => screen.getByRole('button', { name }) };
}

beforeEach(async () => {
  await i18n.changeLanguage('zh-CN');
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it('shows six isolated sessions and keeps timeline and memory controls in one title bar', async () => {
  const { client, user, button, exit } = workspace();
  const side = within(screen.getByRole('complementary'));
  expect(side.getByText('七号')).toBeVisible();
  expect(side.getByText('示例空间 · 陪伴 90 天')).toBeVisible();
  expect(side.getAllByRole('button')).toHaveLength(9);
  for (const story of stories) {
    expect(side.getByRole('button', { name: story.short })).not.toHaveAttribute('aria-haspopup');
  }
  await user.click(side.getByRole('button', { name: stories[1].short }));
  await user.click(button('时间线'));
  const title = screen.getByTestId('desktop-title-bar');
  expect(title).toContainElement(button('按时间'));
  const experiences = button('经历');
  await user.click(experiences);
  expect(experiences).toHaveAttribute('aria-current', 'page');
  expect(experiences).toHaveFocus();
  expect(button('时间线')).toHaveAttribute('aria-current', 'page');
  await user.click(button('记忆'));
  expect(title).toContainElement(button('关于你'));
  await user.click(button('记忆故事'));
  const summaries = await screen.findAllByRole('listitem');
  expect(summaries).toHaveLength(recaps.length);
  for (const [index, recap] of recaps.entries()) {
    const dates = summaries[index].querySelectorAll('time');
    expect(Array.from(dates, item => item.dateTime)).toEqual([...new Set([recap.start, recap.end])]);
  }
  await user.click(button('找记忆'));
  expect(button('记忆')).toHaveAttribute('aria-current', 'page');
  expect(button('找记忆')).toHaveAttribute('aria-current', 'page');
  expect(client.search).toHaveBeenCalledTimes(1);
  await user.click(button('返回上一页'));
  expect(button('记忆故事')).toHaveAttribute('aria-current', 'page');
  await user.click(button('对话'));
  expect(side.getByRole('button', { name: stories[1].short })).toHaveAttribute('aria-current', 'page');
  expect(client.ask).not.toHaveBeenCalled();
  await user.click(button('退出示例'));
  expect(exit).toHaveBeenCalledWith('welcome');
  expect(screen.queryByRole('dialog')).toBeNull();
});

it.each(['return', 'Escape'])('replays without replacing an unfinished search and restores focus on %s', async mode => {
  const { client, user, button, exit } = workspace();
  await user.click(button('记忆'));
  await user.click(button('找记忆'));
  const field = screen.getByRole('textbox');
  await user.type(field, '折页');
  await user.click(button('更多操作'));
  await user.click(await screen.findByRole('menuitem', { name: '重看开场' }));
  const player = within(await screen.findByRole('dialog', { name: '重看开场' }));
  const scene = player.getByRole('region', { name: '小澄的 90 天' });
  await waitFor(() => expect(scene).toHaveFocus());
  await user.keyboard(' ');
  expect(player.getByRole('button', { name: '播放' })).toBeVisible();
  if (mode === 'return') await user.click(player.getByRole('button', { name: '回到刚才的页面' }));
  else await user.keyboard('{Escape}');
  await waitFor(() => expect(button('更多操作')).toHaveFocus());
  expect(screen.getByRole('textbox')).toBe(field);
  expect(field).toHaveValue('折页');
  expect(client.search).toHaveBeenCalledTimes(1);
  expect(client.ask).not.toHaveBeenCalled();
  expect(client.reset).not.toHaveBeenCalled();
  expect(client.decide).not.toHaveBeenCalled();
  expect(exit).not.toHaveBeenCalled();
});

it('keeps the temporary controls available when the sidebar is collapsed', async () => {
  const { user, button, client } = workspace();
  await user.click(button(i18n.t('shell.hideSidebar', { ns: 'app' })));
  expect(screen.queryByRole('complementary')).toBeNull();
  const title = within(screen.getByTestId('desktop-title-bar'));
  expect(title.getByText('示例空间')).toBeVisible();
  await user.click(button('更多操作'));
  await user.click(await screen.findByRole('menuitem', { name: '从头体验' }));
  const confirm = await screen.findByRole('dialog');
  await user.click(within(confirm).getByRole('button', { name: i18n.t('common.cancel', { ns: 'app' }) }));
  expect(client.reset).not.toHaveBeenCalled();
  await waitFor(() => expect(button('更多操作')).toHaveFocus());
  await user.click(button(i18n.t('shell.showSidebar', { ns: 'app' })));
  expect(screen.getByRole('complementary')).toBeVisible();
});

it.each(['zh-CN', 'en'])('matches the live memory navigation and browses only sample source records in %s', async lang => {
  await i18n.changeLanguage(lang);
  const { client, user, button } = workspace();
  const demo = i18n.getFixedT(lang, 'demo');
  const app = i18n.getFixedT(lang, 'app');
  await user.click(button(demo('nav.memory')));
  const tabs = within(screen.getByTestId('desktop-title-bar')).getByRole('navigation', { name: app('shell.memory') });
  expect(within(tabs).getAllByRole('button').map(el => el.getAttribute('aria-label'))).toEqual(
    ['overview', 'portrait', 'pending', 'memories', 'recall', 'sources'].map(key => app(`memory.nav.${key}`)),
  );
  expect(button(app('memory.nav.overview'))).toHaveAttribute('aria-current', 'page');
  await user.click(await screen.findByRole('button', { name: demo('origin.all') }));
  expect(button(app('memory.nav.sources'))).toHaveAttribute('aria-current', 'page');
  for (const [source, count] of Object.entries(edition.sources)) {
    const name = demo('memory.browse', { source: demo(`sources.${source}`) });
    expect(button(name)).toHaveTextContent(demo(source === 'chat' ? 'origin.messages' : 'origin.records', { count }));
    await user.click(button(name));
    expect(button(app('memory.nav.sources'))).toHaveAttribute('aria-current', 'page');
    expect(client.search).toHaveBeenLastCalledWith(expect.objectContaining({ source, query: '' }), expect.any(AbortSignal));
    await user.click(button(demo('previous')));
    expect(button(name)).toHaveFocus();
  }
  await user.click(button(demo('previous')));
  expect(button(app('memory.nav.overview'))).toHaveAttribute('aria-current', 'page');
  expect(client.ask).not.toHaveBeenCalled();
  expect(client.decide).not.toHaveBeenCalled();
});

it('expands only the linked change and restores keyboard position when revisiting the portrait', async () => {
  const { user, button } = workspace();
  await user.click(button('记忆'));
  await user.click(await screen.findByRole('button', { name: '看看口味怎么变了' }));
  expect(button('关于你')).toHaveAttribute('aria-current', 'page');
  expect(screen.getByRole('heading', { name: '下午喝什么' })).toHaveFocus();
  const toggles = screen.getAllByRole('button', { name: '查看变化' });
  expect(toggles.filter(toggle => toggle.getAttribute('aria-expanded') === 'true')).toHaveLength(1);
  const cup = memories.find(item => item.id === 'cup')!;
  expect(screen.getByText(cup.history![0].text)).toBeVisible();
  toggles[0].focus();
  await user.keyboard('{Enter}');
  expect(screen.queryByText(cup.history![0].text)).toBeNull();
  await user.click(button('时间线'));
  await user.click(button('返回上一页'));
  expect(screen.getAllByRole('button', { name: '查看变化' })[0]).toHaveFocus();
  expect(screen.queryByText(cup.history![0].text)).toBeNull();
});

it('uses the frozen calendar and only shows exact bundled pictures in the source gallery', async () => {
  const { client, user, button } = workspace();
  vi.mocked(client.search).mockResolvedValue({ revision, partial: false, next_cursor: null, records: [
    { source: 'photo', at: '2025-11-23T08:44:00+09:00', id: '1123-0844', place: '京都' },
    { source: 'photo', at: '2025-11-23T08:45:00+09:00', id: '1123-0845', place: '无图' },
  ] });
  await user.click(button('记忆'));
  await user.click(button('来源'));
  const demo = i18n.getFixedT('zh-CN', 'demo');
  await user.click(button(demo('memory.browse', { source: demo('sources.photo') })));
  await user.click(await screen.findByText('有图记录 · 1'));
  expect(screen.queryByText('无图')).toBeNull();
  expect(document.querySelectorAll('[data-demo-photo]')).toHaveLength(1);
  await user.click(document.querySelector('[data-demo-photo]')!);
  expect(await screen.findByRole('dialog')).toHaveTextContent('08:44');
  await user.keyboard('{Escape}');
  await user.click(button('全部记录'));
  expect(screen.getByText('无图')).toBeVisible();
  await user.click(screen.getByText('全部'));
  await user.click(await screen.findByText('近 7 天'));
  expect(client.search).toHaveBeenLastCalledWith(expect.objectContaining({
    source: 'photo', start: '2025-12-13', end: '2025-12-19',
  }), expect.any(AbortSignal));
  await user.click(await screen.findByText('京都'));
  expect(client.timeline).toHaveBeenCalled();
  await user.click(button('返回上一页'));
  expect(await screen.findByText('无图')).toBeVisible();
  expect(screen.getByText('近 7 天')).toBeVisible();
  await user.click(button('返回来源'));
  expect(button(demo('memory.browse', { source: demo('sources.photo') }))).toHaveFocus();
});
