import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { ReviewOriginal, ReviewView } from '@/api/modules/timelineReview';
import { MonthReader } from '@/components/timeline/album/MonthReader';
import type { ReviewBookmark } from '@/components/timeline/album/useReviewReading';
import { TimelinePrivacyButton, TimelinePrivacyOutlet } from '@/components/timeline/TimelinePrivacy';
import { APP_EVENTS } from '@/constants/events';
import i18n from '@/i18n';
import { useChatShellStore } from '@/stores';

const network = vi.hoisted(() => ({post:vi.fn(),get:vi.fn(),status:vi.fn()}));
vi.mock('@/api/client', async original => ({...await original<typeof import('@/api/client')>(),api:network}));
vi.mock('@/api/modules/sources',()=>({sourcesApi:{getStatus:network.status}}));

const start = new Date(2024,1,1).getTime()/1000;
const end = new Date(2024,2,1).getTime()/1000;
const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
const note:ReviewOriginal = {event_id:'id1',timestamp:start+3600,kind:'note',text:'The little bakery',source:'manual_entry',origin:'',detail:'',album:''};
const first:ReviewOriginal = {...note,event_id:'id2',kind:'title',text:'Bread workshop',source:'chrome_history'};
const second:ReviewOriginal = {...note,event_id:'id3',timestamp:start+86400,kind:'words',text:'I made sourdough for the first time',source:'chat'};
const third:ReviewOriginal = {...first,event_id:'id4',timestamp:start+172800,text:'Wholemeal recipe'};
const token = 'a'.repeat(43), receipt = 'b'.repeat(43), version = 'c'.repeat(43);
const quick = {start,end,items:[],partial:false,offer:null,comparison:null,photo_accounts:[]};
const grant: ReviewBookmark['grant'] = {read:['notes','chat','browser','music'],share:['chat','browser']};
const saved = {...grant,version};
const counts = {notes:1, chat:1, browser:2, music:0};
const coverage:ReviewView['coverage'] = (['notes','chat','browser','music'] as const).map(family => ({
  family, readable:counts[family], shareable:grant.share.includes(family) ? counts[family] : 0,
  partial:false,missing_metadata:family === 'music' ? 4 : 0,
}));
const selection:ReviewView = {start,end,coverage,passages:[[first,second,third]],offer:null,blocked:null,receipt};
const prepare:ReviewView = {...selection,passages:[],receipt:null,
  offer:{recipient:'Fixture / Paper',local:false,count:3,estimated_tokens:435,token}};
const local:ReviewView = {...selection,passages:[[note]],coverage:coverage.filter(row=>['music','notes'].includes(row.family))};
const path='/timeline/album/review';
const edition='/timeline/album/edition';

function setup(bookmark?: ReviewBookmark) {
  const props = {start,end,timezone,heading:'February 2024',blind:false,trials:new Map(),bookmark,
    onDay:vi.fn(),onMoment:vi.fn(),onOriginal:vi.fn(),onAddNote:vi.fn(),onWeek:vi.fn(),onRecent:vi.fn(),
    onCalendar:vi.fn(),onExperience:vi.fn(),onFind:vi.fn(),onTrial:vi.fn(),onAll:vi.fn(),onOrganize:vi.fn()};
  const tree=render(<MemoryRouter initialEntries={['/timeline']}>
    <TimelinePrivacyButton calendar/>
    <Routes><Route path="timeline" element={<TimelinePrivacyOutlet/>}>
      <Route index element={<MonthReader {...props}/>}/>
    </Route></Routes>
  </MemoryRouter>);
  return {props,tree};
}

const button=(name:string)=>screen.getByRole('button',{name});
const calls=(intent:string)=>network.post.mock.calls.filter(call=>call[1]?.intent===intent);
async function open(){
  fireEvent.click(await screen.findByRole('button',{name:'Review originals'}));
  await screen.findByText('Which records would you like to revisit?');
}
async function confirm(){
  await open();
  fireEvent.click(screen.getByLabelText('My words · Share with model'));
  fireEvent.click(screen.getByLabelText('Page titles · Share with model'));
  await screen.findByText(/External model Fixture/);
  expect(calls('select')).toHaveLength(0);
  fireEvent.click(button('Confirm and send'));
}

