import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import { APP_EVENTS } from '@/constants/events';
import { historyApi, type HistoryEvent, type HistoryWindow } from '@/api/modules/timelineHistory';
import { EvidenceReader } from '@/components/timeline/immersive/EvidenceReader';
import { NearbyMoments } from '@/components/timeline/immersive/NearbyMoments';

vi.mock('@/api/modules/timelineHistory', () => ({ historyApi: {around: vi.fn()} }));

const route: HistoryEvent = {
  event_id: 'route', title: '鸭川日落路线', timestamp: 1_700_000_000, source_type: 'chrome_history',
  summary: '', content: '', archived: false, match: 'time', correction_status: 'uncorrected', correction_event_id: null,
};
const song = {...route, event_id: 'song', title: '山与海', timestamp: route.timestamp - 600, source_type: 'netease_music'};
const shop = {...route, event_id: 'shop', title: '豆大福店', timestamp: route.timestamp - 1200};
function page(anchor: HistoryEvent, before: HistoryEvent[], after: HistoryEvent[]): HistoryWindow {
  return {anchor, before, after, before_cursor: null, after_cursor: null, coverage: 'complete'};
}

beforeEach(async () => {vi.resetAllMocks(); await i18n.changeLanguage('zh-CN');});

describe('nearby moments', () => {
  it('reads a small window inline, moves the center and never includes nearby items in the draft', async () => {
    const openHistory = vi.fn();
    const organize = vi.fn();
    const focus = vi.fn();
    const hour = vi.fn();
    vi.mocked(historyApi.around).mockImplementation(async id => id === 'song' ? page(song, [shop], [route]) : page(route, [song], []));
    render(<EvidenceReader cluster={{
      block_id:'route', time_start:route.timestamp, time_end:route.timestamp, duration_seconds:0, label:route.title,
      summary:route.title, dominant_mode:'activity', source_types:[route.source_type], event_count:1, representative_event_ids:['route'],
      keywords:[], media_refs:[],
    }} context={{
      anchor:{anchor_id:'route',anchor_type:'cluster',title:'',summary:''}, l1_events:[route],
      l2_state_evidence:[], l3_reflections:[], l4_related_procedures:[], chat_excerpts:[], runtime_trace:[],
    }} loading={false} failed={false} onClose={vi.fn()} onRetry={vi.fn()} onAround={openHistory}
      onOrganizeExperience={organize} onFocusMoment={focus} onOpenHour={hour}/>);
    const songLink = await screen.findByRole('button', {name:/山与海/});
    expect(historyApi.around).toHaveBeenCalledWith('route', {limit:3});
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    await userEvent.click(songLink);
    expect(await screen.findByText('豆大福店')).toBeInTheDocument();
    expect(screen.getByRole('button', {name:/山与海/})).toHaveAttribute('aria-current','true');
    expect(focus).toHaveBeenLastCalledWith(song.timestamp, 'song');
    expect(openHistory).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole('button',{name:'查看这一小时'}));
    expect(hour).toHaveBeenCalledWith(song.timestamp);
    await userEvent.click(screen.getByRole('button', {name:'查看完整记录'}));
    expect(openHistory).toHaveBeenCalledWith('song');
    await userEvent.click(screen.getByRole('button', {name:'回到原记录'}));
    await waitFor(() => expect(focus).toHaveBeenLastCalledWith(route.timestamp, 'route'));
    await userEvent.click(screen.getByRole('button', {name:'整理这条记录'}));
    expect(organize).toHaveBeenCalledWith(['route']);
  });

  it('discards stale private reads when permissions change and can retry a partial result', async () => {
    let resolve!: (result: HistoryWindow) => void;
    vi.mocked(historyApi.around).mockImplementationOnce(() => new Promise(done => {resolve = done;}))
      .mockResolvedValueOnce({...page(route, [], []), coverage:'partial'});
    render(<NearbyMoments original="route" onAround={vi.fn()}/>);
    act(() => { window.dispatchEvent(new Event(APP_EVENTS.MEMORY_CLEAR_STARTED)); });
    await act(async () => resolve(page(route, [song], [])));
    expect(screen.queryByText('山与海')).not.toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('无法读取前后记录');
    await userEvent.click(screen.getByRole('button', {name:'重试'}));
    expect(await screen.findByText(/部分记录暂时无法读取/)).toBeInTheDocument();
    expect(screen.queryByText(/没有其他可见记录/)).not.toBeInTheDocument();
  });

  it('keeps individual visit times available after collapsing repeats in the mounted reading mode', async () => {
    const visit = {...route, page_key:'visit', url:'https://example.org/route'};
    vi.mocked(historyApi.around).mockResolvedValue(page(route, [], []));
    render(<EvidenceReader cluster={{
      block_id:'route', time_start:route.timestamp, time_end:route.timestamp + 120, duration_seconds:120, label:'查询路线',
      summary:'', dominant_mode:'activity', source_types:[route.source_type], event_count:2, representative_event_ids:['route'],
      keywords:[], media_refs:[],
    }} context={{
      anchor:{anchor_id:'route',anchor_type:'cluster',title:'',summary:''},
      l1_events:[visit, {...visit, title:'再次查询', event_id:'return', timestamp:route.timestamp + 120}],
      l2_state_evidence:[], l3_reflections:[], l4_related_procedures:[], chat_excerpts:[], runtime_trace:[],
    }} loading={false} failed={false} onClose={vi.fn()} onRetry={vi.fn()} onAround={vi.fn()} onOrganizeExperience={vi.fn()}/>);
    expect(screen.queryByText('再次查询')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button',{name:'逐条查看'}));
    expect(screen.getByText('再次查询')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button',{name:'合并重复浏览'}));
    await userEvent.click(screen.getByRole('button',{name:'选择记录'}));
    expect(screen.getAllByRole('checkbox')).toHaveLength(2);
    expect(screen.getByRole('button',{name:/整理为经历/})).toBeDisabled();
    await userEvent.click(screen.getByRole('checkbox',{name:'再次查询'}));
    expect(screen.getByRole('button',{name:/整理为经历/})).toBeEnabled();
    await userEvent.click(screen.getByRole('button',{name:'取消'}));
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    expect(screen.queryByText('再次查询')).not.toBeInTheDocument();
  });
});
