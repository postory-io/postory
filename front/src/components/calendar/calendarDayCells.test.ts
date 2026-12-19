import { describe, expect, it } from "vitest";
import { calendarDayCells } from "./calendarDayCells";

describe("Day grid cells", () => {
  it("uses real local dates across midnight in the Today boundary", () => {
    const cells = calendarDayCells("2026-12-31", true, true);
    expect(cells).toHaveLength(49);
    expect(cells[0]).toEqual({ date: "2026-12-30", hour: 23, isPreviousDay: true, isNextDay: false });
    expect(cells[1]).toEqual({ date: "2026-12-31", hour: 0, isPreviousDay: false, isNextDay: false });
    expect(cells[24]).toEqual({ date: "2026-12-31", hour: 23, isPreviousDay: false, isNextDay: false });
    expect(cells[25]).toEqual({ date: "2027-01-01", hour: 0, isPreviousDay: false, isNextDay: true });
    expect(cells[48]).toEqual({ date: "2027-01-01", hour: 23, isPreviousDay: false, isNextDay: true });
  });

  it("has no Yesterday row during ordinary Today hours", () => {
    const cells = calendarDayCells("2026-12-31", true, false);
    expect(cells).toHaveLength(48);
    expect(cells[0]).toEqual({ date: "2026-12-31", hour: 0, isPreviousDay: false, isNextDay: false });
    expect(cells[47]).toEqual({ date: "2027-01-01", hour: 23, isPreviousDay: false, isNextDay: true });
  });

  it("shows exactly the selected day's 24 chronological hours", () => {
    const cells = calendarDayCells("2026-12-31", false);
    expect(cells).toHaveLength(24);
    expect(cells[0]).toEqual({ date: "2026-12-31", hour: 0, isPreviousDay: false, isNextDay: false });
    expect(cells[23]).toEqual({ date: "2026-12-31", hour: 23, isPreviousDay: false, isNextDay: false });
  });
});
