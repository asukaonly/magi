import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { APP_EVENTS } from '@/constants/events';
import { recentAlbumWindow } from '@/domain/timeline/calendarWindow';
import { checkAlbumCoverage, requestAlbum, type AlbumItem, type AlbumView } from '@/api/modules/timelineAlbum';
import { MonthReader } from '@/components/timeline/album/MonthReader';
import { useRecentWindow } from '@/pages/timeline/useRecentWindow';
import { ImportAlbumButton } from '@/components/history-imports/ImportAlbumButton';
import { useTimelineState } from '@/components/timeline/experiences/navigation';
import { startTrial, type TrialLog } from '@/components/timeline/album/BlindReading';
import { centerLocalStorage, setCenterStorageScope } from '@/runtime/center-storage';
import { getCurrentPeriodStart } from '@/domain/timeline/calendarWindow';

const transport = vi.hoisted(() => ({get:vi.fn(),post:vi.fn(),status:vi.fn()}));
vi.mock('@/api/client', async original => ({...await original<typeof import('@/api/client')>(),api:transport}));
vi.mock('@/api/modules/sources',()=>({sourcesApi:{getStatus:transport.status}}));

const start = new Date(2024,1,1).getTime()/1000;
const end = new Date(2024,2,1).getTime()/1000;
const scope = {month:'2024-02',timezone:Intl.DateTimeFormat().resolvedOptions().timeZone,include_chat:false,include_web:false,compare_history:false,photos:[]};
const note:AlbumItem = {event_id:'original',timestamp:start+43200,text:'A small chipped cup',source:'manual_entry',kind:'note',experience_id:null,photo:null,cue:null};
const words:AlbumItem = {...note, event_id:'user',text:'The empty chair',kind:'words',source:'chat',timestamp:start+129600};
const result:AlbumView = {start,end,items:[note],partial:false,offer:null,comparison:null,photo_accounts:[]};
const offer = {recipient:'Test model', count:2, rounds:1, local:false,token:'g'.repeat(43)};
const account = {source:'photo_library',connection_id:'camera'};
const photo = {...account,event_id:'pic',timestamp:start+7200,asset_ref:'source-object://pic.'+'f'.repeat(64)};
const pic:AlbumItem = {...note,event_id:photo.event_id,source:photo.source,timestamp:photo.timestamp,photo,text:'Spring',kind:'activity'};

function setup(blind=false,importJobId?:string) {
  const props = {
    start,end,timezone:scope.timezone,heading:'February 2024',trials:new Map(),blind,importJobId,
    onOriginal:vi.fn(),onMoment:vi.fn(),onExperience:vi.fn(),onDay:vi.fn(),onWeek:vi.fn(),
    onRecent:vi.fn(),onCalendar:vi.fn(),onOrganize:vi.fn(),
    onTrial:vi.fn(),onAddNote:vi.fn(),onFind:vi.fn(),onAll:vi.fn(),
  };
  const view = render(<MemoryRouter><MonthReader {...props}/></MemoryRouter>);
  return {props,...view};
}

it('rolls the open reading across a year boundary and refreshes after device sleep', () => {
  vi.useFakeTimers();
  try {
    vi.setSystemTime(new Date(2026,11,31,23,59,59));
    const {result, unmount} = renderHook(() => useRecentWindow(true));
    expect(result.current?.through).toBe('2026-12-31');
    act(() => {vi.advanceTimersByTime(1200);});
    expect(result.current?.through).toBe('2027-01-01');
    vi.setSystemTime(new Date(2027,0,5,9));
    act(() => {window.dispatchEvent(new Event('focus'));});
    expect(result.current?.through).toBe('2027-01-05');
    unmount();
  } finally { vi.useRealTimers(); }
});

it('binds a rolling read to 30 local dates and refuses mixed import or baseline scopes', async () => {
  const acrossYears = recentAlbumWindow(new Date(2026, 0, 3, 11));
  expect(acrossYears).toEqual({
    through:'2026-01-03', start:new Date(2025,11,5).getTime()/1000, end:new Date(2026,0,4).getTime()/1000,
  });
  const recent = recentAlbumWindow();
  const request = {
    recent_through:recent.through, timezone:scope.timezone, photos:[],
    include_chat:false, include_web:false, compare_history:false,
  };
  const signal = new AbortController().signal;
  transport.post.mockResolvedValueOnce({...result,start:recent.start,end:recent.end,items:[]});
  await requestAlbum(request,{intent:'read'},recent.start,recent.end,signal);
  expect(transport.post.mock.calls[0][1]).toEqual({...request,intent:'read'});
  for (const update of [{import_job_id:'test'}, {compare_history:true}, {recent_through:'2023-01-01'}]) {
    await expect(requestAlbum({...request,...update},{intent:'read'},recent.start,recent.end,signal)).rejects.toThrow();
  }
  expect(transport.post).toHaveBeenCalledOnce();
});

