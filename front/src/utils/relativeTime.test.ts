/**
 * `formatRelativeTime` labels every timestamp in the notification list, the chat
 * session list and the connector cards. It has five branches with sharp boundaries,
 * and each boundary is a `<` — one flipped comparison turns "1m ago" into
 * "Just now" for a whole minute of every message.
 *
 * The clock is frozen; the last branch falls through to a locale date, which is
 * rendered in the LOCAL zone, so it is asserted against the same Date rather than a
 * hardcoded string.
 */
import { afterEach, describe, expect, test, vi } from "vitest";

import { formatRelativeTime } from "./relativeTime";

const NOW = new Date("2026-07-15T10:30:00Z");

function freeze() {
  vi.useFakeTimers();
  vi.setSystemTime(NOW);
}

/** An ISO timestamp `seconds` before the frozen now. */
function ago(seconds: number): string {
  return new Date(NOW.getTime() - seconds * 1000).toISOString();
}

afterEach(() => {
  vi.useRealTimers();
});

describe("formatRelativeTime", () => {
  // The labels users actually see, one per branch.
  test.each([
    [30, "Just now"],
    [5 * 60, "5m ago"],
    [3 * 3600, "3h ago"],
    [2 * 86400, "2d ago"],
    [10 * 86400, "1w ago"],
  ])("%i seconds ago reads as %s", (seconds, expected) => {
    freeze();
    expect(formatRelativeTime(ago(seconds))).toBe(expected);
  });

  // Every boundary, both sides. These are the `<` comparisons; a `<=` here
  // shifts an entire bucket.
  test.each([
    [59, "Just now"],
    [60, "1m ago"],
    [59 * 60, "59m ago"],
    [3600, "1h ago"],
    [23 * 3600, "23h ago"],
    [86400, "1d ago"],
    [6 * 86400, "6d ago"],
    [7 * 86400, "1w ago"],
    [29 * 86400, "4w ago"],
  ])("the boundary at %i seconds reads as %s", (seconds, expected) => {
    freeze();
    expect(formatRelativeTime(ago(seconds))).toBe(expected);
  });

  // 30 days is where relative time stops and an absolute date starts. The date is
  // rendered in the viewer's local zone, so it is compared to the same instant
  // rather than to a hardcoded day.
  test("at 30 days it falls through to a short absolute date", () => {
    freeze();
    const iso = ago(30 * 86400);
    const expected = new Date(iso).toLocaleDateString("en-US", {
      month: "short",
      day: "numeric",
    });
    expect(formatRelativeTime(iso)).toBe(expected);
    expect(formatRelativeTime(iso)).toMatch(/^[A-Z][a-z]{2} \d{1,2}$/);
  });

  // Clock skew between server and browser produces future timestamps. The
  // function has no guard, so they read as "Just now". Pinned, not endorsed.
  test("a future timestamp reads as 'Just now' — there is no guard", () => {
    freeze();
    expect(formatRelativeTime(new Date(NOW.getTime() + 60_000).toISOString())).toBe("Just now");
  });

  // An unparseable value makes every NaN comparison false, so it falls all
  // the way through to `toLocaleDateString`, which prints "Invalid Date". It does
  // NOT throw, which is why a bad timestamp never takes a list down.
  test("an unparseable string renders 'Invalid Date' instead of throwing", () => {
    freeze();
    expect(formatRelativeTime("not-a-date")).toBe("Invalid Date");
  });
});
