/**
 * The calendar's URL slug is deliberately NOT the internal view id for the
 * list mode: the "list" slug is the `posts` view (Drafts · Scheduled ·
 * Published). Getting it crossed sends every deep link and tab click to the wrong place,
 * which is why the round-trip is pinned here rather than left to the page component.
 */
import { describe, expect, it } from "vitest";

import { readableError, scopeOf, URL_TO_VIEW, VIEW_TO_URL, type CalendarPageView } from "./types";

const VIEWS: CalendarPageView[] = ["month", "week", "day", "posts"];

describe("URL_TO_VIEW / VIEW_TO_URL", () => {
  it.each(VIEWS)("round-trips the %s view through its URL slug", (view) => {
    expect(URL_TO_VIEW[VIEW_TO_URL[view]]).toBe(view);
  });

  it("?view=list is the posts list", () => {
    expect(URL_TO_VIEW.list).toBe("posts");
    expect(VIEW_TO_URL.posts).toBe("list");
  });

  it("reads an old ?view=today link (the retired Today agenda) as the Day view, which has no slug of its own back", () => {
    expect(URL_TO_VIEW.today).toBe("day");
    expect(VIEW_TO_URL.day).toBe("day");
  });

  it("has no slug for the retired History, agenda or Your plan views (the page rewrites ?view=history)", () => {
    expect(URL_TO_VIEW.history).toBeUndefined();
    expect(URL_TO_VIEW.plan).toBeUndefined();
    expect(URL_TO_VIEW.agenda).toBeUndefined();
  });

  it("covers every view exactly once, so no tab is unreachable by URL", () => {
    expect(Object.keys(VIEW_TO_URL).sort()).toEqual([...VIEWS].sort());
    expect(Object.values(URL_TO_VIEW).sort()).toEqual([...VIEWS, "day"].sort());
    expect(new Set(Object.values(VIEW_TO_URL)).size).toBe(VIEWS.length);
  });

  it("returns undefined for an unknown slug so the caller can fall back", () => {
    expect(URL_TO_VIEW["bogus"]).toBeUndefined();
  });
});

describe("scopeOf", () => {
  it('reports "all" when no account filter is active', () => {
    expect(scopeOf(null)).toBe("all");
  });

  it("reports the connection id when one account is filtered", () => {
    expect(scopeOf("conn-1")).toBe("conn-1");
  });
});

describe("readableError", () => {
  it("uses an Error's own message", () => {
    expect(readableError(new Error("Task already done"))).toBe("Task already done");
  });

  it("passes a thrown string through", () => {
    expect(readableError("plain string")).toBe("plain string");
  });

  it.each([[{}], [null], [undefined], [42]])(
    "falls back to a generic message for %s rather than rendering [object Object]",
    (value) => {
      expect(readableError(value)).toBe("Something went wrong");
    },
  );
});