it('lets the owner add a separate note from a monthly excerpt without copying it', async () => {
  setup();
  await screen.findByText(note.text);
  transport.post.mockResolvedValueOnce({items:[],partial:false});
  await userEvent.click(screen.getAllByRole('button',{ name:/Options for/ })[0]);
  await userEvent.click(await screen.findByRole('menuitem',{name:'Add a note today'}));
  expect(await screen.findByRole('textbox')).toHaveValue('');
  expect(transport.post).toHaveBeenCalledWith('/timeline/reflections/read',{event_id:'original'},expect.anything());
});

const button = (name:string) => screen.getByRole('button',{name});
const choose = async () => {
  await screen.findByText(note.text);
  await userEvent.click(button('Arrange this month'));
  await userEvent.click(screen.getByLabelText(/Include my messages/));
  await userEvent.click(screen.getByLabelText('Use a model for this selection'));
  expect(await screen.findByText(/External model Test model/)).toHaveTextContent('2 candidates');
};
beforeEach(async () => {
  vi.resetAllMocks();
  setCenterStorageScope('album-test','epoch-1');
  await i18n.changeLanguage('en');
  transport.status.mockResolvedValue({sources:[]});
  transport.post.mockImplementation(async (_path,body) => {
    if (body.intent==='prepare') return {...result,items:[],offer};
    if (body.intent==='compare') return {...result,items:[words],comparison:[note]};
    if (body.intent==='select') return {...result,items:[words]};
    return result;
  });
});
afterEach(() => {
  centerLocalStorage().clear();
  vi.restoreAllMocks();
});

it('opens locally, reaches the original, day and week, and indexes each local leap day',async()=>{
  const {props} = setup();
  await userEvent.click(await screen.findByText(note.text));
  expect(props.onOriginal).toHaveBeenCalledWith('original');
  expect(transport.post).toHaveBeenCalledOnce();
  expect(transport.post.mock.calls[0].slice(0,2)).toEqual(['/timeline/album',{...scope,intent:'read'}]);
  expect(transport.get).not.toHaveBeenCalled();
  await userEvent.click(button('Thursday, February 29, 2024'));
  expect(props.onDay).toHaveBeenCalledWith(new Date(2024,1,29).getTime()/1000);
  await userEvent.click(button('Week 1'));
  expect(props.onWeek).toHaveBeenCalledWith(start);
  await userEvent.click(button(new Date(note.timestamp * 1000).toLocaleDateString('en',{month:'short',day:'numeric',weekday:'short'})));
  expect(props.onMoment).toHaveBeenCalledWith(note.timestamp,note.event_id);
  await userEvent.click(button('Find originals this month'));
  expect(props.onFind).toHaveBeenCalledOnce();
});

const pair: AlbumItem = {
  ...note, source:'netease_music', kind:'activity', text:'Sample artist',
  cue:{kind:'music',baseline:null,count:5,days:3,distinct:2,link:{
    relation:'return',first:{event_id:note.event_id,timestamp:note.timestamp,label:'Rain',section:null},
    last:{event_id:'next',timestamp:note.timestamp+86400*2,label:'Rain',section:null},
  }},
};
const project: AlbumItem = {
  ...pair, source:'chrome_history', text:'garden',
  cue:{kind:'project',baseline:null,count:5,days:3,distinct:2,link:{
    relation:'change',first:{event_id:note.event_id,timestamp:note.timestamp,label:'v1.2.0',section:'releases'},
    last:{event_id:'next',timestamp:note.timestamp+86400*2,label:'v1.2.1',section:'releases'},
  }},
};

