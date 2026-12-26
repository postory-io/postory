/**
 * A Week wider than its box: the weekend sat past the
 * edge with nothing to say so, today's own column with it.
 */
import { act, fireEvent, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { calendarPostItem } from "@/test/factories/calendar";
import { renderWith } from "@/test/render/providers";

import { CalendarWeekView } from "./CalendarWeekView";

const state = vi.hoisted(() => ({ now: new Date(2026, 10, 29, 14, 30) }));
vi.mock("@/hooks/useIsMobile", () => ({ useIsMobile: () => false }));
vi.mock("@/hooks/useClientNow", () => ({ useClientNow: () => state.now }));
vi.mock("@/contexts/CalendarGateContext", () => ({
  useCalendarGate: () => ({ locked: false, blockWrite: () => false }),
  useOptionalCalendarGate: () => ({ locked: false, blockWrite: () => false }),
}));

/** The grid's own geometry: 50px of hours and seven days of 112px. */
const GRID = 834;
const SUNDAY = new Date(2026, 10, 29, 14, 30);
let box = 624;
const scrollBy = vi.fn();
const scroller = () => screen.getByTestId("calendar-week-grid").parentElement!;
const dayRow = () => screen.getByTestId("calendar-week-days");
const arrows = () => ["left", "right"].filter((side) => screen.queryByTestId(`calendar-week-scroll-${side}`));
const week = (date: Date, items = [calendarPostItem({ date: "2026-11-24" })]) => (
  <CalendarWeekView currentDate={date} items={items} onItemClick={() => {}} onCurrentDateChange={() => {}} />
);

beforeEach(() => {
  box = 624;
  state.now = SUNDAY;
  scrollBy.mockClear();
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(SUNDAY);
  vi.spyOn(HTMLElement.prototype, "clientWidth", "get").mockImplementation(() => box);
  vi.spyOn(HTMLElement.prototype, "scrollWidth", "get").mockReturnValue(GRID);
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    const date = this.dataset.date;
    if (this.dataset.testid !== "calendar-slot" || !date) return { left: 0, right: box } as DOMRect;
    const column = (new Date(`${date}T12:00:00`).getDay() + 6) % 7;
    const left = 50 + column * 112 - scroller().scrollLeft;
    return { left, right: left + 112 } as DOMRect;
  });
  Object.defineProperty(HTMLElement.prototype, "scrollBy", { configurable: true, value: scrollBy });
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  Reflect.deleteProperty(HTMLElement.prototype, "scrollBy");
});

describe("a Week wider than its box", () => {
  it("opens this week with today's column in view, once: never on a refresh or a clock tick", () => {
    const { rerender } = renderWith(week(SUNDAY));
    expect(scroller().scrollLeft).toBe(GRID - 624);

    scroller().scrollLeft = 0;
    state.now = new Date(2026, 10, 29, 14, 31);
    rerender(week(SUNDAY, [calendarPostItem({ date: "2026-11-25" })]));
    expect(scroller().scrollLeft).toBe(0);

    // Another week leaves the scroll alone; coming back is a new entry.
    rerender(week(new Date(2026, 11, 4)));
    expect(scroller().scrollLeft).toBe(0);
    rerender(week(SUNDAY));
    expect(scroller().scrollLeft).toBe(GRID - 624);
  });

  it("leaves a today already in view where it is", () => {
    const monday = new Date(2026, 10, 23, 9, 0);
    state.now = monday;
    vi.setSystemTime(monday);
    renderWith(week(monday));
    expect(scroller().scrollLeft).toBe(0);
  });

  it("says which side hides days, and an arrow scrolls the hours, the day row with them", () => {
    renderWith(week(new Date(2026, 11, 4)));
    expect(arrows()).toEqual(["right"]);
    fireEvent.click(screen.getByTestId("calendar-week-scroll-right"));
    expect(scrollBy).toHaveBeenCalledTimes(1);
    expect(scrollBy.mock.contexts[0]).toBe(scroller());
    expect(scrollBy.mock.calls[0][0].left).toBeGreaterThan(0);

    scroller().scrollLeft = GRID - 624;
    act(() => { fireEvent.scroll(scroller()); });
    expect(arrows()).toEqual(["left"]);
    expect(dayRow().scrollLeft).toBe(GRID - 624);
    // The arrows sit on the sticky row, outside the part that scrolls away.
    expect(dayRow().contains(screen.getByTestId("calendar-week-scroll-left"))).toBe(false);
    expect(dayRow().parentElement).toHaveAttribute("data-calendar-day-row");
    expect(document.querySelectorAll("[data-calendar-day-row]")).toHaveLength(1);
  });

  it("draws no arrow when the week fits", () => {
    box = GRID;
    renderWith(week(SUNDAY));
    expect(arrows()).toEqual([]);
    expect(scroller().scrollLeft).toBe(0);
  });
});
