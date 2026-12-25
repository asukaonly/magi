import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';

import { MemoryRecallPage } from '@/pages/memory-pages/MemoryRecallPage';
import { useMemory } from '@/hooks/useMemory';
import { useDeveloperMode } from '@/hooks/useDeveloperMode';
import { memoryApi } from '@/api/modules/memory';
import { firstContextEvent } from './fixtures/firstContextMemory';

vi.mock('react-i18next', () => {
  const labels: Record<string, string> = {
    'memory.recall.title': '回忆',
    'memory.facts.unavailable': '完整事实暂不可用',
    'memory.governance.statuses.needsReview': '待确认',
    'memory.governance.statuses.active': '有效',
    'memory.sources.user_authored': '你写下的内容',
    'memory.l1.domains.user_authored': '用户写入',
    'memory.recall.subtitle': '用自然语言把过去翻出来',
    'memory.recall.searchPlaceholder': '想找一段对话…',
    'memory.recall.emptyStateIntro': 'magi 对你的了解还很有限',
    'memory.recall.manualEntry': '手动添加一条记忆',
    'memory.recall.rawLayersToggle': '按 14 层原始结构查看',
    'memory.recall.advancedToggle': '调试细节',
    'memory.recall.noResults': '没找到合适的记忆',
    'memory.recall.searching': '正在找相关记忆',
    'memory.recall.groups.memories': '回忆与经历',
    'memory.recall.groups.aboutYou': '关于你的事实与关系',
    'memory.recall.groups.records': '原始轨迹记录',
    'memory.recall.sections.events': '原始记忆',
    'memory.recall.sections.procedures': '做事方式',
    'memory.recall.sections.workbench': '当前上下文',
  };
  const t = (key: string, opts?: { defaultValue?: string }) => labels[key] ?? opts?.defaultValue ?? key;
  return { useTranslation: () => ({ t, i18n: { language: 'zh-CN' } }) };
});

vi.mock('@/hooks/useMemory');
vi.mock('@/hooks/useDeveloperMode', () => ({
  useDeveloperMode: vi.fn(() => false),
}));
vi.mock('@/components/empty-state/EmptyStateAvailableSources', () => ({
  EmptyStateAvailableSources: () => <div data-testid="available-sources" />,
}));

const renderPage = (recallEventId?: string) => render(
  <MemoryRouter initialEntries={[{ pathname: '/memory/recall', state: { recallEventId } }]}>
    <MemoryRecallPage />
  </MemoryRouter>
);

beforeEach(() => {
  vi.mocked(useDeveloperMode).mockReturnValue(false);
  vi.mocked(useMemory).mockReturnValue({
    loading: false,
    stats: { stored_records: 0, l1: { event_count: 0 }, l2: { relation_count: 0, assertion_count: 0 }, l3: { summary_count: 0 }, l4: { skill_count: 0 } },
    searchQuery: '',
    setSearchQuery: vi.fn(),
    searchResults: { l1_events: [], l2_relationships: [], l2_entity_cards: [], l3_reflections: [], l4_procedures: [], trace: {} },
    searching: false,
    handleSearch: vi.fn(),
    refreshAll: vi.fn(),
  } as unknown as ReturnType<typeof useMemory>);
});