it('shows an aggregate as evidence with two separate original links',async()=>{
  transport.post.mockResolvedValueOnce({...result,items:[pair]});
  const {props} = setup();
  expect(await screen.findByText(/“Rain” appears on both/)).toHaveTextContent('Feb 3');
  expect(screen.getByText('3 days · 5 records · 2 tracks')).toBeVisible();
  await userEvent.click(button('Open earlier record'));
  await userEvent.click(button('Open later record'));
  expect(props.onOriginal.mock.calls).toEqual([['original'],['next']]);
  await act(async()=>{await i18n.changeLanguage('zh-CN');});
  expect(screen.getByText('3 天 · 5 条记录 · 2 首歌')).toBeVisible();
  expect(screen.getByText(/《Rain》/)).toBeVisible();
});

it('requires an explicit browsing scope and refreshes the offer on scope changes',async()=>{
  setup();
  await choose();
  await userEvent.click(screen.getByLabelText(/Include recurring projects/));
  expect(button('Send once and select')).toBeDisabled();
  await waitFor(()=>expect(button('Send once and select')).toBeEnabled());
  expect(transport.post.mock.calls.at(-1)![1]).toMatchObject({include_web:true,intent:'prepare'});
  await userEvent.click(screen.getByLabelText('Use a model for this selection'));
  transport.post.mockResolvedValueOnce({...result,items:[project]});
  await userEvent.click(button('Use rules'));
  expect(await screen.findByText(/A page for v1.2.0/)).toHaveTextContent('v1.2.1');
  expect(transport.post.mock.calls.at(-1)![1]).toMatchObject({include_web:true,intent:'read'});
});

it('renders recognized page types without ever interpolating a path or heading', async()=>{
  setup();
  await screen.findByText(note.text);
  await userEvent.click(button('Arrange this month'));
  await userEvent.click(screen.getByLabelText(/Include recurring projects/));
  const {first,last} = project.cue!.link;
  const link = {relation:'span',first:{...first,section:'overview',label:''},last:{...last,section:'code',label:''}};
  const entry = {...project,cue:{...project.cue,link}};
  transport.post.mockResolvedValueOnce({...result,items:[entry]});
  await userEvent.click(button('Use rules'));
  expect(await screen.findByText(/Project overview/)).toHaveTextContent('Source code');
  link.last.section = '/issues/Private';
  transport.post.mockResolvedValueOnce({...result,items:[entry]});
  await expect(requestAlbum({...scope,include_web:true},{intent:'read'},start,end,new AbortController().signal)).rejects.toThrow();
});

it('never shows an unapproved baseline and binds the history choice to this reading',async()=>{
  const recalled = {...result,items:[{...pair,cue:{...pair.cue,baseline:'higher'}}]};
  transport.post.mockResolvedValueOnce(recalled);
  await expect(requestAlbum(scope,{intent:'read'},start,end,new AbortController().signal)).rejects.toThrow();
  setup();
  await choose();
  await userEvent.click(screen.getByLabelText(/Compare frequency across/));
  expect(button('Send once and select')).toBeDisabled();
  await waitFor(()=>expect(button('Send once and select')).toBeEnabled());
  expect(transport.post.mock.calls.at(-1)![1]).toMatchObject({compare_history:true,intent:'prepare'});
  transport.post.mockResolvedValueOnce(recalled);
  await userEvent.click(button('Send once and select'));
  expect(await screen.findByText(/larger share of recorded days/)).toBeVisible();
  expect(transport.post.mock.calls.at(-1)![1]).toMatchObject({compare_history:true,intent:'select'});
});

it('rejects bare music or browser records, hidden web activity and mismatched evidence',async()=>{
  const link = pair.cue!.link;
  for (const row of [project,{...pair,cue:null},{...project,cue:null},
    {...pair,cue:{...pair.cue,days:6}}, {...pair,cue:{...pair.cue,link:{...link,last:link.first}}},
    {...pair,cue:{...pair.cue,link:{...link,last:{...link.last,timestamp:end}}}},
    {...pair,cue:{...pair.cue,link:{...link,last:{...link.last,label:'wrong'}}}},
  ]) {
    transport.post.mockResolvedValueOnce({...result,items:[row]});
    await expect(requestAlbum(scope,{intent:'read'},start,end,new AbortController().signal)).rejects.toThrow();
  }
});

it('never invokes a model from a preview or cancel, and changing scope discards the preview', async()=>{
  setup();
  await choose();
  expect(transport.post.mock.calls.map(([,b])=>b.intent)).toEqual(['read','prepare']);
  await userEvent.click(screen.getByLabelText(/Include my messages/));
  expect(button('Send once and select')).toBeDisabled();
  await userEvent.click(button('Cancel'));
  await screen.findByText(note.text);
  expect(transport.post.mock.calls.every(([,b]) => !b.token)).toBe(true);
});