let status:typeof saved|null;
let waitForSelection:Promise<ReviewView> | undefined;
beforeEach(async()=>{
  vi.resetAllMocks();
  await i18n.changeLanguage('en');
  status=null;
  waitForSelection=undefined;
  network.status.mockResolvedValue({sources:[]});
  network.post.mockImplementation(async (url,body) => {
    if (url==='/timeline/album') return quick;
    if (url===edition) {
      if (body.intent==='save') status=saved;
      if (body.intent==='remove') status=null;
      return {edition:status};
    }
    if (url===path+'/cancel') return undefined;
    if (url!==path) throw new Error('Unexpected endpoint');
    if (body.intent==='select' || body.intent==='resume') return waitForSelection ?? selection;
    if (body.intent==='open') return {...selection, receipt:null};
    if (body.intent==='prepare') return prepare;
    return local;
  });
});
afterEach(()=>{
  act(() => {
    useChatShellStore.setState({timelineDatesOnly:false});
    useChatShellStore.getState().resetContentState();
  });
});

it('reads locally and never asks the model when opening or changing the read column',async()=>{
  const {props}=setup();
  await open();
  expect(screen.getByLabelText('My words · Read here')).not.toBeChecked();
  expect(screen.getByLabelText('Page titles · Read here')).not.toBeChecked();
  expect(screen.queryByLabelText('Code activity · Share with model')).toBeNull();
  fireEvent.click(button('Review with rules'));
  fireEvent.click(await screen.findByText(note.text));
  expect(props.onOriginal).toHaveBeenCalledWith(note.event_id);
  expect(calls('prepare')).toHaveLength(0);
  expect(calls('select')).toHaveLength(0);
  fireEvent.click(screen.getByText('Review sources'));
  expect(screen.getByText(/4 more missing track details/)).toBeVisible();
});

it('shows the approved owner words, expands all evidence, and opens the date or experience draft',async()=>{
  const {props}=setup();
  await confirm();
  expect(calls('select')[0][1]).toEqual({month:'2024-02',timezone,...grant,token,intent:'select'});
  expect(await screen.findByText(second.text)).toBeVisible();
  expect(network.post).not.toHaveBeenCalledWith(path+'/cancel',{token},expect.anything());
  expect(screen.queryByText(first.text)).toBeNull();
  fireEvent.click(button('Show all 3 originals'));
  fireEvent.click(screen.getByText(first.text));
  expect(props.onOriginal).toHaveBeenCalledWith(first.event_id);
  fireEvent.click(button('Start an experience'));
  expect(props.onOrganize).toHaveBeenCalledWith(['id2','id3','id4']);
  const day = new Date(second.timestamp*1000).toLocaleDateString('en',{timeZone:timezone,month:'short',day:'numeric',weekday:'short'});
  fireEvent.click(button(day));
  expect(props.onMoment).toHaveBeenCalledWith(second.timestamp,second.event_id,
    {period:{start,end,month:'2024-02',timezone},mode:'select',grant,token:receipt,focus:second.event_id});
  await userEvent.click(button('Options for '+day));
  expect(await screen.findByRole('menuitem',{name:'Add a note today'})).toBeVisible();
});

it('rechecks a temporary group locally and reveals the returning original',async()=>{
  setup({period:{start,end,month:'2024-02',timezone},mode:'select',grant,token:receipt,focus:first.event_id});
  expect(await screen.findByText(first.text)).toBeVisible();
  expect(calls('resume')[0][1]).toEqual({month:'2024-02',timezone,...grant,token:receipt,intent:'resume'});
  expect(calls('prepare')).toHaveLength(0);
  expect(calls('select')).toHaveLength(0);
  fireEvent.click(button('Arrange again'));
  expect(screen.getByLabelText('My words · Share with model')).not.toBeChecked();
});

