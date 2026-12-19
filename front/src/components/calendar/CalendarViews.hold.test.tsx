/**
 * Nothing mounts above a painted grid. The banners over the
 * calendar answer their own reads; drawn after the grid, they pushed it down
 * (CLS 0.04 at 1440, 0.2 at 390). The views keep their loader while the host
 * holds them, and draw `aboveGrid` at their top with the first grid. jsdom has
 * no layout, so the pin is the order: no slot content while the loader shows,
 * slot and grid in the same render after.
 */
import { screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { renderWith } from "@/test/render/providers";
import { getTimelineRange } from "@/services/calendarTimeline";
import { getTelegramStatus } from "@/services/telegram";

import { CalendarViews } from "./CalendarViews";
import { ConnectTelegramBanner } from "./ConnectTelegramBanner";

vi.mock("@/contexts/CalendarGateContext", () => ({
  useCalendarGate: () => ({ locked: false, blockWrite: () => false }),
  useOptionalCalendarGate: () => ({ locked: false, blockWrite: () => false }),
}));
vi.mock("@/services/calendarTimeline", async (orig) => ({
  ...(await orig<typeof import("@/services/calendarTimeline")>()),
  getTimelineRange: vi.fn(),
}));
vi.mock("@/services/telegram", () => ({ getTelegramStatus: vi.fn() }));

function views(holdLoading: boolean, aboveGrid = (shown: boolean) => (shown ? <p>banner</p> : null)) {
  return (
    <CalendarViews
      scope="all"
      view="month"
      onViewChange={() => {}}
      onAddPostAt={() => {}}
      onEditPost={() => {}}
      currentDate={new Date(2026, 10, 19)}
      onCurrentDateChange={() => {}}
      statusFilter="all"
      holdLoading={holdLoading}
      aboveGrid={aboveGrid}
    />
  );
}

const loader = (c: HTMLElement) => c.querySelector("[data-calendar-loading]");

describe("CalendarViews hold", () => {
  it("keeps the loader while held, then draws the slot with the first grid", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([]);
    const { container, rerender } = renderWith(views(true));
    // The feed has answered; the host still holds.
    await waitFor(() => expect(getTimelineRange).toHaveBeenCalled());
    await Promise.resolve();
    expect(loader(container)).not.toBeNull();
    expect(screen.queryByText("banner")).toBeNull();

    rerender(views(false));
    expect(loader(container)).toBeNull();
    expect(screen.getByText("banner")).toBeInTheDocument();
  });
});

describe("ConnectTelegramBanner", () => {
  it("settles once its read answers and shows only while active", async () => {
    vi.mocked(getTelegramStatus).mockResolvedValue({ connected: false });
    const onSettled = vi.fn();
    const { rerender } = renderWith(<ConnectTelegramBanner active={false} onSettled={onSettled} />);
    await waitFor(() => expect(onSettled).toHaveBeenCalledTimes(1));
    expect(screen.queryByText("Connect Telegram")).toBeNull();

    rerender(<ConnectTelegramBanner active onSettled={onSettled} />);
    expect(screen.getByText("Connect Telegram")).toBeInTheDocument();
    expect(onSettled).toHaveBeenCalledTimes(1);
  });
});

