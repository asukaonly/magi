import i18n from '@/i18n';
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { ModuleNavigation } from "@/components/layout/ModuleNavigation";
import { ReviewDatePicker } from "@/components/timeline/immersive/ReviewDatePicker";
import { useChatShellStore } from "@/stores";
import { act } from "@testing-library/react";
import { MemoryRouter, Routes, Route } from "react-router";

// Mock the API modules BEFORE importing the page
vi.mock("@/api/modules/timeline", async () => {
  const actual = await vi.importActual<typeof import("@/api/modules/timeline")>(
    "@/api/modules/timeline"
  );
  return {
    ...actual,
    timelineApi: {
      getViewport: vi.fn(),
      getContext: vi.fn(),
      getStandout: vi.fn(),
      getMoodCalendar: vi.fn(),
      setCoverPreference: vi.fn(),
    },
  };
});

vi.mock("@/api/modules/memory", () => ({
  memoryApi: {
    annotateEpisode: vi.fn(),
    forgetEpisode: vi.fn(),
    submitAssertionFeedback: vi.fn(),
  },
}));

vi.mock("@/api/modules/manualEntries", async () => {
  const actual = await vi.importActual<typeof import("@/api/modules/manualEntries")>(
    "@/api/modules/manualEntries",
  );
  return {
    ...actual,
    manualEntriesApi: {
      ...actual.manualEntriesApi,
      list: vi.fn().mockResolvedValue([]),
      create: vi.fn(async (payload: ManualEntryCreate) => ({ ...payload, memory_status: "ready" })),
    },
  };
});

import { timelineApi } from "@/api/modules/timeline";
import { manualEntriesApi, type ManualEntryCreate } from "@/api/modules/manualEntries";
import { TimelinePage } from "@/pages/Timeline";
import * as albums from '@/api/modules/timelineAlbum';
import * as reviews from '@/api/modules/timelineReview';
import { isoDateForTimestamp, monthKeyForDate, recentAlbumWindow } from '@/domain/timeline/calendarWindow';

