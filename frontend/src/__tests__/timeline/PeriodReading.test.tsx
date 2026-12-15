import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import { beforeEach, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { PeriodReviewReader } from '@/components/timeline/immersive/PeriodReviewReader';
import { experienceApi } from '@/api/modules/timelineExperiences';
import type { TimelineViewportResponse } from '@/api/modules/timeline';

const transport = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
vi.mock('@/api/client', async importOriginal => ({
  ...await importOriginal<typeof import('@/api/client')>(), api: transport,
}));
const start = 1704103200;
const next = start + 86400;
const end = start + 3 * 86400;
const record = (event_id: string, timestamp: number, title: string) => ({
  event_id, timestamp, title, source: 'chrome_history', chapter: '',
});
const item = (id: string) => ({
  suggestion_id:id, input_fingerprint:id, title:'Shop', reason:'url', time_start:start, time_end:next,
  event_ids:['shop-1', 'shop-2'], evidence:[],
});
const comparison = [
  {anchor_id:'shop-1', records:[record('train', start - 60, 'Train schedule'), record('shop-1', start, 'Shop')]},
  {anchor_id:'shop-2', records:[record('song', next - 60, 'The song'), record('shop-2', next, 'Shop')]},
];
const period = {start, end, target_start:start, scale:'day' as const, summary:'First morning', event_count:2, source_types:[], has_summary:false};
function setup(scale: 'week' | 'month', options: {filtered?: boolean; empty?: boolean; highlightTitles?: string[]} = {}) {
  const future = Date.now() / 1000 + 7 * 86400;
  const calendar = {scale, start, scrollTop:0, trail:[], timezone:'Asia/Shanghai'};
  const viewport: TimelineViewportResponse = {
    coverage:'complete',
    viewport: {scale, start, end, focus:'self', query: options.filtered ? 'Train' : ''},
    summary: {cluster_count:0, event_count:options.empty ? 0 : 6, dominant_modes: []},
    overview: {title:'',summary:'',key_takeaways:[],confidence:0},
    state_summary: {mood_label:'',stress_label:'',engagement_label:'',notable_changes:[]},
    state_bands:[], state_markers:[], source_mix:[], theme_cards:[], clusters:[], reflections:[], raw_events:[],
    period_review: {
      summary_status:'pending', summary_updated_at:null, active_days:2, topics:[],
      periods:[period, {...period, start:future, target_start:future, end:future + 86400, summary:'Future week'}],
      reading: {
        detail:options.empty ? null : record('rare', next+5, 'A fleeting tune'),
        stories:options.empty ? [] : [{
          experience_id:'trip', title:'Kyoto', moments:[record('first', start, 'Map'), {...record('last', next, 'River route'), chapter:'An evening'}]
        }],
      },
    },
  };
  const onOpenMoment = vi.fn();
  const onOpenExperience = vi.fn();
  const onSelectStandout = vi.fn();
  const highlights = [1,2,3].map(id => ({
    episode_id:String(id), start, end, scale:'day', title:options.highlightTitles?.[id - 1] ?? 'Highlight '+id, date:'', source:'user' as const, score:id,
  }));
  render(<MemoryRouter><PeriodReviewReader calendar={calendar} scale={scale} viewport={viewport} dateLabel="January"
    onOpenMoment={onOpenMoment} onOpenExperience={onOpenExperience}
    selectedTopic="" onSelectTopic={vi.fn()} standoutItems={options.empty ? [] : highlights} onSelectStandout={onSelectStandout}/>
  </MemoryRouter>);
  return {onOpenMoment, onOpenExperience, onSelectStandout};
}

beforeEach(async () => {
  vi.resetAllMocks();
  await i18n.changeLanguage('en');
  transport.get.mockResolvedValue({success:true, data:{
    items:[{...item('a'), comparison}, item('b'), item('c')], next_cursor:null,
  }});
});

it('keeps the week and confirmed moments ahead of asynchronously loaded comparisons', async () => {
  const user = userEvent.setup();
  const {onOpenMoment, onOpenExperience, onSelectStandout} = setup('week');
  const pair = await screen.findByRole('region', {name:'Around two visits to the same page'});
  expect(transport.get).toHaveBeenCalledWith('/timeline/suggestions', {params: expect.objectContaining({start,end,timezone:'Asia/Shanghai'})});
  expect(screen.getByText('Kyoto').compareDocumentPosition(pair) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.getByText('First morning').compareDocumentPosition(pair) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(within(pair).getAllByText('Shop')).toHaveLength(1);
  expect(screen.getByText('A fleeting tune')).toBeInTheDocument();
  expect(screen.getAllByText(/Highlight [123]/)).toHaveLength(3);
  expect(screen.queryByText('Future week')).toBeNull();
  await user.click(within(pair).getByRole('button', {name:/The song/}));
  expect(onOpenMoment).toHaveBeenCalledWith(next - 60, 'song');
  await user.click(screen.getByRole('button', {name:/River route/}));
  expect(onOpenMoment).toHaveBeenCalledWith(next, 'last');
  await user.click(screen.getByText('Kyoto'));
  expect(onOpenExperience).toHaveBeenCalledWith('trip', 'last');
  await user.click(screen.getByText('Highlight 2'));
  expect(onSelectStandout).toHaveBeenCalledWith(expect.objectContaining({episode_id:'2'}));
  expect(transport.post).not.toHaveBeenCalled();
});

it('puts confirmed story milestones before the comparison on a month', async () => {
  setup('month');
  const pair = await screen.findByRole('region', {name:'Around two visits to the same page'});
  expect(screen.getByText('An evening').compareDocumentPosition(pair) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.queryByText('Future week')).toBeNull();
});

it('keeps an empty month free of offers and future placeholders', () => {
  setup('month', {empty:true});
  expect(transport.get).not.toHaveBeenCalled();
  expect(screen.queryByText('Future week')).toBeNull();
  expect(screen.queryByText('Overview pending')).toBeNull();
});

it('does not load unfiltered offers or highlights while filtering the calendar', () => {
  setup('week', {filtered:true});
  expect(transport.get).not.toHaveBeenCalled();
  expect(screen.queryByText('Highlight 2')).toBeNull();
  expect(screen.queryByText('Kyoto')).toBeNull();
  expect(screen.queryByText('A fleeting tune')).toBeNull();
});

it('refuses a comparison detached from its suggested originals', async () => {
  transport.get.mockResolvedValue({success:true, data:{
    items:[{...item('a'), comparison, event_ids:['alien']}], next_cursor:null,
  }});
  await expect(experienceApi.suggestions(false, {start,end})).rejects.toThrow();
});


it('keeps keyboard focus and the calendar mounted while the comparison is pending', async () => {
  let resolve!: (value: unknown) => void;
  transport.get.mockReturnValueOnce(new Promise(complete => { resolve = complete; }));
  setup('week');
  const day = screen.getByRole('button', {name:/First morning/});
  day.focus();
  expect(screen.queryByText('Overview pending')).toBeNull();
  expect(screen.getByText('A fleeting tune')).toBeInTheDocument();
  resolve({success:true, data:{items:[{...item('a'), comparison}], next_cursor:null}});
  const pair = await screen.findByRole('region', {name:'Around two visits to the same page'});
  expect(day).toHaveFocus();
  expect(day.compareDocumentPosition(pair) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(screen.getByText('A fleeting tune')).toBeInTheDocument();
});

it('omits redundant and contact-only highlights without losing the original episode link', async () => {
  const user = userEvent.setup();
  const {onSelectStandout} = setup('month', {highlightTitles:[
    'A fleeting tune', 'private@example.com', 'Itinerary https://private.example.com/secret',
  ]});
  expect(screen.getAllByText('A fleeting tune')).toHaveLength(1);
  expect(screen.queryByText(/private|secret/)).toBeNull();
  await user.click(screen.getByText('Itinerary …'));
  expect(onSelectStandout).toHaveBeenCalledWith(expect.objectContaining({episode_id:'3'}));
});

it('keeps possible shared topics separate from repeat visits and validates each offered original', async () => {
  const topic = {
    ...item('topic'), reason:'topic', comparison,
    evidence:['shop-1', 'shop-2'].map((event_id, index) => ({
      event_id, timestamp:index ? next : start, source:'chrome_history',
      content_preview:index ? 'Japanese particles' : 'Japanese grammar', correction_status:'uncorrected',
    })),
  };
  transport.get.mockResolvedValue({success:true, data:{items:[topic], next_cursor:null}});
  setup('month');
  expect(await screen.findByRole('region', {name:'These records may share a topic'})).toBeVisible();
  expect(screen.getByText('2 records may share a topic')).toBeVisible();
  expect(transport.post).not.toHaveBeenCalled();
  for (const change of [
    {reason:'related_update'}, {target_experience_id:'unrelated'}, {outside_count:2},
    {evidence:[topic.evidence[0]]}, {evidence:[topic.evidence[0], {...topic.evidence[1], correction_status:'later_corrected'}]},
  ]) {
    transport.get.mockResolvedValue({success:true, data:{items:[{...topic, ...change}], next_cursor:null}});
    await expect(experienceApi.suggestions(false, {start,end})).rejects.toThrow();
  }
});

it('only accepts related additions in the requested experience', async () => {
  const update = {
    ...item('study'), reason:'related_update', target_experience_id:'study', event_ids:['guide'],
    evidence:[{ event_id:'guide', timestamp:next, source:'manual_entry',
      content_preview:'Japanese particles', correction_status:'uncorrected' }],
  };
  transport.get.mockResolvedValue({success:true, data:{items:[update], next_cursor:null}});
  expect((await experienceApi.suggestions(false, undefined, undefined, 'study')).items[0].event_ids).toEqual(['guide']);
  await expect(experienceApi.suggestions(false)).rejects.toThrow();
  await expect(experienceApi.suggestions(false, undefined, undefined, 'travel')).rejects.toThrow();
});

it('accepts a declared recurring item while keeping suggestion reasons closed', async () => {
  for (const reason of ['object', 'custom-plugin-reason']) {
    transport.get.mockResolvedValue({success:true, data:{
      items:[{...item('new-source'), reason}], next_cursor:null,
    }});
    const result = experienceApi.suggestions(false, {start,end});
    if (reason === 'object') await expect(result).resolves.toMatchObject({items:[{reason}]});
    else await expect(result).rejects.toThrow();
  }
});
