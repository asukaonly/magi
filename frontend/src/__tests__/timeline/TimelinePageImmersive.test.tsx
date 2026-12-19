import i18n from '@/i18n';
import { render, screen, waitFor } from "@testing-library/react";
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
    },
  };
});

import { timelineApi } from "@/api/modules/timeline";
import { TimelinePage } from "@/pages/Timeline";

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
