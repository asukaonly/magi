import i18n from '@/i18n';
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/api/modules/timeline", async () => {
  const actual = await vi.importActual<typeof import("@/api/modules/timeline")>(
    "@/api/modules/timeline",
  );
  return {
    ...actual,
    timelineApi: {
      ...actual.timelineApi,
      getContext: vi.fn(),
      getEventContext: vi.fn(),
    },
  };
});

import { timelineApi, type TimelineViewportResponse } from "@/api/modules/timeline";
import type { ManualEntry } from "@/api/modules/manualEntries";
import { DaySceneReader } from "@/components/timeline/immersive/DaySceneReader";

function makeViewport(
  clusterOverrides: Record<string, unknown> = {},
): TimelineViewportResponse {
  const sceneStart = Math.floor(new Date(2026, 6, 23, 22, 31).getTime() / 1000);
  return {
    coverage: "complete",
    viewport: {
      scale: "day",
      start: 1_700_000_000,
      end: 1_700_086_400,
      focus: "self",
      query: null,
      timezone: null,
      locale: "zh-CN",
    },
    summary: { event_count: 4, cluster_count: 1, dominant_modes: ["chat"] },
    overview: {
      title: "周四晚间",
      summary: "你和明日香聊起正在听的音乐。",
      key_takeaways: [],
      confidence: 0.8,
      essence_prose: "这个晚上只留下了一段短对话，但它保留了当时的声音。",
    },
    state_summary: {
      mood_label: "",
      stress_label: "",
      engagement_label: "",
      notable_changes: [],
    },
    state_bands: [],
    state_markers: [],
    source_mix: [],
    theme_cards: [],
    clusters: [
      {
        block_id: "cluster-a",
        episode_id: "episode-a",
        time_start: sceneStart,
        time_end: sceneStart + 60,
        duration_seconds: 60,
        label: "activity",
        summary: "明日香说最近在听 DIIV，你追问是《Oshin》还是新专辑。",
        slice_narrative: "“是《Oshin》，还是新专辑？”",
        dominant_mode: "chat",
        source_types: ["chat"],
        event_count: 4,
        representative_event_ids: ["event-a"],
        keywords: [],
        media_refs: [],
        ...clusterOverrides,
      },
    ],
    reflections: [],
    raw_events: [],
  };
}