it('announces reordered selection before consent and rejects an unrecognized number of rounds', async()=>{
  setup();
  await screen.findByText(note.text);
  transport.post.mockResolvedValueOnce({...result,items:[],offer:{...offer,rounds:2}});
  await userEvent.click(button('Arrange this month'));
  await userEvent.click(screen.getByLabelText('Use a model for this selection'));
  expect(await screen.findByText(/reviewed in two orders/)).toBeVisible();
  expect(screen.getByText(/up to three pairs/)).toBeVisible();
  expect(button('Confirm two selection rounds')).toBeEnabled();
  expect(transport.post.mock.calls.every(([,b])=>!b.token)).toBe(true);
  await userEvent.click(button('Cancel'));
  await screen.findByText(note.text);
  transport.post.mockResolvedValueOnce({...result,items:[],offer:{...offer,rounds:3}});
  await expect(requestAlbum(scope,{intent:'prepare'},start,end,new AbortController().signal)).rejects.toThrow();
});

it('stops waiting for selection and ignores even a successful late response', async () => {
  setup();
  await choose();
  let finish!: (data: AlbumView) => void;
  transport.post.mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  await userEvent.click(button('Send once and select'));
  const signal = transport.post.mock.calls.at(-1)![2].signal;
  expect(screen.getByText(/Sent data cannot be recalled/)).toBeVisible();
  await userEvent.click(button('Stop waiting and use rules'));
  expect(signal.aborted).toBe(true);
  expect(transport.post.mock.calls.at(-1)![1]).toEqual({...scope, include_chat:true, intent:'read'});
  expect(await screen.findByText(note.text)).toBeVisible();
  await act(async () => finish({...result, items:[words]}));
  expect(screen.queryByText(words.text)).toBeNull();
  expect(transport.post.mock.calls.filter(([,b]) => b.token)).toHaveLength(1);
});

it('dispatches exactly once after confirmation and clears a late result on invalidation', async()=>{
  setup();
  await choose();
  let finish!:(data:AlbumView)=>void;
  transport.post.mockImplementationOnce(() => new Promise(resolve => {finish=resolve;}));
  await userEvent.click(button('Send once and select'));
  const [,command,options] = transport.post.mock.calls.at(-1)!;
  expect(command).toEqual({...scope,include_chat:true,intent:'select', token:offer.token});
  act(() => window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED,{detail:{resource:'memory'}})));
  await act(async () => finish({...result,items:[words]}));
  expect(options.signal.aborted).toBe(true);
  expect(await screen.findByText(note.text)).toBeVisible();
  expect(screen.queryByText(words.text)).toBeNull();
  expect(transport.post.mock.calls.filter(([,b])=>b.token)).toHaveLength(1);
});

it('keeps a new comparison blind until preference and does not display two versions together',async()=>{
  vi.spyOn(Math,'random').mockReturnValue(0.3);
  const {props} = setup(true);
  await screen.findByText(/External model/);
  expect(transport.post.mock.calls.map(([,b])=>b.intent)).toEqual(['prepare']);
  await userEvent.click(screen.getByLabelText(/Include my messages/));
  await waitFor(() => expect(button('Send once and select')).toBeEnabled());
  await userEvent.click(button('Send once and select'));
  expect(await screen.findByText(note.text)).toBeVisible();
  expect(screen.queryByText(words.text)).toBeNull();
  expect(screen.queryByText(/Rule selection/)).toBeNull();
  await userEvent.click(button('Recalled more details'));
  await userEvent.click(button('See the other selection'));
  expect(screen.queryByText(note.text)).toBeNull();
  expect(screen.getByText(words.text)).toBeVisible();
  await userEvent.click(button('Back to the first selection'));
  expect(screen.queryByRole('button', {name:'Recalled more details'})).toBeNull();
  expect(screen.queryByText(/First impression/)).toBeNull();
  await userEvent.click(button('About the same'));
  expect(screen.getByText(/First, Rule selection/)).toBeVisible();
  expect(screen.getByText('First impression · Recalled more details')).toBeVisible();
  expect(props.trials.get(scope.month)).toEqual({first:'rules', repeated:false});
  expect(transport.post.mock.calls.every(([,body]) => !JSON.stringify(body).includes('remembered'))).toBe(true);
  expect(transport.post.mock.calls.filter(([,b])=>b.token)).toHaveLength(1);
});

