import { MemoryRouter } from 'react-router';
import { act, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { api } from '@/api/client';
const m = vi.hoisted(() => ({ getViewport: vi.fn(), setPanel: vi.fn(), setActivePanel: vi.fn(), entries: vi.fn(), mood: vi.fn(), standout: vi.fn(), cover: vi.fn(), card: vi.fn(), t: (key: string) => key }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: m.t, i18n: { language: 'en' } }) }));
vi.mock('@/hooks/useAppNavigate', () => ({ useAppNavigate: () => vi.fn() }));
vi.mock('@/stores', () => ({ useChatShellStore: (selector: (state: unknown) => unknown) => selector({ setActivePanel: m.setActivePanel, setTimelinePanel: m.setPanel }) }));
vi.mock('@/api/modules/timeline', () => ({ timelineApi: { getViewport: m.getViewport, getMoodCalendar: m.mood, getStandout: m.standout, setCoverPreference: m.cover } }));
vi.mock('@/api/modules/memory', () => ({ memoryApi: {} }));
vi.mock('@/api/modules/manualEntries', async () => {
  const { manualEntriesApi } = await vi.importActual<typeof import('@/api/modules/manualEntries')>('@/api/modules/manualEntries');
  return { manualEntriesApi: { list: m.entries, remove: manualEntriesApi.remove } };
});
vi.mock('@/components/timeline/immersive/PeriodCard', () => ({ PeriodCard: (props: { viewport: { marker: string }; dateLabel: string }) => { m.card(props); return <div data-testid="viewport" data-date={props.dateLabel}>{props.viewport.marker}</div>; } }));
vi.mock('@/components/timeline/immersive/HourDetail', () => ({ HourDetail: () => null }));
vi.mock('@/components/timeline/album/MonthReader', () => ({
  MonthReader: (props:{start:number}) => { m.card(props); return <div data-testid="month">{props.start}</div>; },
}));
vi.mock('@/components/timeline/manual-entries/QuickEntrySheet', () => ({ QuickEntrySheet: () => null }));
import { TimelinePage } from '@/pages/Timeline';

const panel = () => m.setPanel.mock.calls.at(-1)![0];
const card = () => m.card.mock.calls.at(-1)![0];
beforeEach(() => { vi.resetAllMocks(); m.getViewport.mockResolvedValue({ marker: 'Initial' }); m.entries.mockResolvedValue([]); m.mood.mockResolvedValue({ days: [] }); m.standout.mockResolvedValue({ items: [] }); });

it('loads the initial viewport once', async () => {
  render(<MemoryRouter><TimelinePage /></MemoryRouter>);
  await waitFor(() => expect(m.getViewport).toHaveBeenCalledTimes(1));
  expect(await screen.findByTestId('viewport')).toHaveTextContent('Initial');
});

it.each(['confirmed', 'interrupted'])('drops the displayed diary before slow reads after note deletion (%s)', async outcome => {
  m.getViewport.mockResolvedValueOnce({ marker: 'Old diary from my note' });
  render(<MemoryRouter><TimelinePage /></MemoryRouter>);
  await screen.findByText('Old diary from my note');
  m.entries.mockImplementation(() => new Promise(() => {}));
  let refresh!: (response: unknown) => void;
  m.getViewport.mockImplementation(() => new Promise(resolve => { refresh = resolve; }));
  const remove = vi.spyOn(api, 'delete');
  if (outcome === 'confirmed') remove.mockResolvedValueOnce({ success: true, message: '', data: null });
  else remove.mockRejectedValueOnce(new Error('Cleanup interrupted'));
  try {
    await act(async () => { card().onDeleteManualEntry('me-note'); });
    expect(remove).toHaveBeenCalledWith('/memory/manual-entries/me-note');
    expect(screen.queryByText('Old diary from my note')).toBeNull();
    await waitFor(() => expect(m.getViewport).toHaveBeenCalledTimes(2));
    await act(async () => refresh({ marker: 'Fresh day without the note' }));
    expect(screen.getByTestId('viewport')).toHaveTextContent('Fresh day without the note');
    expect(card().notesReady).toBe(false);
  } finally {
    remove.mockRestore();
  }
});

