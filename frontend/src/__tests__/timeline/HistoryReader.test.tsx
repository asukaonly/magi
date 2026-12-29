import { act, fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router';
import { beforeEach, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { historyApi } from '@/api/modules/timelineHistory';
import { APP_EVENTS } from '@/constants/events';
import { HistoryReader } from '@/components/timeline/HistoryReader';

const transport = vi.hoisted(() => ({post:vi.fn(), get:vi.fn(), discover:vi.fn()}));
vi.mock('@/api/client', async importOriginal => ({
  ...await importOriginal<typeof import('@/api/client')>(), api: {
    get: transport.get,
    post: (url: string, ...args: unknown[]) => url === '/timeline/discover' ?
      transport.discover(...args) : transport.post(url, ...args),
  },
}));
const result = (title: string, archived = false) => ({
  success:true, data:{
    events:[{event_id:title,title,timestamp:500,source_type:'music',content:title,summary:'',match:'title',archived,
      correction_status:'uncorrected',correction_event_id:null}],
    experiences:[], experience_search:'available', next_cursor:null,coverage:'complete',
  },
});
const candidate = (name: string, archived = false) => ({
  event:{...result(name, archived).data.events[0],match:'time'}, reasons:['semantic','nearby'], can_reject:false,
});
const possible = (name: string) => ({...candidate(name), reasons:['semantic','possible']});
const discovery = (...candidates: ReturnType<typeof candidate>[]) => ({
  success:true, data:{candidates, coverage:'complete', vectors:'available'},
});

beforeEach(async () => {
  vi.resetAllMocks();
  transport.discover.mockResolvedValue(discovery());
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

it('seals an explicit calendar selection only after a separate confirmation', async () => {
  const user = userEvent.setup();
  const choose = vi.fn();
  const close = vi.fn();
  const response = result('Morning');
  response.data.events.push(result('Evening').data.events[0]);
  transport.post.mockResolvedValueOnce(response).mockResolvedValueOnce({selected: 2, sealed: 2});
  render(<MemoryRouter><HistoryReader initialSelecting initialSearch={{query: ''}}
    calendar={{start: 0, scale: 'day', scrollTop: 0, timezone: 'UTC', trail: []}}
    onChoose={choose} onClose={close}/></MemoryRouter>);
  await user.click(await screen.findByRole('checkbox', {name: 'Morning'}));
  expect(screen.queryByRole('button', {name: 'Seal selection'})).toBeNull();
  await user.click(screen.getByRole('checkbox', {name: 'Evening'}));
  await user.click(screen.getByRole('button', {name: 'Seal selection'}));
  const dialog = await screen.findByRole('dialog', {name: 'Set aside 2 originals?'});
  expect(transport.post).toHaveBeenCalledTimes(1);
  await user.click(within(dialog).getByRole('button', {name: 'Seal selection'}));
  expect(transport.post).toHaveBeenLastCalledWith('/timeline/seals', {event_ids: ['Morning', 'Evening']});
  expect(close).toHaveBeenCalledOnce();
  expect(choose).not.toHaveBeenCalled();
});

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
  expect(screen.queryByRole('checkbox',{name:'Include archives'})).toBeNull();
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
  expect(await screen.findByText('No matching records.')).toBeVisible();
  expect(screen.queryByText(/No matching records or experiences/)).toBeNull();
  await find('Something');
  expect(await screen.findByRole('alert')).toBeVisible();
});

it('waits for ranking before reporting no exact or related matches', async () => {
  const {find} = setup();
  let finish!: (page:unknown) => void;
  transport.post.mockResolvedValue({success:true,data:{...result('Empty').data, events:[]}});
  transport.discover.mockImplementationOnce(() => new Promise(resolve => {finish=resolve;}));
  await find('River');
  expect(await screen.findByText(/Looking for related/)).toBeVisible();
  expect(screen.queryByText(/No matching/)).toBeNull();
  await act(async () => {finish(discovery());});
  expect(await screen.findByText('No matching records or experiences.')).toBeVisible();
  expect(screen.queryByText(/No additional related/)).toBeNull();
  expect(screen.queryByRole('button',{name:/Related records|Exact matches/})).toBeNull();
});

it('limits the empty message to the records checked when ranking is partial', async () => {
  const {find} = setup();
  transport.post.mockResolvedValue({success:true,data:{...result('Empty').data, events:[]}});
  transport.discover.mockResolvedValue({success:true,data:{...discovery().data, coverage:'partial', vectors:'unavailable'}});
  await find('River');
  expect(await screen.findByText('No matches in the records checked.')).toBeVisible();
  expect(screen.getByText(/Only part of the selected history/)).toBeVisible();
  expect(screen.getByText(/Semantic search is unavailable/)).toBeVisible();
  expect(screen.queryByText(/No matching records or experiences/)).toBeNull();
});

it.each(['en','zh-CN'])('uses the current settings path for optional local vector repair in %s', async language => {
  await i18n.changeLanguage(language);
  const path = [i18n.t('settings.tabs.memory'), i18n.t('settings.tabs.memoryData')].join(' → ');
  const action = i18n.t('settings.memory.vector.rebuild');
  for (const hint of [i18n.t('timeline.find.noVectors'), i18n.t('timeline.find.someVectors')]) {
    expect(hint).toContain(language === 'en' ? 'If local embeddings are enabled' : '若已启用本地向量模型');
    expect(hint).toContain(path);
    expect(hint).toContain(action);
  }
  expect(i18n.t('settings.memory.vector.preflightRebuildHint')).toContain(path);
});

it('checks inclusive date bounds and clears the lower bound inside the reader', async () => {
  const {user, find} = setup();
  transport.post.mockResolvedValue(result('Song'));
  await find('Song');
  const range = screen.getByRole('combobox', {name:'Search range'});
  range.focus();
  await user.keyboard(' ');
  await user.click(await screen.findByRole('option', {name:'Custom dates'}));
  expect(screen.queryByText('Song')).toBeNull();
  const start = screen.getByRole('button', {name:'Start date'});
  await user.click(start);
  fireEvent.change(screen.getByRole('textbox', {name:'Date'}), {target:{value:'2026-03-04'}});
  await user.click(screen.getByRole('button', {name:'Apply'}));
  await user.click(screen.getByRole('button', {name:'End date'}));
  const day = screen.getByRole('textbox', {name:'Date'});
  fireEvent.change(day, {target:{value:'2026-03-03'}});
  expect(screen.getByRole('button', {name:'Apply'})).toBeDisabled();
  fireEvent.change(day, {target:{value:'2026-03-04'}});
  await user.click(screen.getByRole('button', {name:'Apply'}));
  await user.click(start);
  await user.click(screen.getByRole('button', {name:'Clear'}));
  await user.click(screen.getByRole('button', {name:'Search'}));
  expect(transport.post).toHaveBeenLastCalledWith('/timeline/find', expect.objectContaining({
    start:undefined, end:new Date(2026, 2, 5).getTime() / 1000,
  }));
});

it('widens nearby records without losing the original search, source or selection', async () => {
  const {user, find} = setup();
  const page = result('Song');
  transport.post.mockResolvedValue(page);
  transport.get.mockResolvedValue({success:true,data:{anchor:page.data.events[0],before:[],after:[],
    coverage:'complete',before_cursor:null,after_cursor:null}});
  await find('Song');
  const source = screen.getByRole('combobox',{name:'Source'});
  await user.click(source);
  await user.click(await screen.findByRole('option', {name:'System media'}));
  await user.click(screen.getByRole('button',{name:'Search'}));
  await user.click(await screen.findByRole('button',{name:'Select records'}));
  await user.click(screen.getByRole('checkbox',{name:'Song'}));
  await user.click(screen.getByRole('button',{name:'Around this time'}));
  await user.click(await screen.findByRole('button',{name:'Clear source filter'}));
  expect(transport.get.mock.calls.at(-1)?.[1].params.source_type).toBeUndefined();
  await user.click(screen.getByRole('button',{name:'Back to results'}));
  expect(screen.getByRole('combobox',{name:'Source'})).toHaveTextContent('System media');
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

it('keeps exact paging independent and shares manual selection across relevant originals and archives', async () => {
  const {user, choose, find} = setup();
  const first = result('First');
  transport.post.mockResolvedValueOnce(first).mockResolvedValueOnce({success:true,data:{...first.data,next_cursor:'more'}})
    .mockResolvedValueOnce(result('Next'));
  transport.discover.mockResolvedValue({success:true,data:{
    ...discovery(candidate('First'),candidate('Next'),candidate('Guide'),candidate('Archived',true)).data,
    coverage:'partial',vectors:'partial',
  }});
  expect(screen.queryByRole('checkbox',{name:'Include archives'})).toBeNull();
  await user.click(screen.getByRole('button',{name:'Search'}));
  expect(transport.discover).not.toHaveBeenCalled();
  await find('Tae Kim');
  await user.click(await screen.findByRole('button',{name:'Load more'}));
  await user.click(await screen.findByRole('button',{name:'Select records'}));
  await user.click(screen.getByRole('checkbox',{name:'Next'}));
  await user.click(screen.getByRole('button',{name:/Related records/}));
  expect(screen.getByText(/Semantic search covers only some records/)).toBeVisible();
  expect(screen.getByText(/Only part of the selected history/)).toBeVisible();
  expect(screen.queryByRole('checkbox',{name:'Next'})).toBeNull();
  expect(screen.queryByRole('checkbox',{name:'Archived'})).toBeNull();
  expect(screen.getByRole('heading',{name:'Archived'})).toBeVisible();
  expect(screen.getAllByText('Similar content · Close in time')).toHaveLength(2);
  expect(screen.queryByRole('button',{name:'These records are unrelated'})).toBeNull();
  expect(screen.queryByText('Time match')).toBeNull();
  await user.click(screen.getByRole('checkbox',{name:'Guide'}));
  await user.click(screen.getByRole('button',{name:'Exact matches'}));
  expect(screen.getByRole('checkbox',{name:'Next'})).toBeChecked();
  await user.click(screen.getByRole('button',{name:'Organize selected records (2)'}));
  expect(choose).toHaveBeenCalledWith(['Next','Guide']);
  expect(transport.discover).toHaveBeenCalledTimes(1);
});

it('keeps possible matches below stronger suggestions with their reasons and nearby originals', async () => {
  const {user, find} = setup();
  transport.post.mockResolvedValue({success:true,data:{...result('Empty').data,events:[]}});
  transport.discover.mockResolvedValue(discovery(possible('Guide'),candidate('Course'),possible('Dictionary')));
  transport.get.mockResolvedValue({success:true,data:{anchor:result('Guide').data.events[0],before:[],after:result('Later').data.events,
    coverage:'complete',before_cursor:null,after_cursor:null}});
  await find('Japanese');
  const group = await screen.findByRole('region',{name:'Possible matches'});
  expect(screen.getAllByRole('article').map(row => within(row).getByRole('heading').textContent))
    .toEqual(['Course','Guide','Dictionary']);
  expect(within(group).getAllByText('Similar content')).toHaveLength(2);
  expect(within(group).queryByText('Course')).toBeNull();
  expect(within(group).getByRole('status')).toHaveTextContent(/Check the originals/);
  expect(screen.queryByRole('button',{name:'These records are unrelated'})).toBeNull();
  await user.click(within(group).getAllByRole('button',{name:'Around this time'})[0]);
  expect(await screen.findByText('Later')).toBeVisible();
});

it('labels the switch when only possible matches remain after removing exact hits and requires explicit selection', async () => {
  const {user, find, choose} = setup();
  transport.post.mockResolvedValue(result('Course'));
  transport.discover.mockResolvedValue(discovery(candidate('Course'),possible('Guide')));
  await find('Course');
  expect(screen.queryByText('Guide')).toBeNull();
  await user.click(await screen.findByRole('button',{name:/Possible matches.*1/}));
  expect(screen.queryByText('Course')).toBeNull();
  expect(screen.queryByRole('region',{name:'Related records'})).toBeNull();
  expect(screen.queryByText(/Showing a selection ranked/)).toBeNull();
  await user.click(screen.getByRole('button',{name:'Select records'}));
  const option = screen.getByRole('checkbox',{name:'Guide'});
  expect(option).not.toBeChecked();
  await user.click(option);
  await user.click(screen.getByRole('button',{name:'Exact matches'}));
  await user.click(screen.getByRole('button',{name:'Organize selected records (1)'}));
  expect(choose).toHaveBeenCalledWith(['Guide']);
});

it('shows a single uncertain heading in Chinese for a search with only tentative matches', async () => {
  await i18n.changeLanguage('zh-CN');
  transport.post.mockResolvedValue({success:true,data:{...result('Empty').data,events:[]}});
  transport.discover.mockResolvedValue(discovery(possible('日语手册')));
  render(<MemoryRouter><HistoryReader initialSearch={{query:'日语'}} onClose={vi.fn()}/></MemoryRouter>);
  expect(await screen.findByRole('heading',{name:'可能相关'})).toBeVisible();
  expect(screen.queryByRole('heading',{name:'相关记录'})).toBeNull();
  expect(screen.getByText('内容相近')).toBeVisible();
  expect(screen.getByText(/对照原文/)).toBeVisible();
});

it.each([
  {reasons:['possible']}, {reasons:['possible','semantic','possible']}, {reasons:['possible','unknown']},
])(
  'withholds malformed clues without hiding original results ($reasons)', async ({reasons}) => {
    const {find} = setup();
    transport.post.mockResolvedValue(result('Course'));
    transport.discover.mockResolvedValue(discovery({...candidate('Guide'),reasons}));
    await find('Course');
    expect(await screen.findByRole('alert')).toHaveTextContent(/Could not load related/);
    expect(screen.queryByText('Guide')).toBeNull();
    expect(screen.getByText('Course')).toBeVisible();
  },
);

it('supports explicit anchor discovery and preserves selection when returning to the time window', async () => {
  const {user, choose, find} = setup();
  const page = result('Song');
  transport.post.mockResolvedValue(page);
  transport.get.mockResolvedValue({success:true,data:{anchor:page.data.events[0],before:[],after:result('Earlier').data.events,
    coverage:'complete',before_cursor:null,after_cursor:null}});
  await find('Song');
  await user.click(screen.getByRole('combobox',{name:'Source'}));
  await user.click(await screen.findByRole('option', {name:'System media'}));
  await user.click(screen.getByRole('button',{name:'Search'}));
  await user.click(await screen.findByRole('button',{name:'Around this time'}));
  expect(transport.discover).toHaveBeenCalledTimes(2);
  transport.discover.mockResolvedValueOnce({
    success:true,data:{...discovery({...candidate('Visit'),reasons:['object']}).data,vectors:'unavailable'},
  });
  await user.click(await screen.findByRole('button',{name:'Find related records'}));
  expect(transport.discover).toHaveBeenLastCalledWith({
    anchor_event_id:'Song',limit:30,include_archived:true,source_type:'music',
  },expect.anything());
  expect(await screen.findByText('Same item')).toBeVisible();
  expect(screen.getByText(/Semantic search is unavailable/)).toBeVisible();
  expect(screen.queryByText('Earlier')).toBeNull();
  await user.click(screen.getByRole('button',{name:'Select records'}));
  await user.click(screen.getByRole('checkbox',{name:'Visit'}));
  await user.click(screen.getByRole('button',{name:'Back to nearby records'}));
  expect(screen.getByText('Earlier')).toBeVisible();
  await user.click(screen.getByRole('button',{name:'Organize selected records (1)'}));
  expect(choose).toHaveBeenCalledWith(['Visit']);
});

it('keeps both neighbors readable while waiting, cancels the request and retries after failure', async () => {
  const user = userEvent.setup();
  transport.get.mockResolvedValue({success:true,data:{
    anchor:result('Song').data.events[0], before:result('Earlier').data.events, after:result('Later').data.events,
    coverage:'complete', before_cursor:null, after_cursor:null,
  }});
  let finish!: (value: unknown) => void;
  transport.discover.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }))
    .mockRejectedValueOnce({ status: 500 })
    .mockResolvedValueOnce(discovery(candidate('Visit')));
  render(<MemoryRouter><HistoryReader initialAnchor="Song" onClose={vi.fn()}/></MemoryRouter>);
  await user.click(await screen.findByRole('button', {name:'Find related records'}));
  expect(screen.getByText('Earlier')).toBeVisible();
  expect(screen.getByText('Later')).toBeVisible();
  await user.click(screen.getByRole('button', {name:'Cancel search'}));
  expect(transport.discover.mock.calls[0][1].signal.aborted).toBe(true);
  await act(async () => { finish(discovery(candidate('Stale'))); });
  expect(screen.queryByText('Stale')).toBeNull();
  await user.click(screen.getByRole('button', {name:'Find related records'}));
  expect(await screen.findByRole('alert')).toHaveTextContent(/Could not load related/);
  expect(screen.getByText('Earlier')).toBeVisible();
  expect(screen.getByText('Later')).toBeVisible();
  await user.click(screen.getByRole('button', {name:/Retry|Try again/}));
  expect(await screen.findByText('Visit')).toBeVisible();
  expect(screen.queryByText('Earlier')).toBeNull();
});

it.each(['ready', 'empty', 'failed', 'scrolled'])('keeps the related view reachable below a long original (%s)', async outcome => {
  const user = userEvent.setup();
  const anchor = {...result('Note').data.events[0],content:'A long original. '.repeat(500)};
  transport.get.mockResolvedValue({success:true,data:{anchor,before:[],after:[],
    coverage:'complete',before_cursor:null,after_cursor:null}});
  let finish!: () => void;
  transport.discover.mockImplementationOnce(() => new Promise((resolve,reject) => {
    finish = () => outcome === 'failed' ? reject({status:500}) :
      resolve(outcome === 'empty' ? discovery() : discovery(possible('Guide')));
  }));
  render(<MemoryRouter><HistoryReader initialAnchor="Note" onClose={vi.fn()}/></MemoryRouter>);
  const button = await screen.findByRole('button',{name:'Find related records'});
  const article = screen.getByRole('article');
  Object.defineProperty(article, 'offsetHeight', {value:1800});
  Object.defineProperty(article.parentElement, 'clientHeight', {value:480});
  const scroll = vi.fn();
  button.scrollIntoView = scroll;
  await user.click(button);
  expect(await screen.findByText(/Looking for related/)).toBeVisible();
  expect(scroll).toHaveBeenCalledWith({block:'start'});
  expect(button).toHaveFocus();
  scroll.mockClear();
  if (outcome === 'scrolled' && article.parentElement) article.parentElement.scrollTop = 80;
  await act(async () => {finish();});
  expect(await screen.findByText(outcome === 'failed' ? /Could not load related/ : outcome === 'empty' ?
    /No additional related/ : 'Guide')).toBeVisible();
  if (outcome === 'scrolled') expect(scroll).not.toHaveBeenCalled();
  else expect(scroll).toHaveBeenCalledWith({block:'start'});
  await user.click(screen.getByRole('button',{name:'Back to nearby records'}));
  expect(button).toHaveFocus();
  expect(scroll).toHaveBeenLastCalledWith({block:'center'});
});

it('aborts pending discovery when the search changes or permission is withdrawn', async () => {
  const {user, find} = setup();
  let finish!: (page: unknown) => void;
  transport.post.mockResolvedValue({success:true,data:{...result('Empty').data,events:[]}});
  transport.discover.mockImplementationOnce(() => new Promise(resolve => {finish=resolve;}))
    .mockResolvedValueOnce(discovery(candidate('Current')));
  await find('Private clue');
  expect(await screen.findByText(/Looking for related/)).toBeVisible();
  await find('Next clue');
  expect(await screen.findByText('Current')).toBeVisible();
  expect(transport.discover.mock.calls[0][1].signal.aborted).toBe(true);
  await act(async () => {finish(discovery(candidate('Stale')));});
  expect(screen.queryByText('Stale')).toBeNull();
  await user.click(screen.getByRole('button',{name:'Select records'}));
  await user.click(screen.getByRole('checkbox',{name:'Current'}));
  act(() => {window.dispatchEvent(new Event(APP_EVENTS.MEMORY_CLEAR_STARTED));});
  expect(screen.queryByText('Current')).toBeNull();
  expect(screen.queryByRole('button',{name:/Organize selected/})).toBeNull();
  expect(screen.getByRole('alert')).toBeVisible();
});

it('rejects an unauthorized candidate without hiding the exact records and retries without losing selection', async () => {
  const {user, find} = setup();
  transport.post.mockResolvedValue(result('Readable'));
  transport.discover.mockResolvedValueOnce(discovery({...candidate('Unexpected archive',true),can_reject:true}))
    .mockResolvedValueOnce(discovery(candidate('Authorized')));
  await find('A clue');
  await user.click(await screen.findByRole('button',{name:'Select records'}));
  await user.click(screen.getByRole('checkbox',{name:'Readable'}));
  expect(screen.getByRole('alert')).toHaveTextContent(/Could not load related/);
  expect(screen.queryByText('Unexpected archive')).toBeNull();
  await user.click(screen.getByRole('button',{name:/Retry|Try again/}));
  await user.click(await screen.findByRole('button',{name:/Related records/}));
  expect(await screen.findByText('Authorized')).toBeVisible();
  await user.click(screen.getByRole('button',{name:'Exact matches'}));
  expect(screen.getByRole('checkbox',{name:'Readable'})).toBeChecked();
});

it('shows only exact matches when all candidates are already visible, preserving coverage notices', async () => {
  const {find} = setup();
  transport.post.mockResolvedValue(result('Guide'));
  transport.discover.mockResolvedValue({success:true,data:{...discovery(candidate('Guide')).data,vectors:'partial'}});
  await find('Guide');
  expect(await screen.findByText('Guide')).toBeVisible();
  expect(screen.getByText(/Semantic search covers only some records/)).toBeVisible();
  expect(screen.queryByRole('button',{name:/Related records|Exact matches/})).toBeNull();
  expect(screen.getAllByRole('article')).toHaveLength(1);
});

it('handles expired anchor authority by withdrawing the current window, candidates and selection', async () => {
  const user = userEvent.setup();
  const song = result('Song').data.events[0];
  transport.get.mockResolvedValue({success:true,data:{anchor:song,before:[],after:[],
    coverage:'complete',before_cursor:null,after_cursor:null}});
  transport.discover.mockRejectedValueOnce({status:409});
  render(<MemoryRouter><HistoryReader initialAnchor="Song" onClose={vi.fn()} onChoose={vi.fn()}/></MemoryRouter>);
  await user.click(await screen.findByRole('button',{name:'Select records'}));
  await user.click(screen.getByRole('checkbox',{name:'Song'}));
  await user.click(screen.getByRole('button',{name:'Find related records'}));
  expect(await screen.findByRole('alert')).toHaveTextContent(/access changed/);
  expect(screen.queryByText('Song')).toBeNull();
  expect(screen.queryByRole('button',{name:/Organize selected/})).toBeNull();
});

it.each([
  {status:'later_corrected', archived:false},
  {status:'unknown', archived:false},
  {status:'later_corrected', archived:true},
])('does not expand an ineligible anchor %j', async ({status, archived}) => {
  const anchor = {...result('Song', archived).data.events[0],correction_status:status};
  transport.get.mockResolvedValue({success:true,data:{anchor,before:[],after:[],
    coverage:'complete',before_cursor:null,after_cursor:null}});
  render(<MemoryRouter><HistoryReader initialAnchor="Song" onClose={vi.fn()}/></MemoryRouter>);
  expect(await screen.findByText('Song')).toBeVisible();
  expect(screen.queryByRole('button',{name:'Find related records'})).toBeNull();
  expect(transport.discover).not.toHaveBeenCalled();
});

async function openInferredPair(tentative = false) {
  const user = userEvent.setup();
  const choose = vi.fn();
  const anchor = result('Song').data.events[0];
  transport.get.mockResolvedValue({success:true,data:{anchor,before:[],after:[],
    coverage:'complete',before_cursor:null,after_cursor:null}});
  transport.discover.mockResolvedValue(discovery(
    {...candidate('Other song'), reasons:['object']},
    {...(tentative ? possible('Web page') : candidate('Web page')), can_reject:true},
  ));
  render(<MemoryRouter><HistoryReader initialAnchor="Song" onChoose={choose} onClose={vi.fn()}/></MemoryRouter>);
  await user.click(await screen.findByRole('button',{name:'Find related records'}));
  const reject = await screen.findByRole('button',{name:'These records are unrelated'});
  return {user, choose, reject};
}

async function openSearchPair() {
  const {user, choose, find} = setup();
  const first = result('Lake');
  transport.post.mockResolvedValueOnce({success:true,data:{...first.data,next_cursor:'more'}})
    .mockResolvedValueOnce(result('Boat'))
    .mockResolvedValue({success:true,data:{ok:true}});
  transport.get.mockResolvedValue({success:true,data:{anchor:result('Trip').data.events[0],before:[],after:[],
    coverage:'complete',before_cursor:null,after_cursor:null}});
  transport.discover.mockResolvedValueOnce(discovery(candidate('Trip'),possible('Picnic')))
    .mockResolvedValueOnce(discovery({...possible('Picnic'),can_reject:true}));
  await find('Lake');
  await user.click(await screen.findByRole('button',{name:'Load more'}));
  await user.click(await screen.findByRole('button',{name:'Select records'}));
  await user.click(await screen.findByRole('checkbox',{name:'Boat'}));
  await user.click(screen.getByRole('button',{name:/Related records.*2/}));
  await user.click(screen.getAllByRole('button',{name:'Around this time'})[0]);
  await user.click(await screen.findByRole('button',{name:'Find related records'}));
  return {user,choose,reject:await screen.findByRole('button',{name:'These records are unrelated'})};
}

it('refreshes only the ranked search after feedback and keeps paging, selection and current view', async () => {
  const {user, choose, reject} = await openSearchPair();
  transport.discover.mockResolvedValueOnce(discovery(candidate('Trip')));
  await user.click(reject);
  expect(await screen.findByRole('button',{name:'Undo'})).toBeVisible();
  await user.click(screen.getByRole('button',{name:'Back to results'}));
  expect(await screen.findByRole('button',{name:/Related records.*1/})).toHaveAttribute('aria-pressed','true');
  expect(screen.queryByText('Picnic')).toBeNull();
  expect(transport.discover.mock.calls[2][0]).toEqual(transport.discover.mock.calls[0][0]);
  await user.click(screen.getByRole('button',{name:'Exact matches'}));
  expect(screen.getByRole('checkbox',{name:'Boat'})).toBeChecked();
  await user.click(screen.getByRole('button',{name:'Organize selected records (1)'}));
  expect(choose).toHaveBeenCalledWith(['Boat']);
});

it('uses the latest search refresh after undo, preserving direct hits', async () => {
  const {user,reject} = await openSearchPair();
  let finish!: (page:unknown) => void;
  transport.discover.mockImplementationOnce(() => new Promise(resolve => {finish=resolve;}))
    .mockResolvedValueOnce(discovery(candidate('Picnic')));
  await user.click(reject);
  await user.click(await screen.findByRole('button',{name:'Undo'}));
  await user.click(screen.getByRole('button',{name:'Back to results'}));
  expect(await screen.findByText('Picnic')).toBeVisible();
  expect(transport.discover.mock.calls[2][1].signal.aborted).toBe(true);
  await act(async () => {finish(discovery(candidate('Stale')));});
  expect(screen.queryByText('Stale')).toBeNull();
  expect(screen.getByText('Picnic')).toBeVisible();
  expect(screen.queryByText('Trip')).toBeNull();
});

it('does not restart an old query after feedback completes in a new search', async () => {
  const {user,reject} = await openSearchPair();
  let finish!: (page:unknown) => void;
  transport.post.mockImplementationOnce(() => new Promise(resolve => {finish=resolve;}))
    .mockResolvedValueOnce(result('Forest'));
  await user.click(reject);
  await user.click(screen.getByRole('button',{name:'Back to results'}));
  await user.clear(screen.getByRole('searchbox'));
  await user.type(screen.getByRole('searchbox'),'Forest{Enter}');
  expect(await screen.findByText('Forest')).toBeVisible();
  await act(async () => {finish({success:true,data:{ok:true}});});
  expect(transport.discover).toHaveBeenCalledTimes(3);
  expect(screen.getByText('Forest')).toBeVisible();
});

it('reconciles late feedback after returning and ignores a refresh after access changes', async () => {
  const {user,reject} = await openSearchPair();
  let confirm!: (page:unknown) => void;
  let finish!: (page:unknown) => void;
  transport.post.mockImplementationOnce(() => new Promise(resolve => {confirm=resolve;}));
  transport.discover.mockImplementationOnce(() => new Promise(resolve => {finish=resolve;}));
  await user.click(reject);
  await user.click(screen.getByRole('button',{name:'Back to results'}));
  await act(async () => {confirm({success:true,data:{ok:true}});});
  expect(await screen.findByText(/Looking for related/)).toBeVisible();
  expect(screen.queryByText('Picnic')).toBeNull();
  act(() => {window.dispatchEvent(new Event(APP_EVENTS.MEMORY_CLEAR_STARTED));});
  expect(transport.discover.mock.calls[2][1].signal.aborted).toBe(true);
  await act(async () => {finish(discovery(candidate('Revoked')));});
  expect(screen.queryByText('Revoked')).toBeNull();
  expect(screen.queryByRole('button',{name:/Organize selected/})).toBeNull();
});

it.each([false, true])('rejects and restores only the inferred pair without changing the explicit draft selection (tentative %s)', async tentative => {
  const {user, choose, reject} = await openInferredPair(tentative);
  if (tentative) expect(screen.getByRole('region',{name:'Possible matches'})).toContainElement(reject);
  transport.post.mockResolvedValue({success:true,data:{ok:true}});
  await user.click(screen.getByRole('button',{name:'Select records'}));
  await user.click(screen.getByRole('checkbox',{name:'Web page'}));
  await user.click(reject);
  expect(transport.post).toHaveBeenCalledWith('/timeline/revisit-feedback',{
    action:'unrelated',event_ids:['Song','Web page'],
  });
  expect(await screen.findByText('Marked this pair as unrelated')).toBeVisible();
  expect(screen.queryByText('Web page')).toBeNull();
  expect(screen.getByText('Other song')).toBeVisible();
  await user.click(screen.getByRole('button',{name:'Organize selected records (1)'}));
  expect(choose).toHaveBeenCalledWith(['Web page']);
  await user.click(screen.getByRole('button',{name:'Undo'}));
  expect(transport.post).toHaveBeenLastCalledWith('/timeline/revisit-feedback',{
    action:'undo',feedback_kind:'unrelated',event_ids:['Song','Web page'],
  });
  expect(await screen.findByRole('checkbox',{name:'Web page'})).toBeChecked();
});

it('keeps rejected feedback retryable but withdraws a pair when its access changes', async () => {
  const {user, reject} = await openInferredPair();
  transport.post.mockResolvedValueOnce({success:true,data:{ok:false}}).mockRejectedValueOnce({status:403});
  await user.click(reject);
  expect(await screen.findByRole('alert')).toHaveTextContent(/Could not finish/);
  expect(screen.getByText('Web page')).toBeVisible();
  await user.click(reject);
  expect(await screen.findByRole('alert')).toHaveTextContent(/access changed/);
  expect(screen.queryByText('Web page')).toBeNull();
  expect(screen.queryByText('Song')).toBeNull();
});

it('ignores a pending pair response after leaving the related view', async () => {
  const {user, reject} = await openInferredPair();
  let finish!: (page:unknown) => void;
  transport.post.mockImplementationOnce(() => new Promise(resolve => {finish=resolve;}));
  await user.click(reject);
  expect(reject).toBeDisabled();
  await user.click(screen.getByRole('button',{name:'Back to nearby records'}));
  await act(async () => {finish({success:true,data:{ok:true}});});
  expect(screen.queryByRole('button',{name:'Undo'})).toBeNull();
  expect(screen.getByRole('button',{name:'Find related records'})).toBeVisible();
});

it('rejects pair actions supplied by ordinary description results', async () => {
  const {find} = setup();
  transport.post.mockResolvedValue(result('Original'));
  transport.discover.mockResolvedValue(discovery({...candidate('Unexpected'),can_reject:true}));
  await find('Original');
  expect(await screen.findByRole('alert')).toHaveTextContent(/Could not load related/);
  expect(screen.queryByText('Unexpected')).toBeNull();
  expect(screen.getByText('Original')).toBeVisible();
});

it('reports incomplete local archive scoring without directing the reader to rebuild', async () => {
  const {find} = setup();
  transport.post.mockResolvedValue({success:true, data:{...result('Empty').data, events:[]}});
  transport.discover.mockResolvedValue({success:true, data:{...discovery().data, vectors:'archive_partial'}});
  await find('River');
  expect(await screen.findByText(i18n.t('timeline.find.archiveVectors'))).toBeVisible();
  expect(screen.getByText('No matches in the records checked.')).toBeVisible();
  expect(screen.queryByText(/Rebuild Vectors/)).toBeNull();
  await expect(historyApi.discover({query:'River',include_archived:false},new AbortController().signal))
    .rejects.toThrow('Unexpected archive coverage');
});

it('keeps the two user-supplied searches, cursors and clues independent while sharing selection', async () => {
  const {user, choose} = setup();
  transport.post.mockImplementation((_url: string, {query, cursor}: {query:string; cursor?:string}) => {
    const page = result(cursor ? 'Later shop' : query === 'coffee' ? 'Shop map' : 'Recipe');
    return {...page, data:{...page.data, next_cursor:query === 'coffee' && !cursor ? 'shops' : null}};
  });
  transport.discover.mockImplementation(({query}: {query:string}) =>
    discovery(possible(query === 'coffee' ? 'Possible shop' : 'Possible cake')));
  await user.type(screen.getByRole('searchbox'), 'coffee');
  await user.click(screen.getByRole('button',{name:i18n.t('timeline.find.addTarget')}));
  const second = screen.getByRole('searchbox',{name:i18n.t('timeline.find.secondTarget')});
  await user.type(second, 'coffee');
  expect(screen.getByRole('button',{name:'Search'})).toBeDisabled();
  await user.clear(second);
  await user.type(second, 'cake');
  await user.click(screen.getByRole('button',{name:'Search'}));
  await user.click(await screen.findByRole('button',{name:'Select records'}));
  await user.click(screen.getByRole('checkbox',{name:'Shop map'}));
  await user.click(screen.getByRole('button',{name:'cake'}));
  expect(screen.getByRole('checkbox',{name:'Recipe'})).toBeVisible();
  expect(screen.queryByText('Shop map')).toBeNull();
  expect(screen.queryByRole('button',{name:'Load more'})).toBeNull();
  await user.click(screen.getByRole('checkbox',{name:'Recipe'}));
  await user.click(screen.getByRole('button',{name:/Possible matches/}));
  expect(screen.getByText('Possible cake')).toBeVisible();
  expect(screen.queryByText('Possible shop')).toBeNull();
  await user.click(screen.getByRole('button',{name:'coffee'}));
  await user.click(screen.getByRole('button',{name:'Load more'}));
  expect(await screen.findByText('Later shop')).toBeVisible();
  expect(transport.post).toHaveBeenLastCalledWith('/timeline/find',expect.objectContaining({query:'coffee', cursor:'shops'}));
  expect(transport.discover).toHaveBeenCalledTimes(2);
  await user.click(screen.getByRole('button',{name:'Organize selected records (2)'}));
  expect(choose).toHaveBeenCalledWith(['Shop map','Recipe']);
});

it('invalidates both queries on access changes and drops late secondary results', async () => {
  const {user} = setup();
  let finish!: (value:unknown) => void;
  transport.post.mockResolvedValueOnce(result('First')).mockImplementationOnce(() => new Promise(resolve => {finish=resolve;}));
  await user.type(screen.getByRole('searchbox'),'京都');
  await user.click(screen.getByRole('button',{name:i18n.t('timeline.find.addTarget')}));
  await user.type(screen.getByRole('searchbox',{name:i18n.t('timeline.find.secondTarget')}),'カフェ');
  await user.click(screen.getByRole('button',{name:'Search'}));
  expect(await screen.findByText('First')).toBeVisible();
  await act(async () => { window.dispatchEvent(new Event(APP_EVENTS.MEMORY_CLEAR_STARTED)); });
  await act(async () => { finish(result('Withdrawn')); });
  expect(screen.queryByText('First')).toBeNull();
  expect(screen.queryByText('Withdrawn')).toBeNull();
  expect(screen.queryByRole('group',{name:i18n.t('timeline.find.byTarget')})).toBeNull();
});

it('keeps literal matches visible while a large history is still being ranked', async () => {
  vi.useFakeTimers();
  try {
    transport.post.mockResolvedValue(result('Literal'));
    let finish!: (page: unknown) => void;
    transport.discover.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
    render(<MemoryRouter><HistoryReader onClose={vi.fn()}/></MemoryRouter>);
    fireEvent.change(screen.getByRole('searchbox'), {target:{value:'forest'}});
    await act(async () => { fireEvent.click(screen.getByRole('button', {name:'Search'})); });
    expect(transport.discover.mock.calls[0][1].timeout).toBe(300_000);
    expect(screen.getByText('Literal')).toBeVisible();
    expect(screen.queryByText(/narrow the dates and sources/)).toBeNull();
    act(() => { vi.advanceTimersByTime(5000); });
    expect(screen.getByText(/narrow the dates and sources/)).toBeVisible();
    expect(screen.getByText('Literal')).toBeVisible();
    await act(async () => { finish(discovery()); });
    expect(screen.queryByText(/narrow the dates and sources/)).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

it('uses read-only originals as anchors without offering to write them to a draft', async () => {
  const user = userEvent.setup();
  const anchor = result('Song',true).data.events[0];
  transport.get.mockResolvedValue({success:true,data:{anchor,before:[],after:[],
    coverage:'complete',before_cursor:null,after_cursor:null}});
  transport.discover.mockResolvedValueOnce(discovery(candidate('Concert')));
  render(<MemoryRouter><HistoryReader initialAnchor="Song" onClose={vi.fn()} onChoose={vi.fn()}/></MemoryRouter>);
  expect(await screen.findByText('Archived · read-only')).toBeVisible();
  await user.click(screen.getByRole('button',{name:'Select records'}));
  expect(screen.queryByRole('checkbox',{name:'Song'})).toBeNull();
  await user.click(screen.getByRole('button',{name:'Find related records'}));
  expect(await screen.findByText('Concert')).toBeVisible();
  expect(transport.discover).toHaveBeenCalledWith(expect.objectContaining({anchor_event_id:'Song',include_archived:true}),expect.anything());
  expect(screen.queryByRole('button',{name:'These records are unrelated'})).toBeNull();
});

it('rejects excluded records on all explicitly active-only reads', async () => {
  const page = result('Earlier',true);
  const query = {query:'Earlier',include_archived:false};
  transport.post.mockResolvedValueOnce(page);
  transport.discover.mockResolvedValueOnce(discovery(candidate('Earlier',true)));
  transport.get.mockResolvedValueOnce({success:true,data:{anchor:page.data.events[0],before:[],after:[],
    coverage:'complete',before_cursor:null,after_cursor:null}});
  await expect(historyApi.find(query)).rejects.toThrow('Unexpected archived result');
  await expect(historyApi.discover(query,new AbortController().signal)).rejects.toThrow('Unexpected related record');
  await expect(historyApi.around('Earlier',query)).rejects.toThrow('Unexpected archived neighbor');
});

it('distinguishes imported speakers and rejects forged role values', async () => {
  const {find} = setup();
  const page = result('Dinner');
  const incoming = (role: string) => ({
    ...page,
    data: {...page.data, events: [{...page.data.events[0], source_type: 'history_import', speaker: {role, name: '小周'}}]},
  });
  transport.post.mockResolvedValueOnce(incoming('other')).mockResolvedValueOnce(incoming('confirmed-user'));
  await find('Dinner');
  expect(await screen.findByText('小周')).toBeVisible();
  expect(screen.getByText(/Other speaker/)).toBeVisible();
  await find('Another');
  expect(await screen.findByRole('alert')).toBeVisible();
});
