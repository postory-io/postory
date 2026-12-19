/**
 * The Day view's card column must be able to shrink below its cards' content.
 *
 * A bare `1fr` track is `minmax(auto, 1fr)`: its floor is the cards' min-content
 * width, and a card's title is a no-wrap truncating line — so on a phone the
 * column grew to the full title and cards ran past the viewport, clipping the
 * status pill and actions (390px). jsdom has no layout, so the pin is
 * the track itself: every grid of the view floors its card column at 0.
 */
import { screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { calendarPostItem, CALENDAR_DATE } from "@/test/factories/calendar";
import { renderWith } from "@/test/render/providers";
import { parseDateStr } from "@/lib/calendarDates";

import { CalendarDayView, DAY_CARD_GRID } from "./CalendarDayView";

vi.mock("@/contexts/CalendarGateContext", () => ({
  useCalendarGate: () => ({ locked: false, blockWrite: () => false }),
  useOptionalCalendarGate: () => ({ locked: false, blockWrite: () => false }),
}));

describe("CalendarDayView", () => {
  it("floors the card column at 0 so long titles truncate instead of widening the day", () => {
    const title = "A long scheduled post title that should truncate on a phone screen";
    const { container } = renderWith(
      <CalendarDayView
        currentDate={parseDateStr(CALENDAR_DATE)}
        items={[calendarPostItem({ contentPreview: title })]}
        onItemClick={() => {}}
      />,
    );

    expect(screen.getByText(title)).toBeInTheDocument();
    const grids = [...container.querySelectorAll<HTMLElement>(".grid[style]")];
    expect(grids).toHaveLength(1); // the hour grid
    for (const grid of grids) {
      expect(grid.getAttribute("style")).toContain("grid-template-columns: 50px minmax(0, 1fr)");
    }
    // The hour's cards grid: a cell is never wider than its row (min(100%, …)).
    for (const cell of screen.getAllByTestId("calendar-day-cards")) expect(cell.className).toBe(DAY_CARD_GRID);
    expect(DAY_CARD_GRID).toContain("minmax(min(100%,");
  });

  it("lays an hour's cards out side by side, up to three columns, top-aligned", () => {
    const at = (id: string, startTime: string) => calendarPostItem({ id, startTime, contentPreview: `Post ${id}` });
    renderWith(
      <CalendarDayView
        currentDate={parseDateStr(CALENDAR_DATE)}
        items={[at("a", "10:00:00"), at("b", "10:05:00"), at("c", "10:30:00"), at("d", "10:45:00")]}
        onItemClick={() => {}}
      />,
    );
    const filled = screen
      .getAllByTestId("calendar-day-cards")
      .filter((cell) => cell.querySelector("[data-testid='calendar-post-card']"));
    // The 10 AM hour's four cards share one grid.
    expect(filled).toHaveLength(1);
    expect(filled[0].querySelectorAll("[data-testid='calendar-post-card']")).toHaveLength(4);
    // auto-fill columns at least a third of the row (so never more than 3), 21.25rem at the least.
    expect(DAY_CARD_GRID).toMatch(/repeat\(auto-fill,minmax\(min\(100%,max\(21\.25rem,calc\(\(100%_-_0\.75rem\)\/3\)\)\),1fr\)\)/);
    expect(DAY_CARD_GRID).toContain("items-start");
  });
});