it('requests month keys only on demand and opens the matching batch in calendar state',async()=>{
  transport.post.mockResolvedValueOnce({months:['2024-02'],partial:true});
  function Destination() {
    const {calendar} = useTimelineState();
    return <p>{calendar?.importJobId}/{calendar?.start}</p>;
  }
  render(<MemoryRouter><Routes>
    <Route path="/" element={<ImportAlbumButton jobId="j1"/>}/>
    <Route path="/timeline" element={<Destination/>}/>
  </Routes></MemoryRouter>);
  expect(transport.post).not.toHaveBeenCalled();
  await userEvent.click(button('Revisit this import'));
  await userEvent.click(await screen.findByRole('link',{name:'February 2024'}));
  expect(await screen.findByText('j1/'+start)).toBeVisible();
  expect(transport.post.mock.calls[0].slice(0,2)).toEqual([
    '/timeline/album/imports',{job_id:'j1',timezone:scope.timezone},
  ]);
});

it('never broadens a first reading to other chat sources or invokes a model',async()=>{
  const imported = {...words,source:'history_import'};
  transport.post.mockResolvedValueOnce({...result,items:[imported]});
  const {props} = setup(false,'batch');
  expect(await screen.findByText(imported.text)).toBeVisible();
  expect(transport.post.mock.calls[0][1]).toEqual({
    ...scope,include_chat:true,import_job_id:'batch',intent:'read',
  });
  expect(transport.status).not.toHaveBeenCalled();
  await userEvent.click(button('Show the full month'));
  expect(props.onAll).toHaveBeenCalledOnce();
  await expect(requestAlbum({...scope,include_chat:true,import_job_id:'batch'},{intent:'read'},start,end,new AbortController().signal)).rejects.toThrow();
});

it('alternates initial reading and marks an already seen month',()=>{
  const log:TrialLog = new Map();
  const first = startTrial(log,'2024-01');
  log.set('2023-12', 'seen');
  const revisit = startTrial(log,'2023-12');
  expect(revisit.repeated).toBe(true);
  expect(startTrial(log,'2023-12')).toEqual(revisit);
  expect(startTrial(log,'2024-02').first).not.toBe(first.first);
  expect(startTrial(log,'2024-01')).toEqual({...first,repeated:true});
});

it('allows preferences but does not collect another first impression after a local reading', async () => {
  setup();
  await choose();
  await userEvent.click(screen.getByLabelText('Compare two selections without labels'));
  await userEvent.click(button('Send once and select'));
  expect(await screen.findByText(/Revisit/)).toBeVisible();
  expect(screen.queryByRole('button', {name:'Recalled more details'})).toBeNull();
  await userEvent.click(button('See the other selection'));
  expect(button('About the same')).toBeVisible();
});

it('distinguishes model failure, an empty model choice and a local reading', async()=>{
  setup();
  await choose();
  transport.post.mockRejectedValueOnce(new Error('model declined'));
  await userEvent.click(button('Send once and select'));
  expect(await screen.findByRole('alert')).toHaveTextContent(/No model result/);
  expect(screen.queryByText(note.text)).toBeNull();
  expect(button('Week 3')).toBeVisible();
  await userEvent.click(button('Show rule selection'));
  await choose();
  transport.post.mockResolvedValueOnce({...result,items:[]});
  await userEvent.click(button('Send once and select'));
  expect(await screen.findByText('No excerpts were selected for this version.')).toBeVisible();
  expect(screen.queryByText(note.text)).toBeNull();
});

it('shows the calendar on read failure and when there are no excerpts',async()=>{
  transport.post.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce({...result,items:[],partial:true});
  setup();
  const alert = await screen.findByRole('alert');
  expect(button('Week 1')).toBeVisible();
  fireEvent.click(alert.querySelector('button')!);
  expect(await screen.findByText(/No selections in this scope/)).toBeVisible();
  expect(screen.getByRole('status')).toBeVisible();
});

