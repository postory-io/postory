/**
 * `lib/dateFormat.ts` has TWO deliberately different clocks and the difference is
 * a production incident, not a style choice:
 *
 *  - `formatDate` / `formatTime` / `formatDateTime` / `formatHour` render in the
 *    viewer's LOCAL zone (date-fns `format`), which is what an app UI wants.
 *  - `formatPublishedDate` renders in UTC via module-level `Intl.DateTimeFormat`
 *    instances, because blog dates are printed by BOTH the server and the client
 *    and any divergence is a React #418 hydration mismatch that white-screens the
 *    post. That divergence is invisible except within a few hours of a UTC date
 *    boundary — so the UTC pinning gets its own P0 tests here.
 *
 * Timezone policy (see src/test/support/time.ts): vitest's threads pool latches
 * the zone at worker start, so a test cannot change it. Assertions that hold in
 * EVERY zone run always; zone-specific contrasts are gated with `describeInTz`
 * and are meant to be run as
 *   TZ=America/New_York npx vitest run src/lib/dateFormat.test.ts
 */
import { describe, expect, test, vi } from "vitest";

import { describeInTz, zonedDateKey, SUITE_TZ } from "@/test/support/time";

import {
  formatDate,
  formatDateTime,
  formatHour,
  formatPublishedDate,
  formatTime,
  type DateStyle,
} from "./dateFormat";

/** Local-time Date for 2026-07-15 10:30 — identical wall clock in every zone. */
const LOCAL_WEDNESDAY = new Date(2026, 6, 15, 10, 30, 0);

describe("formatDate", () => {
  // A Date is passed through untouched, so the wall clock the caller built
  // is the wall clock that renders. Holds in every zone.
  test("renders a Date in the four documented styles", () => {
    expect(formatDate(LOCAL_WEDNESDAY, "short")).toBe("Jul 15, 2026");
    expect(formatDate(LOCAL_WEDNESDAY, "long")).toBe("July 15, 2026");
    expect(formatDate(LOCAL_WEDNESDAY, "full")).toBe("Wednesday, July 15, 2026");
    expect(formatDate(LOCAL_WEDNESDAY, "compact")).toBe("Wed, Jul 15");
  });

  test("defaults to the short style", () => {
    expect(formatDate(LOCAL_WEDNESDAY)).toBe(formatDate(LOCAL_WEDNESDAY, "short"));
  });

  // `parseISO` resolves a DATE-ONLY string to LOCAL midnight, so the day the
  // caller typed is the day that renders. If `toDate` ever switched to
  // `new Date(str)` (UTC midnight) this flips a day west of Greenwich.
  test("a date-only string keeps its calendar day in every zone", () => {
    expect(formatDate("2026-07-15")).toBe("Jul 15, 2026");
  });

  // An epoch-millisecond input takes the `new Date(number)` branch and must
  // agree with the equivalent Date. 1784111400000 === 2026-07-15T10:30:00Z.
  test("an epoch-millisecond input matches the equivalent Date", () => {
    const millis = 1784111400000;
    expect(formatDate(millis)).toBe(formatDate(new Date(millis)));
    expect(formatDateTime(millis, "long")).toBe(formatDateTime(new Date(millis), "long"));
  });

  // The contract every call site inherits: garbage in throws, it does not
  // render "Invalid Date". Callers must pre-guard.
  test("an unparseable string throws RangeError instead of rendering garbage", () => {
    expect(() => formatDate("not-a-date")).toThrow(RangeError);
    expect(() => formatDate("not-a-date")).toThrow("Invalid time value");
  });
});

// The ISO-instant cases the spec states in UTC. They are zone-dependent
// by construction, so they are honest about the zone they need.
describeInTz("UTC")("formatDate / formatTime on a UTC instant", () => {
  test("renders the four styles for 2026-07-15T10:30:00Z", () => {
    expect(formatDate("2026-07-15T10:30:00Z", "short")).toBe("Jul 15, 2026");
    expect(formatDate("2026-07-15T10:30:00Z", "long")).toBe("July 15, 2026");
    expect(formatDate("2026-07-15T10:30:00Z", "full")).toBe("Wednesday, July 15, 2026");
    expect(formatDate("2026-07-15T10:30:00Z", "compact")).toBe("Wed, Jul 15");
  });

  test("formatTime renders 12-hour wall clock", () => {
    expect(formatTime("2026-07-15T13:05:00Z")).toBe("1:05 PM");
  });

  test("formatDateTime joins date and time per style", () => {
    expect(formatDateTime("2026-07-15T13:05:00Z", "short")).toBe("Jul 15, 2026, 1:05 PM");
    expect(formatDateTime("2026-07-15T13:05:00Z", "long")).toBe("July 15, 2026 at 1:05 PM");
  });
});

// Proves the app clock is deliberately LOCAL: an instant that is still
// July 14 in New York renders as July 14 there.
describeInTz("America/New_York")("formatDate is local, not UTC", () => {
  test("02:30Z renders as the previous day in New York", () => {
    expect(formatDate("2026-07-15T02:30:00Z")).toBe("Jul 14, 2026");
  });
});

describe("formatTime / formatDateTime on a local Date", () => {
  // U7/U8 in a zone-independent form: the input is a local wall clock.
  test("renders the local wall clock in 12-hour form", () => {
    const at = new Date(2026, 6, 15, 13, 5, 0);
    expect(formatTime(at)).toBe("1:05 PM");
    expect(formatDateTime(at, "short")).toBe("Jul 15, 2026, 1:05 PM");
    expect(formatDateTime(at, "long")).toBe("July 15, 2026 at 1:05 PM");
  });

  test("formatDateTime defaults to the short style", () => {
    expect(formatDateTime(LOCAL_WEDNESDAY)).toBe(formatDateTime(LOCAL_WEDNESDAY, "short"));
  });
});