describe("DaySceneReader", () => {
  it.each([
    ['conversation', null, 'chat_projector', '昨晚的电影'],
    ['Chrome History', null, 'chrome_history', '昨晚的电影'],
    ['conversation', 'conversation', 'chat_projector', 'conversation'],
  ])('uses content or the exact authored title for %s (%s)', async (label, userLabel, source, title) => {
    const viewport = makeViewport({ label, summary: '昨晚的电影', user_label: userLabel, source_types: [source] });
    render(<DaySceneReader viewport={viewport} dateLabel="11月5日" manualEntries={[]} />);
    expect(screen.getByRole('button', { name: `22:31 查看“${title}”的记录` })).toBeInTheDocument();
  });

  it("hides machine titles and runtime-only previews", async () => {
    await i18n.changeLanguage('zh-CN');
    const viewport = makeViewport({ label: 'entity:52b5f111f', slice_narrative: '', summary: 'Codex conversed <environment_context>', source_types: ['codex_agent_history'] });
    render(<DaySceneReader viewport={viewport} dateLabel="11月5日" manualEntries={[]} />);
    expect(screen.getByRole('button', { name: '22:31 查看“Codex”的记录' })).toBeInTheDocument();
    expect(screen.queryByText(/entity:|environment_context/)).not.toBeInTheDocument();
  });

  it('prefers the actual page title over domain tags and keeps an authored label first', () => {
    const viewport = makeViewport({
      label: 'example.org', label_is_themeable: true, record_title: '京都站到鞍马的换乘路线',
      summary: '从出町柳换车', slice_narrative: '', source_types: ['chrome_history'], event_count: 1,
    });
    viewport.clusters.push({...viewport.clusters[0], block_id:'labelled', user_label:'我的周末路线'});
    render(<DaySceneReader viewport={viewport} dateLabel="11月5日" manualEntries={[]} />);
    expect(screen.getByRole('button', {name:/查看“京都站到鞍马的换乘路线”/})).toBeInTheDocument();
    expect(screen.getByRole('button', {name:/查看“我的周末路线”/})).toBeInTheDocument();
  });

  it("loads the complete transient selection and reveals more than thirty records", async () => {
    const entries = Array.from({ length: 35 }, (_, i) => ({event_id: String(i), timestamp: i + 1, title: `Page ${i}`, summary: '', source_type: 'chrome_history'}));
    vi.mocked(timelineApi.getEventContext).mockResolvedValue({anchor: {anchor_id:'selection',anchor_type:'cluster',title:'',summary:''},l1_events:entries,l2_state_evidence:[],l3_reflections:[],l4_related_procedures:[],chat_excerpts:[],runtime_trace:[]});
    const ids = entries.map(item => item.event_id);
    render(<DaySceneReader viewport={makeViewport({episode_id: undefined, source_event_ids: ids})} dateLabel="11月5日" manualEntries={[]} />);
    await userEvent.click(screen.getByRole('button', { name:/查看.*的记录/ }));
    expect(await screen.findByText('Page 29')).toBeInTheDocument();
    expect(screen.queryByText('Page 34')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', {name:/继续显示/}));
    expect(screen.getByText('Page 34')).toBeInTheDocument();
    expect(timelineApi.getEventContext).toHaveBeenCalledWith(ids);
  });

  it("ignores a late response after closing and reopening another record", async () => {
    let resolveOld!: (value: Awaited<ReturnType<typeof timelineApi.getContext>>) => void;
    vi.mocked(timelineApi.getContext).mockImplementationOnce(() => new Promise(resolve => { resolveOld = resolve; }));
    const viewport = makeViewport();
    viewport.clusters.push({...viewport.clusters[0], block_id:'cluster-b', episode_id:'episode-b', label:'Second record'});
    render(<DaySceneReader viewport={viewport} dateLabel="11月5日" manualEntries={[]} />);
    await userEvent.click(screen.getAllByRole('button', {name:/查看.*的记录/})[0]);
    await userEvent.click(screen.getByRole('button', {name:'返回当天'}));
    await userEvent.click(screen.getByRole('button', {name:/查看“Second record”的记录/}));
    expect(await screen.findByText('我最近在听 DIIV，挺好听。')).toBeInTheDocument();
    await act(async () => resolveOld({anchor:{anchor_id:'old',anchor_type:'episode',title:'',summary:''},l1_events:[{event_id:'old',summary:'Stale content'}],l2_state_evidence:[],l3_reflections:[],l4_related_procedures:[],chat_excerpts:[],runtime_trace:[]}));
    expect(screen.queryByText('Stale content')).not.toBeInTheDocument();
  });
  beforeEach(async () => {
    await i18n.changeLanguage("zh-CN");
    vi.clearAllMocks();
    vi.mocked(timelineApi.getContext).mockResolvedValue({
      anchor: {
        anchor_id: "episode:episode-a",
        anchor_type: "episode",
        title: "episode-a",
        summary: "",
      },
      l1_events: [
        {
          event_id: "event-a",
          timestamp: 1_700_080_260,
          title: "对话",
          summary: "我最近在听 DIIV，挺好听。",
          source_type: "chat",
        },
      ],
      l2_state_evidence: [],
      l3_reflections: [],
      l4_related_procedures: [],
      chat_excerpts: [],
      runtime_trace: [],
    });
  });

  it("shows a real chapter only when a persisted chapter is present", () => {
    render(
      <DaySceneReader
        viewport={makeViewport({
          experience_id: "experience-a",
          experience_title: "在音乐里认识彼此",
          experience_chapter_id: "chapter-a",
          experience_chapter_title: "DIIV 的新旧声音",
        })}
        dateLabel="2026年7月23日"
        manualEntries={[]}
      />,
    );

    expect(screen.getByRole("heading", { name: "2026年7月23日" })).toBeInTheDocument();
    expect(screen.getByText(/在音乐里认识彼此/)).toHaveTextContent("在音乐里认识彼此 / DIIV 的新旧声音");
    expect(screen.queryByText(/经历中的一天/)).not.toBeInTheDocument();
  });

  it("puts a handwritten note at its actual time between browser and calendar records", () => {
    const at = (hour: number) => new Date(2026, 6, 23, hour).getTime() / 1000;
    const viewport = makeViewport({
      time_start: at(9), time_end: at(9), label: 'Chrome 历史', label_is_themeable: false,
      summary: '鸭川日落路线', event_count: 1, slice_narrative: '', source_types: ['chrome_history'],
    });
    viewport.overview.essence_prose = '鸭川日落路线';
    viewport.clusters.unshift({...viewport.clusters[0], block_id: 'calendar', source_types: ['apple_calendar'],
      time_start: at(18), time_end: at(18), label: '日历', summary: '读书会'});
    const note: ManualEntry = {
      entry_id: 'a', revision: '1', created_at: at(19), event_at: at(14), kind: 'quick',
      body: '想在河边走走', body_doc: null, mood: null, location_label: null, location_lat: null,
      location_lng: null, attachments: [], exclude_from_llm: false, user_pinned: false, deleted_at: null,
      l1_event_id: 'note', weather: null,
    };
    const {container} = render(<DaySceneReader viewport={viewport} dateLabel="7月23日" manualEntries={[
      {...note, entry_id: 'gone', deleted_at: at(20), body: '不应出现'}, note,
    ]} />);
    expect(container.querySelector('.timeline-records')).toHaveTextContent(/上午.*鸭川日落路线.*下午.*想在河边走走.*傍晚.*读书会/);
    expect(screen.getByText('鸭川日落路线')).toBeInTheDocument();
    expect(screen.getByText('日历安排 · 出席未确认')).toBeInTheDocument();
    expect(screen.queryByText('不应出现')).not.toBeInTheDocument();
    expect(screen.queryByText('1 条记录')).not.toBeInTheDocument();
  });

  it('navigates to the verified member of the selected experience and records the time anchor', async () => {
    const onOpenExperience = vi.fn();
    const onFocusMoment = vi.fn();
    const onOpenHour = vi.fn();
    const viewport = makeViewport({
      source_event_ids: ['unrelated', 'song', 'concert'],
      experience_id: 'songs', experience_title: '夏日歌曲',
      experience_chapter_id: 'first', experience_chapter_title: '沿途',
      experiences: [
        {experience_id:'songs', title:'夏日歌曲', event_id:'song'},
        {experience_id:'concerts', title:'演唱会', event_id:'concert'},
      ],
    });
    render(<DaySceneReader viewport={viewport} dateLabel="7月23日" manualEntries={[]} onOpenHour={onOpenHour}
      onFocusMoment={onFocusMoment} onOpenExperience={onOpenExperience} />);
    await userEvent.click(screen.getByRole('button', {name:/查看.*的记录/}));
    expect(onFocusMoment).toHaveBeenCalledWith(viewport.clusters[0].time_start, 'unrelated');
    await userEvent.click(screen.getByRole('button', {name: '夏日歌曲 / 沿途'}));
    expect(onOpenExperience).toHaveBeenCalledWith('songs', 'song', undefined);
    await userEvent.click(screen.getByRole('button', {name: '演唱会'}));
    expect(onOpenExperience).toHaveBeenCalledWith('concerts', 'concert', undefined);
    await userEvent.click(screen.getByRole('button', {name: '查看这一小时'}));
    expect(onOpenHour).toHaveBeenCalledWith(viewport.clusters[0].time_start);
  });

  it("keeps an experience member without a chapter labeled as a fragment", () => {
    render(
      <DaySceneReader
        viewport={makeViewport({
          experience_id: "experience-a",
          experience_title: "在音乐里认识彼此",
        })}
        dateLabel="2026年7月23日"
        manualEntries={[]}
      />,
    );

    expect(screen.getByText(/在音乐里认识彼此/)).toBeInTheDocument();
    expect(screen.queryByText(/经历章节/)).not.toBeInTheDocument();
  });

  it("shows an independent fragment and exposes the organize action", async () => {
    const user = userEvent.setup();
    const onOrganize = vi.fn();
    render(
      <DaySceneReader
        viewport={makeViewport()}
        dateLabel="2026年7月23日"
        manualEntries={[]}
        onOrganizeExperience={onOrganize}
      />,
    );

    expect(screen.queryByText("尚未形成经历")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /整理为经历/ })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /查看.*的记录/ }));
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    await user.click(await screen.findByRole('button', {name:'整理这条记录'}));
    expect(onOrganize).toHaveBeenCalledWith(['event-a'], undefined);
  });

  it("keeps evidence collapsed until a scene is opened, then closes it again", async () => {
    const user = userEvent.setup();
    render(
      <DaySceneReader
        viewport={makeViewport()}
        dateLabel="2026年7月23日"
        manualEntries={[]}
      />,
    );

    expect(screen.queryByTestId("timeline-context-drawer")).not.toBeInTheDocument();
    const evidenceAction = screen.getByRole("button", { name: /查看.*的记录/ });
    const sceneButton = evidenceAction.closest("button")!;
    expect(sceneButton).toHaveAttribute("aria-expanded", "false");
    await user.click(sceneButton);

    await waitFor(() => {
      expect(screen.getByTestId("timeline-context-drawer")).toHaveFocus();
      expect(screen.getByText("我最近在听 DIIV，挺好听。")).toBeInTheDocument();
    });
    expect(sceneButton).toHaveAttribute("aria-expanded", "true");
    expect(timelineApi.getContext).toHaveBeenCalledWith("episode:episode-a");

    await user.click(screen.getByRole("button", { name: "返回当天" }));
    await waitFor(() => {
      expect(screen.queryByTestId("timeline-context-drawer")).not.toBeInTheDocument();
      expect(sceneButton).toHaveFocus();
    });
  });

  it('keeps reading across a background refresh but drops a reused block with different members', async () => {
    const page = (id: string) => <DaySceneReader
      viewport={makeViewport({source_event_ids:[id]})} dateLabel="7月23日" manualEntries={[]} />;
    const {rerender} = render(page('event-a'));
    await userEvent.click(screen.getByRole('button', {name:/查看.*的记录/}));
    expect(await screen.findByText('我最近在听 DIIV，挺好听。')).toBeInTheDocument();
    rerender(page('event-a'));
    expect(screen.getByText('我最近在听 DIIV，挺好听。')).toBeInTheDocument();
    expect(timelineApi.getContext).toHaveBeenCalledTimes(1);
    rerender(page('event-b'));
    expect(screen.queryByTestId('timeline-context-drawer')).not.toBeInTheDocument();
    rerender(page('event-a'));
    expect(screen.queryByTestId('timeline-context-drawer')).not.toBeInTheDocument();
  });

  it("closes the old evidence drawer when the selected day changes", async () => {
    const user = userEvent.setup();
    const { rerender } = render(
      <DaySceneReader
        viewport={makeViewport()}
        dateLabel="2026年7月23日"
        manualEntries={[]}
      />,
    );

    await user.click(screen.getByRole("button", { name: /查看.*的记录/ }).closest("button")!);
    await waitFor(() => {
      expect(screen.getByTestId("timeline-context-drawer")).toBeInTheDocument();
    });

    const nextDay = makeViewport();
    nextDay.viewport.start += 86_400;
    nextDay.viewport.end += 86_400;
    rerender(
      <DaySceneReader
        viewport={nextDay}
        dateLabel="2026年7月24日"
        manualEntries={[]}
      />,
    );

    await waitFor(() => {
      expect(screen.queryByTestId("timeline-context-drawer")).not.toBeInTheDocument();
    });
  });

  it("does not repeat a chat record in both drawer sections", async () => {
    vi.mocked(timelineApi.getContext).mockResolvedValue({
      anchor: {
        anchor_id: "episode:episode-a",
        anchor_type: "episode",
        title: "episode-a",
        summary: "",
      },
      l1_events: [
        {
          event_id: "event-a",
          timestamp: 1_700_080_260,
          title: "对话",
          summary: "只显示一次的原始对话。",
          source_type: "chat",
        },
      ],
      l2_state_evidence: [],
      l3_reflections: [],
      l4_related_procedures: [],
      chat_excerpts: [
        {
          event_id: "event-a",
          content: "只显示一次的原始对话。",
        },
      ],
      runtime_trace: [],
    });
    const user = userEvent.setup();
    render(
      <DaySceneReader
        viewport={makeViewport()}
        dateLabel="2026年7月23日"
        manualEntries={[]}
      />,
    );

    await user.click(screen.getByRole("button", { name: /查看.*的记录/ }).closest("button")!);
    await waitFor(() => {
      expect(screen.getAllByText("只显示一次的原始对话。")).toHaveLength(1);
    });
    expect(screen.queryByText("来源事实")).not.toBeInTheDocument();
    expect(screen.queryByText("原始对话")).not.toBeInTheDocument();
  });
});