it('retains the current period when an older response finishes last', async () => {
  render(<MemoryRouter><TimelinePage /></MemoryRouter>);
  await waitFor(() => expect(m.getViewport).toHaveBeenCalledTimes(1));
  let finishA: (value: unknown) => void = () => {};
  let finishB: (value: unknown) => void = () => {};
  m.getViewport.mockImplementationOnce(() => new Promise(resolve => { finishA = resolve; }));
  act(() => panel().onPrevious());
  await waitFor(() => expect(m.getViewport).toHaveBeenCalledTimes(2));
  m.getViewport.mockImplementationOnce(() => new Promise(resolve => { finishB = resolve; }));
  act(() => panel().onPrevious());
  await waitFor(() => expect(m.getViewport).toHaveBeenCalledTimes(3));
  expect(m.getViewport.mock.calls[1][0].signal.aborted).toBe(true);
  const newestLabel = panel().dateLabel;
  await act(async () => finishB({ marker: 'New period' }));
  expect(screen.getByTestId('viewport')).toHaveTextContent('New period');
  await act(async () => finishA({ marker: 'Old period' }));
  expect(screen.getByTestId('viewport')).toHaveTextContent('New period');
  expect(screen.getByTestId('viewport')).toHaveAttribute('data-date', newestLabel);
});

it('drills from month to week to day and returns to the original month', async () => {
  render(<MemoryRouter><TimelinePage /></MemoryRouter>);
  await screen.findByTestId('viewport');
  act(() => panel().onScaleChange('month'));
  await screen.findByTestId('month');
  expect(m.getViewport).toHaveBeenCalledTimes(1);
  expect(m.standout).not.toHaveBeenCalled();
  const monthStart = panel().viewportStart;
  const entriesBefore = m.entries.mock.calls.length;
  const weekStart = monthStart + 7 * 86400;
  act(() => card().onWeek(weekStart));
  await waitFor(() => expect(m.getViewport.mock.calls.at(-1)?.[0].scale).toBe('week'));
  expect(m.entries).toHaveBeenCalledTimes(entriesBefore);
  act(() => card().onSelectPeriod({ scale: 'day', target_start: weekStart + 86400 }));
  await waitFor(() => expect(m.getViewport.mock.calls.at(-1)?.[0].scale).toBe('day'));
  const breadcrumbs = screen.getByRole('navigation');
  act(() => (breadcrumbs.querySelector('button') as HTMLButtonElement).click());
  expect(await screen.findByTestId('month')).toHaveTextContent(String(monthStart));
  expect(panel().scale).toBe('month');
  expect(m.getViewport.mock.calls.some(([request]) => request.scale === 'month')).toBe(false);
  expect(m.mood).not.toHaveBeenCalled();
  expect(m.standout.mock.calls.at(-1)?.[0].limit).toBe(3);
});

it('keeps manual entries owned by the current day without loading sidebar data', async () => {
  let finishEntries: (value: unknown) => void = () => {};
  let finishMood: (value: unknown) => void = () => {};
  m.entries.mockImplementationOnce(() => new Promise(resolve => { finishEntries = resolve; }));
  m.mood.mockImplementationOnce(() => new Promise(resolve => { finishMood = resolve; }));
  render(<MemoryRouter><TimelinePage /></MemoryRouter>);
  await screen.findByTestId('viewport');
  m.entries.mockResolvedValue([{ entry_id: 'new' }]);
  m.mood.mockResolvedValue({ days: [{ date: 'new' }] });
  act(() => panel().onPrevious());
  await waitFor(() => expect(card().manualEntries).toEqual([{ entry_id: 'new' }]));
  await act(async () => {
    finishEntries([{ entry_id: 'old' }]);
    finishMood({ days: [{ date: 'old' }] });
  });
  expect(card().manualEntries).toEqual([{ entry_id: 'new' }]);
  expect(m.mood).not.toHaveBeenCalled();
  expect(panel().moodDays).toEqual([]);
});

