import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import en from '@/i18n/locales/en/app.json';
import controls from '@/i18n/locales/en/controls.json';
import zh from '@/i18n/locales/zh-CN/app.json';
import reading from '@/i18n/locales/en/timeline-experience.json';
import readingZh from '@/i18n/locales/zh-CN/timeline-experience.json';
import day from '@/i18n/locales/en/timeline-day.json';

const transport = vi.hoisted(() => ({get:vi.fn(), post:vi.fn(), patch:vi.fn(), delete:vi.fn()}));
vi.mock('@/api/client', async importOriginal => ({
  ...await importOriginal<typeof import('@/api/client')>(), api: transport,
}));
vi.mock('@/api/modules/config', () => ({ configApi: {getOnboardingStatus: async () => ({data:{completed:true}})} }));
vi.mock('@/api/modules/sources', () => ({sourcesApi:{getStatus:async () => ({sources:[]})}}));
vi.mock('@/api/modules/manualEntries', () => ({manualEntriesApi:{list:async () => []}}));
vi.mock('@/components/layout/MainLayout', async () => {
  const {Outlet, Link} = await import('react-router');
  return {default: () => <><Link to="/timeline/experiences">Test navigation</Link><Outlet/></>};
});

async function chooseOption(user: ReturnType<typeof userEvent.setup>, field: HTMLElement, label: string) {
  await user.click(field);
  await user.click(await screen.findByRole('option', {name: label}));
}

const t = en.timeline.curate;
const stamp = Math.floor(new Date(2026, 10, 7, 22, 50).getTime()/1000);
const original = {event_id:'song', timestamp:stamp, source:'system_media', content_preview:'Piano nocturne'};
const other = {...original, event_id:'directions', timestamp:stamp - 300, content_preview:'Route to Kyoto'};
const draft = {
  display_title:'My private title', title_correction_status:'uncorrected', source_event_count:1,
  target_members:{existing:[], excluded:[]},
  draft_id:'draft-1', suggestion:false, target_changed:false, revision:1.125, title:'My private title', user_note:'', time_start:stamp, time_end:stamp,
  event_ids:['song'], evidence:[original], target_experience_id:null,
};
const detail = {
  source_event_ids:['directions','song'], display_title:'Summer / 2026', title_correction_status:'uncorrected',
  reading_sections:[{chapter_id:null, count:2, records:[other,original]}],
  experience_id:'trip', progress:'ongoing', status:'active', version:'version-1', annotation_revision:'b'.repeat(64),
  structure_revision:3, decision_revision:4, review_rejected:false, chapters:[], excluded_event_ids:[], excluded_evidence:[],
  user_label:'Summer / 2026', user_note:'A business trip', user_pinned:false,
  time_start:stamp, time_end:stamp, source_event_count:2, latest_evidence:original, chapter_titles:[],
};
const page = <T,>(items:T[], next_cursor:string|null = null) => ({items, next_cursor, previous_cursor:null});
const viewport = {
  coverage:'complete',
  viewport:{start:stamp-80000,end:stamp+6400,scale:'day'}, overview:{}, summary:{event_count:2},
  clusters:[{block_id:'night', label:'An evening', time_start:stamp-300, time_end:stamp, dominant_mode:'activity',
    source_types:['system_media'], event_count:2, source_event_ids:['directions','song'], representative_event_ids:['directions']}],
  source_mix:[], raw_events:[], theme_cards:[], reflections:[],
};
const bundle = {
  anchor:{anchor_id:'night',anchor_type:'cluster',title:'',summary:''},
  l1_events:[other, original].map(record => ({...record,archived:false,source_type:record.source,title:record.content_preview,summary:''})),
  l2_state_evidence:[], l3_reflections:[], l4_related_procedures:[], chat_excerpts:[], runtime_trace:[],
};
const ok = (data:unknown) => ({success:true,message:'ok',data});
async function open(path:string, state:unknown = null) {
  window.history.replaceState({usr:state},'',path);
  vi.resetModules();
  const {default:i18n} = await import('@/i18n');
  await i18n.changeLanguage('en');
  // Keep cold route transforms outside the DOM interaction timeout.
  if (path === '/timeline') await Promise.all([import('@/pages/Timeline'), import('@/pages/timeline/ExperienceDraftPage')]);
  if (path === '/timeline/experiences') await import('@/pages/timeline/ExperiencesPage');
  const {default:AppRouter} = await import('@/router');
  await act(async () => {render(<AppRouter/>);});
  return {i18n};
}

// Transform both lazy pages before timing navigation. The router itself must still
// be created after each test installs its history entry.
beforeAll(async () => {
  await Promise.all([import('@/pages/timeline/ExperiencesPage'), import('@/pages/timeline/ExperienceDetailPage')]);
});

beforeEach(() => {
  vi.resetAllMocks();
  transport.get.mockImplementation(async (path:string) => {
    if (path === '/timeline/drafts') return ok(page([]));
    if (path === '/timeline/suggestions') return ok(page([]));
    if (path === '/timeline/viewport') return ok(viewport);
    if (path === '/timeline/drafts/draft-1') return ok(draft);
    if (path === '/timeline/experiences') return ok(page([detail]));
    if (path === '/timeline/experiences/trip') return ok(detail);
    if (path === '/timeline/experiences/trip/evidence') return ok({...page([original,other]),version:detail.version});
    throw new Error('Unexpected read');
  });
  transport.post.mockImplementation(async (path:string) => {
    if (path === '/timeline/context') return ok(bundle);
    if (path === '/timeline/drafts') return ok(draft);
    if (path === '/timeline/drafts/draft-1/commit') return ok(detail);
    if (path === '/timeline/experiences/apply') return ok({ok:true});
    throw new Error('Unexpected write');
  });
  transport.patch.mockImplementation(async (_:string, edits:unknown) => ok({...draft, ...(edits as object), revision:2.5}));
});

