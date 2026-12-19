/**
 * Date-key arithmetic for the Upcoming / agenda rail.
 *
 * Every bucket key in the calendar is a LOCAL "YYYY-MM-DD". One UTC slip moves a
 * user's post to the wrong day with no error anywhere, so the local-ness is the
 * contract under test — not an implementation detail.
 *
 * Timezone note: under vitest's `threads` pool V8 latches the zone at worker
 * start, so the DST/offset rows are wrapped in `describeInTz` and really run
 * with `TZ=Europe/Kyiv npx vitest run <path>`.
 * The zone-independent rows below are the ones that must hold everywhere.
 */
import { createIntl } from "react-intl";
import { afterEach, describe, expect, it } from "vitest";

import enMessages from "@/locales/en.json";

import {
  dateLabel,
  dateSubLabel,
  dateToStr,
  parseDateStr,
  shiftDateStr,
  todayDateStr,
} from "./upcomingHelpers";
import { describeInTz, freezeAt, SUITE_TZ, zonedDateKey } from "@/test/support/time";

const EN = createIntl({ locale: "en", messages: enMessages });
const DE = createIntl({ locale: "de", messages: enMessages });

/** The section's canonical instant: Wed 22 Jul 2026, 09:15 LOCAL. */
const NOW_LOCAL = new Date(2026, 6, 22, 9, 15, 0);

/**
 * Node's bundled ICU still reports `TZ=Europe/Kyiv` under its legacy alias
 * `Europe/Kiev`, so gating on the modern spelling alone would skip the DST
 * block even in a Kyiv run. Accept whichever name this runtime resolves to.
 */
const describeInKyiv =
  SUITE_TZ === "Europe/Kyiv" ? describeInTz("Europe/Kyiv") : describeInTz("Europe/Kiev");

let clock: { restore: () => void } | null = null;
afterEach(() => {
  clock?.restore();
  clock = null;
});

describe("dateToStr", () => {
  it("zero-pads month and day so keys sort lexically and match the API's date format", () => {
    expect(dateToStr(new Date(2026, 0, 5))).toBe("2026-01-05");
  });

  it("uses the LOCAL calendar day for a late-evening instant, never the UTC one", () => {
    const lateEvening = new Date(2026, 6, 22, 23, 30, 0);
    expect(dateToStr(lateEvening)).toBe(zonedDateKey(lateEvening, SUITE_TZ));
    expect(dateToStr(lateEvening)).toBe("2026-07-22");
  });
});

describe("todayDateStr", () => {
  it("is still today one second before midnight — the agenda must not roll over early", () => {
    clock = freezeAt(new Date(2026, 6, 22, 23, 59, 59));
    expect(todayDateStr()).toBe("2026-07-22");
  });
});

describe("parseDateStr", () => {
  it("builds a local midnight Date, so the day number survives any offset", () => {
    const d = parseDateStr("2026-03-29");
    expect(d.getFullYear()).toBe(2026);
    expect(d.getMonth()).toBe(2);
    expect(d.getDate()).toBe(29);
    expect(d.getHours()).toBe(0);
  });
});

describe("shiftDateStr", () => {
  it("crosses a year boundary in both directions", () => {
    expect(shiftDateStr("2026-12-31", 1)).toBe("2027-01-01");
    expect(shiftDateStr("2026-01-01", -1)).toBe("2025-12-31");
  });

  it("respects leap years — 2026 has no Feb 29, 2024 does", () => {
    expect(shiftDateStr("2026-02-28", 1)).toBe("2026-03-01");
    expect(shiftDateStr("2024-02-28", 1)).toBe("2024-02-29");
  });

  it("is a no-op for 0 and reversible for +n/-n", () => {
    expect(shiftDateStr("2026-07-22", 0)).toBe("2026-07-22");
    expect(shiftDateStr(shiftDateStr("2026-07-22", 5), -5)).toBe("2026-07-22");
  });
});

describeInKyiv("shiftDateStr across DST (Europe/Kyiv)", () => {
  it("does not skip the 23-hour spring-forward day", () => {
    expect(shiftDateStr("2026-03-28", 1)).toBe("2026-03-29");
    expect(shiftDateStr("2026-03-29", 1)).toBe("2026-03-30");
  });

  it("does not repeat the 25-hour fall-back day", () => {
    expect(shiftDateStr("2026-10-25", 1)).toBe("2026-10-26");
  });
});

describe("dateLabel", () => {
  it("names today, tomorrow and yesterday, and dates anything further out", () => {
    clock = freezeAt(NOW_LOCAL);
    expect(dateLabel("2026-07-22", EN)).toBe("Today");
    expect(dateLabel("2026-07-23", EN)).toBe("Tomorrow");
    expect(dateLabel("2026-07-21", EN)).toBe("Yesterday");
    expect(dateLabel("2026-07-24", EN)).toBe("Fri, Jul 24");
  });

  it("adds the year to a day outside the current year", () => {
    clock = freezeAt(NOW_LOCAL);
    expect(dateLabel("2025-10-13", EN)).toBe("Mon, Oct 13, 2025");
    expect(dateLabel("2027-01-04", EN)).toBe("Mon, Jan 4, 2027");
  });

  it("formats a further day in the app locale", () => {
    clock = freezeAt(NOW_LOCAL);
    expect(dateLabel("2026-07-24", DE)).toBe(
      new Intl.DateTimeFormat("de", { weekday: "short", month: "short", day: "numeric" }).format(new Date(2026, 6, 24)),
    );
    expect(dateLabel("2025-10-13", DE)).toContain("2025");
  });
});

describe("dateSubLabel", () => {
  it("spells the full weekday and month for the section sub-header", () => {
    clock = freezeAt(NOW_LOCAL);
    expect(dateSubLabel("2026-07-22", EN)).toBe("Wednesday, July 22");
  });

  it("adds the year outside the current year", () => {
    clock = freezeAt(NOW_LOCAL);
    expect(dateSubLabel("2025-10-13", EN)).toBe("Monday, October 13, 2025");
  });
});
