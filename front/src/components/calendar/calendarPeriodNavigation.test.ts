/**
 * The controls row's ‹ period ›: the range each view shows, a step of one
 * whole period, and whether the period holds today (the Today button's
 * disabled state) — in the app's locale, the week starting on Monday.
 */
import { createIntl } from "react-intl";
import { describe, expect, it } from "vitest";

import { getPeriodInfo, shiftCalendarPeriod, shortPeriodLabel } from "./calendarPeriodNavigation";

const en = createIntl({ locale: "en", messages: {} });
const de = createIntl({ locale: "de", messages: {} });
/** Wednesday 2026-11-18. */
const TODAY = new Date(2026, 10, 18, 9, 0);
const plain = (s: string) => s.replace(/[   ]/g, " ");

describe("getPeriodInfo", () => {
  it.each([
    ["week", "Nov 16 – 22, 2026", "Nov 16 – 22"],
    ["month", "November 2026", "Nov 2026"],
    ["day", "Wed, Nov 18", "Wed, Nov 18"],
  ] as const)("labels the %s with its actual range, and a narrow form", (view, label, short) => {
    const info = getPeriodInfo(view, TODAY, en, TODAY);
    expect(plain(info.label)).toBe(label);
    expect(plain(info.shortLabel)).toBe(short);
  });

  it("follows the interface language for the narrow month, ending at the year", () => {
    const info = getPeriodInfo("month", TODAY, de, TODAY);
    expect(plain(info.shortLabel)).toMatch(/^Nov\.? 2026$/);
  });

  it.each([
    // Sunday the 22nd is still today's (Monday-first) week; Monday the 23rd is the next.
    ["week", new Date(2026, 10, 22), true],
    ["week", new Date(2026, 10, 23), false],
    ["month", new Date(2026, 10, 1), true],
    ["month", new Date(2025, 10, 18), false],
    ["day", new Date(2026, 10, 18, 23, 59), true],
    ["day", new Date(2026, 10, 19), false],
  ] as const)("knows whether the %s around %s holds today", (view, date, current) => {
    expect(getPeriodInfo(view, date, en, TODAY).isCurrent).toBe(current);
  });

  it("names its step buttons for the view", () => {
    expect(getPeriodInfo("week", TODAY, en, TODAY)).toMatchObject({ prevAria: "Previous week", nextAria: "Next week" });
    expect(getPeriodInfo("day", TODAY, en, TODAY)).toMatchObject({ prevAria: "Previous day", nextAria: "Next day" });
  });
});

describe("shiftCalendarPeriod", () => {
  it.each([
    ["day", new Date(2026, 10, 19)],
    ["week", new Date(2026, 10, 25)],
    ["month", new Date(2026, 11, 18)],
  ] as const)("steps one whole %s", (view, next) => {
    expect(shiftCalendarPeriod(new Date(2026, 10, 18), view, 1)).toEqual(next);
  });
});

describe("shortPeriodLabel", () => {
  it("spans a week across two months", () => {
    expect(plain(shortPeriodLabel(en, "week", new Date(2026, 10, 30)))).toBe("Nov 30 – Dec 6");
  });
});
