import i18n from '@/i18n';
import { render, screen, within } from "@testing-library/react";
import type { ImgHTMLAttributes } from "react";
import userEvent from "@testing-library/user-event";
import { describe, it, expect, vi, beforeEach } from "vitest";

import { PeriodCard } from "@/components/timeline/immersive/PeriodCard";
import type {
  TimelineClusterBlock,
  TimelineViewportResponse,
} from "@/api/modules/timeline";

vi.mock("@/components/media/ProtectedImage", () => {
  const ProtectedImage = ({
    eager,
    onProtectedAccessError,
    ...imageProps
  }: ImgHTMLAttributes<HTMLImageElement> & {
    eager?: boolean;
    onProtectedAccessError?: () => void;
  }) => {
    void eager;
    void onProtectedAccessError;
    return <img {...imageProps} />;
  };
  return { ProtectedImage, default: ProtectedImage };
});

function makeViewport(overrides: Partial<TimelineViewportResponse> = {}): TimelineViewportResponse {
  return {
    viewport: { scale: "day", start: 0, end: 86400, focus: 0, query: null, timezone: null, locale: "zh" },
    summary: { event_count: 0, cluster_count: 0, dominant_modes: [] },
    overview: {
      title: "5/17 周日",
      summary: "fallback summary",
      key_takeaways: [],
      essence_prose: "周日。你大部分时间在 localhost 之间游走。",
    },
    state_summary: { dominant_valence: "cool", volatility: 0.4, notable_changes: [] },
    state_bands: [],
    state_markers: [],
    source_mix: [],
    theme_cards: [],
    clusters: [],
    reflections: [],
    raw_events: [],
    ...overrides,
  } as unknown as TimelineViewportResponse;
}