it('never displays the old reading or retries a model if the receipt is stale',async()=>{
  setup({period:{start,end,month:'2024-02',timezone},mode:'select',grant,token:'x'.repeat(43)});
  expect(await screen.findByText(/previous reading expired/)).toBeVisible();
  expect(screen.queryByText(second.text)).toBeNull();
  expect(calls('select')).toHaveLength(0);
});

it('uses the saved version on return and does not consume a new receipt',async()=>{
  status=saved;
  setup({period:{start,end,month:'2024-02',timezone},mode:'open',grant,token:version});
  expect(await screen.findByText(second.text)).toBeVisible();
  expect(calls('open')[0][1]).toEqual({month:'2024-02',timezone,...grant,token:version,intent:'open'});
  expect(calls('resume')).toHaveLength(0);
  expect(calls('select')).toHaveLength(0);
});

it('can save, reopen locally, and remove just the arrangement with a second confirmation',async()=>{
  const app=setup();
  await confirm();
  fireEvent.click(await screen.findByRole('button',{name:'Save this album'}));
  await screen.findByText('Saved album');
  expect(calls('save')[0][1]).toEqual({month:'2024-02',timezone,intent:'save',previous:null,receipt});
  app.tree.unmount();
  setup();
  await open();
  expect(await screen.findByText(/This edition drew from My words · Page titles\./)).toBeVisible();
  fireEvent.click(await screen.findByRole('button',{name:'Read saved album'}));
  expect(await screen.findByText(second.text)).toBeVisible();
  expect(calls('open')[0][1]).toEqual({month:'2024-02',timezone,...grant,intent:'open',token:version});
  expect(calls('select')).toHaveLength(1);
  fireEvent.click(button('Arrange again'));
  fireEvent.click(button('Remove album'));
  expect(calls('remove')).toHaveLength(0);
  fireEvent.click(button('Remove album'));
  await waitFor(()=>expect(screen.queryByText('You saved this month')).toBeNull());
  expect(calls('remove')[0][1]).toEqual({month:'2024-02',timezone,intent:'remove',previous:version});
});

it.each(['stop','privacy','withdraw'])('cancels the model and rejects late data on %s',async(reason)=>{
  setup();
  let finish: (view:ReviewView) => void = () => {};
  waitForSelection = new Promise(resolve => { finish=resolve; });
  await confirm();
  await screen.findByRole('button',{name:'Stop review'});
  if (reason==='withdraw') {
    act(()=>{window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED,{detail:{resource:'memory'}}));});
  } else {
    fireEvent.click(button(reason==='stop'?'Stop review':'Dates only'));
  }
  expect(network.post).toHaveBeenCalledWith(path+'/cancel',{token},expect.anything());
  expect(calls('select')[0][2].signal.aborted).toBe(true);
  await act(async()=>{finish(selection);await waitForSelection;});
  expect(screen.queryByText(second.text)).toBeNull();
  if (reason==='privacy') {
    fireEvent.click(button('Show records'));
    await screen.findByRole('button',{name:'Review originals'});
    expect(screen.queryByText(second.text)).toBeNull();
  }
  expect(calls('select')).toHaveLength(1);
});

it('invalidates a prepared send immediately when a read grant is revoked',async()=>{
  setup();
  await open();
  fireEvent.click(screen.getByLabelText('My words · Share with model'));
  fireEvent.click(screen.getByLabelText('Page titles · Share with model'));
  await screen.findByText(/External model Fixture/);
  fireEvent.click(screen.getByLabelText('My words · Read here'));
  expect(screen.getByLabelText('My words · Share with model')).not.toBeChecked();
  expect(button('Confirm and send')).toBeDisabled();
  expect(network.post).toHaveBeenCalledWith(path+'/cancel',{token},expect.anything());
  expect(calls('select')).toHaveLength(0);
});

it('revokes an unused offer on exit without starting selection',async()=>{
  const {tree}=setup();
  await open();
  fireEvent.click(screen.getByLabelText('My words · Share with model'));
  fireEvent.click(screen.getByLabelText('Page titles · Share with model'));
  await screen.findByText(/External model Fixture/);
  tree.unmount();
  expect(network.post).toHaveBeenCalledWith(path+'/cancel',{token},expect.anything());
  expect(calls('select')).toHaveLength(0);
});