describe('production timeline routes and HTTP boundaries', () => {
  it('shortens provider titles beside their source without changing the accessible or authored name', async () => {
    const user = userEvent.setup();
    const raw = '网易云音乐 听歌 · 夜曲';
    const song = {...original, source:'netease_music', content_preview:raw, compact_title:'夜曲'};
    const label = '网易云音乐 听歌 · 我的一天';
    const entry = {...detail, user_label:label, latest_evidence:song,
      reading_sections:[{chapter_id:null,count:2,records:[other,song]}]};
    const read = transport.get.getMockImplementation()!;
    transport.get.mockImplementation(async (path:string) => {
      if (path === '/timeline/experiences') return ok(page([entry]));
      if (path === '/timeline/experiences/trip') return ok(entry);
      if (path === '/timeline/events/song/around') {
        const anchor = {event_id:'song', source_type:song.source, timestamp:stamp, title:raw, content:raw, summary:'',
          compact_title:song.compact_title, archived:false, correction_status:'uncorrected', correction_event_id:null, match:'time'};
        return ok({anchor, before:[{...anchor, event_id:'another'}], after:[],
          coverage:'complete', before_cursor:null, after_cursor:null});
      }
      return read(path);
    });
    await open('/timeline/experiences');
    await user.click(await screen.findByText(song.compact_title));
    expect(await screen.findByRole('heading',{name:label})).toBeVisible();
    const button = await screen.findByRole('button',{name:raw}, {timeout:5000});
    expect(within(button).getByText(song.compact_title)).toBeVisible();
    expect(within(button).getByText(raw)).toHaveClass('sr-only');
    await user.click(button);
    await screen.findByRole('button',{name:day.more});
    expect(screen.getAllByText(song.compact_title)).toHaveLength(3);
    await user.click(screen.getByRole('button',{name:day.more}));
    const picker = within(await screen.findByRole('dialog'));
    expect(await picker.findAllByRole('heading',{name:raw})).toHaveLength(2);
    expect(picker.getAllByText(song.compact_title)).toHaveLength(2);
  });

  it('retains the full source name on a draft checkbox and provisional title', async () => {
    const raw = 'Chrome 浏览 · River crossing';
    const event = {...original, source:'chrome_history', content_preview:raw, compact_title:'River crossing'};
    transport.get.mockResolvedValueOnce(ok({...draft,title:'',display_title:raw,evidence:[event]}));
    await open('/timeline/drafts/draft-1');
    expect(await screen.findByRole('checkbox',{name:raw})).toBeChecked();
    expect(screen.getByText('River crossing')).toBeVisible();
    expect(screen.getByLabelText(t.name)).toHaveAttribute('placeholder',raw);
  });

  it('shows the confirmed experience and keeps the original activity one step back', {timeout: 15000}, async () => {
    const user = userEvent.setup();
    const origin = {scale:'day', start:stamp - 82200, scrollTop:42, timezone:'Asia/Shanghai',
      trail:[{scale:'month', start:stamp-12*86400, scrollTop:20}, {scale:'week',start:stamp-86400,scrollTop:10}]};
    await open('/timeline',{calendar:origin});
    const row = await screen.findByRole('button',{name:/An evening/}, {timeout:5000});
    await user.click(row);
    await user.click(await screen.findByRole('button',{name:'Select records'}));
    await user.click(await screen.findByRole('checkbox',{name:original.content_preview}));
    await user.click(screen.getByRole('button',{name:/Organize as experience/}));
    await screen.findByRole('heading',{name:t.draft});
    expect(transport.post).toHaveBeenCalledWith('/timeline/drafts',{event_ids:['song'],idempotency_key:expect.any(String)});
    expect(window.location.pathname).toBe('/timeline/drafts/draft-1');
    expect(window.location.search).toBe('');
    expect(JSON.stringify(window.history.state)).not.toContain('private title');
    await chooseOption(user, await screen.findByRole('combobox', {name:t.target}), detail.user_label);
    await user.click(screen.getByRole('button',{name:t.add}));
    await screen.findByRole('heading',{name:detail.user_label});
    expect(window.history.state.usr).toMatchObject({eventId:'song',calendar:{start:origin.start}});
    await user.click(screen.getByRole('link',{name:t.backDay}));
    const returned = await screen.findByRole('button',{name:/An evening/});
    await waitFor(() => expect(returned).toHaveFocus());
    expect(transport.patch).toHaveBeenCalledWith('/timeline/drafts/draft-1',expect.objectContaining({
      expected_revision:draft.revision,target_experience_id:'trip',
    }));
    expect(transport.post).toHaveBeenCalledWith('/timeline/drafts/draft-1/commit',expect.objectContaining({expected_revision:2.5}));
    expect(transport.get).toHaveBeenLastCalledWith('/timeline/viewport',expect.objectContaining({params:expect.objectContaining({start:origin.start,timezone:origin.timezone})}));
    expect(screen.getByRole('navigation').querySelectorAll('button')).toHaveLength(2);
  });

  it('keeps unsaved text on conflict, blocks confirmation and reloads only on request', async () => {
    const user = userEvent.setup();
    transport.patch.mockRejectedValueOnce({status:409});
    await open('/timeline/drafts/draft-1');
    const name = await screen.findByLabelText(t.name);
    fireEvent.change(name,{target:{value:'My edit'}});
    await user.click(screen.getByRole('button',{name:t.create}));
    expect(await screen.findByRole('alert')).toHaveTextContent(t.conflict);
    expect(name).toHaveValue('My edit');
    expect(screen.getByRole('button',{name:t.create})).toBeDisabled();
    expect(transport.post).not.toHaveBeenCalled();
    transport.get.mockResolvedValueOnce(ok({...draft,revision:3,title:'Edited elsewhere'}));
    await user.click(screen.getByRole('button',{name:t.reload}));
    await waitFor(() => expect(name).toHaveValue('Edited elsewhere'));
  });

  it('reapplies only unsaved text to an authorized revision without replaying confirmation', async () => {
    const user = userEvent.setup();
    transport.patch.mockRejectedValueOnce({status:409});
    await open('/timeline/drafts/draft-1');
    fireEvent.change(await screen.findByLabelText(t.name),{target:{value:'My title'}});
    await user.click(screen.getByRole('button',{name:t.create}));
    const keep = await screen.findByRole('button',{name:t.continueEditing});
    transport.get.mockResolvedValueOnce(ok({...draft,revision:3,title:'Other title',user_note:'New note'}));
    await user.click(keep);
    await screen.findByDisplayValue('New note');
    expect(screen.getByLabelText(t.name)).toHaveValue('My title');
    expect(transport.post).not.toHaveBeenCalled();
    expect(transport.patch).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole('button',{name:t.saveDraft}));
    await screen.findByRole('link',{name:/Summer/});
    expect(transport.patch).toHaveBeenLastCalledWith('/timeline/drafts/draft-1',{
      title:'My title', expected_revision:3, idempotency_key:expect.any(String),
    });
    expect(transport.patch.mock.calls[1][1].idempotency_key).not.toEqual(transport.patch.mock.calls[0][1].idempotency_key);
  });

  it('clears private text if the originals are no longer available during conflict recovery', async () => {
    const user = userEvent.setup();
    transport.patch.mockRejectedValueOnce({status:409});
    await open('/timeline/drafts/draft-1');
    fireEvent.change(await screen.findByLabelText(t.note),{target:{value:'Private text'}});
    await user.click(screen.getByRole('button',{name:t.saveDraft}));
    const keep = await screen.findByRole('button',{name:t.continueEditing});
    transport.get.mockResolvedValueOnce(ok({...draft,revision:3,event_ids:[other.event_id],evidence:[other]}));
    await user.click(keep);
    await screen.findByText(t.unavailable);
    expect(screen.queryByDisplayValue('Private text')).toBeNull();
    expect(transport.patch).toHaveBeenCalledTimes(1);
  });

  it('serializes a cover and newer text, waiting for both before committing', async () => {
    const user = userEvent.setup();
    let release!: (value:unknown) => void;
    transport.post.mockImplementationOnce(() => new Promise(resolve => {release=resolve;}));
    await open('/timeline/drafts/draft-1');
    const name = await screen.findByLabelText(t.name);
    fireEvent.change(document.querySelector('input[type=file]')!, {target:{files:[new File(['x'],'test.png')]}});
    await waitFor(() => expect(transport.post).toHaveBeenCalledOnce());
    const form = transport.post.mock.calls[0][1] as FormData;
    expect(form.get('expected_revision')).toBe(String(draft.revision));
    fireEvent.change(name,{target:{value:'After upload'}});
    await user.click(screen.getByRole('button',{name:t.create}));
    expect(transport.patch).not.toHaveBeenCalled();
    await act(async () => release(ok({...draft, revision:2})));
    await screen.findByRole('heading',{name:detail.user_label});
    expect(transport.patch).toHaveBeenCalledWith('/timeline/drafts/draft-1',expect.objectContaining({expected_revision:2,title:'After upload'}));
    expect(transport.post).toHaveBeenLastCalledWith('/timeline/drafts/draft-1/commit',expect.objectContaining({expected_revision:2.5}));
  });

  it('opens the linked chapter and nearby originals without showing editing controls or a full evidence query', async () => {
    const focus = {...original, event_id:'sunset', content_preview:'River walk'};
    const active = {event_id:focus.event_id, timestamp:stamp, title:focus.content_preview, source_type:'browser', content:'', summary:'',
      match:'time', correction_status:'uncorrected', correction_event_id:null, archived:false};
    const chapter = {chapter_id:'kyoto', title:'An evening in Kyoto', summary:'Leave time for the river', event_ids:['song','sunset']};
    const read = transport.get.getMockImplementation()!;
    transport.get.mockImplementation(async (path:string) => {
      if (path === '/timeline/experiences/trip') return ok({...detail, source_event_ids:['song','sunset'], chapters:[chapter],
        reading_sections:[{chapter_id:'kyoto',count:2,records:[original,focus]}]});
      if (path === '/timeline/viewport') return ok({...viewport, clusters:[
        {...viewport.clusters[0], episode_id:'kyoto', source_event_ids:['song','sunset'], representative_event_ids:['song'],
          experience_id:'trip', experience_title:'Summer trip', experiences:[
            {experience_id:'trip',title:'Summer trip',event_id:'song',other_event_ids:['sunset']},
          ]},
      ]});
      if (path.startsWith('/timeline/context/')) return ok({...bundle, l1_events:[bundle.l1_events[1],active]});
      if (path === '/timeline/events/sunset/around') return ok({
        anchor:active, before:[{...active,event_id:'shop',title:'Sweet shop'}], after:[],
        coverage:'complete', before_cursor:null, after_cursor:null,
      });
      return read(path);
    });
    await open('/timeline/experiences/trip',{eventId:focus.event_id});
    await screen.findByText('Sweet shop');
    expect(await screen.findByRole('heading',{name:chapter.title})).toBeInTheDocument();
    expect(screen.getByText(chapter.summary)).toBeInTheDocument();
    expect(screen.getByRole('article',{current:true})).toHaveFocus();
    expect(screen.queryByRole('checkbox')).toBeNull();
    expect(screen.queryByRole('button',{name:t.remove})).toBeNull();
    expect(transport.get).toHaveBeenCalledWith('/timeline/experiences/trip',{params:{include_hidden:false,focus_event_id:focus.event_id}});
    expect(transport.get).not.toHaveBeenCalledWith('/timeline/experiences/trip/evidence',expect.anything());
    expect(transport.post).not.toHaveBeenCalled();
    await userEvent.click(within(screen.getByRole('article',{current:true})).getByRole('link',{name:t.day}));
    expect(window.history.state.usr).toMatchObject({fromExperience:'trip',calendar:{eventId:'sunset',moment:stamp}});
    const row = await screen.findByRole('button',{name:/An evening/}, {timeout:5000});
    await waitFor(() => expect(row).toHaveFocus());
    await userEvent.click(row);
    await waitFor(() => expect(screen.getByRole('article',{current:true})).toHaveTextContent('River walk'));
    await userEvent.click(screen.getByRole('button',{name:'Summer trip'}));
    await screen.findByRole('heading',{name:chapter.title});
    expect(window.history.state.usr).toMatchObject({eventId:'sunset',calendar:{eventId:'sunset',moment:stamp}});
    expect(screen.getByRole('article',{current:true})).toHaveTextContent('River walk');
  });

  it('marks corrected default titles and protects existing and excluded originals in the nearby picker', async () => {
    const corrected = {...original, correction_status:'later_corrected'};
    const current = {event_id:original.event_id, timestamp:stamp, title:original.content_preview, source_type:'system_media',
      content:'',summary:'',match:'time', correction_status:'later_corrected', correction_event_id:null, archived:false};
    const read = transport.get.getMockImplementation()!;
    transport.get.mockImplementation(async (path:string) => {
      if (path === '/timeline/experiences/trip') return ok({...detail,
        user_label:null, display_title:corrected.content_preview, title_correction_status:corrected.correction_status,
        source_event_count:1, source_event_ids:[corrected.event_id], excluded_event_ids:[other.event_id], excluded_evidence:[other],
        reading_sections:[{chapter_id:null,count:1,records:[corrected]}]});
      if (path === '/timeline/events/song/around') return ok({
        anchor:current,
        before:[{...current,event_id:other.event_id,title:other.content_preview}],
        after:[{...current,event_id:'new',title:'New visit'}],
        coverage:'complete',before_cursor:null,after_cursor:null,
      });
      return read(path);
    });
    await open('/timeline/experiences/trip',{eventId:original.event_id});
    const header = await screen.findByTestId('experience-cover-hero');
    expect(within(header).getByText(en.timeline.find.later_corrected)).toBeInTheDocument();
    await userEvent.click(await screen.findByRole('button',{name:day.more}));
    const picker = within(await screen.findByRole('dialog'));
    await userEvent.click(await picker.findByRole('button',{name:en.timeline.find.select}));
    expect(picker.getByRole('checkbox',{name:original.content_preview})).toBeDisabled();
    expect(picker.getByRole('checkbox',{name:other.content_preview})).toBeDisabled();
    expect(picker.getByRole('checkbox',{name:'New visit'})).toBeEnabled();
    expect(transport.post).not.toHaveBeenCalled();
  });

  it('keeps the linked member after pinning, expands its own page and reads in both directions', async () => {
    const user = userEvent.setup();
    const rows = Array.from({length: 104}, (_,index) => ({
      ...original, event_id:'e' + index, timestamp:stamp + index * 3600, content_preview:'Track ' + index,
    }));
    const linked = rows[51];
    const item = {...detail, source_event_ids:rows.map(record => record.event_id), source_event_count:rows.length,
      reading_sections:[{chapter_id:null, count:rows.length, records:[rows[0], rows[34], linked, rows[69], rows[103]]}]};
    let pinned = false;
    transport.get.mockImplementation(async (path:string, options?:{params?:{cursor?:string}}) => {
      if (path === '/timeline/experiences/trip') return ok({...item,user_pinned:pinned,version:pinned ? 'pinned' : item.version});
      if (path === '/timeline/experiences/trip/evidence') {
        const cursor = options?.params?.cursor;
        const start = cursor === 'earlier' ? 0 : cursor === 'later' ? 100 : 50;
        return ok({version:'pinned',items:rows.slice(start,start + 50),previous_cursor:start ? 'earlier' : null,
          next_cursor:start < 100 ? 'later' : null});
      }
      if (path === '/timeline/events/e51/around') return ok({
        anchor:{...linked, source_type:linked.source, title:linked.content_preview, content:'',summary:'',
          match:'time', correction_status:'uncorrected', correction_event_id:null,archived:false},
        before:[],after:[],coverage:'complete',before_cursor:null,after_cursor:null,
      });
      return ok(page([]));
    });
    transport.patch.mockImplementationOnce(async () => {
      pinned = true;
      return ok({...item,user_pinned:true,version:'pinned',
        reading_sections:[{chapter_id:null,count:rows.length,records:[rows[0],rows[34],rows[69],rows[103]]}]});
    });
    await open('/timeline/experiences/trip',{eventId:linked.event_id});
    await screen.findByText(linked.content_preview);
    await user.click(screen.getByRole('button',{name:reading.settings}));
    await user.click(await screen.findByRole('menuitem',{name:t.pin}));
    await waitFor(() => expect(transport.get.mock.calls.filter(([path]) => path === '/timeline/experiences/trip')).toHaveLength(2));
    expect(screen.queryByText(reading.missing)).toBeNull();
    await user.click(screen.getByRole('button',{name:reading.show.replace('{{count}}','104')}));
    await screen.findByText(rows[50].content_preview);
    expect(transport.get).toHaveBeenCalledWith('/timeline/experiences/trip/evidence',
      {params:expect.objectContaining({focus_event_id:linked.event_id, unassigned:true})});
    expect(screen.getByRole('article',{current:true})).toHaveFocus();
    await user.click(screen.getByRole('button',{name:en.timeline.find.before}));
    await screen.findByText(rows[1].content_preview);
    expect(screen.getByText(rows[49].content_preview).closest('article')).toHaveFocus();
    expect(screen.getByRole('article',{current:true})).toHaveTextContent(linked.content_preview);
    await user.click(screen.getByRole('button',{name:en.timeline.find.after}));
    await screen.findByText(rows[102].content_preview);
    expect(screen.getByText(rows[100].content_preview).closest('article')).toHaveFocus();
    expect(screen.getByRole('article',{current:true})).toHaveTextContent(linked.content_preview);
    expect(screen.getAllByRole('article')).toHaveLength(rows.length);
    expect(screen.getAllByRole('heading',{level:3}).length).toBeGreaterThan(1);
    expect(screen.getAllByText(linked.content_preview)).toHaveLength(1);
  });

  it('expands only the chosen chapter and keeps unassigned records visible', async () => {
    const third = {...original,event_id:'cafe',content_preview:'Cafe'};
    const chapter = {chapter_id:'return', title:'Return train', event_ids:[other.event_id,third.event_id,original.event_id]};
    const unassigned = {...original,event_id:'late',content_preview:'Late bus'};
    transport.get.mockResolvedValueOnce(ok({...detail, chapters:[chapter],source_event_count:4,reading_sections:[
      {chapter_id:'return',count:3,records:[other,original]},{chapter_id:null,count:1,records:[unassigned]},
    ]}));
    await open('/timeline/experiences/trip');
    await screen.findByText(chapter.title);
    expect(screen.queryByText(third.content_preview)).toBeNull();
    transport.get.mockResolvedValueOnce(ok({...page([other,third,original]),version:detail.version}));
    await userEvent.click(screen.getByRole('button',{name:reading.show.replace('{{count}}','3')}));
    await screen.findByText(third.content_preview);
    expect(screen.getByText(unassigned.content_preview)).toBeInTheDocument();
    expect(transport.get).toHaveBeenLastCalledWith('/timeline/experiences/trip/evidence',
      {params:expect.objectContaining({chapter_id:chapter.chapter_id, include_hidden:false})});
    await userEvent.click(screen.getByRole('button',{name:reading.collapse}));
    expect(screen.queryByText(third.content_preview)).toBeNull();
  });

  it('rejects an empty chapter preview from a malformed detail response', async () => {
    transport.get.mockResolvedValueOnce(ok({...detail,reading_sections:[{chapter_id:null,count:1,records:[]}]}));
    await open('/timeline/experiences/trip');
    await screen.findByRole('alert');
    expect(screen.queryByText(detail.user_label)).toBeNull();
  });

  it('renders on a direct visit, preserves user titles across languages and confirms removal separately from deletion', async () => {
    const user = userEvent.setup();
    const {i18n} = await open('/timeline/experiences/trip');
    await screen.findByText(original.content_preview);
    await act(async () => {await i18n.changeLanguage('zh-CN');});
    const c = zh.timeline.curate;
    expect(screen.getByRole('heading',{name:detail.user_label})).toBeInTheDocument();
    await user.click(screen.getByRole('button',{name:readingZh.organize}));
    await user.click((await screen.findAllByRole('button',{name:c.remove}))[0]);
    expect(transport.post).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button',{name:c.exclude}));
    expect(transport.post).toHaveBeenCalledWith('/timeline/experiences/apply',expect.objectContaining({
      experience_id:'trip',action:'remove',event_ids:['song'],expected_structure_revision:3,expected_decision_revision:4,
    }));
    await user.click(await screen.findByRole('button',{name:readingZh.settings}));
    await user.click(await screen.findByRole('menuitem',{name:c.delete}));
    const confirmation = screen.getByRole('alert');
    expect(confirmation).toHaveTextContent('保留 2 条原件');
    expect(transport.post).toHaveBeenCalledOnce();
    await user.click(within(confirmation).getByRole('button',{name:c.confirmDelete}));
    expect(transport.post).toHaveBeenCalledWith('/timeline/experiences/apply',expect.objectContaining({action:'delete',confirmed:true}));
  });

  it('preserves all other assignments when moving records across manual chapters', async () => {
    const user = userEvent.setup();
    await open('/timeline/experiences/trip');
    await user.click(await screen.findByRole('button',{name:reading.organize}));
    await user.click(await screen.findByRole('button',{name:t.editChapters}));
    await user.click(screen.getByRole('button',{name:t.newChapter}));
    const heading = screen.getByRole('textbox');
    await user.type(heading,'Train ride');
    const select = screen.getAllByRole('combobox')[0];
    await chooseOption(user, select, 'Train ride');
    await user.click(screen.getByRole('button',{name:en.common.save}));
    expect(transport.post).toHaveBeenCalledWith('/timeline/experiences/apply',expect.objectContaining({
      action:'chapters',chapters:[{title:'Train ride', chapter_id:expect.any(String), event_ids:['song']}],
    }));
  });

  it('reads the latest record and user-authored sequence without opening the organizer', async () => {
    transport.get.mockResolvedValueOnce(ok(page([{...detail, chapter_titles:['Train ride','Sunset']} ])));
    await open('/timeline/experiences');
    const row = await screen.findByRole('link', {name:/Summer/});
    expect(row).toHaveTextContent('Train ride → Sunset');
    expect(row).toHaveTextContent(original.content_preview);
    expect(row).toHaveTextContent(detail.user_note);
    expect(screen.queryByRole('button', {name:t.filters.drafts})).toBeNull();
    expect(transport.get.mock.calls.map(([path]) => path)).toEqual(['/timeline/experiences', '/timeline/drafts']);
  });

  it('offers one suggestion and a direct search before there are any saved experiences', async () => {
    const user = userEvent.setup();
    const offer = {reason:'track', title:'Piano nocturne', evidence:[original], event_ids:['song'],
      suggestion_id:'first', input_fingerprint:'snapshot', time_start:stamp-86400, time_end:stamp};
    transport.get.mockResolvedValueOnce(ok(page([]))).mockResolvedValueOnce(ok(page([])))
      .mockResolvedValueOnce(ok(page([offer,{...offer, title:'Second song',suggestion_id:'second',input_fingerprint:'two'}])));
    await open('/timeline/experiences');
    await screen.findByText('Piano nocturne');
    expect(screen.queryByText('Second song')).toBeNull();
    expect(screen.queryByRole('button',{name:t.filters.ongoing})).toBeNull();
    await user.click(screen.getByRole('button',{name:reading.firstSearch}));
    await screen.findByRole('searchbox');
    expect(transport.post).not.toHaveBeenCalled();
  });

  it('keeps first search focused on a chat change while removing the private suggestion and rechecking the library', async () => {
    const {APP_EVENTS} = await import('@/constants/events');
    const offer = {reason:'track', title:'Piano nocturne', evidence:[original], event_ids:['song'],
      suggestion_id:'first', input_fingerprint:'snapshot', time_start:stamp-86400, time_end:stamp};
    transport.get.mockImplementation(async (path:string) => ok(page(path === '/timeline/suggestions' ? [offer] : [])));
    await open('/timeline/experiences');
    await screen.findByText('Piano nocturne');
    const firstSearch = screen.getByRole('button', {name:reading.firstSearch});
    firstSearch.focus();
    let publish: (() => void) | undefined;
    transport.get.mockImplementation(async (path:string) => {
      if (path === '/timeline/experiences') return new Promise(resolve => {publish = () => resolve(ok(page([detail])));});
      return ok(page([]));
    });
    act(() => { window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, {detail:{resource:'chat'}})); });
    expect(screen.queryByText('Piano nocturne')).not.toBeInTheDocument();
    expect(firstSearch).toHaveFocus();
    await waitFor(() => expect(publish).toBeDefined(), {timeout:3000});
    expect(firstSearch).toHaveFocus();
    expect(screen.queryByRole('button', {name:t.filters.ongoing})).not.toBeInTheDocument();
    await act(async () => { publish?.(); });
    await screen.findByRole('link', {name:/Summer/});
    expect(firstSearch).not.toBeInTheDocument();
  });

  it('separates resumable drafts from saved stories and warns on corrected titles', async () => {
    const user = userEvent.setup();
    transport.get.mockResolvedValueOnce(ok(page([{...detail,title_correction_status:'later_corrected'}])))
      .mockResolvedValueOnce(ok(page([{...draft,title:'',display_title:'Piano nocturne',title_correction_status:'later_corrected'}])));
    await open('/timeline/experiences');
    expect(await screen.findByRole('link',{name:/Summer/})).toHaveTextContent(en.timeline.find.later_corrected);
    await user.click(await screen.findByRole('button',{name:/Drafts · 1/}));
    const row = await screen.findByRole('link',{name:/Piano nocturne/});
    expect(row).toHaveTextContent(en.timeline.find.later_corrected);
    expect(row).toHaveTextContent(reading.toAdd.replace('{{count}}','1'));
    expect(screen.queryByRole('link',{name:/Summer/})).toBeNull();
    expect(transport.get).toHaveBeenCalledTimes(2);
  });

  it('rebuilds the saved filter with fresh cursors and restores scroll after returning', async () => {
    const user = userEvent.setup();
    let opens = 0;
    const read = transport.get.getMockImplementation()!;
    transport.get.mockImplementation(async (path:string, options?:{params?:{cursor?:string;progress?:string}}) => {
      if (path === '/timeline/experiences' && options?.params?.progress === 'ongoing') {
        if (!options.params.cursor) return ok(page([{...detail,experience_id:'one',user_label:'First'}], 'page-'+(++opens)));
        return ok(page([{...detail,user_note:'Refreshed '+options.params.cursor}]));
      }
      return read(path,options);
    });
    await open('/timeline/experiences');
    await user.click(await screen.findByRole('button',{name:t.filters.ongoing}));
    await user.click(await screen.findByRole('button',{name:en.timeline.find.more}));
    const target = await screen.findByText('Refreshed page-1');
    screen.getByRole('main').scrollTop = 428;
    await user.click(target);
    await waitFor(() => expect(window.location.pathname).toBe('/timeline/experiences/trip'));
    await screen.findByRole('button',{name:reading.settings});
    await user.click(screen.getByRole('link',{name:t.back}));
    await screen.findByText('Refreshed page-2');
    expect(screen.getByRole('main').scrollTop).toBe(428);
    expect(screen.getByRole('button',{name:t.filters.ongoing})).toHaveAttribute('aria-pressed','true');
  });

  it('uses explicit hidden management and rechecks identity on every fetched snapshot', async () => {
    const user = userEvent.setup();
    await open('/timeline/experiences');
    await screen.findByRole('link',{name:/Summer/});
    expect(screen.queryByRole('button',{name:t.filters.hidden})).toBeNull();
    transport.get.mockResolvedValueOnce(ok({enabled:true,model_enabled:false,status:'ready',updated_at:null}));
    await user.click(screen.getByRole('button',{name:t.settings}));
    await user.click(screen.getByRole('button',{name:t.filters.hidden}));
    const link = await screen.findByRole('link',{name:/Summer/});
    expect(transport.get).toHaveBeenCalledWith('/timeline/experiences',{params:expect.objectContaining({status:'hidden',limit:30})});
    transport.get.mockResolvedValueOnce(ok({...detail,experience_id:'other',user_label:'Wrong private title'}));
    await user.click(link);
    expect(await screen.findByRole('alert')).toHaveTextContent(t.failed);
    expect(screen.queryByText('Wrong private title')).toBeNull();
    expect(transport.get).toHaveBeenLastCalledWith('/timeline/experiences/trip',{params:{include_hidden:true}});
  });

  it('keeps suggestions out of the saved list and requires a reviewed draft for continuation', async () => {
    const user = userEvent.setup();
    await open('/timeline/experiences');
    await screen.findByRole('link',{name:/Summer/});
    const candidate = {suggestion_id:'group', input_fingerprint:'snapshot', evidence:[original],
      reason:'continuation', event_ids:['song'],target_experience_id:'trip',title:'More from this trip',time_start:stamp,time_end:stamp};
    transport.get.mockResolvedValueOnce(ok({items:[candidate], next_cursor:null}));
    expect(screen.queryByRole('button',{name:t.filters.suggestions})).toBeNull();
    await user.click(screen.getByRole('button',{name:reading.organize}));
    await user.click(await screen.findByText(candidate.title));
    expect(transport.post).not.toHaveBeenCalled();
    await user.click(screen.getByRole('button',{name:t.continue}));
    expect(transport.post).toHaveBeenCalledWith('/timeline/drafts',expect.objectContaining({
      suggestion_id:'group',input_fingerprint:'snapshot',target_experience_id:'trip',event_ids:['song'],
    }));
  });
});

