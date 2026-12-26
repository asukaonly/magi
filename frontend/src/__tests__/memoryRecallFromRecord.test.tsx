import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { memoryApi, type L1Event, type MemorySearchResultPayload } from '@/api/modules/memory';
import { APP_EVENTS } from '@/constants/events';
import { MemoryRecallPage } from '@/pages/memory-pages/MemoryRecallPage';
import { firstContextEvent } from './fixtures/firstContextMemory';

const { translate } = vi.hoisted(() => ({
  translate: (key: string, params?: { excerpt?: string }) => params?.excerpt ?? key,
}));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({ i18n: { language: 'zh-CN' }, t: translate }),
}));
vi.mock('@/hooks/useDeveloperMode', () => ({ useDeveloperMode: () => false }));

const selected = {
  ...firstContextEvent, event_id: 'second', event_type: 'history_import.document', source: 'history_import',
  content: '# 周末手记\n\n下班在桥西旧书摊买到一本书。', importance_score: 0.72,
};
const page = (record: L1Event) => ({ items: [record], total: 1, limit: 1, offset: 0 });
const empty: MemorySearchResultPayload = {
  l0_workbench: [], l1_events: [], l2_entity_cards: [], l2_relationships: [],
  l3_reflections: [], l4_procedures: [], trace: {},
};

const open = () => render(
  <MemoryRouter initialEntries={[{ pathname: '/memory/recall', state: { recallEventId: selected.event_id } }]}>
    <MemoryRecallPage />
  </MemoryRouter>,
);
const inputField = () => screen.getByRole<HTMLInputElement>('textbox', { name: 'memory.recall.searchPlaceholder' });

beforeEach(() => {
  vi.spyOn(memoryApi, 'getStatistics').mockResolvedValue({
    stored_records: 3,
    l0: { active_sessions: 0, total_attention_items: 0 }, l1: { event_count: 3 },
    l2: { relation_count: 0, assertion_count: 0 }, l3: { summary_count: 0 },
    l4: { skill_count: 0, open_circuit_breakers: 0 },
  });
  vi.spyOn(memoryApi, 'getL1Events').mockResolvedValue(page(selected));
  vi.spyOn(memoryApi, 'search').mockResolvedValue(empty);
  vi.spyOn(memoryApi, 'previewSearch').mockResolvedValue({ l1_events: [] });
});
afterEach(() => vi.restoreAllMocks());

async function searchWithPreview() {
  let finish!: (value: MemorySearchResultPayload) => void;
  let fail!: (error: unknown) => void;
  vi.mocked(memoryApi.search).mockImplementationOnce(() => new Promise((resolve, reject) => {
    finish = resolve;
    fail = reject;
  }));
  vi.mocked(memoryApi.previewSearch).mockResolvedValueOnce({ l1_events: [selected] });
  open();
  await waitFor(() => expect(inputField()).toHaveFocus());
  fireEvent.keyDown(inputField(), { key: 'Enter' });
  const list = await screen.findByTestId('memory-recall-results');
  expect(list).toHaveAttribute('data-search-stage', 'preview');
  expect(screen.getByText('memory.recall.searchingMore')).toBeVisible();
  expect(screen.queryByText('memory.recall.selectionMiss')).toBeNull();
  expect(within(list).getByText('memory.recall.selectionHit')).toBeVisible();
  expect(memoryApi.search).toHaveBeenCalledTimes(1);
  expect(memoryApi.previewSearch).toHaveBeenCalledTimes(1);
  return { list, finish, fail };
}