describe('MemoryRecallPage', () => {
  afterEach(() => { vi.restoreAllMocks(); });

  it('rechecks a visible original and pre-fills an editable excerpt without starting a search', async () => {
    const read = vi.spyOn(memoryApi, 'getL1Events').mockResolvedValue({
      items: [{ ...firstContextEvent, source: 'history_import', event_id: 'hi', content: '# 青柚陶艺坊\n海盐蓝的杯子' }],
      total: 1, limit: 1, offset: 0,
    });
    const original = vi.mocked(useMemory)();
    const { setSearchQuery, handleSearch } = original;
    vi.mocked(useMemory).mockReturnValue({ ...original, searchQuery: '海盐蓝的杯子' });
    renderPage('hi');
    expect(await screen.findByText('memory.recall.fromRecord')).toBeInTheDocument();
    expect(read).toHaveBeenCalledWith({ event_id: 'hi', limit: 1 });
    expect(setSearchQuery).toHaveBeenCalledWith('海盐蓝的杯子');
    expect(handleSearch).not.toHaveBeenCalled();
  });

  it('does not restore a forgotten record from the navigation state', async () => {
    vi.spyOn(memoryApi, 'getL1Events').mockResolvedValue({ items: [], total: 0, limit: 1, offset: 0 });
    const { setSearchQuery } = vi.mocked(useMemory)();
    renderPage('deleted');
    expect(await screen.findByText('memory.recall.unavailableRecord')).toBeInTheDocument();
    expect(setSearchQuery).not.toHaveBeenCalled();
  });

  it('keeps expanded dialogue neighbors out of results and retains evidence for a multi-record summary', async () => {
    const original = vi.mocked(useMemory)();
    const hit = { event_id: 'one', content: 'The pottery studio' };
    const question = { event_id: 'question', content: 'Where can I buy flowers?', conversation_only: true };
    const reply = { event_id: 'reply', content: 'Try the market.', conversation_only: true };
    vi.mocked(useMemory).mockReturnValue({ ...original, searchResults: {
      ...original.searchResults,
      l1_events: [hit],
      l1_evidence_bundles: [{
        hit_event_ids: ['one'], events: [question, reply, hit], answer_events: [hit], neighbor_expansion_applied: true,
      }],
      l1_timeline_summary: [
        { supporting_event_ids: ['one'], summary: 'Another copy' },
        { supporting_event_ids: ['one', 'two'], summary: 'Two visits' },
      ],
    } });
    const read = vi.spyOn(memoryApi, 'getL1Events').mockImplementation(async ({ event_id = '' } = {}) => ({
      items: [{ ...firstContextEvent, event_id, content: `Visit ${event_id}` }], total: 1, limit: 1, offset: 0,
    }));
    renderPage();
    expect(screen.getAllByRole('heading', { level: 3 }).map(element => element.textContent))
      .toEqual(['The pottery studio', 'Two visits']);
    await userEvent.click(within(screen.getAllByRole('article')[1]).getByRole('button'));
    expect(await screen.findByText('Visit one')).toBeVisible();
    expect(await screen.findByText('Visit two')).toBeVisible();
    expect(read.mock.calls.map(([params]) => params?.event_id)).toEqual(['one', 'two']);
  });

  it.each([false, true])('preserves governed hits missing from the ranked list without adding neighbors (dialogue %s)', (includeConversation) => {
    const original = vi.mocked(useMemory)();
    const ranked = { event_id: 'ranked', content: 'First hit' };
    const missing = { event_id: 'missing', content: 'Additional hit' };
    const neighbor = { event_id: 'other', content: 'Not a hit' };
    const unavailable = { event_id: 'blocked', content: 'No longer eligible' };
    const dialogue = { event_id: 'reply', content: 'Response', l1_retrieval_scope: 'conversation_only' };
    vi.mocked(useMemory).mockReturnValue({ ...original, includeConversation, searchResults: {
      ...original.searchResults, l1_events: [ranked],
      l1_evidence_bundles: [{
        hit_event_ids: ['missing', 'ranked', 'blocked', 'reply'],
        events: [ranked, missing, neighbor, unavailable, dialogue],
        answer_events: [neighbor, missing, ranked, dialogue],
      }],
      l1_timeline_summary: [{ supporting_event_ids: ['missing'], summary: 'Duplicate copy' }],
    } });
    renderPage();
    expect(within(screen.getByTestId('memory-recall-group-records')).getAllByRole('heading', { level: 3 })
      .map(element => element.textContent)).toEqual(['First hit', 'Additional hit']);
    if (includeConversation) expect(screen.getByTestId('memory-recall-group-dialogue')).toHaveTextContent('Response');
    else expect(screen.queryByText('Response')).toBeNull();
  });

  it('shows a session context bundle only in the developer raw view, even if it has multiple hits', async () => {
    vi.mocked(useDeveloperMode).mockReturnValue(true);
    const original = vi.mocked(useMemory)();
    vi.mocked(useMemory).mockReturnValue({ ...original, searchResults: {
      ...original.searchResults, l1_evidence_bundles: [{ hit_event_ids: ['one', 'two'], events: [] }],
    } });
    renderPage();
    expect(screen.queryByRole('article')).toBeNull();
    await userEvent.click(screen.getByText('按 14 层原始结构查看'));
    expect(screen.getByTestId('memory-recall-group-l1_evidence_bundles')).toBeVisible();
  });

  it('waits for a separate Enter after the input method confirms a candidate', () => {
    const original = vi.mocked(useMemory)();
    vi.mocked(useMemory).mockReturnValue({ ...original, searchQuery: '本地' });
    renderPage();
    const field = screen.getByRole('textbox', { name: '想找一段对话…' });
    fireEvent.compositionStart(field);
    fireEvent.keyDown(field, { key: 'Enter' });
    fireEvent.compositionEnd(field);
    fireEvent.keyDown(field, { key: 'Enter', keyCode: 229 });
    fireEvent.keyDown(field, { key: 'Enter', isComposing: true });
    expect(original.handleSearch).not.toHaveBeenCalled();
    fireEvent.keyDown(field, { key: 'Enter' });
    expect(original.handleSearch).toHaveBeenCalledTimes(1);
  });

  it('offers bounded continuation without reporting a miss or exposing the cursor', async () => {
    const original = vi.mocked(useMemory)();
    const cursor = 'A'.repeat(32);
    vi.mocked(useMemory).mockReturnValue({
      ...original,
      searchQuery: 'ferry',
      searchResults: { ...original.searchResults, trace: { archive_coverage: {
        status: 'partial', reason: 'scan_budget', scanned_files: 8, total_candidate_files: 9,
        scanned_rows: 1024, errors: 0, oldest_scanned_ts: 1750000000,
        budget_exhausted: true, next_cursor: cursor,
      } } },
    });
    renderPage();
    await userEvent.click(screen.getByRole('button', { name: 'common.search' }));
    expect(screen.getByRole('status')).toHaveTextContent('memory.recall.archiveProgress');
    expect(screen.queryByText('没找到合适的记忆')).not.toBeInTheDocument();
    expect(document.body).not.toHaveTextContent(cursor);
    await userEvent.click(screen.getByRole('button', { name: 'memory.recall.continue' }));
    expect(original.handleSearch).toHaveBeenLastCalledWith(undefined, cursor);
  });

  it('distinguishes incomplete archive reads and separates questions from original observations', async () => {
    const original = vi.mocked(useMemory)();
    const setIncludeConversation = vi.fn();
    vi.mocked(useMemory).mockReturnValue({
      ...original, setIncludeConversation, includeConversation: true, searchQuery: 'ferry',
      searchResults: { ...original.searchResults, l1_events: [
        { event_id: 'q', content: 'Where is the ferry?', conversation_only: true },
        { event_id: 'answer', content: 'Ferry boarding ticket', archived: true },
      ], trace: { archive_coverage: {
        status: 'partial', reason: 'archive_read_failed', scanned_files: 2, total_candidate_files: 9,
        scanned_rows: 2, errors: 1, oldest_scanned_ts: null,
        budget_exhausted: false, next_cursor: null,
      } } },
    });
    renderPage();
    await userEvent.click(screen.getByRole('button', { name: 'common.search' }));
    expect(screen.getByRole('alert')).toHaveTextContent('memory.recall.archiveErrors');
    expect(screen.getByTestId('memory-recall-group-dialogue')).toHaveTextContent('Where is the ferry?');
    const originals = screen.getByTestId('memory-recall-group-records');
    expect(originals).toHaveTextContent('Ferry boarding ticket');
    expect(originals).not.toHaveTextContent('Where is the ferry?');
    await userEvent.click(screen.getByRole('checkbox', { name: 'memory.recall.includeConversation' }));
    expect(setIncludeConversation).toHaveBeenCalledWith(false);
  });

  it('shows incomplete semantic retrieval without claiming there are no memories', async () => {
    const original = vi.mocked(useMemory)();
    vi.mocked(useMemory).mockReturnValue({ ...original, searchQuery: 'ferry', searchResults: { ...original.searchResults, trace: { assertion_semantic_incomplete: true } } });
    renderPage();
    await userEvent.click(screen.getByRole('button', { name: 'common.search' }));
    expect(screen.getByRole('alert')).toHaveTextContent('memory.recall.partial');
    expect(screen.queryByText('没找到合适的记忆')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'common.retry' })).toBeInTheDocument();
  });

  it('shows a retryable error instead of an empty-result claim', async () => {
    const original = vi.mocked(useMemory)();
    const handleSearch = vi.fn();
    vi.mocked(useMemory).mockReturnValue({ ...original, searchQuery: 'ferry', searchError: true, handleSearch });
    renderPage();
    expect(screen.getByRole('alert')).toHaveTextContent('memory.recall.searchFailed');
    expect(screen.queryByText('没找到合适的记忆')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'common.retry' }));
    expect(handleSearch).toHaveBeenCalledOnce();
    expect(screen.getByRole('button', { name: 'common.search' })).toBeInTheDocument();
  });

  it('does not render the page header card', () => {
    renderPage();
    expect(screen.queryByTestId('memory-page-header')).not.toBeInTheDocument();
    expect(screen.queryByText('回忆')).not.toBeInTheDocument();
  });

  it('shows the cold-start guide when there are no memories yet', () => {
    renderPage();
    expect(screen.getByText('magi 对你的了解还很有限')).toBeInTheDocument();
    expect(screen.getByTestId('available-sources')).toBeInTheDocument();
    expect(screen.getByText('手动添加一条记忆')).toBeInTheDocument();
  });

  it('hides the cold-start guide when overview stats already include memories', () => {
    vi.mocked(useMemory).mockReturnValue({
      loading: false,
      stats: {
        stored_records: 12,
        l1: { event_count: 8 },
        l2: { relation_count: 1, assertion_count: 2 },
        l3: { summary_count: 1 },
        l4: { skill_count: 0 },
      },
      searchQuery: '',
      setSearchQuery: vi.fn(),
      searchResults: { l1_events: [], l2_relationships: [], l2_entity_cards: [], l3_reflections: [], l4_procedures: [], trace: {} },
      searching: false,
      handleSearch: vi.fn(),
      refreshAll: vi.fn(),
    } as unknown as ReturnType<typeof useMemory>);

    renderPage();

    expect(screen.queryByText('magi 对你的了解还很有限')).not.toBeInTheDocument();
    expect(screen.queryByTestId('available-sources')).not.toBeInTheDocument();
    expect(screen.queryByText('手动添加一条记忆')).not.toBeInTheDocument();
  });

  it('renders returned memory search results', () => {
    vi.mocked(useMemory).mockReturnValue({
      loading: false,
      stats: { stored_records: 0, l1: { event_count: 0 }, l2: { relation_count: 0, assertion_count: 0 }, l3: { summary_count: 0 }, l4: { skill_count: 0 } },
      searchQuery: '东京',
      setSearchQuery: vi.fn(),
      searchResults: {
        l1_events: [
          {
            event_id: 'evt-1',
            content: '在东京站附近看到了很安静的夜景',
            source_type: 'manual',
          },
        ],
        l2_relationships: [],
        l2_entity_cards: [],
        l3_reflections: [],
        l4_procedures: [],
        trace: {},
      },
      searching: false,
      handleSearch: vi.fn(),
      refreshAll: vi.fn(),
    } as unknown as ReturnType<typeof useMemory>);

    renderPage();

    expect(screen.getByText('在东京站附近看到了很安静的夜景')).toBeInTheDocument();
  });

  it('searches without exposing a manual mode selector', async () => {
    const handleSearch = vi.fn();
    vi.mocked(useMemory).mockReturnValue({
      loading: false,
      stats: { stored_records: 0, l1: { event_count: 0 }, l2: { relation_count: 0, assertion_count: 0 }, l3: { summary_count: 0 }, l4: { skill_count: 0 } },
      searchQuery: '东京',
      setSearchQuery: vi.fn(),
      searchResults: { l1_events: [], l2_relationships: [], l2_entity_cards: [], l3_reflections: [], l4_procedures: [], trace: {} },
      searching: false,
      handleSearch,
      refreshAll: vi.fn(),
    } as unknown as ReturnType<typeof useMemory>);

    const user = userEvent.setup();
    renderPage();

    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();
    const active = screen.getByRole('tab', { name: 'memory.recall.history.active' });
    const history = screen.getByRole('tab', { name: 'memory.recall.history.tab' });
    expect(screen.getByTestId('memory-sub-toolbar')).toContainElement(active);
    expect(active).toHaveAttribute('aria-selected', 'true');
    active.focus();
    await user.keyboard('{ArrowRight}');
    expect(history).toHaveFocus();
    expect(history).toHaveAttribute('aria-selected', 'true');
    await user.keyboard('{Home}');
    expect(active).toHaveFocus();
    expect(active).toHaveAttribute('aria-selected', 'true');
    const searchSection = screen.getByTestId('memory-recall-search');
    const searchButton = searchSection.querySelector('button.bg-primary');
    expect(searchButton).toBeInstanceOf(HTMLButtonElement);
    await user.click(searchButton as HTMLButtonElement);
    expect(handleSearch).toHaveBeenCalledWith();
  });

  it('shows progress instead of no results while a search is pending', async () => {
    const handleSearch = vi.fn();
    let memoryState = {
      loading: false,
      stats: { stored_records: 5, l1: { event_count: 3 }, l2: { relation_count: 1, assertion_count: 1 }, l3: { summary_count: 0 }, l4: { skill_count: 0 } },
      searchQuery: '我听过的歌',
      setSearchQuery: vi.fn(),
      searchResults: { l1_events: [], l2_relationships: [], l2_entity_cards: [], l3_reflections: [], l4_procedures: [], trace: {} },
      searching: false,
      handleSearch,
      refreshAll: vi.fn(),
    } as unknown as ReturnType<typeof useMemory>;
    vi.mocked(useMemory).mockImplementation(() => memoryState);

    const user = userEvent.setup();
    const { rerender } = renderPage();
    const searchSection = screen.getByTestId('memory-recall-search');
    const searchButton = searchSection.querySelector('button.bg-primary');

    await user.click(searchButton as HTMLButtonElement);
    memoryState = { ...memoryState, searching: true } as ReturnType<typeof useMemory>;
    rerender(
      <MemoryRouter>
        <MemoryRecallPage />
      </MemoryRouter>
    );

    expect(screen.queryByText('没找到合适的记忆')).not.toBeInTheDocument();
    expect(screen.getByText('正在找相关记忆')).toBeInTheDocument();
  });

  it('groups results into 3 human-readable buckets and hides developer controls in standard mode', () => {
    vi.mocked(useMemory).mockReturnValue({
      loading: false,
      stats: { stored_records: 4, l1: { event_count: 1 }, l2: { relation_count: 1, assertion_count: 0 }, l3: { summary_count: 1 }, l4: { skill_count: 1 } },
      searchQuery: '京都',
      setSearchQuery: vi.fn(),
      searchResults: {
        l1_events: [{ event_id: 'evt-1', content: '傍晚走过鸭川', source_type: 'manual' }],
        l2_relationships: [{ id: 'rel-1', title: '京都行程偏好' }],
        l2_entity_cards: [],
        l3_reflections: [{ summary_id: 'sum-1', title: '京都秋行总结' }],
        l4_procedures: [{ skill_id: 'proc-1', skill_name: '内部工具策略' }],
        l0_workbench: [{ id: 'wb-1', title: '临时上下文片段' }],
        trace: { total_ms: 42 },
      },
      searching: false,
      handleSearch: vi.fn(),
      refreshAll: vi.fn(),
    } as unknown as ReturnType<typeof useMemory>);

    renderPage();

    expect(screen.getByTestId('memory-recall-group-memories')).toBeInTheDocument();
    expect(screen.getByTestId('memory-recall-group-aboutYou')).toBeInTheDocument();
    expect(screen.getByTestId('memory-recall-group-records')).toBeInTheDocument();
    expect(screen.getByText('京都秋行总结')).toBeInTheDocument();
    expect(screen.getByText('京都行程偏好')).toBeInTheDocument();
    expect(screen.getByText('傍晚走过鸭川')).toBeInTheDocument();
    expect(screen.queryByText('内部工具策略')).not.toBeInTheDocument();
    expect(screen.queryByText('临时上下文片段')).not.toBeInTheDocument();
    expect(screen.queryByText('调试细节')).not.toBeInTheDocument();
    expect(screen.queryByText('按 14 层原始结构查看')).not.toBeInTheDocument();
  });

  it('reveals 14-layer view and diagnostics toggles in developer mode', async () => {
    vi.mocked(useDeveloperMode).mockReturnValue(true);
    vi.mocked(useMemory).mockReturnValue({
      loading: false,
      stats: { stored_records: 2, l1: { event_count: 1 }, l2: { relation_count: 0, assertion_count: 0 }, l3: { summary_count: 0 }, l4: { skill_count: 1 } },
      searchQuery: '京都',
      setSearchQuery: vi.fn(),
      searchResults: {
        l1_events: [{ event_id: 'evt-1', content: '傍晚走过鸭川', source_type: 'manual' }],
        l2_relationships: [],
        l2_entity_cards: [],
        l3_reflections: [],
        l4_procedures: [{ skill_id: 'proc-1', skill_name: '内部工具策略' }],
        l0_workbench: [{ id: 'wb-1', title: '临时上下文片段' }],
        trace: { total_ms: 42 },
      },
      searching: false,
      handleSearch: vi.fn(),
      refreshAll: vi.fn(),
    } as unknown as ReturnType<typeof useMemory>);

    const user = userEvent.setup();
    renderPage();

    expect(screen.queryByTestId('memory-recall-diagnostics')).not.toBeInTheDocument();
    expect(screen.queryByText('内部工具策略')).not.toBeInTheDocument();

    await user.click(screen.getByText('按 14 层原始结构查看'));
    expect(screen.getByTestId('memory-recall-group-l1_events')).toBeInTheDocument();
    expect(screen.getByText('内部工具策略')).toBeInTheDocument();
    expect(screen.getByText('临时上下文片段')).toBeInTheDocument();

    await user.click(screen.getByText('调试细节'));
    expect(screen.getByTestId('memory-recall-diagnostics')).toBeInTheDocument();
  });

  it('routes photo structured results to activity records, deduplicates repeated evidence, and preserves evidence links', () => {
    vi.mocked(useMemory).mockReturnValue({
      loading: false,
      stats: { stored_records: 5, l1: { event_count: 2 }, l2: { relation_count: 0, assertion_count: 1 }, l3: { summary_count: 0 }, l4: { skill_count: 0 } },
      searchQuery: '上周拍的照片',
      setSearchQuery: vi.fn(),
      searchResults: {
        structured_results: [
          {
            domain: 'photo',
            title: '上周京都照片合集',
            items: [{ event_id: 'evt-photo-1' }, { event_id: 'evt-photo-2' }],
          },
          {
            assertion_id: 'assert-1',
            display_text: '用户喜欢安静的摄影路线。',
            display_status: 'complete',
          },
        ],
        l2_assertions: [
          {
            assertion_id: 'assert-1',
            display_text: '用户喜欢安静的摄影路线。',
            display_status: 'complete',
            evidence_event_ids: ['evt-chat-9'],
          },
        ],
        l1_events: [
          { event_id: 'evt-walk-1', content: '傍晚走过鸭川', source_type: 'manual' },
        ],
        l1_evidence_bundles: [
          { event_id: 'evt-walk-1', content: '傍晚走过鸭川', evidence_event_ids: ['evt-walk-1'] },
        ],
        l2_relationships: [],
        l2_entity_cards: [],
        l3_reflections: [],
        l4_procedures: [],
        trace: {},
      },
      searching: false,
      handleSearch: vi.fn(),
      refreshAll: vi.fn(),
    } as unknown as ReturnType<typeof useMemory>);

    renderPage();

    const recordsGroup = screen.getByTestId('memory-recall-group-records');
    const aboutYouGroup = screen.getByTestId('memory-recall-group-aboutYou');

    // Photo structured recall belongs under Activity Records, NOT About You.
    expect(recordsGroup).toHaveTextContent('上周京都照片合集');
    expect(aboutYouGroup).not.toHaveTextContent('上周京都照片合集');

    // Deduplicated across structured_results + l2_assertions and across l1_events + l1_evidence_bundles.
    expect(screen.getAllByRole('heading', { name: '用户喜欢安静的摄影路线。' })).toHaveLength(1);
    expect(screen.getAllByRole('heading', { name: '傍晚走过鸭川' })).toHaveLength(1);

    // Photo structured recall retains an evidence viewer entry via nested items[].event_id.
    const evidenceButtons = recordsGroup.querySelectorAll('button');
    expect(evidenceButtons.length).toBeGreaterThanOrEqual(2);
  });

  it('shows the empty result state in standard mode when only L0/L4 layers match', async () => {
    vi.mocked(useMemory).mockReturnValue({
      loading: false,
      stats: { stored_records: 2, l1: { event_count: 0 }, l2: { relation_count: 0, assertion_count: 0 }, l3: { summary_count: 0 }, l4: { skill_count: 2 } },
      searchQuery: '工具策略',
      setSearchQuery: vi.fn(),
      searchResults: {
        l0_workbench: [{ id: 'wb-1', title: '临时上下文' }],
        l4_procedures: [{ skill_id: 'proc-1', skill_name: '工具重试策略' }],
        l1_events: [],
        l2_relationships: [],
        l2_entity_cards: [],
        l3_reflections: [],
        trace: {},
      },
      searching: false,
      handleSearch: vi.fn(),
      refreshAll: vi.fn(),
    } as unknown as ReturnType<typeof useMemory>);

    const user = userEvent.setup();
    renderPage();
    await user.click(screen.getByRole('button', { name: 'common.search' }));

    expect(screen.getByText('没找到合适的记忆')).toBeInTheDocument();
    expect(screen.queryByTestId('memory-recall-results')).not.toBeInTheDocument();
  });
});