describe("formatHour", () => {
  // The calendar's hour gutter. Built from `new Date(2000, 0, 1, hour)`, a
  // local constructor, so it is zone-independent.
  test.each([
    [0, "12 AM"],
    [9, "9 AM"],
    [12, "12 PM"],
    [13, "1 PM"],
    [23, "11 PM"],
  ])("hour %i renders %s", (hour, expected) => {
    expect(formatHour(hour)).toBe(expected);
  });

  // 24 rolls into the next day rather than clamping. Pinned so that adding
  // an `hour % 24` guard later is a visible, reviewed change.
  test("hour 24 rolls over to the next day's midnight", () => {
    expect(formatHour(24)).toBe("12 AM");
  });
});

describe("formatPublishedDate", () => {
  // THE React #418 regression test. 2026-07-16T02:00:00Z is still July 15
  // in New York; the blog must print July 16 (UTC) on the server AND the client.
  // Asserting the absolute string makes this hold in every zone, which is exactly
  // the property the function exists to provide.
  test("pins a blog date to UTC across the date boundary", () => {
    expect(formatPublishedDate("2026-07-16T02:00:00Z")).toBe("Jul 16, 2026");
    // The UTC calendar day this instant belongs to, stated independently.
    expect(zonedDateKey("2026-07-16T02:00:00Z", "UTC")).toBe("2026-07-16");
  });

  // All four styles are UTC-pinned, not just `short`. A style added
  // without `timeZone: "UTC"` would drift on exactly one surface.
  test.each<[DateStyle, string]>([
    ["short", "Jul 16, 2026"],
    ["long", "July 16, 2026"],
    ["full", "Thursday, July 16, 2026"],
    ["compact", "Thu, Jul 16"],
  ])("style %s is UTC-pinned regardless of the runner's zone", (style, expected) => {
    expect(formatPublishedDate("2026-07-16T02:00:00Z", style)).toBe(expected);
  });

  // P0, and the only form of this guard that bites in the runner CI
  // actually uses. The absolute-string assertions above detect a WRONG timeZone,
  // but deleting `timeZone: "UTC"` outright leaves every one of them green while
  // the process is in UTC — which it is in the container and in CI, because
  // vitest.config.mts pins no TZ. (Proven: removing the `short` formatter's
  // `timeZone` line kept all 28 tests passing.) This reads the option the
  // formatters are really constructed with, so losing the pin on ANY of the four
  // styles — the exact React #418 regression — fails in EVERY zone.
  test("all four published-date formatters are constructed with timeZone UTC", async () => {
    const built: Intl.DateTimeFormatOptions[] = [];
    const RealDateTimeFormat = Intl.DateTimeFormat;
    const Recording = function (
      locales?: Intl.LocalesArgument,
      options?: Intl.DateTimeFormatOptions,
    ) {
      built.push(options ?? {});
      return new RealDateTimeFormat(locales, options);
    } as unknown as typeof Intl.DateTimeFormat;

    const intl = Intl as { DateTimeFormat: typeof Intl.DateTimeFormat };
    intl.DateTimeFormat = Recording;
    try {
      vi.resetModules();
      await import("./dateFormat");
    } finally {
      intl.DateTimeFormat = RealDateTimeFormat;
    }

    // One per DateStyle: short, long, full, compact.
    expect(built).toHaveLength(4);
    for (const options of built) expect(options.timeZone).toBe("UTC");
  });

  // The `input instanceof Date` branch, not `new Date(string)`.
  test("accepts a Date without re-parsing it", () => {
    expect(formatPublishedDate(new Date("2026-07-15T00:00:00Z"))).toBe("Jul 15, 2026");
  });

  test("defaults to the short style", () => {
    expect(formatPublishedDate("2026-07-16T02:00:00Z")).toBe(
      formatPublishedDate("2026-07-16T02:00:00Z", "short"),
    );
  });

  // Intl throws on an invalid Date rather than printing "Invalid Date"
  // into the article header.
  test("an unparseable string throws RangeError", () => {
    expect(() => formatPublishedDate("garbage")).toThrow(RangeError);
  });
});

// U11 contrast — only meaningful outside UTC: the two clocks must disagree here,
// which is the whole reason `formatPublishedDate` exists.
describeInTz("America/New_York")("formatPublishedDate vs formatDate", () => {
  test("the UTC-pinned formatter disagrees with the local one at the boundary", () => {
    expect(formatDate("2026-07-16T02:00:00Z")).toBe("Jul 15, 2026");
    expect(formatPublishedDate("2026-07-16T02:00:00Z")).toBe("Jul 16, 2026");
  });
});

describeInTz("Asia/Tokyo")("formatPublishedDate vs formatDate", () => {
  test("the UTC-pinned formatter disagrees with the local one at the boundary", () => {
    // 2026-07-15T22:00:00Z is already July 16 in Tokyo but still July 15 in UTC.
    expect(formatDate("2026-07-15T22:00:00Z")).toBe("Jul 16, 2026");
    expect(formatPublishedDate("2026-07-15T22:00:00Z")).toBe("Jul 15, 2026");
  });
});

test("the suite reports which timezone it actually ran in", () => {
  // Not an assertion about behaviour — it makes a UTC-only CI run visible in the
  // report instead of letting the `describeInTz` blocks vanish silently.
  expect(typeof SUITE_TZ).toBe("string");
});
