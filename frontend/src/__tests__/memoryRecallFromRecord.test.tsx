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
});
afterEach(() => vi.restoreAllMocks());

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
