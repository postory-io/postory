/**
 * Wall-clock formatting for calendar cards.
 *
 * These take an "HH:MM[:SS]" STRING, never an instant — a task at 09:00 is at
 * 09:00 in every timezone. The empty-string fallbacks are load-bearing:
 * `CalendarPostCard` renders "—" off an empty `time`, so returning "NaN:NaN AM"
 * would put literal NaN on a user's calendar.
 */
import { describe, expect, it } from "vitest";

import { displayTimeZone, formatClock, formatClockAt, formatClockParts, formatHour, timeZoneAbbreviation } from "./timeFormat";
import { SUITE_TZ } from "@/test/support/time";

describe("formatClock", () => {
  it.each([
    ["09:05:00", "9:05 AM"],
    ["00:00:00", "12:00 AM"],
    ["12:00", "12:00 PM"],
    ["23:59", "11:59 PM"],
  ])("formats %s as %s", (hms, expected) => {
    expect(formatClock(hms, "en")).toBe(expected);
  });

  it("returns an empty string — never 'NaN:NaN AM' — for missing or junk input", () => {
    expect(formatClock(null, "en")).toBe("");
    expect(formatClock(undefined, "en")).toBe("");
    expect(formatClock("", "en")).toBe("");
    expect(formatClock("bogus", "en")).toBe("");
  });

  it("falls back to :00 when only the minutes are unparseable", () => {
    expect(formatClock("09:xx:00", "en")).toBe("9:00 AM");
  });
});

describe("formatHour", () => {
  it("labels the two hours a 12-hour clock gets wrong most often", () => {
    expect(formatHour(0, "en")).toBe("12 AM");
    expect(formatHour(11, "en")).toBe("11 AM");
    expect(formatHour(12, "en")).toBe("12 PM");
    expect(formatHour(13, "en")).toBe("1 PM");
    expect(formatHour(23, "en")).toBe("11 PM");
  });
});

describe("formatClockParts", () => {
  it("splits into the stacked time + meridiem the compact cards render", () => {
    expect(formatClockParts("08:35:00", "en")).toEqual({ time: "8:35", meridiem: "AM" });
  });

  it("follows a 24-hour locale: its own clock, no meridiem, never English AM/PM", () => {
    expect(formatHour(13, "de")).toBe("13:00");
    expect(formatClockParts("13:05:00", "de")).toEqual({ time: "13:05", meridiem: "" });
    expect(formatClock("13:05:00", "de")).toBe("13:05");
    expect(formatClockAt(new Date(2026, 10, 20, 20, 56), "de")).toBe("20:56");
  });

  it("returns empty parts for null, which is how CalendarPostCard decides to render an em dash", () => {
    expect(formatClockParts(null, "en")).toEqual({ time: "", meridiem: "" });
  });

  it("keeps noon PM and midnight AM on the right side of the meridiem flip", () => {
    expect(formatClockParts("12:00:00", "en")).toEqual({ time: "12:00", meridiem: "PM" });
    expect(formatClockParts("00:30:00", "en")).toEqual({ time: "12:30", meridiem: "AM" });
  });

  it("is independent of the process timezone — these format a wall clock, not an instant", () => {
    // The assertion holds in every zone by construction; SUITE_TZ is reported so
    // a failing CI run names the zone it ran in instead of leaving it a mystery.
    expect({ tz: SUITE_TZ, ...formatClockParts("08:35:00", "en") }).toEqual({
      tz: SUITE_TZ,
      time: "8:35",
      meridiem: "AM",
    });
    expect(formatClock("08:35:00", "en")).toBe("8:35 AM");
    expect(formatHour(8, "en")).toBe("8 AM");
  });
});

describe("formatClockAt", () => {
  it("is the wall clock of a Date on the locale's clock, empty for an invalid one", () => {
    expect(formatClockAt(new Date(2026, 10, 20, 20, 56), "en")).toMatch(/^8:56\sPM$/);
    expect(formatClockAt(new Date("bogus"), "en")).toBe("");
  });
});

describe("displayTimeZone", () => {
  it("shows a renamed IANA id by its current name and leaves the rest alone", () => {
    expect(displayTimeZone("Europe/Kiev")).toBe("Europe/Kyiv");
    expect(displayTimeZone("Asia/Calcutta")).toBe("Asia/Kolkata");
    expect(displayTimeZone("Europe/Warsaw")).toBe("Europe/Warsaw");
  });

  it("the calendar's zone tooltip reads the current name too", () => {
    expect(timeZoneAbbreviation(new Date("2026-11-20T12:00:00Z"), "Europe/Kiev")?.zone).toBe("Europe/Kyiv");
  });
});