it('does not apply a cover response to a different period or retain its pending state', async () => {
  let finish: (value: unknown) => void = () => {};
  m.cover.mockImplementation(() => new Promise(resolve => { finish = resolve; }));
  render(<MemoryRouter><TimelinePage /></MemoryRouter>);
  await screen.findByTestId('viewport');
  let pending = Promise.resolve();
  act(() => { pending = card().onChangeCover({ mode: 'auto' }); });
  expect(card().coverSaving).toBe(true);
  act(() => panel().onPrevious());
  await waitFor(() => expect(m.getViewport).toHaveBeenCalledTimes(2));
  await act(async () => { finish({ title: 'Old cover' }); await pending; });
  expect(card().viewport.cover).toBeUndefined();
  expect(card().coverSaving).toBe(false);
});

it('withholds the old viewport on remount until its private records are reauthorized', async () => {
  const first = render(<MemoryRouter><TimelinePage /></MemoryRouter>);
  await screen.findByTestId('viewport');
  first.unmount();
  m.getViewport.mockImplementationOnce(() => new Promise(() => {}));
  render(<MemoryRouter><TimelinePage /></MemoryRouter>);
  expect(screen.queryByTestId('viewport')).toBeNull();
  expect(m.getViewport).toHaveBeenCalledTimes(2);
});

it('carries the original day and local hour across week/month zoom changes', async () => {
  render(<MemoryRouter><TimelinePage /></MemoryRouter>);
  await screen.findByTestId('viewport');
  act(() => panel().onSelectFromDateInput('2024-03-13'));
  await waitFor(() => expect(panel().selectedDate).toBe('2024-03-13'));
  const moment = new Date(2024, 2, 13, 17, 42).getTime()/1000;
  act(() => card().onFocusMoment(moment));
  for (const next of ['week','month','day','hour']) {
    act(() => panel().onScaleChange(next));
    await waitFor(() => expect(panel().scale).toBe(next));
    expect(panel().selectedDate).toBe('2024-03-13');
  }
  expect(panel().viewportStart).toBe(new Date(2024, 2, 13, 17).getTime()/1000);
});

it('clamps month paging to the last day and does not carry old event anchors to a new month', async () => {
  render(<MemoryRouter><TimelinePage /></MemoryRouter>);
  await screen.findByTestId('viewport');
  act(() => panel().onSelectFromDateInput('2024-01-31'));
  await waitFor(() => expect(panel().selectedDate).toBe('2024-01-31'));
  act(() => card().onFocusMoment(new Date(2024,0,31,15).getTime()/1000, 'January'));
  act(() => panel().onScaleChange('month'));
  await waitFor(() => expect(panel().scale).toBe('month'));
  act(() => panel().onNext());
  await waitFor(() => expect(panel().selectedDate).toBe('2024-02-29'));
  act(() => panel().onScaleChange('day'));
  await waitFor(() => expect(panel().scale).toBe('day'));
  expect(card().calendar.eventId).toBeUndefined();
  expect(panel().viewportStart).toBe(new Date(2024,1,29).getTime()/1000);
});

it('distinguishes an unavailable notes service from an empty day and retries only the notes', async () => {
  m.entries.mockRejectedValueOnce(new Error('unavailable'));
  render(<MemoryRouter><TimelinePage /></MemoryRouter>);
  expect(await screen.findByRole('alert')).toHaveTextContent('timeline.readDay.notesFailed');
  expect(card().notesReady).toBe(false);
  m.entries.mockResolvedValueOnce([{entry_id:'returned'}]);
  act(() => screen.getByRole('button', {name:'timeline.review.retry'}).click());
  await waitFor(() => expect(card().notesReady).toBe(true));
  expect(card().manualEntries).toEqual([{entry_id:'returned'}]);
  expect(screen.queryByRole('alert')).toBeNull();
  expect(m.getViewport).toHaveBeenCalledTimes(1);
});