describe('timeline history and confirmation boundaries', () => {
  const find = en.timeline.find;
  const record = {
    event_id:'entry', timestamp:stamp, title:'Itinerary', summary:'', source_type:'manual_entry', content:'Kyoto',
    match:'content', correction_status:'later_corrected', correction_event_id:'correction', archived:false,
  };
  const nearby = {anchor:record,before:[],after:[],before_cursor:'earlier',after_cursor:'later',coverage:'complete'};

  it('uses POST for private text, carries archive and source choices through both directions and clears stale pages', async () => {
    const user = userEvent.setup();
    await open('/timeline/experiences');
    await user.click(await screen.findByRole('button',{name:find.search}));
    await user.type(screen.getByRole('searchbox'),record.content);
    await chooseOption(user, screen.getByRole('combobox', {name:find.source}), en.timeline.manualEntry.groupLabel);
    transport.post.mockResolvedValueOnce(ok({
      events:[record], experiences:[], experience_search:'available', next_cursor:'more', coverage:'partial',
    }));
    await user.click(within(screen.getByRole('dialog')).getByRole('button',{name:find.search}));
    await screen.findByText(find.partial);
    expect(transport.post).toHaveBeenCalledWith('/timeline/find',{
      query:'Kyoto', source_type:'manual_entry', include_archived:true, limit:50, cursor:undefined,
    });
    expect(window.location.href).not.toContain('Kyoto');
    expect(screen.getByText(find.correction)).toBeInTheDocument();
    transport.get.mockResolvedValueOnce(ok(nearby));
    await user.click(screen.getByRole('button',{name:find.around}));
    transport.get.mockResolvedValueOnce(ok({...nearby, before_cursor:null, after_cursor:null,
      before:[{...record, event_id:'archive', title:'Old itinerary',archived:true}]}));
    await user.click(await screen.findByRole('button',{name:find.before}));
    await screen.findByText('Old itinerary');
    expect(screen.queryByRole('checkbox',{name:'Old itinerary'})).toBeNull();
    expect(transport.get).toHaveBeenLastCalledWith('/timeline/events/entry/around',{
      params:{source_type:'manual_entry', include_archived:true, limit:50, before_cursor:'earlier'},
    });
    transport.get.mockResolvedValueOnce(ok({...nearby, before_cursor:null, after_cursor:null,
      after:[{...record, event_id:'new', title:'New itinerary'}]}));
    await user.click(screen.getByRole('button',{name:find.after}));
    await screen.findByText('New itinerary');
    expect(screen.getByText('Old itinerary')).toBeInTheDocument();
    expect(transport.get).toHaveBeenLastCalledWith('/timeline/events/entry/around',{
      params:{source_type:'manual_entry', include_archived:true, limit:50, after_cursor:'later'},
    });
    await user.click(screen.getByRole('button',{name:find.results}));
    transport.post.mockRejectedValueOnce({status:409});
    await user.click(screen.getByRole('button',{name:find.more}));
    expect(await screen.findByRole('alert')).toHaveTextContent(find.failed);
    expect(screen.queryByText(record.title)).toBeNull();
  });

  it('uses the full last local date to discover records, then drafts only explicit IDs', async () => {
    const user = userEvent.setup();
    await open('/timeline/experiences');
    await screen.findByRole('link',{name:/Summer/});
    transport.get.mockResolvedValueOnce(ok(page([])));
    await user.click(screen.getByRole('button',{name:reading.organize}));
    await user.click(await screen.findByText(t.describe));
    await user.type(screen.getByLabelText(t.description),'Private clue');
    for (const [label, value] of [[find.from, '2026-11-04'], [find.until, '2026-11-06']]) {
      await user.click(screen.getByRole('button', {name:label}));
      fireEvent.change(screen.getByRole('textbox', {name:controls.date}), {target:{value}});
      await user.click(screen.getByRole('button', {name:controls.apply}));
    }
    const event = {...record, event_id:'song', timestamp:new Date(2026,10,6,23,58).getTime()/1000, title:original.content_preview,
      match:'time', content:original.content_preview, correction_status:'uncorrected', correction_event_id:null};
    transport.post.mockResolvedValueOnce(ok({
      events:[], experiences:[], experience_search:'available',next_cursor:null, coverage:'complete',
    })).mockResolvedValueOnce(ok({
      candidates:[{event,reasons:['semantic'],can_reject:false},{event:{...event,event_id:'ignored',title:'Unrelated'},reasons:['terms'],can_reject:false}],
      coverage:'complete',vectors:'available',
    }));
    await user.click(screen.getByRole('button',{name:t.findRecords}));
    const box = await screen.findByRole('checkbox',{name:original.content_preview});
    expect(box).not.toBeChecked();
    expect(transport.post).toHaveBeenCalledWith('/timeline/discover', {
      query:'Private clue', start:new Date(2026,10,4).getTime()/1000, end:new Date(2026,10,7).getTime()/1000,
      include_archived:true,limit:30,
    }, expect.objectContaining({signal:expect.any(AbortSignal)}));
    expect(transport.post).not.toHaveBeenCalledWith('/timeline/drafts',expect.anything());
    await user.click(box);
    await user.click(screen.getByRole('button',{name:'Organize selected records (1)'}));
    await screen.findByRole('heading',{name:t.draft});
    expect(transport.post).toHaveBeenCalledWith('/timeline/drafts',{
      event_ids:['song'],
      idempotency_key:expect.any(String),
    });
    expect(JSON.stringify(window.history.state)).not.toContain('Private clue');
    expect(screen.getByLabelText(original.content_preview)).toBeChecked();
    expect(screen.getByLabelText(original.content_preview)).toBeDisabled();
  });

  it('keeps model requests opt-in and opens the organization controls when assistance is off', async () => {
    const user = userEvent.setup();
    await open('/timeline/experiences/trip');
    await screen.findByText(original.content_preview);
    await user.click(screen.getByRole('button',{name:reading.organize}));
    const settings = ok({enabled:true,model_enabled:false,status:'ready',updated_at:null});
    transport.get.mockResolvedValueOnce(settings).mockResolvedValueOnce(settings);
    await user.click(screen.getByRole('button',{name:t.request}));
    await user.click(await screen.findByRole('link',{name:t.enableModel}));
    expect(screen.getByRole('button',{name:t.settings})).toHaveAttribute('aria-expanded','true');
    expect(transport.post).not.toHaveBeenCalled();
  });

  it('requires confirming the configured model scope and version before queueing a preview', async () => {
    const user = userEvent.setup();
    await open('/timeline/experiences/trip');
    await screen.findByText(original.content_preview);
    await user.click(screen.getByRole('button',{name:reading.organize}));
    transport.get.mockResolvedValueOnce(ok({enabled:true,model_enabled:true,status:'ready',updated_at:null}));
    await user.click(screen.getByRole('button',{name:t.request}));
    await screen.findByText(t.modelHint);
    expect(transport.post).not.toHaveBeenCalled();
    transport.post.mockResolvedValueOnce(ok({ok:true,task_id:'task'}));
    transport.get.mockResolvedValueOnce(ok({...detail,review_status:'queued'}));
    await user.click(screen.getByRole('button',{name:t.generate}));
    expect(transport.post).toHaveBeenCalledWith('/timeline/experiences/trip/review',{
      action:'request', expected_structure_revision:3, expected_decision_revision:4, idempotency_key:expect.any(String),
    });
    expect(await screen.findByText(t.queued)).toBeInTheDocument();
    expect(screen.queryByRole('button',{name:t.request})).toBeNull();
  });
});

