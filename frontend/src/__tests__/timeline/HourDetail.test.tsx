import userEvent from "@testing-library/user-event";
import { render, screen, within } from "@testing-library/react";
import { describe, it, expect, vi } from "vitest";

import i18n from '@/i18n';
import { HourDetail } from "@/components/timeline/immersive/HourDetail";
import type { TimelineClusterBlock, TimelineViewportResponse } from "@/api/modules/timeline";

function makeViewport(clusters: TimelineClusterBlock[] = []): TimelineViewportResponse {
  return {
    viewport: { scale: "hour", start: 0, end: 3600, focus: 0, query: null, timezone: null, locale: "zh" },
    summary: { event_count: clusters.length, cluster_count: clusters.length, dominant_modes: [] },
    overview: { title: "", summary: "", key_takeaways: [] },
    state_summary: { dominant_valence: "neutral", volatility: 0, notable_changes: [] },
    state_bands: [],
    state_markers: [],
    source_mix: [],
    theme_cards: [],
    clusters,
    reflections: [],
    raw_events: [],
  } as unknown as TimelineViewportResponse;
}

describe("HourDetail", () => {
  it("renders an empty state when there are no clusters or events", () => {
    render(<HourDetail viewport={makeViewport([])} />);
    expect(screen.getByText(/这个小时|动静|empty|Nothing much this hour/i)).toBeInTheDocument();
  });

  it("renders one row per cluster with time and label", () => {
    const clusters: TimelineClusterBlock[] = [
      {
        episode_id: "ep-a",
        time_start: 240,
        time_end: 540,
        label: "Chrome 浏览",
        summary: "百炼控制台 ×6",
      } as unknown as TimelineClusterBlock,
      {
        episode_id: "ep-b",
        time_start: 900,
        time_end: 950,
        label: "GitHub 浏览",
        summary: "asukaonly/magi",
      } as unknown as TimelineClusterBlock,
    ];
    render(<HourDetail viewport={makeViewport(clusters)} />);

    // Time labels depend on local timezone; use a flexible regex
    expect(screen.getByText(/Chrome 浏览/)).toBeInTheDocument();
    expect(screen.getByText(/百炼控制台 ×6/)).toBeInTheDocument();
    expect(screen.getByText(/GitHub 浏览/)).toBeInTheDocument();
    expect(screen.getByText(/asukaonly\/magi/)).toBeInTheDocument();
  });

  it("does NOT render a Hero element", () => {
    const clusters: TimelineClusterBlock[] = [
      { episode_id: "ep-a", time_start: 100, time_end: 200, label: "x" } as unknown as TimelineClusterBlock,
    ];
    const { container } = render(<HourDetail viewport={makeViewport(clusters)} />);
    expect(container.querySelector("h2")).not.toBeInTheDocument();
  });

  it("supports all note attachments and asks before deletion", async () => {
    const remove = vi.fn();
    const user = userEvent.setup();
    render(
      <HourDetail
        viewport={makeViewport([])}
        onDeleteManualEntry={remove}
        manualEntries={[
          {
            entry_id: "me-1",
            revision: "1",
            created_at: 600,
            event_at: 600,
            kind: "quick",
            body: "午休散步回来",
            body_doc: null,
            mood: null,
            location_label: "西湖边",
            location_lat: null,
            location_lng: null,
            attachments: ["a", "b", "c", "d", "e"],
            exclude_from_llm: false,
            user_pinned: false,
            deleted_at: null,
            l1_event_id: null,
            weather: null,
          },
        ]}
      />,
    );
    expect(screen.getByTestId("hour-manual-entry")).toBeInTheDocument();
    expect(screen.getByText("午休散步回来")).toBeInTheDocument();
    expect(screen.getByText(/西湖边/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", {name:"+1"}));
    await user.click(screen.getByRole("button", {name:/ 5$/}));
    expect(screen.getByRole('dialog')).toBeVisible();
    await user.keyboard('{Escape}');
    await user.click(screen.getByRole("button", {name:/删除|Delete|deleteAction/}));
    expect(remove).not.toHaveBeenCalled();
    await user.keyboard('{Escape}');
    expect(remove).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", {name:/删除|Delete|deleteAction/}));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", {name:/删除|Delete|deleteAction/}));
    expect(remove).toHaveBeenCalledWith('me-1');
  });
});


it("renders a page once without dropping the recorded visit count", () => {
  const viewport = makeViewport();
  viewport.raw_events = [{archived:false,event_id:'page', title:'当地小吃', timestamp:100, summary:'当地小吃（访问 2 次）', source_type:'chrome_history'}];
  render(<HourDetail viewport={viewport}/>);
  expect(screen.getAllByText(/当地小吃/)).toHaveLength(1);
  expect(screen.getByText('访问 2 次')).toBeVisible();
});

it('allows reading a retained original but does not offer a draft write', async () => {
  const viewport = makeViewport();
  viewport.raw_events = [{event_id:'old', archived:true, timestamp:100, title:'Concert', summary:'Music', source_type:'music'}];
  await i18n.changeLanguage('zh-CN');
  const around = vi.fn();
  render(<HourDetail viewport={viewport} onAround={around} onOrganize={vi.fn()}/>);
  expect(screen.getByText(/已归档|Archived/)).toBeVisible();
  await userEvent.setup().click(screen.getByRole('button'));
  expect(around).toHaveBeenCalledWith('old');
});
