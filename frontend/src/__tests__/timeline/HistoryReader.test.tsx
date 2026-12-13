import { act, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router';
import { beforeEach, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { APP_EVENTS } from '@/constants/events';
import { HistoryReader } from '@/components/timeline/HistoryReader';

const transport = vi.hoisted(() => ({post:vi.fn(), get:vi.fn()}));
vi.mock('@/api/client', async importOriginal => ({
  ...await importOriginal<typeof import('@/api/client')>(), api: transport,
}));
const result = (title: string, archived = false) => ({
  success:true, data:{
    events:[{event_id:title,title,timestamp:500,source_type:'music',content:title,summary:'',match:'title',archived,
      correction_status:'uncorrected',correction_event_id:null}],
    experiences:[], experience_search:'available', next_cursor:null,coverage:'complete',
  },
});

beforeEach(async () => {
  vi.resetAllMocks();
  await i18n.changeLanguage('en');
});

function setup() {
  const choose = vi.fn();
  render(<MemoryRouter><HistoryReader onChoose={choose} onClose={vi.fn()}/></MemoryRouter>);
  const user = userEvent.setup();
  const find = async (name:string) => {
    await user.clear(screen.getByRole('searchbox'));
    await user.type(screen.getByRole('searchbox'),name);
    await user.click(screen.getByRole('button',{name:'Search'}));
  };
  return {user, choose, find};
}

function Destination() {
  const location = useLocation();
  return <output>{JSON.stringify(location.state)}</output>;
}

it.each([null, 'Recent'])('keeps the first linked hit as more matches arrive after %s', async first => {
  const user = userEvent.setup();
  const response = (title:string, focus:string|null, next:string|null) => ({
    success:true, data:{
      ...result(title).data, next_cursor:next,
      experiences:[{experience_id:'trip', title:'Kyoto visit', title_correction_status:'later_corrected',
        time_start:100, time_end:500, focus_event_id:focus}],
    },
  });
  transport.post.mockResolvedValueOnce(response('Recent',first,'more'))
    .mockResolvedValueOnce(response('Earlier','Earlier','last'))
    .mockResolvedValueOnce(response('Oldest','Oldest',null));
  render(<MemoryRouter><Routes>
    <Route path="/" element={<HistoryReader initialSearch={{query:'Kyoto'}} onClose={vi.fn()}/>}/>
    <Route path="/timeline/experiences/trip" element={<Destination/>}/>
  </Routes></MemoryRouter>);
  await user.click(await screen.findByRole('button',{name:'Load more'}));
  await user.click(await screen.findByRole('button',{name:'Load more'}));
  await screen.findByText('Oldest');
  const link = screen.getByRole('link',{name:/Kyoto visit/});
  expect(link).toHaveTextContent('Corrected later');
  await user.click(link);
  expect(await screen.findByRole('status')).toHaveTextContent(JSON.stringify({eventId:first ?? 'Earlier'}));
});

it('rejects a history title without a correction decision', async () => {
  const {find} = setup();
  transport.post.mockResolvedValueOnce({success:true,data:{
    ...result('River').data, experiences:[{experience_id:'trip', title:'Unverified title',
      time_start:100, time_end:500, focus_event_id:'River'}],
  }});
  await find('River');
  expect(await screen.findByRole('alert')).toBeVisible();
  expect(screen.queryByRole('link',{name:/Unverified title/})).toBeNull();
});

it('keeps an inspectable selection across queries, scope changes and archive results', async () => {
  const {user,choose,find} = setup();
  transport.post.mockResolvedValueOnce(result('River')).mockResolvedValueOnce(result('Song')).mockResolvedValueOnce(result('Old',true));
  await find('River');
  expect(screen.queryByRole('checkbox',{name:'River'})).toBeNull();
  await user.click(await screen.findByRole('button',{name:'Select records'}));
  await user.click(screen.getByRole('checkbox',{name:'River'}));
  await user.click(screen.getByRole('checkbox',{name:'Include archives'}));
  await find('Song');
  await user.click(await screen.findByRole('checkbox',{name:'Song'}));
  await find('Old');
  expect(await screen.findByText('Old')).toBeVisible();
  expect(screen.queryByRole('checkbox',{name:'Old'})).toBeNull();
  await user.click(screen.getByRole('button',{name:'Selected (2)'}));
  await user.click(screen.getByRole('button',{name:'Organize selected records (2)'}));
  expect(choose).toHaveBeenCalledWith(['River','Song']);
  await user.click(screen.getByRole('button',{name:'Remove River from selection'}));
  expect(screen.getByText('Selected (1)')).toBeVisible();
  await user.click(screen.getByRole('button',{name:'Clear selection'}));
  expect(screen.queryByText('Song')).toBeNull();
});

it('withdraws both previous selections and pending results on authority changes', async () => {
  const {user,find} = setup();
  let finish!: (value:unknown) => void;
  transport.post.mockResolvedValueOnce(result('River')).mockImplementationOnce(() => new Promise(resolve => {finish = resolve;}));
  await find('River');
  await user.click(await screen.findByRole('button',{name:'Select records'}));
  await user.click(screen.getByRole('checkbox',{name:'River'}));
  await find('Song');
  await user.click(screen.getByRole('button',{name:'Selected (1)'}));
  expect(screen.getByText('River')).toBeVisible();
  act(() => {window.dispatchEvent(new Event(APP_EVENTS.MEMORY_CLEAR_STARTED));});
  await act(async () => {finish(result('Revoked'));});
  expect(screen.queryByText('River')).toBeNull();
  expect(screen.queryByText('Revoked')).toBeNull();
  expect(screen.getByRole('alert')).toBeVisible();
});

it('distinguishes no results from unavailable experience search and rejects invalid status', async () => {
  const {find} = setup();
  const data = {...result('River').data,events:[]};
  transport.post.mockResolvedValueOnce({success:true,data:{...data,experience_search:'unavailable'}})
    .mockResolvedValueOnce({success:true,data:{...data,experience_search:'maybe'}});
  await find('River');
  expect(await screen.findByText(/Experience search is unavailable/)).toBeVisible();
  expect(screen.queryByText(/No matching records or experiences/)).toBeNull();
  await find('Something');
  expect(await screen.findByRole('alert')).toBeVisible();
});

it('widens nearby records without losing the original search, source or selection', async () => {
  const {user, find} = setup();
  const page = result('Song');
  transport.post.mockResolvedValue(page);
  transport.get.mockResolvedValue({success:true,data:{anchor:page.data.events[0],before:[],after:[],
    coverage:'complete',before_cursor:null,after_cursor:null}});
  await find('Song');
  const source = screen.getByRole('combobox',{name:'Source'});
  await user.selectOptions(source, 'music');
  await user.click(screen.getByRole('button',{name:'Search'}));
  await user.click(await screen.findByRole('button',{name:'Select records'}));
  await user.click(screen.getByRole('checkbox',{name:'Song'}));
  await user.click(screen.getByRole('button',{name:'Around this time'}));
  await user.click(await screen.findByRole('button',{name:'Clear source filter'}));
  expect(transport.get.mock.calls.at(-1)?.[1].params.source_type).toBeUndefined();
  await user.click(screen.getByRole('button',{name:'Back to results'}));
  expect(screen.getByRole('combobox',{name:'Source'})).toHaveValue('music');
  expect(screen.getByRole('checkbox',{name:'Song'})).toBeChecked();
  expect(screen.getByRole('searchbox')).toHaveValue('Song');
});

it('separates mentions and prevents adding existing and removed originals again', async () => {
  const user = userEvent.setup();
  render(<MemoryRouter><HistoryReader onChoose={vi.fn()} disabledEventIds={['Song']}
    excludedEventIds={['River']} onClose={vi.fn()}/></MemoryRouter>);
  const data = result('Song').data;
  transport.post.mockResolvedValue({success:true,data:{...data,events:[
    {...data.events[0], event_id:'chat', source_type:'chat', content:'Song from yesterday'},
    ...data.events, ...result('River').data.events,
  ]}});
  await user.type(screen.getByRole('searchbox'),'Song{Enter}');
  expect(await screen.findByText('Original activity')).toBeVisible();
  expect(screen.getAllByRole('article')[0]).toHaveTextContent('Already included');
  await user.click(screen.getByRole('button',{name:'Select records'}));
  expect(screen.getAllByRole('checkbox',{name:'Song'})[0]).toBeDisabled();
  expect(screen.getByRole('checkbox',{name:'River'})).toBeDisabled();
  await user.click(screen.getByRole('button',{name:'Sort by time'}));
  expect(screen.getAllByRole('article')[0]).toHaveTextContent('Song from yesterday');
});

it('keeps the selected day when retrying a sentence with a literal name', async () => {
  const user = userEvent.setup();
  const {data} = result('Tae Kim');
  const start = new Date(2026,11,6).getTime()/1000;
  const end = new Date(2026,11,7).getTime()/1000;
  transport.post.mockResolvedValueOnce({success:true,data:{...data,events:[]}})
    .mockResolvedValueOnce({success:true,data});
  render(<MemoryRouter><HistoryReader onClose={vi.fn()} initialSearch={{
    query:'我从听力问题查到 Tae Kim 的日语语法指南',start,end,
  }}/></MemoryRouter>);
  await user.click(await screen.findByRole('button',{name:'Tae Kim'}));
  expect(transport.post).toHaveBeenLastCalledWith('/timeline/find',expect.objectContaining({query:'Tae Kim', start, end}));
  expect(await screen.findByRole('article')).toHaveTextContent('Tae Kim');
});