it('links an empty day to the latest authorized record day only after notes are ready', async () => {
  const viewport = makeViewport();
  viewport.clusters = [];
  viewport.latest_record_at = 1700000000;
  viewport.latest_record_preview = '去植物园看樱花';
  const go = vi.fn();
  const sources = vi.fn();
  const props = {viewport, dateLabel:'今天', manualEntries:[], onLatestDay:go, onOpenSources:sources};
  const ui = render(<DaySceneReader {...props} notesReady={false}/>);
  expect(screen.queryByText(/最近有记录/)).toBeNull();
  ui.rerender(<DaySceneReader {...props} notesReady/>);
  await userEvent.click(screen.getByRole('button', {name:'查看来源状态'}));
  expect(sources).toHaveBeenCalledOnce();
  await userEvent.click(screen.getByRole('button', {name:/最近有记录.*去植物园看樱花/}));
  expect(go).toHaveBeenCalledWith(1700000000);
});


it('opens the original visit after the thirtieth record at its own hour, including repeat URLs', async () => {
  const records = Array.from({length:63}, (_,index) => ({
    event_id:'visit-' + index, timestamp:1700000000 + 100*index,
    source_type:'chrome_history', page_key:'visit', title:'Visit ' + index, summary:'', url:'https://example.com/page',
  }));
  const target = records.at(-1)!;
  const viewport = makeViewport({episode_id:undefined, source_event_ids:records.map(item => item.event_id)});
  vi.mocked(timelineApi.getEventContext).mockResolvedValueOnce({
    anchor:{anchor_id:'group',anchor_type:'cluster',title:'',summary:''}, l1_events:records,
    l2_state_evidence:[], l3_reflections:[], l4_related_procedures:[], chat_excerpts:[], runtime_trace:[],
  });
  const openHour = vi.fn();
  const focus = vi.fn();
  render(<DaySceneReader viewport={viewport} dateLabel="今天" manualEntries={[]} anchorId={target.event_id}
    anchorTime={target.timestamp} onOpenHour={openHour} onFocusMoment={focus}/>);
  await userEvent.click(screen.getByRole('button', {name:/查看.*的记录/}));
  await waitFor(() => expect(screen.getByRole('article',{current:true})).toHaveFocus());
  expect(screen.getByRole('article',{current:true})).toHaveTextContent(target.title);
  expect(focus).toHaveBeenCalledWith(target.timestamp,target.event_id);
  expect(screen.queryByText('Visit 0')).toBeNull();
  await userEvent.click(screen.getByRole('button',{name:'查看这一小时'}));
  expect(openHour).toHaveBeenCalledWith(target.timestamp);
});


