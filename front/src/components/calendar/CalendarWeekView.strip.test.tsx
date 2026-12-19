/**
 * A phone's Week: a strip of the week's seven days above
 * the one day shown — each day's count, a failure's mark, the shown day
 * pressed; a tap opens that day. The day's label opens "Go to date" (#20).
 */
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { calendarPostItem, CALENDAR_DATE } from "@/test/factories/calendar";
import { renderWith } from "@/test/render/providers";
import { parseDateStr } from "@/lib/calendarDates";

import { CalendarWeekView } from "./CalendarWeekView";

vi.mock("@/hooks/useIsMobile", () => ({ useIsMobile: () => true }));
vi.mock("@/contexts/CalendarGateContext", () => ({
  useCalendarGate: () => ({ locked: false, blockWrite: () => false }),
  useOptionalCalendarGate: () => ({ locked: false, blockWrite: () => false }),
}));

describe("a phone's week strip", () => {
  it("shows the week's days with their counts, the open day pressed, and a tap moves to a day", async () => {
    const onCurrentDateChange = vi.fn();
    renderWith(
      <CalendarWeekView
        currentDate={parseDateStr(CALENDAR_DATE)}
        items={[
          calendarPostItem({ id: "a" }),
          calendarPostItem({ id: "b", status: "failed" }),
          calendarPostItem({ id: "c", date: "2026-07-17" }),
        ]}
        onItemClick={() => {}}
        onCurrentDateChange={onCurrentDateChange}
      />,
    );

    const days = screen.getAllByTestId("calendar-week-strip-day");
    expect(days).toHaveLength(7);
    const open = days.find((d) => d.dataset.date === CALENDAR_DATE)!;
    expect(open).toHaveAttribute("aria-pressed", "true");
    expect(open).toHaveTextContent("2");
    // A failure reads by its own mark and its name, never by colour alone.
    expect(open.querySelector("[data-testid='calendar-week-strip-failed']")).not.toBeNull();
    expect(open).toHaveAccessibleName(/a post failed$/);
    expect(days.filter((d) => d.getAttribute("aria-pressed") === "true")).toHaveLength(1);

    await userEvent.click(days.find((d) => d.dataset.date === "2026-07-17")!);
    expect(onCurrentDateChange).toHaveBeenCalledTimes(1);
    expect(onCurrentDateChange.mock.calls[0][0].getDate()).toBe(17);
  });

  it("the day's label opens Go to date", async () => {
    renderWith(
      <CalendarWeekView
        currentDate={parseDateStr(CALENDAR_DATE)}
        items={[]}
        onItemClick={() => {}}
        onCurrentDateChange={() => {}}
      />,
    );
    await userEvent.click(screen.getByTestId("calendar-week-mobile-pick"));
    expect(await screen.findByText("Go to date")).toBeInTheDocument();
  });

  it.each([17, 19, 23, 30])("its Today, beside the day stepper, returns to today from Nov %i", async (day) => {
    const now = new Date(2026, 10, 18, 12, 0);
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(now);
    const onCurrentDateChange = vi.fn();
    renderWith(
      <CalendarWeekView currentDate={new Date(2026, 10, day)} items={[]} onItemClick={() => {}} onCurrentDateChange={onCurrentDateChange} />,
    );
    const today = screen.getByRole("button", { name: "Today" });
    expect(today).toBeEnabled();
    await userEvent.click(today);
    expect(onCurrentDateChange).toHaveBeenCalledWith(now);
    vi.useRealTimers();
  });

  it("mutes its Today on today", () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 10, 18, 12, 0));
    renderWith(
      <CalendarWeekView currentDate={new Date(2026, 10, 18)} items={[]} onItemClick={() => {}} onCurrentDateChange={() => {}} />,
    );
    expect(screen.getByRole("button", { name: "Today" })).toBeDisabled();
    vi.useRealTimers();
  });
});
