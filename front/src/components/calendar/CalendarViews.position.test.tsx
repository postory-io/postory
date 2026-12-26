import { act, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { renderWith } from "@/test/render/providers";
import { calendarPostItem } from "@/test/factories/calendar";
import { getTimelineRange } from "@/services/calendarTimeline";
import { CalendarViews } from "./CalendarViews";
import type { CalendarView } from "./viewTypes";

const state = vi.hoisted(() => ({ mobile: false, now: new Date(2026, 10, 27, 14, 30) }));
vi.mock("@/hooks/useIsMobile", () => ({ useIsMobile: () => state.mobile }));
vi.mock("@/hooks/useClientNow", () => ({ useClientNow: () => state.now }));
vi.mock("@/contexts/CalendarGateContext", () => ({
  useCalendarGate: () => ({ locked: false, blockWrite: () => false }),
  useOptionalCalendarGate: () => ({ locked: false, blockWrite: () => false }),
}));
vi.mock("@/services/calendarTimeline", async (orig) => ({
  ...(await orig<typeof import("@/services/calendarTimeline")>()),
  getTimelineRange: vi.fn(),
}));

const scroll = vi.fn();
function views(date = new Date(2026, 10, 27), view: CalendarView = "week") {
  return (
    <main id="main-content">
      <CalendarViews scope="all" view={view} currentDate={date} statusFilter="all"
        onViewChange={() => {}} onAddPostAt={() => {}} onEditPost={() => {}} onCurrentDateChange={() => {}} />
    </main>
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  state.mobile = false;
  state.now = new Date(2026, 10, 27, 14, 30);
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(state.now);
  vi.mocked(getTimelineRange).mockResolvedValue([]);
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    const hour = this.dataset.hour ?? this.dataset.timelineHour?.split("|")[1];
    return { top: hour ? Number(hour) * 100 : 0 } as DOMRect;
  });
  Object.defineProperty(HTMLElement.prototype, "scrollTo", { configurable: true, value: scroll });
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  Reflect.deleteProperty(HTMLElement.prototype, "scrollTo");
});

describe("Week's current time and entry position", () => {
  it("opens the current week above now, even with an earlier post, and draws the line across this week only", async () => {
    vi.mocked(getTimelineRange).mockResolvedValue([
      calendarPostItem({ date: "2026-11-25", startTime: "02:00:00" }),
    ]);
    const { container, rerender } = renderWith(views(new Date(2026, 10, 25)));
    await screen.findByTestId("calendar-week-grid");
    await waitFor(() => expect(scroll).toHaveBeenLastCalledWith({ top: 1292, behavior: "auto" }));
    // The line crosses every day of the current week at now's hour; its time badge sits once, in the hours column.
    const lines = [...container.querySelectorAll('[data-testid="calendar-slot"] > [style="top: 50%;"]')];
    const slots = lines.map((line) => line.parentElement!);
    expect(slots.map((slot) => slot.dataset.hour)).toEqual(Array(7).fill("14"));
    expect(new Set(slots.map((slot) => slot.dataset.date)).size).toBe(7);
    expect(slots.map((slot) => slot.dataset.date)).toContain("2026-11-27");
    expect(lines.filter((line) => line.querySelector(".tabular-nums"))).toHaveLength(0);
    const badges = container.querySelectorAll('[data-calendar-hour] > .tabular-nums[style="top: 50%;"]');
    expect(badges).toHaveLength(1);

    scroll.mockClear();
    state.now = new Date(2026, 10, 27, 15, 31);
    rerender(views(new Date(2026, 10, 25)));
    await act(async () => {});
    expect(scroll).not.toHaveBeenCalled();
  });

  it("keeps the earliest-post and empty-period positions on other weeks", async () => {
    vi.mocked(getTimelineRange).mockResolvedValueOnce([
      calendarPostItem({ date: "2026-11-20", startTime: "11:30:00" }),
    ]);
    const { container, rerender } = renderWith(views(new Date(2026, 10, 20)));
    await waitFor(() => expect(scroll).toHaveBeenLastCalledWith({ top: 992, behavior: "auto" }));
    expect(container.querySelector('[style="top: 50%;"]')).toBeNull();
    rerender(views(new Date(2026, 11, 4)));
    await waitFor(() => expect(scroll).toHaveBeenLastCalledWith({ top: 792, behavior: "auto" }));
  });

  it("positions each entry when switching Day and Week", async () => {
    const { rerender } = renderWith(views());
    await waitFor(() => expect(scroll).toHaveBeenCalled());
    scroll.mockClear();
    rerender(views(new Date(2026, 10, 27), "day"));
    await waitFor(() => expect(scroll).toHaveBeenLastCalledWith({ top: 1292, behavior: "auto" }));
    scroll.mockClear();
    rerender(views());
    await waitFor(() => expect(scroll).toHaveBeenLastCalledWith({ top: 1292, behavior: "auto" }));
  });

  it("positions a phone's selected day, including another day of the same week", async () => {
    state.mobile = true;
    const { rerender } = renderWith(views());
    await waitFor(() => expect(scroll).toHaveBeenLastCalledWith({ top: 1292, behavior: "auto" }));
    scroll.mockClear();
    rerender(views(new Date(2026, 10, 28)));
    await waitFor(() => expect(scroll).toHaveBeenLastCalledWith({ top: 792, behavior: "auto" }));
  });

  it("opens at midnight rather than yesterday's 23:00 at the start of a day", async () => {
    state.now = new Date(2026, 10, 23, 0, 30);
    vi.setSystemTime(state.now);
    renderWith(views(new Date(2026, 10, 23)));
    await waitFor(() => expect(scroll).toHaveBeenLastCalledWith({ top: 0, behavior: "auto" }));
  });
});