describe('draft save and navigation boundaries', () => {
  it('rechecks a destination, retains choices when switching back and commits only new originals', async () => {
    const user = userEvent.setup();
    const added = {...original, event_id:'new', content_preview:'Evening walk'};
    const source = {...draft, event_ids:['song','directions','new'], evidence:[original,other,added]};
    const existing = {existing:['song'],excluded:['directions']};
    transport.get.mockResolvedValueOnce(ok(source));
    const target = {...source, target_experience_id:'trip', target_members:existing};
    let release!: (value:unknown) => void;
    transport.patch.mockImplementationOnce(() => new Promise(resolve => {release=resolve;}))
      .mockResolvedValueOnce(ok({...source, revision:3}))
      .mockResolvedValueOnce(ok({...target, revision:4}))
      .mockResolvedValueOnce(ok({...target, event_ids:['new'], revision:5}));
    await open('/timeline/drafts/draft-1');
    const destination = await screen.findByRole('combobox', {name:t.target});
    await chooseOption(user, destination, detail.user_label);
    expect(screen.getByRole('button',{name:t.add})).toBeDisabled();
    expect(screen.getByText(reading.checking)).toBeInTheDocument();
    await act(async () => release(ok({...target, revision:2})));
    expect(screen.getByText(reading.discardDetails)).toBeInTheDocument();
    expect(screen.getByRole('heading',{name:en.timeline.find.alreadyIn})).toBeInTheDocument();
    expect(screen.getByRole('heading',{name:en.timeline.find.excluded})).toBeInTheDocument();
    expect(screen.getAllByRole('checkbox')).toHaveLength(1);
    expect(screen.getByRole('checkbox',{name:added.content_preview})).toBeChecked();
    await chooseOption(user, destination, t.create);
    expect(screen.getAllByRole('checkbox')).toHaveLength(3);
    expect(screen.getByLabelText(t.name)).toHaveValue(draft.title);
    await chooseOption(user, destination, detail.user_label);
    await user.click(screen.getByRole('button',{name:t.add}));
    await screen.findByRole('heading',{name:detail.user_label});
    expect(transport.patch).toHaveBeenLastCalledWith('/timeline/drafts/draft-1', expect.objectContaining({
      event_ids:['new'], expected_revision:4,
    }));
    expect(transport.post).toHaveBeenCalledWith('/timeline/drafts/draft-1/commit',expect.objectContaining({expected_revision:5}));
    expect(window.history.state.usr.eventId).toBe('new');
  });

  it('does not offer to save an existing or excluded member as a new addition', async () => {
    transport.get.mockResolvedValueOnce(ok({...draft, target_experience_id:'trip',
      target_members:{existing:[], excluded:['song']}}));
    await open('/timeline/drafts/draft-1');
    expect(await screen.findByText(reading.noneToAdd)).toBeInTheDocument();
    expect(screen.getByRole('button',{name:t.add})).toBeDisabled();
    expect(screen.queryByRole('checkbox')).toBeNull();
    expect(transport.post).not.toHaveBeenCalled();
  });

  it('shows the provisional title without persisting it or requiring a form', async () => {
    transport.get.mockResolvedValueOnce(ok({...draft,title:''}));
    await open('/timeline/drafts/draft-1');
    await screen.findByText(original.content_preview);
    expect(screen.getByLabelText(t.name)).toHaveAttribute('placeholder',original.content_preview);
    expect(screen.queryByLabelText(t.note)).toBeNull();
    expect(screen.getByText(reading.suggested)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button',{name:reading.optional}));
    expect(screen.getByLabelText(t.name)).toHaveAttribute('placeholder',original.content_preview);
    await userEvent.click(screen.getByRole('button',{name:reading.optional}));
    await userEvent.click(screen.getByRole('button',{name:t.create}));
    await screen.findByRole('heading',{name:detail.user_label});
    expect(transport.patch).not.toHaveBeenCalled();
    expect(transport.post).toHaveBeenCalledTimes(1);
  });

  it('returns from a continuation draft to the experience with its calendar origin intact', async () => {
    transport.get.mockResolvedValueOnce(ok({...draft,target_experience_id:'trip'}));
    const calendar = {start:stamp,scale:'day',timezone:'Asia/Shanghai',trail:[],scrollTop:25};
    await open('/timeline/drafts/draft-1',{fromExperience:'trip',calendar});
    await waitFor(() => expect(screen.getByRole('combobox', {name:t.target})).toHaveTextContent(detail.user_label));
    expect(screen.getByRole('link',{name:reading.backExperience})).toHaveAttribute('href','/timeline/experiences/trip');
    await userEvent.click(screen.getByRole('button',{name:t.add}));
    await screen.findByRole('heading',{name:detail.user_label});
    expect(window.location.pathname).toBe('/timeline/experiences/trip');
    expect(window.history.state.usr.calendar).toEqual(calendar);
  });

  it('blocks confirmation until a missing destination is authorized', async () => {
    transport.get.mockResolvedValueOnce(ok({...draft,target_experience_id:'other'}));
    await open('/timeline/drafts/draft-1');
    await waitFor(() => expect(screen.getByRole('combobox', {name:t.target})).toHaveTextContent(t.unavailable));
    expect(screen.getByRole('button',{name:t.add})).toBeDisabled();
    expect(transport.post).not.toHaveBeenCalled();
  });

  it('flushes the last debounced edit before allowing shell navigation', async () => {
    let acknowledge!: (value:unknown) => void;
    transport.patch.mockImplementationOnce(() => new Promise(resolve => {acknowledge=resolve;}));
    await open('/timeline/drafts/draft-1');
    const field = await screen.findByLabelText(t.name);
    expect(field).toHaveAttribute('maxlength','200');
    expect(screen.getByLabelText(t.note)).toHaveAttribute('maxlength','10000');
    fireEvent.change(field,{target:{value:'Last edit'}});
    fireEvent.click(screen.getByText('Test navigation'));
    await waitFor(() => expect(transport.patch).toHaveBeenCalledWith('/timeline/drafts/draft-1',expect.objectContaining({title:'Last edit'})));
    expect(window.location.pathname).toBe('/timeline/drafts/draft-1');
    await act(async () => acknowledge(ok({...draft,revision:2,title:'Last edit'})));
    await screen.findByRole('link',{name:/Summer/});
    expect(window.location.pathname).toBe('/timeline/experiences');
  });

  it('allows correction after validation errors and retries a transport failure with its original key', async () => {
    const user = userEvent.setup();
    transport.patch.mockRejectedValueOnce({status:422}).mockRejectedValueOnce({status:503});
    await open('/timeline/drafts/draft-1');
    const field = await screen.findByLabelText(t.name);
    fireEvent.change(field,{target:{value:'Rejected input'}});
    await user.click(screen.getByRole('button',{name:t.saveDraft}));
    expect(await screen.findByRole('alert')).toHaveTextContent(t.invalid);
    expect(field).toBeEnabled();
    fireEvent.change(field,{target:{value:'Valid input'}});
    await user.click(screen.getByRole('button',{name:t.saveDraft}));
    expect(await screen.findByRole('alert')).toHaveTextContent(t.failed);
    await user.click(screen.getByRole('button',{name:en.timeline.review.retry}));
    await screen.findByRole('link',{name:/Summer/});
    expect(transport.patch).toHaveBeenCalledTimes(3);
    expect(transport.patch.mock.calls[2]).toEqual(transport.patch.mock.calls[1]);
  });

  it('retries the original cover file and the commit itself', async () => {
    const user = userEvent.setup();
    const file = new File(['demo'],'cover.png',{type:'image/png'});
    transport.post.mockRejectedValueOnce({status:500}).mockResolvedValueOnce(ok({...draft, revision:2}))
      .mockRejectedValueOnce({status:500}).mockResolvedValueOnce(ok(detail));
    await open('/timeline/drafts/draft-1');
    await screen.findByLabelText(t.name);
    fireEvent.change(document.querySelector('input[type=file]')!, {target:{files:[file]}});
    await user.click(await screen.findByRole('button',{name:en.timeline.review.retry}));
    await waitFor(() => expect(transport.post).toHaveBeenCalledTimes(2));
    expect((transport.post.mock.calls[1][1] as FormData).get('file')).toBe(file);
    await user.click(screen.getByRole('button',{name:t.create}));
    await user.click(await screen.findByRole('button',{name:en.timeline.review.retry}));
    await screen.findByRole('heading',{name:detail.user_label});
    expect(transport.post.mock.calls[3]).toEqual(transport.post.mock.calls[2]);
  });

  it('retries the confirmed discard instead of merely clearing the error', async () => {
    const user = userEvent.setup();
    transport.delete.mockRejectedValueOnce({status:500}).mockResolvedValueOnce(ok({ok:true}));
    await open('/timeline/drafts/draft-1');
    await user.click(await screen.findByRole('button',{name:t.discard}));
    await user.click(screen.getByRole('button',{name:t.discard}));
    await user.click(await screen.findByRole('button',{name:en.timeline.review.retry}));
    await screen.findByRole('link',{name:/Summer/});
    expect(transport.delete).toHaveBeenCalledTimes(2);
  });

  it('retains selected originals after a suggestion conflict and asks for a new destination', async () => {
    const user = userEvent.setup();
    transport.get.mockResolvedValueOnce(ok({...draft, suggestion:true, target_experience_id:'trip'}));
    transport.post.mockRejectedValueOnce({status:409});
    await open('/timeline/drafts/draft-1');
    await user.click(await screen.findByRole('button',{name:t.add}));
    expect(await screen.findByRole('alert')).toHaveTextContent(t.conflict);
    await user.click(screen.getByRole('button',{name:t.makeManual}));
    expect(transport.patch).toHaveBeenCalledWith('/timeline/drafts/draft-1',expect.objectContaining({
      manual:true, target_experience_id:null, event_ids:['song'], expected_revision:draft.revision,
    }));
    expect(await screen.findByLabelText(t.name)).toHaveValue(draft.title);
    expect(screen.getByRole('combobox', {name:t.target})).toHaveTextContent(t.create);
    expect(transport.post).toHaveBeenCalledTimes(1);
  });

  it('prevents silently joining a stale target and permits manual reassessment', async () => {
    const user = userEvent.setup();
    transport.get.mockResolvedValueOnce(ok({...draft, target_changed:true, target_experience_id:'trip'}));
    await open('/timeline/drafts/draft-1');
    expect(await screen.findByRole('button',{name:t.add})).toBeDisabled();
    await user.click(screen.getByRole('button',{name:t.makeManual}));
    expect(await screen.findByLabelText(t.name)).toHaveValue(draft.title);
    expect(transport.post).not.toHaveBeenCalled();
  });
});

describe('experience edits across refresh, conflicts and failed writes', () => {
  const detailPath = '/timeline/experiences/trip';
  const chapter = {chapter_id:'rail', title:'Train ride', event_ids:[original.event_id]};

  it('keeps edits after a failed refresh and permits a read retry without saving', async () => {
    const user = userEvent.setup();
    await open(detailPath);
    await screen.findByText(original.content_preview);
    await user.click(screen.getByRole('button',{name:reading.organize}));
    await user.click(screen.getByRole('button',{name:t.edit}));
    fireEvent.change(screen.getByLabelText(t.name), {target:{value:'Unsaved title'}});
    const read = transport.get.getMockImplementation()!;
    transport.get.mockImplementation(async (path:string) => {
      if (path === detailPath) throw {status:503};
      return read(path);
    });
    act(() => { window.dispatchEvent(new Event('focus')); });
    expect(await screen.findByText(t.editInterrupted,{}, {timeout:3000})).toBeInTheDocument();
    expect(screen.getByLabelText(t.name)).toHaveValue('Unsaved title');
    transport.get.mockImplementation(read);
    await user.click(screen.getByRole('button',{name:en.timeline.review.retry}));
    await waitFor(() => expect(screen.queryByText(t.editInterrupted)).toBeNull());
    expect(screen.getByLabelText(t.name)).toHaveValue('Unsaved title');
    expect(transport.patch).not.toHaveBeenCalled();
  });

  it('hides pending text until reauthorization, then clears it if access is lost', async () => {
    const user = userEvent.setup();
    await open(detailPath);
    const {APP_EVENTS} = await import('@/constants/events');
    const recheck = () => act(() => {
      window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, {detail:{resource:'sources'}}));
    });
    await screen.findByText(original.content_preview);
    await user.click(screen.getByRole('button',{name:reading.organize}));
    await user.click(screen.getByRole('button',{name:t.edit}));
    fireEvent.change(screen.getByLabelText(t.name), {target:{value:'Local private edit'}});
    let authorize!: (value:unknown) => void;
    transport.get.mockImplementationOnce(() => new Promise(resolve => {authorize = resolve;}));
    recheck();
    expect(screen.queryByDisplayValue('Local private edit')).toBeNull();
    expect(screen.queryByText(detail.user_note)).toBeNull();
    await act(async () => authorize(ok(detail)));
    expect(await screen.findByLabelText(t.name)).toHaveValue('Local private edit');
    await screen.findByText(original.content_preview);
    transport.get.mockRejectedValueOnce({status:403});
    recheck();
    await screen.findByText(t.unavailable);
    expect(screen.queryByDisplayValue('Local private edit')).toBeNull();
    expect(screen.queryByText(original.content_preview)).toBeNull();
    await user.click(screen.getByRole('button',{name:en.timeline.review.retry}));
    await screen.findByText(original.content_preview);
    expect(screen.queryByRole('textbox')).toBeNull();
  });

  it('keeps only changed annotation fields on explicit conflict recovery', async () => {
    const user = userEvent.setup();
    await open(detailPath);
    await screen.findByText(original.content_preview);
    await user.click(screen.getByRole('button',{name:reading.organize}));
    await user.click(screen.getByRole('button',{name:t.edit}));
    const save = screen.getByRole('button',{name:en.common.save});
    expect(save).toBeDisabled();
    fireEvent.change(screen.getByLabelText(t.name), {target:{value:'My title'}});
    const updated = {...detail, annotation_revision:'c'.repeat(64), user_note:'Another device'};
    transport.patch.mockRejectedValueOnce({status:409}).mockResolvedValueOnce(ok({...updated, user_label:'My title'}));
    transport.get.mockResolvedValueOnce(ok(updated));
    await user.click(save);
    await screen.findByText(t.conflict);
    expect(screen.getByLabelText(t.name)).toHaveValue('My title');
    expect(screen.getByLabelText(t.note)).toHaveValue(updated.user_note);
    expect(save).toBeDisabled();
    await user.click(screen.getByRole('button',{name:t.continueEditing}));
    await user.click(save);
    await screen.findByRole('heading',{name:'My title'});
    expect(transport.patch).toHaveBeenLastCalledWith(detailPath,{user_label:'My title',expected_revision:updated.annotation_revision});
  });

  it('guards chapter edits against other actions, navigation and remote structure changes', async () => {
    const user = userEvent.setup();
    transport.get.mockResolvedValueOnce(ok({...detail,chapters:[chapter]}));
    await open(detailPath);
    await screen.findByText(original.content_preview);
    await user.click(screen.getByRole('button',{name:reading.organize}));
    await user.click(screen.getByRole('button',{name:t.editChapters}));
    fireEvent.change(screen.getByRole('textbox'), {target:{value:'New chapter name'}});
    for (const name of [t.edit, reading.settings, reading.read]) {
      expect(screen.getByRole('button',{name})).toBeDisabled();
    }
    const ask = vi.spyOn(window,'confirm').mockReturnValue(false);
    try {
      await user.click(screen.getByText('Test navigation'));
      expect(ask).toHaveBeenCalledWith(t.leaveUnsaved);
      expect(window.location.pathname).toBe(detailPath);
    } finally { ask.mockRestore(); }
    transport.post.mockRejectedValueOnce({status:409});
    transport.get.mockResolvedValueOnce(ok({...detail,structure_revision:4}));
    await user.click(screen.getByRole('button',{name:en.common.save}));
    await screen.findByText(t.chapterConflict);
    expect(screen.getByRole('textbox')).toHaveValue('New chapter name');
    expect(screen.getByRole('button',{name:en.common.save})).toBeDisabled();
    await user.click(screen.getByRole('button',{name:t.continueEditing}));
    await user.click(screen.getByRole('button',{name:en.common.save}));
    expect(transport.post).toHaveBeenLastCalledWith('/timeline/experiences/apply',expect.objectContaining({
      action:'chapters', chapters:[{...chapter,title:'New chapter name'}], expected_structure_revision:4,
    }));
  });

  it('locks the detail during mutation and retries the same decision with the same key', async () => {
    const user = userEvent.setup();
    await open(detailPath);
    await screen.findByText(original.content_preview);
    let fail!: () => void;
    transport.post.mockImplementationOnce(() => new Promise((_, reject) => {fail=() => reject({status:503});}));
    await user.click(screen.getByRole('button',{name:reading.organize}));
    await user.click(screen.getByRole('button',{name:reading.settings}));
    await user.click(await screen.findByRole('menuitem',{name:t.complete}));
    expect(screen.getByRole('button',{name:t.edit})).toBeDisabled();
    expect(screen.getByRole('button',{name:t.editChapters})).toBeDisabled();
    await user.click(screen.getByText('Test navigation'));
    expect(window.location.pathname).toBe(detailPath);
    await act(async () => fail());
    await user.click(await screen.findByRole('button',{name:en.timeline.review.retry}));
    await screen.findByText(original.content_preview);
    expect(transport.post).toHaveBeenCalledTimes(2);
    expect(transport.post.mock.calls[1]).toEqual(transport.post.mock.calls[0]);
  });

  it('warns before removing the only record in a chapter', async () => {
    const user = userEvent.setup();
    transport.get.mockResolvedValueOnce(ok({...detail,chapters:[chapter]}));
    await open(detailPath);
    await screen.findByText(original.content_preview);
    await user.click(screen.getByRole('button',{name:reading.organize}));
    await user.click((await screen.findAllByRole('button',{name:t.remove}))[0]);
    expect(screen.getByText(t.emptyChapterWarning.replace('{{title}}',chapter.title))).toBeInTheDocument();
    expect(transport.post).not.toHaveBeenCalled();
  });
});