it('searches only a bounded selection made inside the current day summary', async () => {
  const viewport = makeViewport();
  const find = vi.fn();
  viewport.overview.essence_prose = '散步'.repeat(150);
  render(<DaySceneReader viewport={viewport} dateLabel="今天" manualEntries={[]} onFindOriginals={find}/>);
  const search = screen.getByRole('button',{name:'查找当天原件'});
  const select = (element:HTMLElement) => {
    const range = document.createRange();
    range.selectNodeContents(element);
    window.getSelection()!.removeAllRanges();
    window.getSelection()!.addRange(range);
  };
  select(screen.getByText(viewport.overview.essence_prose));
  await userEvent.click(search);
  expect(find).toHaveBeenLastCalledWith('散步'.repeat(128));
  select(screen.getByRole('button',{name:/查看.*的记录/}));
  await userEvent.click(search);
  expect(find).toHaveBeenLastCalledWith('');
  window.getSelection()?.removeAllRanges();
});


it('shows track names rather than group tags or duplicate generated narration', () => {
  const viewport = makeViewport({
    label:'Netease Music、Music', source_types:['netease_music'], event_count:5,
    record_title:'春风 - 甲 · 小雨 - 乙', slice_narrative:'', summary:'在网易云音乐听了甲的《春风》。',
  });
  render(<DaySceneReader viewport={viewport} dateLabel="今天" manualEntries={[]}/>);
  expect(screen.getByRole('button',{name:/春风 - 甲 · 小雨 - 乙/})).toBeVisible();
  expect(screen.queryByText(/Netease Music、Music|在网易云音乐听了/)).toBeNull();
});