describe('progressive recall', () => {
  it('keeps a focused original stable as ranked results replace the preview', async () => {
    const { list, finish } = await searchWithPreview();
    const trigger = within(list).getByRole('button');
    const frame = screen.getByTestId('memory-theme-root');
    const row = within(list).getByRole('article');
    let offset = 110;
    vi.spyOn(row, 'getBoundingClientRect').mockImplementation(() => new DOMRect(0, offset, 200, 48));
    trigger.focus();
    offset += 52;
    await act(async () => finish({
      ...empty,
      l1_events: [{ event_id: 'first', content: 'First' }, { ...selected, id: 42, content: 'Revised' }],
    }));
    expect(list).toHaveAttribute('data-search-stage', 'complete');
    expect(within(list).getAllByRole('heading', { level: 3 }).map(row => row.textContent)).toEqual(['First', 'Revised']);
    expect(trigger).toHaveFocus();
    expect(frame.scrollTop).toBe(52);
    expect(screen.queryByText('memory.recall.searchingMore')).toBeNull();
  });

  it('returns focus to the query if the focused preview row disappears', async () => {
    const { list, finish } = await searchWithPreview();
    within(list).getByRole('button').focus();
    await act(async () => finish(empty));
    expect(inputField()).toHaveFocus();
    expect(screen.queryByTestId('memory-recall-results')).toBeNull();
  });

  it('keeps the independently opened original readable even if the final ranking drops it', async () => {
    const user = userEvent.setup();
    const { list, finish } = await searchWithPreview();
    await user.click(within(list).getByRole('button'));
    const dialog = await screen.findByRole('dialog');
    await waitFor(() => expect(dialog).toHaveTextContent('桥西旧书摊'));
    await act(async () => finish(empty));
    expect(screen.queryByTestId('memory-recall-results')).toBeNull();
    expect(dialog).toBeVisible();
    expect(memoryApi.getL1Events).toHaveBeenCalledTimes(2);
    await user.keyboard('{Escape}');
    await waitFor(() => expect(inputField()).toHaveFocus());
    expect(screen.getByText('memory.recall.selectionMiss')).toBeVisible();
    expect(memoryApi.previewSearch).toHaveBeenCalledTimes(1);
  });

  it('drops a visible preview and the open reader when the source is revoked', async () => {
    const { list, finish } = await searchWithPreview();
    await userEvent.click(within(list).getByRole('button'));
    expect(await screen.findByRole('dialog')).toBeVisible();
    act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, { detail: { resource: 'sources' } })));
    await act(async () => finish({ ...empty, l1_events: [selected] }));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.queryByTestId('memory-recall-results')).toBeNull();
    expect(inputField()).toHaveValue('');
    expect(document.body).not.toHaveTextContent('桥西旧书摊');
  });

  it('shows only freshly reauthorized originals on degraded empty retrieval', async () => {
    const { finish } = await searchWithPreview();
    vi.mocked(memoryApi.previewSearch).mockResolvedValueOnce({ l1_events: [
      { ...selected, content: 'Rechecked' }, { event_id: 'extra', content: 'Not a preview hit' },
    ] });
    await act(async () => finish({ ...empty, trace: { model_budget: { degraded: true } } }));
    const list = screen.getByTestId('memory-recall-results');
    expect(list).toHaveAttribute('data-search-stage', 'partial');
    expect(list).toHaveTextContent('Rechecked');
    expect(list).not.toHaveTextContent('Not a preview hit');
    expect(list).not.toHaveTextContent('桥西旧书摊');
    expect(memoryApi.previewSearch).toHaveBeenCalledTimes(2);
    expect(screen.getByRole('alert')).toHaveTextContent('memory.recall.semanticIncomplete');
    expect(screen.queryByText('memory.recall.selectionMiss')).toBeNull();
    expect(screen.getByRole('button', { name: 'common.retry' })).toBeEnabled();
  });

  it('does not mix preview items into a non-empty degraded result', async () => {
    const { finish } = await searchWithPreview();
    await act(async () => finish({
      ...empty, l1_events: [{ event_id: 'different', content: 'Ranked match' }], trace: { model_budget: { degraded: true } },
    }));
    expect(memoryApi.previewSearch).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId('memory-recall-results')).toHaveTextContent('Ranked match');
    expect(screen.queryByText('memory.recall.selectionHit')).toBeNull();
    expect(screen.queryByText('memory.recall.selectionMiss')).toBeNull();
  });

  it('keeps expansion-only feedback quiet beside results and clears it after a full retry', async () => {
    const { list, finish } = await searchWithPreview();
    await act(async () => finish({
      ...empty, l1_events: [selected],
      trace: { model_budget: { degraded: false }, recall_issues: ['expansion_incomplete'] },
    }));
    expect(list).toHaveAttribute('data-search-stage', 'partial');
    expect(screen.getByText('memory.recall.expansionIncomplete').closest('[role="status"]')).toBeVisible();
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.queryByText('memory.recall.vectorUnavailable')).toBeNull();
    vi.mocked(memoryApi.search).mockResolvedValueOnce({ ...empty, l1_events: [selected] });
    await userEvent.click(screen.getByRole('button', { name: 'common.retry' }));
    expect(memoryApi.search).toHaveBeenCalledTimes(2);
    expect(screen.getByTestId('memory-recall-results')).toHaveAttribute('data-search-stage', 'complete');
    expect(screen.queryByText('memory.recall.expansionIncomplete')).toBeNull();
  });

  it.each(['expansion_incomplete', 'retrieval_incomplete'] as const)(
    'freshly authorizes only preview hits after %s with a healthy transport', async issue => {
      const { finish } = await searchWithPreview();
      vi.mocked(memoryApi.previewSearch).mockResolvedValueOnce({ l1_events: [
        { ...selected, content: 'Rechecked' }, { event_id: 'another', content: 'Unrelated' },
      ] });
      await act(async () => finish({
        ...empty, trace: { model_budget: { degraded: false }, recall_issues: [issue] },
      }));
      expect(memoryApi.previewSearch).toHaveBeenCalledTimes(2);
      const results = screen.getByTestId('memory-recall-results');
      expect(results).toHaveAttribute('data-search-stage', 'partial');
      expect(results).toHaveTextContent('Rechecked');
      expect(results).not.toHaveTextContent('Unrelated');
      expect(results).not.toHaveTextContent('桥西旧书摊');
    },
  );

  it('drops the preview if the original is no longer returned after an outer timeout', async () => {
    const { finish } = await searchWithPreview();
    await act(async () => finish({
      ...empty,
      trace: {
        model_budget: { degraded: false }, recall_issues: ['expansion_incomplete'], query_expansion_status: 'timeout',
      },
    }));
    expect(memoryApi.previewSearch).toHaveBeenCalledTimes(2);
    expect(screen.queryByTestId('memory-recall-results')).toBeNull();
    expect(screen.getByRole('alert')).toHaveTextContent('memory.recall.expansionNoHits');
  });

  it.each([true, false])('keeps a verified empty result after an expansion failure (transport degraded %s)', async degraded => {
    const { finish } = await searchWithPreview();
    await act(async () => finish({
      ...empty,
      trace: {
        model_budget: { degraded }, recall_issues: ['expansion_incomplete'],
        grounding_filter: { applied: true },
      },
    }));
    expect(memoryApi.previewSearch).toHaveBeenCalledTimes(1);
    expect(screen.queryByTestId('memory-recall-results')).toBeNull();
    expect(screen.getByRole('alert')).toHaveTextContent('memory.recall.expansionNoHits');
    expect(screen.queryByText('memory.recall.selectionMiss')).toBeNull();
    expect(screen.queryByText('memory.recall.noResults')).toBeNull();
    expect(screen.getByRole('button', { name: 'common.retry' })).toBeEnabled();
  });

  it('reports distinct lookup and relevance problems once without repeating the budget warning', async () => {
    const { list, finish } = await searchWithPreview();
    await act(async () => finish({
      ...empty, l1_events: [selected],
      trace: { model_budget: { degraded: true }, recall_issues: ['vector_unavailable', 'relevance_unverified'] },
    }));
    expect(list).toHaveAttribute('data-search-stage', 'partial');
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('memory.recall.vectorUnavailable');
    expect(alert).toHaveTextContent('memory.recall.relevanceUnverified');
    expect(screen.queryByText('memory.recall.semanticIncomplete')).toBeNull();
    expect(screen.getByRole('button', { name: 'common.retry' })).toBeEnabled();
    fireEvent.change(inputField(), { target: { value: 'ferry' } });
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.queryByTestId('memory-recall-results')).toBeNull();
  });

  it.each(['empty', 'skipped', 'no_gain'])('keeps a healthy %s expansion quiet', async status => {
    const { list, finish } = await searchWithPreview();
    await act(async () => finish({
      ...empty, l1_events: [selected],
      trace: { recall_issues: [], query_expansion_status: status },
    }));
    expect(list).toHaveAttribute('data-search-stage', 'complete');
    expect(screen.queryByRole('alert')).toBeNull();
    expect(screen.queryByRole('button', { name: 'common.retry' })).toBeNull();
  });

  it('does not reuse stale originals if reauthorization returns nothing', async () => {
    const { finish } = await searchWithPreview();
    await act(async () => finish({ ...empty, trace: { model_budget: { degraded: true } } }));
    expect(screen.queryByTestId('memory-recall-results')).toBeNull();
    expect(screen.getByRole('alert')).toHaveTextContent('memory.recall.semanticIncomplete');
    expect(screen.queryByText('memory.recall.selectionMiss')).toBeNull();
  });

  it('never restores a late recheck after cancellation', async () => {
    const { finish } = await searchWithPreview();
    let recheck!: (value: MemorySearchResultPayload) => void;
    vi.mocked(memoryApi.previewSearch).mockImplementationOnce(() => new Promise(resolve => { recheck = resolve; }));
    await act(async () => finish({ ...empty, trace: { model_budget: { degraded: true } } }));
    await userEvent.click(screen.getByRole('button', { name: 'common.cancel' }));
    await act(async () => recheck({ ...empty, l1_events: [selected] }));
    expect(screen.queryByTestId('memory-recall-results')).toBeNull();
    expect(screen.getByText('memory.recall.interrupted')).toBeVisible();
    expect(screen.queryByText('memory.recall.selectionMiss')).toBeNull();
  });

  it('retries a timeout with verified originals but discards a permission failure', async () => {
    const { fail } = await searchWithPreview();
    vi.mocked(memoryApi.previewSearch).mockResolvedValue({ l1_events: [selected] });
    await act(async () => fail({ kind: 'network', code: 'REQUEST_TIMEOUT' }));
    expect(screen.getByRole('alert')).toHaveTextContent('memory.recall.previewOnly');
    expect(screen.getByTestId('memory-recall-results')).toHaveAttribute('data-search-stage', 'partial');
    vi.mocked(memoryApi.search).mockRejectedValueOnce({ kind: 'http', status: 403 });
    await userEvent.click(screen.getByRole('button', { name: 'common.retry' }));
    expect(screen.getByRole('alert')).toHaveTextContent('memory.recall.accessDenied');
    expect(inputField()).toHaveValue('');
    expect(document.body).not.toHaveTextContent('桥西旧书摊');
    expect(screen.queryByTestId('memory-recall-results')).toBeNull();
    expect(memoryApi.previewSearch).toHaveBeenCalledTimes(3);
    expect(screen.queryByText('memory.recall.selectionMiss')).toBeNull();
  });

  it.each([401, 403])('revokes the entire search when the first preview returns %i', async status => {
    let finish!: (value: MemorySearchResultPayload) => void;
    vi.mocked(memoryApi.search).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    vi.mocked(memoryApi.previewSearch).mockRejectedValueOnce({ kind: 'http', status });
    open();
    await waitFor(() => expect(inputField()).toHaveFocus());
    await userEvent.click(screen.getByRole('checkbox'));
    expect(screen.getByRole('checkbox')).toBeChecked();
    fireEvent.keyDown(inputField(), { key: 'Enter' });
    expect(await screen.findByRole('alert')).toHaveTextContent('memory.recall.accessDenied');
    expect(vi.mocked(memoryApi.search).mock.lastCall?.[1]?.signal?.aborted).toBe(true);
    expect(vi.mocked(memoryApi.previewSearch).mock.lastCall?.[1].signal.aborted).toBe(true);
    await act(async () => finish({ ...empty, l1_events: [selected] }));
    expect(screen.getByRole('alert')).toHaveTextContent('memory.recall.accessDenied');
    expect(screen.getByRole('checkbox')).not.toBeChecked();
    expect(inputField()).toHaveValue('');
    expect(screen.queryByRole('button', { name: 'memory.recall.viewOriginal' })).toBeNull();
    expect(screen.queryByTestId('memory-recall-results')).toBeNull();
    expect(document.body).not.toHaveTextContent('桥西旧书摊');
  });

  it.each(['timeout', 'degraded'])('clears the original and reader on denied recheck after %s', async reason => {
    const { list, finish, fail } = await searchWithPreview();
    await userEvent.click(within(list).getByRole('button'));
    expect(await screen.findByRole('dialog')).toBeVisible();
    vi.mocked(memoryApi.previewSearch).mockRejectedValueOnce({ kind: 'http', status: reason === 'timeout' ? 403 : 401 });
    await act(async () => {
      if (reason === 'timeout') fail({ kind: 'network', code: 'REQUEST_TIMEOUT' });
      else finish({ ...empty, trace: { model_budget: { degraded: true } } });
    });
    expect(memoryApi.previewSearch).toHaveBeenCalledTimes(2);
    expect(screen.getByRole('alert')).toHaveTextContent('memory.recall.accessDenied');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(inputField()).toHaveValue('');
    expect(screen.queryByRole('button', { name: 'memory.recall.viewOriginal' })).toBeNull();
    expect(screen.queryByTestId('memory-recall-results')).toBeNull();
    expect(document.body).not.toHaveTextContent('桥西旧书摊');
  });

  it('ignores a late permission failure from a superseded recheck', async () => {
    const { finish } = await searchWithPreview();
    let deny!: (reason: unknown) => void;
    vi.mocked(memoryApi.previewSearch).mockImplementationOnce(() => new Promise((_resolve, reject) => { deny = reject; }));
    await act(async () => finish({ ...empty, trace: { model_budget: { degraded: true } } }));
    vi.mocked(memoryApi.search).mockResolvedValueOnce({ ...empty, l1_events: [{ event_id: 'fresh', content: 'Next match' }] });
    fireEvent.change(inputField(), { target: { value: 'next' } });
    fireEvent.keyDown(inputField(), { key: 'Enter' });
    expect(await screen.findByText('Next match')).toBeVisible();
    await act(async () => deny({ kind: 'http', status: 403 }));
    expect(screen.getByText('Next match')).toBeVisible();
    expect(inputField()).toHaveValue('next');
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('lets full retrieval succeed after a preview failure', async () => {
    vi.mocked(memoryApi.previewSearch).mockRejectedValueOnce(new Error('Preview unavailable'));
    vi.mocked(memoryApi.search).mockResolvedValueOnce({ ...empty, l1_events: [selected] });
    open();
    await waitFor(() => expect(inputField()).toHaveFocus());
    fireEvent.keyDown(inputField(), { key: 'Enter' });
    expect(await screen.findByTestId('memory-recall-results')).toHaveAttribute('data-search-stage', 'complete');
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('recall from a selected original', () => {
  it('selects editable words, preserves result order and labels the actual event only after search', async () => {
    const user = userEvent.setup();
    let finish!: (value: MemorySearchResultPayload) => void;
    vi.mocked(memoryApi.search).mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    open();
    const input = inputField();
    await waitFor(() => expect(input).toHaveFocus());
    expect(input.value).toBe('下班在桥西旧书摊买到一本书。');
    expect([input.selectionStart, input.selectionEnd]).toEqual([0, input.value.length]);
    expect(memoryApi.search).not.toHaveBeenCalled();
    await user.keyboard('周末手记{Enter}');
    expect(memoryApi.search).toHaveBeenCalledWith('周末手记', expect.objectContaining({ include_conversation: false }));
    expect(screen.getByText('memory.recall.searching')).toBeVisible();
    expect(screen.getByRole('button', { name: 'memory.recall.viewOriginal' })).toBeEnabled();
    expect(screen.getByText('下班在桥西旧书摊买到一本书。')).toBeVisible();
    expect(screen.queryByText('memory.recall.selectionMiss')).toBeNull();
    await act(async () => finish({
      ...empty,
      l1_events: [
        { event_id: 'first', content: '周末手记 遛狗' },
        selected,
        { event_id: 'third', content: '周末手记 雨伞' },
      ],
    }));
    const rows = screen.getAllByRole('article');
    expect(rows).toHaveLength(3);
    expect(rows[0]).toHaveTextContent('遛狗');
    expect(within(rows[1]).getByText('memory.recall.selectionHit')).toBeVisible();
    expect(screen.getAllByText('memory.recall.selectionHit')).toHaveLength(1);
    expect(screen.queryByText('0.72')).toBeNull();
    expect(screen.queryByText('memory.recall.selectionMiss')).toBeNull();
  });

  it('does not count a derived reference as a hit, offers another query and rechecks the original on demand', async () => {
    const user = userEvent.setup();
    vi.mocked(memoryApi.search).mockResolvedValue({
      ...empty, l1_timeline_summary: [{ supporting_event_ids: ['second'], summary: '书摊回顾' }],
    });
    open();
    await waitFor(() => expect(inputField()).toHaveFocus());
    await user.keyboard('{Enter}');
    expect(await screen.findByText('memory.recall.selectionMiss')).toBeVisible();
    expect(screen.queryByText('memory.recall.selectionHit')).toBeNull();
    await user.click(screen.getByText('memory.recall.tryOtherWords'));
    expect(inputField()).toHaveFocus();
    vi.mocked(memoryApi.getL1Events).mockResolvedValue({ items: [], total: 0, offset: 0, limit: 1 });
    await user.click(screen.getByText('memory.recall.viewOriginal'));
    expect(await screen.findByText('memory.evidence.recordUnavailable')).toBeVisible();
    expect(memoryApi.getL1Events).toHaveBeenCalledTimes(2);
  });

  it.each(['user', 'assistant'])('makes conversation scope opt-in for a %s turn, resetting with the next query', async author => {
    const user = userEvent.setup();
    const turn = { ...selected, event_type: 'history_import.chat', author_type: author, l1_retrieval_scope: 'conversation_only' };
    vi.mocked(memoryApi.getL1Events).mockResolvedValue(page(turn));
    open();
    await waitFor(() => expect(inputField()).toHaveFocus());
    expect(screen.getByText(author === 'user' ? 'memory.recall.speaker.you' : 'memory.recall.speaker.assistant')).toBeVisible();
    const scope = screen.getByRole('checkbox', { name: 'memory.recall.includeThisDialogue' });
    expect(scope).not.toBeChecked();
    await user.keyboard('{Enter}');
    expect(await screen.findByText('memory.recall.outsideDialogue')).toBeVisible();
    await user.click(scope);
    expect(memoryApi.search).toHaveBeenCalledTimes(1);
    vi.mocked(memoryApi.search).mockResolvedValue({ ...empty, l1_events: [{ ...turn, conversation_only: true }] });
    await user.click(screen.getByRole('button', { name: 'common.search' }));
    expect(vi.mocked(memoryApi.search).mock.lastCall?.[1]?.include_conversation).toBe(true);
    expect(screen.getByTestId('memory-recall-group-dialogue')).toHaveTextContent('memory.recall.selectionHit');
    await user.type(inputField(), 'abc');
    expect(scope).not.toBeChecked();
    expect(screen.queryByText('memory.recall.selectionHit')).toBeNull();
  });

  it('drops the selection and cancels an in-flight search after memory clearing', async () => {
    vi.mocked(memoryApi.search).mockReturnValue(new Promise(() => {}));
    open();
    await waitFor(() => expect(inputField()).toHaveFocus());
    fireEvent.keyDown(inputField(), { key: 'Enter' });
    act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.MEMORY_CLEAR_STARTED)));
    expect(vi.mocked(memoryApi.search).mock.lastCall?.[1]?.signal?.aborted).toBe(true);
    expect(inputField()).toHaveValue('');
    expect(screen.queryByText('memory.recall.selectionMiss')).toBeNull();
    expect(screen.queryByText('memory.recall.noResults')).toBeNull();
    expect(screen.queryByText('下班在桥西旧书摊买到一本书。')).toBeNull();
  });

  it('leaves manual input intact when the original arrives late', async () => {
    let resolve!: (result: ReturnType<typeof page>) => void;
    vi.mocked(memoryApi.getL1Events).mockImplementation(() => new Promise(done => { resolve = done; }));
    open();
    fireEvent.change(inputField(), { target: { value: 'my search' } });
    await act(async () => resolve(page(selected)));
    expect(inputField()).toHaveValue('my search');
    expect(screen.queryByText('memory.recall.fromRecord')).toBeNull();
  });
});