describe('draft autosave while a read or write is pending', () => {
  it('pauses debounced writes until authorization succeeds and then saves the pending input', async () => {
    await open('/timeline/drafts/draft-1');
    const {APP_EVENTS} = await import('@/constants/events');
    const name = await screen.findByLabelText(t.name);
    await waitFor(() => expect(screen.getByRole('combobox', {name:t.target})).toHaveTextContent(t.create));
    let allow = false;
    const read = transport.get.getMockImplementation()!;
    transport.get.mockImplementation(async (path:string) => {
      if (!allow && path === '/timeline/drafts/draft-1') throw {status:503};
      return read(path);
    });
    fireEvent.change(name,{target:{value:'Pending draft'}});
    act(() => {
      window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, {detail:{resource:'memory'}}));
    });
    await screen.findByText(t.failed);
    await act(async () => { await new Promise(resolve => window.setTimeout(resolve,400)); });
    expect(transport.patch).not.toHaveBeenCalled();
    expect(screen.queryByDisplayValue('Pending draft')).toBeNull();
    expect(screen.queryByText(original.content_preview)).toBeNull();
    allow = true;
    fireEvent.click(screen.getByRole('button',{name:en.timeline.review.retry}));
    await waitFor(() => expect(transport.patch).toHaveBeenCalledWith('/timeline/drafts/draft-1',expect.objectContaining({
      expected_revision:draft.revision, title:'Pending draft',
    })));
    expect(screen.getByLabelText(t.name)).toHaveValue('Pending draft');
  });

  it('drops private edits when reauthorization no longer covers all the originals', async () => {
    await open('/timeline/drafts/draft-1');
    const {APP_EVENTS} = await import('@/constants/events');
    const name = await screen.findByLabelText(t.name);
    await waitFor(() => expect(screen.getByRole('combobox', {name:t.target})).toHaveTextContent(t.create));
    fireEvent.change(name,{target:{value:'Removed source text'}});
    transport.get.mockResolvedValueOnce(ok({...draft,evidence:[other],event_ids:[other.event_id],revision:3}));
    act(() => {
      window.dispatchEvent(new CustomEvent(APP_EVENTS.CENTER_STATE_CHANGED, {detail:{resource:'sources'}}));
    });
    await screen.findByText(t.unavailable);
    expect(screen.queryByDisplayValue('Removed source text')).toBeNull();
    expect(screen.queryByText(original.content_preview)).toBeNull();
    expect(transport.patch).not.toHaveBeenCalled();
  });

  it('does not replay an older invalid title over a newer queued edit', async () => {
    const user = userEvent.setup();
    let fail!: () => void;
    transport.patch.mockImplementationOnce(() => new Promise((_, reject) => {fail = () => reject({status:422});}));
    await open('/timeline/drafts/draft-1');
    const field = await screen.findByLabelText(t.name);
    fireEvent.change(field,{target:{value:'Invalid first title'}});
    await waitFor(() => expect(transport.patch).toHaveBeenCalledOnce());
    fireEvent.change(field,{target:{value:'Already corrected'}});
    await user.click(screen.getByRole('button',{name:t.saveDraft}));
    await act(async () => fail());
    await screen.findByText(t.invalid);
    expect(field).toHaveValue('Already corrected');
    fireEvent.change(screen.getByLabelText(t.note),{target:{value:'Keep both'}});
    await user.click(screen.getByRole('button',{name:t.saveDraft}));
    await screen.findByRole('link',{name:/Summer/});
    expect(transport.patch).toHaveBeenCalledTimes(2);
    expect(transport.patch).toHaveBeenLastCalledWith('/timeline/drafts/draft-1',expect.objectContaining({
      title:'Already corrected',user_note:'Keep both',
    }));
  });
});