describe("TimelinePage (immersive)", () => {
  const renderPage = () =>
    render(
      <MemoryRouter>
        <TimelinePage />
      </MemoryRouter>,
    );

  beforeEach(async () => {
    await i18n.changeLanguage("zh-CN");
    vi.clearAllMocks();
    (timelineApi.getViewport as any).mockResolvedValue({
      viewport: { scale: "day", start: 0, end: 86400, focus: 0, query: null, timezone: null, locale: "zh" },
      summary: { event_count: 1, cluster_count: 1, dominant_modes: [] },
      overview: {
        title: "test day",
        summary: "",
        key_takeaways: [],
        essence_prose: "周日。你大部分时间在 localhost 之间游走。",
      },
      state_summary: { dominant_valence: "cool", volatility: 0.4, notable_changes: [] },
      state_bands: [],
      state_markers: [],
      source_mix: [],
      theme_cards: [],
      clusters: [{
        episode_id: "ep-a",
        time_start: 100,
        time_end: 200,
        label: "x",
        slice_narrative: "narrative",
        user_pinned: false,
      }],
      reflections: [],
      raw_events: [],
    });
    (timelineApi.getStandout as any).mockResolvedValue({ month: null, items: [] }); // options-object signature
    (timelineApi.getMoodCalendar as any).mockResolvedValue({ month: "2026-05", days: [] });
    (timelineApi.getContext as any).mockResolvedValue({
      anchor: { anchor_id: "episode:ep-a", anchor_type: "episode", title: "ep-a", summary: "" },
      l1_events: [
        {
          event_id: "event-a",
          timestamp: 100,
          title: "聊天",
          summary: "当时留下的原话",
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

  it("renders the immersive page with essence_prose on initial load", async () => {
    renderPage();

    await waitFor(() => {
      expect(screen.getByText(/localhost/)).toBeInTheDocument();
    });
  });

  it("restores entry focus after cancelling, continuing and discarding a note", async () => {
    const user = userEvent.setup();
    renderPage();
    const open = await screen.findByRole("button", { name: "记一笔" });
    open.focus();
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("textbox", { name: "写下…" })).toHaveFocus();
    await user.click(screen.getByRole("button", { name: "取消" }));
    await waitFor(() => expect(open).toHaveFocus());

    await user.keyboard("{Enter}");
    const editor = await screen.findByRole("textbox", { name: "写下…" });
    await user.keyboard("note{Escape}");
    await user.click(await screen.findByRole("button", { name: "继续编辑" }));
    await waitFor(() => expect(editor).toHaveFocus());
    expect(editor).toHaveValue("note");
    await user.keyboard("{Escape}");
    await user.click(await screen.findByRole("button", { name: "放弃修改" }));
    await waitFor(() => expect(open).toHaveFocus());

    await user.keyboard("{Enter}");
    await user.click(await screen.findByRole("radio", { name: "长文" }));
    await user.click(screen.getByRole("button", { name: "取消" }));
    await waitFor(() => expect(open).toHaveFocus());
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("textbox", { name: "写下…" })).toHaveFocus();
  });

  it("does not take focus back after the user returns to the note mode control", async () => {
    const user = userEvent.setup();
    renderPage();
    await user.click(await screen.findByRole("button", { name: "记一笔" }));
    const long = await screen.findByRole("radio", { name: "长文" });
    const queue: FrameRequestCallback[] = [];
    const frame = vi.spyOn(window, "requestAnimationFrame").mockImplementation(callback => queue.push(callback));
    try {
      await user.click(long);
      expect(document.activeElement).toHaveClass("ProseMirror");
      long.focus();
      await act(async () => {
        await new Promise(resolve => setTimeout(resolve, 0));
        for (const callback of queue.splice(0)) callback(performance.now());
      });
      expect(long).toHaveFocus();
    } finally {
      frame.mockRestore();
    }
  });

  it.each(["pointer", "keyboard"])("resumes typing after switching back to a short note with the %s", async method => {
    const user = userEvent.setup();
    renderPage();
    const open = await screen.findByRole("button", { name: "记一笔" });
    open.focus();
    await user.keyboard("{Enter}");
    const long = await screen.findByRole("radio", { name: "长文" });
    await user.click(long);
    if (method === "keyboard") {
      long.focus();
      await user.keyboard("{ArrowLeft}");
    } else {
      await user.click(screen.getByRole("radio", { name: "简单" }));
    }
    const editor = screen.getByRole("textbox", { name: "写下…" });
    expect(editor).toHaveFocus();
    await user.keyboard("draft");
    expect(editor).toHaveValue("draft");
    await user.keyboard("{Escape}");
    await user.click(await screen.findByRole("button", { name: "放弃修改" }));
    await waitFor(() => expect(open).toHaveFocus());
  });

  it("keeps the selected minute when keyboard users switch app languages in a note", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 11, 19, 11, 35));
    const user = userEvent.setup();
    try {
      renderPage();
      await user.click(await screen.findByRole("button", { name: "记一笔" }));
      await user.keyboard("note");
      await user.click(screen.getByRole("button", { name: "刚才" }));
      const picker = await screen.findByRole("dialog", { name: "选择时间" });
      expect(picker).toHaveClass("overflow-y-auto", "max-h-(--radix-popover-content-available-height)");
      await user.click(within(picker).getByRole("button", { name: "自定义…" }));
      const minutes = within(picker).getByRole("group", { name: "分" });
      within(minutes).getByRole("button", { name: ":00" }).focus();
      await user.keyboard("{Tab}{Enter}");
      expect(within(minutes).getByRole("button", { name: ":15" })).toHaveAttribute("aria-pressed", "true");
      await user.keyboard("{Escape}");
      const trigger = await screen.findByRole("button", { name: /12月19日.*11:15/ });
      await act(async () => { await i18n.changeLanguage("en"); });
      expect(trigger).toHaveTextContent(/Dec 19.*11:15/);
      await act(async () => { await i18n.changeLanguage("zh-CN"); });
      expect(trigger).toHaveTextContent(/12月19日.*11:15/);
      await user.click(screen.getByRole("button", { name: "保存" }));
      expect(manualEntriesApi.create).toHaveBeenCalledWith(expect.objectContaining({
        event_at: new Date(2026, 11, 19, 11, 15).getTime() / 1000,
      }));
      await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    } finally {
      vi.useRealTimers();
    }
  });

  it("limits timeline notes to the present, including a late time carried over from another day", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 11, 19, 8, 35));
    const user = userEvent.setup();
    try {
      renderPage();
      await user.click(await screen.findByRole("button", { name: "记一笔" }));
      await user.keyboard("note");
      await user.click(screen.getByRole("button", { name: "刚才" }));
      const picker = within(await screen.findByRole("dialog", { name: "选择时间" }));
      expect(picker.getByRole("button", { name: "今早" })).toBeDisabled();
      await user.click(picker.getByRole("button", { name: "自定义…" }));
      const day = (name: string) => picker.getByText(name, { selector: "table button" });
      const hour = (name: string) => within(picker.getByRole("group", { name: "时" })).getByRole("button", { name });
      expect(day("22")).toBeDisabled();
      expect(hour("09")).toBeDisabled();
      expect(picker.getByRole("button", { name: ":45" })).toBeDisabled();
      await user.click(day("18"));
      await user.click(hour("23"));
      await user.click(day("19"));
      await user.keyboard("{Escape}");
      expect(await screen.findByRole("alert")).toHaveTextContent("手记时间不能晚于现在");
      expect(screen.getByRole("button", { name: "保存" })).toBeDisabled();
      await user.click(screen.getByRole("textbox", { name: "写下…" }));
      await user.keyboard("{Control>}{Enter}{/Control}");
      expect(manualEntriesApi.create).not.toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("defaults to day scale on today (current local day) on mount", async () => {
    renderPage();

    await waitFor(() => {
      expect(timelineApi.getViewport).toHaveBeenCalled();
    });
    const call = (timelineApi.getViewport as any).mock.calls[0][0];
    const now = new Date();
    const expectedTodayStart = Math.floor(
      new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime() / 1000,
    );
    expect(call.scale).toBe("day");
    expect(call.start).toBe(expectedTodayStart);
    expect(screen.getByText(/进行中|In progress/i)).toBeInTheDocument();
  });

  it('keeps a temporary reading across a day drill without storing its handle in the calendar', async () => {
    const user = userEvent.setup();
    const {start,end} = recentAlbumWindow();
    const receipt = 'r'.repeat(43);
    const text = '新种的薄荷长出了第三片叶子';
    const quick = vi.spyOn(albums, 'requestAlbum').mockResolvedValue({
      start,end,items:[],comparison:null,partial:false,photo_accounts:[],offer:null,
    });
    const reader = vi.spyOn(reviews, 'readReview').mockResolvedValue({
      start,end,receipt,blocked:null,offer:null,
      coverage:[{family:'notes',readable:1,shareable:0,missing_metadata:0,partial:false},
        {family:'music',readable:0,shareable:0,missing_metadata:0,partial:false}],
      passages:[[{event_id:'mint',source:'manual_entry',kind:'note',timestamp:start+60,text,origin:'',album:'',detail:''}]],
    });
    try {
      renderPage();
      await user.click(await screen.findByRole('button',{name:'最近的日子'}));
      await user.click(await screen.findByRole('button',{name:'回看原件'}));
      await user.click(await screen.findByRole('button',{name:'按规则回看'}));
      expect(await screen.findByText(text)).toBeVisible();
      expect(screen.queryByRole('button',{name:'保存这版月册'})).toBeNull();
      await user.click(screen.getByRole('button',{name:new Date(start*1000).toLocaleDateString('zh-CN',{dateStyle:'full'})}));
      await waitFor(() => expect(useChatShellStore.getState().timelinePanel.scale).toBe('day'));
      act(() => useChatShellStore.getState().timelinePanel.rememberPosition?.());
      const serialized = JSON.stringify(useChatShellStore.getState().timelinePanel.resume);
      expect(serialized).not.toContain(receipt);
      expect(serialized).not.toContain(text);
      expect(serialized).not.toContain('"share"');
      await user.click(within(screen.getByRole('navigation')).getByRole('button',{name:'最近的日子'}));
      expect(await screen.findByText(text)).toBeVisible();
      expect(reader.mock.calls.map(call=>call[2])).toEqual([{intent:'read'},{intent:'resume',token:receipt}]);
    } finally {
      reader.mockRestore();
      quick.mockRestore();
    }
  });

  it('keeps the last 30 days across a day drill and allows a deliberate calendar month', async () => {
    const user = userEvent.setup();
    const {start, end, through} = recentAlbumWindow();
    const reader = vi.spyOn(albums, 'requestAlbum').mockImplementation(async (_scope,_action,start,end) => ({
      start,end,items:[],comparison:null,partial:false,photo_accounts:[],offer:null,
    }));
    try {
      renderPage();
      await user.click(await screen.findByRole('button',{name:'最近的日子'}));
      expect(await screen.findByRole('button',{name:'最近 30 天'})).toHaveAttribute('aria-pressed','true');
      expect(reader.mock.calls.at(-1)?.[0]).toMatchObject({recent_through:through,include_chat:false,compare_history:false});
      expect(reader.mock.calls.at(-1)?.slice(2,4)).toEqual([start,end]);
      expect(useChatShellStore.getState().timelinePanel.viewportStart).toBe(start);
      expect(useChatShellStore.getState().timelinePanel.monthForCalendar).toBe(through.slice(0,7));
      expect(useChatShellStore.getState().timelinePanel.selectedRangeStart).toBe(isoDateForTimestamp(start));
      expect(useChatShellStore.getState().timelinePanel.selectedRangeEnd).toBe(through);
      expect(document.querySelectorAll('button[id^="review-album-day-"]')).toHaveLength(30);
      await user.click(screen.getByRole('button',{name:new Date(start*1000).toLocaleDateString('zh-CN',{dateStyle:'full'})}));
      await waitFor(() => expect(useChatShellStore.getState().timelinePanel.scale).toBe('day'));
      await user.click(await screen.findByRole('button',{name:'最近的日子'}));
      expect(await screen.findByRole('button',{name:'最近 30 天'})).toHaveAttribute('aria-pressed','true');
      await user.click(screen.getByRole('button',{name:'自然月'}));
      await waitFor(() => expect(reader.mock.calls.at(-1)?.[0].month).toBe(monthKeyForDate(Date.now()/1000)));
      expect(reader.mock.calls.at(-1)?.[0].recent_through).toBeUndefined();
      expect(reader.mock.calls.every(call => call[1].intent === 'read')).toBe(true);
    } finally {
      reader.mockRestore();
    }
  });

  it("opens the evidence drawer only after the scene is selected", async () => {
    const user = userEvent.setup();
    renderPage();

    await screen.findAllByText("narrative");
    expect(document.querySelector("[data-testid='timeline-context-drawer']")).toBeNull();

    const evidenceAction = screen.getByRole("button", { name: /查看.*的记录/ });
    await user.click(evidenceAction.closest("button")!);

    await waitFor(() => {
      expect(screen.getByTestId("timeline-context-drawer")).toBeInTheDocument();
      expect(screen.getByText("当时留下的原话")).toBeInTheDocument();
    });
  });
});


it('returns from the experiences tab to the previous day and scroll offset after a fresh read', async () => {
  const user = userEvent.setup();
  await i18n.changeLanguage("zh-CN");
  const viewport = {viewport:{scale:'day',start:0,end:86400}, clusters:[], overview:{}, source_mix:[]};
  vi.mocked(timelineApi.getViewport).mockResolvedValue(viewport as unknown as Awaited<ReturnType<typeof timelineApi.getViewport>>);
  render(<MemoryRouter initialEntries={['/timeline']}>
    <ModuleNavigation section="timeline"/>
    <Routes>
      <Route path="/timeline" element={<><ReviewDatePicker dateLabel="Review date"/><TimelinePage/></>}/>
      <Route path="/timeline/experiences" element={<p>Experiences panel</p>}/>
    </Routes>
  </MemoryRouter>);
  await screen.findByText('这一天还没有留下记录');
  act(() => useChatShellStore.getState().timelinePanel.onSelectDate?.('2024-03-13'));
  await waitFor(() => expect(useChatShellStore.getState().timelinePanel.selectedDate).toBe('2024-03-13'));
  // A day change resets the scroll position when the new viewport receives focus.
  await waitFor(() => expect(screen.getByRole('button',{name:'Review date'})).toHaveFocus());
  const area = document.querySelector('.timeline-review-scroll')!;
  area.scrollTop = 123;
  await user.click(screen.getByRole('link',{name:i18n.t('timeline.curate.title',{ns:'app'})}));
  expect(await screen.findByText('Experiences panel')).toBeVisible();
  expect(useChatShellStore.getState().timelinePanel.resume?.scrollTop).toBe(123);
  await user.click(screen.getByRole('link',{name:i18n.t('timeline.curate.calendar',{ns:'app'})}));
  await waitFor(() => expect(document.querySelector('.timeline-review-scroll')?.scrollTop).toBe(123));
  expect(useChatShellStore.getState().timelinePanel.selectedDate).toBe('2024-03-13');
  expect(vi.mocked(timelineApi.getViewport).mock.calls.at(-1)?.[0].start).toBe(new Date(2024,2,13).getTime()/1000);
});
