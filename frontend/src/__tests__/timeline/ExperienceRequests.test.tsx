import { act, renderHook, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { APP_EVENTS } from '@/constants/events';
import { usePages } from '@/components/timeline/experiences/usePages';
import { useStartDraft } from '@/components/timeline/experiences/useStartDraft';

const api = vi.hoisted(() => ({createDraft:vi.fn(), navigate:vi.fn()}));
vi.mock('@/api/modules/timelineExperiences', () => ({experienceApi:api}));
vi.mock('@/hooks/useAppNavigate', () => ({useAppNavigate: () => api.navigate}));

const page = (items: string[], next_cursor: string | null = null) => ({items, next_cursor});
const change = (resource: string) => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, {detail:{resource}}));

it.each([{items:[]}, {items:['first']}])('keeps a settled page visible across polling and focus with $items', async ({items}) => {
  vi.useFakeTimers();
  const read = vi.fn().mockResolvedValueOnce(page(items))
    .mockImplementation(() => new Promise(resolve => setTimeout(() => resolve(page(['new'])), 180)));
  const hook = renderHook(() => usePages<string>('all', read));
  try {
    await act(async () => { await vi.advanceTimersByTimeAsync(30_250); });
    expect(read).toHaveBeenCalledTimes(2);
    expect(hook.result.current).toMatchObject({loading:false, items});
    await act(async () => { await vi.advanceTimersByTimeAsync(4_750); });
    expect(hook.result.current).toMatchObject({loading:false, items:['new']});
    await act(async () => {
      window.dispatchEvent(new Event('focus'));
      await vi.advanceTimersByTimeAsync(250);
    });
    expect(read).toHaveBeenCalledTimes(3);
    expect(hook.result.current).toMatchObject({loading:false, items:['new']});
    await act(async () => { await vi.advanceTimersByTimeAsync(180); });
  } finally {
    hook.unmount();
    vi.useRealTimers();
  }
});

it.each(['sources','chat','memory','reset'])('immediately drops private rows and rejects late reads on %s', async resource => {
  let complete!: (result:ReturnType<typeof page>) => void;
  const read = vi.fn().mockResolvedValueOnce(page(['private'], 'token'))
    .mockImplementationOnce(() => new Promise(resolve => {complete=resolve;}));
  const hook = renderHook(() => usePages<string>('all', read));
  await waitFor(() => expect(hook.result.current.more).toBeDefined());
  act(() => hook.result.current.more?.());
  act(() => {
    if (resource === 'reset') window.dispatchEvent(new Event(APP_EVENTS.MEMORY_CLEAR_STARTED));
    else change(resource);
  });
  expect(hook.result.current).toMatchObject({items:[], more:undefined, loading:true});
  await act(async () => { complete(page(['late'])); });
  expect(hook.result.current).toMatchObject({items:[], more:undefined, loading:true});
  hook.unmount();
});

it('discards private rows on failed background authorization', async () => {
  const read = vi.fn().mockResolvedValueOnce(page(['private'])).mockRejectedValueOnce({status:403});
  const hook = renderHook(() => usePages<string>('all', read));
  await waitFor(() => expect(hook.result.current.items).toEqual(['private']));
  act(() => { change('timeline'); });
  await waitFor(() => expect(hook.result.current).toMatchObject({items:[], failed:true}), {timeout:3000});
  hook.unmount();
});

it('revalidates loaded pages on timeline changes using new continuation tokens', async () => {
  const read = vi.fn()
    .mockResolvedValueOnce({items:['old'], next_cursor:'old-position'})
    .mockResolvedValueOnce({items:['second'], next_cursor:null})
    .mockResolvedValueOnce({items:['new'], next_cursor:'new-position'})
    .mockResolvedValueOnce({items:['third'], next_cursor:null});
  const hook = renderHook(() => usePages<string>('all',read));
  await waitFor(() => expect(hook.result.current.more).toBeDefined());
  await act(async () => hook.result.current.more?.());
  expect(hook.result.current.items).toEqual(['old','second']);
  act(() => {window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, {detail:{resource:'timeline'}}));});
  await waitFor(() => expect(hook.result.current.items).toEqual(['new','third']),{timeout:3000});
  expect(read).toHaveBeenLastCalledWith('new-position');
  hook.unmount();
});

it('releases the pending draft action on day changes and ignores the stale completion', async () => {
  let resolve!: (value:unknown) => void;
  api.createDraft.mockImplementationOnce(() => new Promise(done => {resolve=done;}))
    .mockResolvedValueOnce({draft_id:'second'});
  const hook = renderHook((day:string) => useStartDraft(day),{initialProps:'first'});
  act(() => {void hook.result.current.start({event_ids:['one']});});
  expect(hook.result.current.busy).toBe(true);
  hook.rerender('second');
  expect(hook.result.current.busy).toBe(false);
  await act(async () => {await hook.result.current.start({event_ids:['two']});});
  await act(async () => {resolve({draft_id:'first'});});
  expect(api.navigate).toHaveBeenCalledTimes(1);
  expect(api.navigate.mock.calls[0][0]).toBe('/timeline/drafts/second');
  hook.unmount();
});
