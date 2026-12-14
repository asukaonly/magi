import { act, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { Suggestions } from '@/components/timeline/experiences/Suggestions';
import { APP_EVENTS } from '@/constants/events';
import i18n from '@/i18n';
import en from '@/i18n/locales/en/app.json';
import zh from '@/i18n/locales/zh-CN/app.json';

const transport = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
const notify = vi.hoisted(() => vi.fn());
vi.mock('sonner', () => ({ toast: Object.assign(notify, { error: vi.fn() }) }));
vi.mock('@/api/client', async importOriginal => ({
  ...await importOriginal<typeof import('@/api/client')>(), api: transport,
}));

const t = en.timeline.curate;
const candidate = {
  suggestion_id:'card', input_fingerprint:'fingerprint', title:'Itinerary', reason:'url',
  time_start:1783130000, time_end:1783216400, event_ids:['original'], evidence:[
    {event_id:'original', timestamp:1783130000, source:'manual_entry', content_preview:'Note from Kyoto'},
  ],
};
const result = (items: unknown[], next_cursor: string | null = null) => ({success:true, data:{items, next_cursor}});

beforeEach(async () => {
  vi.resetAllMocks();
  await i18n.changeLanguage('en');
  transport.post.mockResolvedValue({success:true, data:{ok:true}});
});

describe('suggestion feedback', () => {
  it.each(['less','dismiss'] as const)('undoes the exact %s action from its calendar notification', async kind => {
    const user = userEvent.setup();
    transport.get.mockResolvedValueOnce(result([candidate])).mockResolvedValue(result([]));
    render(<MemoryRouter><Suggestions range={{start:1783130000, end:1783216400}}/></MemoryRouter>);
    await user.click(await screen.findByText(candidate.title));
    await user.click(screen.getByRole('button', {name:t[kind]}));
    expect(transport.post).toHaveBeenCalledWith('/timeline/revisit-feedback', {action:kind, event_ids:['original']});
    expect(notify).toHaveBeenCalledWith(t.feedback[kind], expect.objectContaining({
      action:{label:t.undo, onClick:expect.any(Function)},
    }));
    await act(async () => { notify.mock.calls[0][1].action.onClick(); });
    await waitFor(() => expect(transport.post).toHaveBeenLastCalledWith('/timeline/revisit-feedback', {
      action:'undo', event_ids:['original'], feedback_kind:kind,
    }));
  });

  it('only offers dismissal on organization suggestions', async () => {
    const user = userEvent.setup();
    transport.get.mockResolvedValue(result([candidate]));
    render(<MemoryRouter><Suggestions/></MemoryRouter>);
    await user.click(await screen.findByText(candidate.title));
    expect(screen.getByRole('button',{name:t.dismiss})).toBeInTheDocument();
    expect(screen.queryByRole('button',{name:t.less})).toBeNull();
  });

  it.each(['less','dismiss'] as const)('labels managed %s feedback for a single remaining original and restores only that scope', async kind => {
    const user = userEvent.setup();
    await i18n.changeLanguage('zh-CN');
    const copy = zh.timeline.curate;
    transport.get.mockResolvedValueOnce(result([{...candidate, feedback_kind:kind}])).mockResolvedValue(result([]));
    render(<MemoryRouter><Suggestions dismissed/></MemoryRouter>);
    await user.click(await screen.findByText(copy.feedback[kind]));
    expect(screen.queryByText(/不同日期/)).toBeNull();
    expect(screen.getByText('Note from Kyoto')).toBeInTheDocument();
    await user.click(screen.getByRole('button',{name:copy.undo}));
    expect(transport.post).toHaveBeenCalledWith('/timeline/revisit-feedback', {
      action:'undo', event_ids:['original'], feedback_kind:kind,
    });
  });

  it('restores an older choice without undoing the first three', async () => {
    const user = userEvent.setup();
    const rows = [5,4,3,2,1].map(i => ({...candidate, feedback_kind:'dismiss', event_ids:[String(i)],
      input_fingerprint:String(i), title:`Choice ${i}`}));
    transport.get.mockResolvedValueOnce(result(rows.slice(0,3), 'next'))
      .mockResolvedValueOnce(result(rows.slice(3))).mockResolvedValue(result([]));
    render(<MemoryRouter><Suggestions dismissed/></MemoryRouter>);
    await user.click(await screen.findByRole('button',{name:en.timeline.find.more}));
    expect(transport.get).toHaveBeenLastCalledWith('/timeline/suggestions',
      {params: {limit:3, dismissed:true, cursor:'next'}});
    const oldest = await screen.findByText('Choice 1');
    await user.click(oldest);
    expect(screen.getByText('Choice 5')).toBeInTheDocument();
    await user.click(within(oldest.closest('details')!).getByRole('button',{name:t.undo}));
    expect(transport.post).toHaveBeenCalledWith('/timeline/revisit-feedback', {
      action:'undo', event_ids:['1'], feedback_kind:'dismiss',
    });
  });

  it('keeps calendar errors retryable and hides an empty successful result', async () => {
    const user = userEvent.setup();
    transport.get.mockRejectedValueOnce(new Error('Offline')).mockResolvedValue(result([]));
    render(<MemoryRouter><Suggestions range={{start:1783130000, end:1783216400}}/></MemoryRouter>);
    await user.click(await screen.findByRole('button',{name:en.timeline.review.retry}));
    await waitFor(() => expect(screen.queryByRole('alert')).toBeNull());
    expect(transport.get).toHaveBeenCalledTimes(2);
    expect(screen.queryByText(en.timeline.period.highlights)).toBeNull();
  });

  it('rejects a management row without a feedback scope', async () => {
    transport.get.mockResolvedValue(result([candidate]));
    render(<MemoryRouter><Suggestions dismissed/></MemoryRouter>);
    await screen.findByRole('alert');
    expect(screen.queryByRole('button',{name:t.undo})).toBeNull();
    expect(transport.post).not.toHaveBeenCalled();
  });
});

it('requests only continuations of the open story and keeps drafting explicit', async () => {
  const row = {...candidate, reason: 'continuation', target_experience_id: 'trip', target_experience_title: 'Kyoto'};
  transport.get.mockResolvedValue(result([row]));
  const user = userEvent.setup();
  render(<MemoryRouter><Suggestions targetExperienceId="trip"/></MemoryRouter>);
  expect(await screen.findByText('Possibly related new records')).toBeInTheDocument();
  expect(transport.get).toHaveBeenCalledWith('/timeline/suggestions', {params: expect.objectContaining({target_experience_id: 'trip'})});
  await user.click(screen.getByText('Itinerary'));
  expect(transport.post).not.toHaveBeenCalled();
  await user.click(screen.getByRole('button', {name: t.continue}));
  expect(transport.post).toHaveBeenCalledWith('/timeline/drafts', expect.objectContaining({target_experience_id: 'trip', event_ids: ['original']}));
});

it('rejects a mismatched suggestion target before rendering', async () => {
  transport.get.mockResolvedValue(result([{...candidate, target_experience_id: 'another'}]));
  render(<MemoryRouter><Suggestions targetExperienceId="trip"/></MemoryRouter>);
  expect(await screen.findByRole('alert')).toBeInTheDocument();
  expect(screen.queryByText('Itinerary')).toBeNull();
});

it('mounts a long offer only when opened and reveals its originals in short batches', async () => {
  const user = userEvent.setup();
  const evidence = Array.from({length: 50}, (_, index) => ({
    ...candidate.evidence[0], event_id: String(index), content_preview: 'Entry number ' + index,
  }));
  transport.get.mockResolvedValue(result([{...candidate, evidence, event_ids:evidence.map(row => row.event_id)}]));
  render(<MemoryRouter><Suggestions/></MemoryRouter>);
  const offer = await screen.findByText(candidate.title);
  expect(screen.queryAllByText(/^Entry number/)).toHaveLength(0);
  await user.click(offer);
  await screen.findByText('Entry number 0');
  expect(screen.getAllByText(/^Entry number/)).toHaveLength(12);
  await user.click(screen.getByRole('button', {name: en.timeline.find.more}));
  expect(screen.getAllByText(/^Entry number/)).toHaveLength(24);
  await user.click(offer);
  await waitFor(() => expect(screen.queryAllByText(/^Entry number/)).toHaveLength(0));
});

it.each([false, true])('requires explicit expansion for out-of-period suggestions (%s)', async expand => {
  const user = userEvent.setup();
  const scope = {start:1783130000, end:1783216400};
  transport.get.mockResolvedValue(result([{...candidate, outside_count:42}]));
  transport.post.mockRejectedValueOnce(new Error('Unavailable'));
  render(<MemoryRouter><Suggestions range={scope}/></MemoryRouter>);
  await user.click(await screen.findByText(candidate.title));
  expect(screen.getByText('1 in this period · 42 on other dates')).toBeVisible();
  await user.click(screen.getByRole('button', {name:expand ? 'Also include 42 from other dates' : 'Review this period (1)'}));
  const [url, request] = transport.post.mock.calls[0];
  expect(url).toBe('/timeline/drafts');
  expect(request).toMatchObject({time_start:scope.start, time_end:scope.end,event_ids:['original']});
  expect(request.include_related).toBe(expand ? true : undefined);
});

it('restores just the two records marked unrelated from the feedback page', async () => {
  const user = userEvent.setup();
  await i18n.changeLanguage('zh-CN');
  const pair = {...candidate, feedback_kind:'unrelated', event_ids:['original','other'],
    evidence:[candidate.evidence[0],{...candidate.evidence[0],event_id:'other',content_preview:'Second item'}]};
  transport.get.mockResolvedValueOnce(result([pair])).mockResolvedValue(result([]));
  render(<MemoryRouter><Suggestions dismissed/></MemoryRouter>);
  await user.click(await screen.findByText(zh.timeline.curate.feedback.unrelated));
  expect(screen.getByText('Second item')).toBeVisible();
  await user.click(screen.getByRole('button',{name:zh.timeline.curate.undo}));
  expect(transport.post).toHaveBeenCalledWith('/timeline/revisit-feedback',{
    action:'undo',feedback_kind:'unrelated',event_ids:['original','other'],
  });
});

it('never offers undo for an incomplete unrelated pair', async () => {
  transport.get.mockResolvedValue(result([{...candidate, feedback_kind:'unrelated'}]));
  render(<MemoryRouter><Suggestions dismissed/></MemoryRouter>);
  expect(await screen.findByRole('alert')).toBeVisible();
  expect(screen.queryByRole('button',{name:t.undo})).toBeNull();
  expect(transport.post).not.toHaveBeenCalled();
});

describe('pair feedback behind the history reader', () => {
  const song = {
    event_id:'song', title:'Song', timestamp:500, source_type:'music', content:'Song', summary:'',
    match:'time', archived:false, correction_status:'uncorrected',correction_event_id:null,
  };
  const other = {...song,event_id:'other',title:'Playlist',content:'Playlist',timestamp:90000};
  const evidence = [song,other].map(event => ({
    ...event,source:event.source_type,content_preview:event.content,
  }));
  const topic = {...candidate,title:'Topic',reason:'topic',evidence,event_ids:['song','other']};
  const update = {...candidate,title:'Update',reason:'related_update',target_experience_id:'trip',
    evidence:[evidence[1]],event_ids:['other']};

  async function openPair() {
    const user = userEvent.setup();
    const reads = vi.fn().mockImplementation((target?: string) => result([target ? update : topic]));
    transport.get.mockImplementation(async (url:string, options:{params:{target_experience_id?:string}}) => {
      if (url === '/timeline/suggestions') return reads(options.params.target_experience_id);
      if (url === '/timeline/events/song/around') return {success:true,data:{
        anchor:song, before:[], after:[], before_cursor:null,after_cursor:null,coverage:'complete',
      }};
      throw new Error('Unexpected read');
    });
    transport.post.mockResolvedValueOnce({success:true,data:{
      candidates:[{event:other, reasons:['terms','semantic'], can_reject:true}],
      coverage:'complete',vectors:'available',
    }});
    render(<MemoryRouter><Suggestions/><Suggestions targetExperienceId="trip"/></MemoryRouter>);
    await screen.findByText('Update');
    await user.click(await screen.findByText('Topic'));
    await user.click((await screen.findAllByRole('button',{name:'Around this time'}))[0]);
    await user.click(await screen.findByRole('button',{name:'Find related records'}));
    const reject = await screen.findByRole('button',{name:'These records are unrelated'});
    expect(reads).toHaveBeenCalledTimes(2);
    return {user,reads,reject};
  }

  it('retains a nested reader through reject and undo, then refreshes every mounted suggestion list once', async () => {
    const {user,reads,reject} = await openPair();
    await user.click(reject);
    await user.click(await screen.findByRole('button',{name:t.undo}));
    expect(await screen.findByRole('button',{name:'These records are unrelated'})).toBeVisible();
    expect(reads).toHaveBeenCalledTimes(2);
    await user.keyboard('{Escape}');
    await waitFor(() => expect(reads).toHaveBeenCalledTimes(4));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(await screen.findByText('Topic')).toBeVisible();
    expect(await screen.findByText('Update')).toBeVisible();
  });

  it.each([false,true])('drops the stale topic after close, including a late acknowledgment (%s)', async late => {
    const {user,reads,reject} = await openPair();
    let finish!: () => void;
    transport.post.mockImplementationOnce(() => new Promise(resolve => {
      finish = () => resolve({success:true,data:{ok:true}});
    }));
    reads.mockReturnValue(result([]));
    await user.click(reject);
    if (!late) {
      await act(async () => {finish();});
      expect(await screen.findByRole('button',{name:t.undo})).toBeVisible();
    }
    expect(reads).toHaveBeenCalledTimes(2);
    await user.keyboard('{Escape}');
    if (late) {
      expect(reads).toHaveBeenCalledTimes(2);
      await act(async () => {finish();});
    }
    await waitFor(() => expect(reads).toHaveBeenCalledTimes(4));
    expect(screen.queryByText('Topic')).toBeNull();
    expect(screen.queryByText('Update')).toBeNull();
  });

  it('never republishes a pending decision after a private-data reset', async () => {
    const {user,reads,reject} = await openPair();
    let finish!: () => void;
    transport.post.mockImplementationOnce(() => new Promise(resolve => {
      finish = () => resolve({success:true,data:{ok:true}});
    }));
    await user.click(reject);
    act(() => {window.dispatchEvent(new Event(APP_EVENTS.MEMORY_CLEAR_STARTED));});
    await act(async () => {finish();});
    expect(reads).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.queryByText('Update')).toBeNull();
  });
});