describe("PeriodCard", () => {
  beforeEach(async () => { await i18n.changeLanguage("zh-CN"); });
  it("renders Hero with essence_prose from overview", () => {
    render(
      <PeriodCard
        scale="day"
        viewport={makeViewport()}
        dateLabel="2026 · 5 · 17 · 周日"
        onTogglePinned={vi.fn()}
        onHide={vi.fn()}
        pendingAction={{}}
        onChangeCover={vi.fn()}
      />
    );

    expect(screen.getByText(/localhost/)).toBeInTheDocument();
  });

  it("renders one Slice per cluster", () => {
    const clusters: TimelineClusterBlock[] = [
      {
        episode_id: "ep-a",
        time_start: 0,
        time_end: 3600,
        label: "morning",
        slice_narrative: "上午你在调试。",
        user_pinned: false,
      } as unknown as TimelineClusterBlock,
      {
        episode_id: "ep-b",
        time_start: 7200,
        time_end: 10800,
        label: "afternoon",
        slice_narrative: "下午你换了一个新方向。",
        user_pinned: true,
      } as unknown as TimelineClusterBlock,
    ];

    render(
      <PeriodCard
        scale="day"
        viewport={makeViewport({ clusters })}
        dateLabel="2026 · 5 · 17 · 周日"
        onTogglePinned={vi.fn()}
        onHide={vi.fn()}
        pendingAction={{}}
        onChangeCover={vi.fn()}
      />
    );

    expect(screen.getAllByText("上午你在调试。").length).toBeGreaterThan(0);
    expect(screen.getAllByText("下午你换了一个新方向。").length).toBeGreaterThan(0);
  });

  it("renders bounded period topics and ignores raw clusters on a month", () => {
    render(<PeriodCard scale="month" viewport={makeViewport({
      clusters: Array.from({ length: 5000 }, (_, index) => ({ block_id: String(index), label: 'Raw event' } as TimelineClusterBlock)),
      period_review: { reading: { stories: [], detail: null }, periods: [], topics: [{ topic_id: 'topic', title: 'Reporting', summary: 'Compare results', source_types: [], period_starts: [] }], summary_status: 'partial', summary_updated_at: null, active_days: 1 },
    })} dateLabel="October" onTogglePinned={vi.fn()} onHide={vi.fn()} pendingAction={{}} />);
    expect(screen.getByText('Reporting')).toBeInTheDocument();
    expect(screen.queryByRole('button', {name:/Reporting/})).toBeNull();
    expect(screen.queryByText('Raw event')).not.toBeInTheDocument();
  });

  it("keeps an inline note action visible on an empty day", async () => {
    const user = userEvent.setup();
    const onAddNote = vi.fn();
    render(
      <PeriodCard
        scale="day"
        viewport={makeViewport({ overview: { title: "", summary: "", key_takeaways: [], essence_prose: "" } as any })}
        dateLabel="2026 · 5 · 17 · 周日"
        onTogglePinned={vi.fn()}
        onHide={vi.fn()}
        pendingAction={{}}
        onAddNote={onAddNote}
      />
    );

    expect(screen.getByRole("heading", { name: "2026 · 5 · 17 · 周日" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "补一句只有你记得的事" }));
    expect(onAddNote).toHaveBeenCalledOnce();
  });

  it("shows the selected cover in the day reader", () => {
    render(
      <PeriodCard
        scale="day"
        viewport={makeViewport({
          clusters: [
            {
              block_id: "cluster-a",
              time_start: 10,
              time_end: 20,
              duration_seconds: 10,
              label: "一段记录",
              summary: "",
              dominant_mode: "photo",
              source_types: ["photo_library"],
              event_count: 1,
              representative_event_ids: ["event-a"],
              keywords: [],
              media_refs: [],
            },
          ],
          cover: {
            mode: "asset",
            asset_ref: "photo-library://manual",
            source: "current_period",
            candidates: [],
          },
        })}
        dateLabel="2026 · 5 · 17 · 周日"
        onTogglePinned={vi.fn()}
        onHide={vi.fn()}
        pendingAction={{}}
        onChangeCover={vi.fn()}
      />,
    );

    expect(screen.getByTestId("timeline-day-cover")).toHaveAttribute(
      "src",
      expect.stringContaining("photo-library%3A%2F%2Fmanual"),
    );
  });

  it("uses a manually selected timeline cover over the automatic cluster photo", () => {
    const clusters: TimelineClusterBlock[] = [
      {
        episode_id: "ep-a",
        block_id: "cluster-a",
        time_start: 0,
        time_end: 3600,
        label: "morning",
        representative_asset_ref: "photo-library://auto",
      } as unknown as TimelineClusterBlock,
    ];

    render(
      <PeriodCard
        scale="week"
        viewport={makeViewport({
          clusters,
          cover: {
            mode: "asset",
            asset_ref: "photo-library://manual",
            source: "current_period",
            candidates: [],
          },
        } as Partial<TimelineViewportResponse>)}
        dateLabel="2026 · 5 · 17 · 周日"
        onTogglePinned={vi.fn()}
        onHide={vi.fn()}
        pendingAction={{}}
        onChangeCover={vi.fn()}
      />
    );

    expect(screen.getByTestId("timeline-period-cover")).toHaveAttribute(
      "src",
      expect.stringContaining("photo-library%3A%2F%2Fmanual")
    );
  });

  it("hides the hero image when the cover is hidden", () => {
    const clusters: TimelineClusterBlock[] = [
      {
        episode_id: "ep-a",
        block_id: "cluster-a",
        time_start: 0,
        time_end: 3600,
        label: "morning",
        representative_asset_ref: "photo-library://auto",
      } as unknown as TimelineClusterBlock,
    ];

    render(
      <PeriodCard
        scale="week"
        viewport={makeViewport({
          clusters,
          cover: {
            mode: "hidden",
            asset_ref: null,
            source: "hidden",
            candidates: [],
          },
        } as Partial<TimelineViewportResponse>)}
        dateLabel="2026 · 5 · 17 · 周日"
        onTogglePinned={vi.fn()}
        onHide={vi.fn()}
        pendingAction={{}}
        onChangeCover={vi.fn()}
      />
    );

    expect(screen.queryByTestId("timeline-period-cover")).not.toBeInTheDocument();
  });

  it("lets the user choose, hide, and restore the cover", async () => {
    const user = userEvent.setup();
    const onChangeCover = vi.fn().mockResolvedValue(undefined);
    const clusters: TimelineClusterBlock[] = [
      {
        episode_id: "ep-a",
        block_id: "cluster-a",
        time_start: 0,
        time_end: 3600,
        label: "morning",
        representative_asset_ref: "photo-library://asset-a",
      } as unknown as TimelineClusterBlock,
    ];

    render(
      <PeriodCard
        scale="week"
        viewport={makeViewport({
          clusters,
          cover: {
            mode: "auto",
            asset_ref: "photo-library://asset-a",
            source: "auto",
            candidates: [
              {
                asset_ref: "photo-library://asset-a",
                source: "current_period",
                label: "晨间照片",
                cluster_id: "cluster-a",
              },
            ],
          },
        } as Partial<TimelineViewportResponse>)}
        dateLabel="2026 · 5 · 17 · 周日"
        onTogglePinned={vi.fn()}
        onHide={vi.fn()}
        pendingAction={{}}
        onChangeCover={onChangeCover}
      />
    );

    await user.click(screen.getByRole("button", { name: "更换封面" }));
    const sheet = screen.getByRole("dialog", { name: "更换封面" });
    await user.click(within(sheet).getByRole("button", { name: "晨间照片" }));
    await user.click(within(sheet).getByRole("button", { name: "设为封面" }));
    expect(onChangeCover).toHaveBeenCalledWith({
      mode: "asset",
      asset_ref: "photo-library://asset-a",
      source: "current_period",
    });

    await user.click(within(sheet).getByRole("button", { name: "隐藏封面" }));
    expect(onChangeCover).toHaveBeenCalledWith({ mode: "hidden" });

    await user.click(within(sheet).getByRole("button", { name: "恢复自动" }));
    expect(onChangeCover).toHaveBeenCalledWith({ mode: "auto" });
  });

  it("shows cluster representative photos in the picker when cover candidates are empty", async () => {
    const user = userEvent.setup();
    const onChangeCover = vi.fn().mockResolvedValue(undefined);
    const clusters: TimelineClusterBlock[] = [
      {
        episode_id: "ep-food",
        block_id: "cluster-food",
        time_start: 0,
        time_end: 3600,
        label: "晚餐照片",
        representative_asset_ref: "photo-library://food-cover",
      } as unknown as TimelineClusterBlock,
    ];

    render(
      <PeriodCard
        scale="week"
        viewport={makeViewport({
          clusters,
          cover: {
            mode: "auto",
            asset_ref: null,
            source: "auto",
            candidates: [],
          },
        } as Partial<TimelineViewportResponse>)}
        dateLabel="2026 · 5 · 17 · 周日"
        onTogglePinned={vi.fn()}
        onHide={vi.fn()}
        pendingAction={{}}
        onChangeCover={onChangeCover}
      />
    );

    expect(screen.getByTestId("timeline-period-cover")).toHaveAttribute(
      "src",
      expect.stringContaining("photo-library%3A%2F%2Ffood-cover")
    );

    await user.click(screen.getByRole("button", { name: "更换封面" }));
    const sheet = screen.getByRole("dialog", { name: "更换封面" });
    expect(within(sheet).queryByText("这个周期暂时没有可用图片")).not.toBeInTheDocument();
    await user.click(within(sheet).getByRole("button", { name: "晚餐照片" }));
    await user.click(within(sheet).getByRole("button", { name: "设为封面" }));

    expect(onChangeCover).toHaveBeenCalledWith({
      mode: "asset",
      asset_ref: "photo-library://food-cover",
      source: "current_period",
    });
  });

  it("uploads a custom local image in the shared medium drawer", async () => {
    const user = userEvent.setup();
    const onChangeCover = vi.fn().mockResolvedValue(undefined);
    const onUploadCover = vi.fn().mockResolvedValue("manual-entry-asset://custom-cover.jpg");

    render(
      <PeriodCard
        scale="week"
        viewport={makeViewport({
          cover: {
            mode: "auto",
            asset_ref: null,
            source: "auto",
            candidates: [],
          },
        } as Partial<TimelineViewportResponse>)}
        dateLabel="2026 · 5 · 17 · 周日"
        onTogglePinned={vi.fn()}
        onHide={vi.fn()}
        pendingAction={{}}
        onChangeCover={onChangeCover}
        onUploadCover={onUploadCover}
      />
    );

    await user.click(screen.getByRole("button", { name: "更换封面" }));
    const sheet = screen.getByRole("dialog", { name: "更换封面" });
    expect(sheet).toHaveClass("magi-sheet", "w-[600px]");

    const file = new File(["cover"], "cover.jpg", { type: "image/jpeg" });
    await user.upload(within(sheet).getByTestId("timeline-cover-upload-input"), file);

    expect(onUploadCover).toHaveBeenCalledWith(file);
    expect(onChangeCover).toHaveBeenCalledWith({
      mode: "asset",
      asset_ref: "manual-entry-asset://custom-cover.jpg",
      source: "custom_upload",
    });
  });

  it("keeps a day with only a manual note out of the empty state", () => {
    render(
      <PeriodCard
        scale="day"
        viewport={makeViewport({
          overview: {
            title: "",
            summary: "",
            key_takeaways: [],
            confidence: 0,
            essence_prose: "",
          },
        })}
        dateLabel="2026 · 5 · 17 · 周日"
        onTogglePinned={vi.fn()}
        onHide={vi.fn()}
        pendingAction={{}}
        manualEntries={[
          {
            entry_id: "note-a",
            revision: "a".repeat(64),
            created_at: 100,
            event_at: 100,
            kind: "quick",
            body: "傍晚走回家的风很好。",
            body_doc: null,
            mood: null,
            location_label: null,
            location_lat: null,
            location_lng: null,
            attachments: [],
            exclude_from_llm: false,
            user_pinned: false,
            deleted_at: null,
            l1_event_id: null,
            weather: null,
          },
        ]}
      />
    );

    expect(screen.getAllByText("傍晚走回家的风很好。").length).toBeGreaterThan(0);
    expect(screen.getByText("你的记录")).toBeInTheDocument();
    expect(screen.queryByText(/再陪你几天/)).not.toBeInTheDocument();
  });
});