it('uses a confirmed photo connection for this device and ignores account changes', async () => {
  transport.status.mockResolvedValue({sources:[{source_name:account.source,connection_id:account.connection_id,
    connection_display_name:'Family',plugin_id:'photos',connection_revision:4,enabled:true}]});
  transport.post.mockImplementation(async (path,body)=>{
    if(path === '/private-resource-tickets') return {data:{
      access_url:'/api/timeline/asset/'+encodeURIComponent(body.asset_ref)+'?resource_ticket=issued',
      expires_at_ms:Date.now()+60000,
    }};
    return {...result,photo_accounts:[account],items:body.photos.length ? [pic] : []};
  });
  setup();
  await screen.findByText(/No selections in this scope/);
  const tickets = () => transport.post.mock.calls.filter(([path])=>path==='/private-resource-tickets');
  expect(tickets()).toHaveLength(0);
  await userEvent.click(button('Arrange this month'));
  await userEvent.click(await screen.findByRole('switch'));
  await userEvent.click(button('Use rules'));
  await screen.findByText('Spring');
  await waitFor(()=>expect(tickets()).toHaveLength(1));
  transport.status.mockResolvedValue({sources:[]});
  act(()=>window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED,{detail:{resource:'sources'}})));
  expect(screen.queryByText('Spring')).toBeNull();
  await screen.findByText(/No selections in this scope/);
  expect(tickets()).toHaveLength(1);
});

const counts = {
  references: 1, unavailable: 0, excluded: 0, missed: 0, preview: 0, candidates: 1,
  selected: 0, permitted: 0, shortlisted: 0, partial: false,
};

it('checks a known original without keeping it, changing the ranking, or preparing a model call', async () => {
  setup();
  await screen.findByText(note.text);
  await userEvent.click(button('Arrange this month'));
  await userEvent.click(button('Check known originals'));
  expect(transport.post).toHaveBeenCalledTimes(1);
  const record = {
    event_id: 'archived', timestamp: start + 4, title: 'Old page', content: 'Reference text',
    source_type: 'note', summary: '', match: 'time', correction_status: 'uncorrected',
    correction_event_id: null, archived: true,
  };
  transport.post.mockResolvedValueOnce({
    events: [record], experiences: [], experience_search: 'available', next_cursor: null, coverage: 'complete',
  });
  await userEvent.click(button('Find in month'));
  await userEvent.click(await screen.findByRole('checkbox', {name: /Reference text/}));
  expect(transport.post).toHaveBeenCalledWith('/timeline/find', expect.objectContaining({
    start, end, query: '', include_archived: true,
  }));
  transport.post.mockResolvedValueOnce(counts);
  await userEvent.click(button('Check 1'));
  await screen.findByText(/1 reached the new selection pool/);
  expect(screen.queryByText('Reference text')).toBeNull();
  expect(transport.post).toHaveBeenCalledTimes(3);
  expect(transport.post).toHaveBeenLastCalledWith('/timeline/album', {
    ...scope, intent: 'check', references: ['archived'],
  }, expect.objectContaining({signal: expect.any(AbortSignal)}));
  await userEvent.keyboard('{Escape}');
  await userEvent.click(screen.getByLabelText('Use a model for this selection'));
  expect(screen.queryByRole('button', {name: 'Check known originals'})).toBeNull();
});

it('rejects inconsistent coverage or any returned original', async () => {
  const request = () => checkAlbumCoverage(scope, ['anchor'], new AbortController().signal);
  for (const change of [
    {candidates: 2}, {unavailable: 1}, {shortlisted: 1}, {permitted: 2},
    {preview: 2}, {selected: 2}, {references: 0}, {text: 'unexpected'},
  ]) {
    transport.post.mockResolvedValueOnce({...counts, ...change});
    await expect(request()).rejects.toThrow();
  }
});

it('rejects wrong owners, windows, extra prose, unauthorized images, and duplicate or unordered clips',async()=>{
  for (const change of [
    {end:end-1}, {items:[note,note]}, {items:[words]}, {items:[pic]}, {caption:'invented'},
    {items:[{...note,timestamp:end}]}, {items:[note,{...note,event_id:'x',timestamp:start}]},
    {items:[{...pic,photo:{...photo,asset_ref:'https://example.org'}}]}, {comparison:[]},
  ]) {
    transport.post.mockResolvedValueOnce({...result,...change});
    await expect(requestAlbum(scope,{intent:'read'},start,end,new AbortController().signal)).rejects.toThrow();
  }
  expect(getCurrentPeriodStart('month',new Date(start*1000))).toBe(start);
});