describe('assertion recall display', () => {
  const showAssertions = (items: Array<Record<string, unknown>>, field = 'l2_assertions') => {
    const current = vi.mocked(useMemory)();
    vi.mocked(useMemory).mockReturnValue({
      ...current,
      stats: { ...current.stats, stored_records: items.length },
      searchResults: { ...current.searchResults, [field]: items },
    });
    return renderPage();
  };

  it.each([
    ['喜欢', { natural_summary: '用户喜欢草莓。', display_text: '用户喜欢草莓。', display_status: 'complete' }, '用户喜欢草莓。'],
    ['不喜欢', { trait_value: 'dislike', natural_summary: '用户不喜欢草莓。', display_text: '用户不喜欢草莓。', display_status: 'complete' }, '用户不喜欢草莓。'],
    ['兴趣', { trait_name: 'interest.attention', trait_value: 'interested', display_text: '用户对摄影感兴趣。', display_status: 'complete' as const }, '用户对摄影感兴趣。'],
    ['称呼', { trait_name: 'communication.address.preferred', trait_value: '小涵', display_text: '用户希望被称为小涵。', display_status: 'complete' as const }, '用户希望被称为小涵。'],
    ['近期偏好', { temporal_scope: 'recent', display_text: '用户最近喜欢草莓。', display_status: 'complete' as const }, '用户最近喜欢草莓。'],
    ['摘要缺失', { display_text: '用户喜欢草莓。', display_status: 'complete' as const }, '用户喜欢草莓。'],
    ['实体未解析', { target_entity_name: null, display_text: '用户表达了喜欢，但具体对象暂不可用。', display_status: 'partial' as const }, '用户表达了喜欢，但具体对象暂不可用。'],
    ['完整描述缺失', { display_text: '完整事实暂不可用', display_status: 'unavailable' }, '完整事实暂不可用'],
  ] as const)('renders %s from the fact contract and keeps internal values out of the result', (_name, override, expected) => {
    showAssertions([{
      assertion_id: 'assert_f0246f5594db404196b430b6bc9a5ab4',
      entity_id: 'user:self',
      trait_name: 'preference.affinity',
      trait_value: 'like',
      value: 'like',
      target_entity_id: 'entity-strawberry',
      target_entity_name: '草莓',
      source: 'user_authored',
      memory_domain: 'user_authored',
      status: 'tentative',
      ...override,
    }]);
    expect(screen.getByRole('heading', { name: expected })).toBeInTheDocument();
    expect(screen.getByText('待确认')).toBeInTheDocument();
    expect(screen.queryByText('like')).not.toBeInTheDocument();
    expect(screen.queryByText('dislike')).not.toBeInTheDocument();
    expect(screen.queryByText('user_authored')).not.toBeInTheDocument();
    expect(screen.queryByText('tentative')).not.toBeInTheDocument();
    expect(screen.queryByText('entity-strawberry')).not.toBeInTheDocument();
  });

  it('preserves every concrete object and prioritizes the host display over an older summary', () => {
    showAssertions([
      { assertion_id: 'strawberry', trait_value: 'like', natural_summary: '用户喜欢草莓。', display_text: '用户最近喜欢草莓。', display_status: 'complete' as const },
      { assertion_id: 'blueberry', trait_value: 'like', natural_summary: '用户喜欢蓝莓。', display_text: '用户喜欢蓝莓。', display_status: 'complete' },
    ]);
    expect(screen.getByRole('heading', { name: '用户最近喜欢草莓。' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: '用户喜欢蓝莓。' })).toBeInTheDocument();
    expect(screen.queryByText('用户喜欢草莓。')).not.toBeInTheDocument();
  });

  it('uses the same assertion presentation in structured result groups', () => {
    showAssertions([{ assertion_id: 'strawberry', trait_value: 'like', value: 'like', display_text: '用户喜欢草莓。', display_status: 'complete' as const }], 'structured_results');
    expect(screen.getByRole('heading', { name: '用户喜欢草莓。' })).toBeInTheDocument();
    expect(screen.queryByText('like')).not.toBeInTheDocument();
  });
});
