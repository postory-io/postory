import { describe, expect, test } from "vitest";

import { calendarPostItem, draftItem } from "@/test/factories/calendar";
import type { CalendarPostItem } from "@/types/calendar";

import {
  byTimeOfDay,
  groupCalendarItems,
  hasAccountVariants,
  rowsOf,
  worstStatus,
} from "./calendarGroups";

const AT = "2026-07-15T13:00:00Z";

function row(platform: string, o: Partial<CalendarPostItem> = {}): CalendarPostItem {
  return calendarPostItem({
    postId: "p1",
    scheduledAt: AT,
    socialConnectionPlatform: platform,
    socialConnectionUsername: `${platform}-user`,
    ...o,
  });
}

describe("groupCalendarItems", () => {
  test("rows of one post at one time become one item carrying every row", () => {
    const rows = [row("bluesky"), row("x"), row("threads")];
    const out = groupCalendarItems(rows);
    expect(out).toHaveLength(1);
    expect(out[0].rows?.map((r) => r.socialConnectionPlatform)).toEqual(["x", "threads", "bluesky"]);
    // The item's own fields are the first account's.
    expect(out[0].id).toBe(out[0].rows![0].id);
  });

  test("the same post at another time stays its own card", () => {
    const out = groupCalendarItems([row("x"), row("bluesky", { scheduledAt: "2026-07-15T14:30:00Z" })]);
    expect(out).toHaveLength(2);
    expect(out.every((it) => it.rows === undefined)).toBe(true);
  });

  test("the same instant written two ways is one time", () => {
    const out = groupCalendarItems([row("x"), row("threads", { scheduledAt: "2026-07-15T13:00:00.000+00:00" })]);
    expect(out).toHaveLength(1);
  });

  test("accounts of one plan that went out minutes apart stay one card, beside one that failed", () => {
    const out = groupCalendarItems([
      row("x", { status: "published", publishedAt: "2026-07-15T13:00:20Z" }),
      row("instagram", { status: "published", publishedAt: "2026-07-15T13:12:00Z" }),
      row("threads", { status: "failed" }),
    ]);
    expect(out).toHaveLength(1);
    expect(out[0].status).toBe("failed");
  });

  test("a row that went out on another day than planned leaves its group, the plan kept", () => {
    const early = row("x", { status: "published", publishedAt: "2026-07-12T09:05:00Z", date: "2026-07-12", startTime: "09:05:00" });
    const out = groupCalendarItems([early, row("threads"), row("bluesky")]);
    expect(out.map((it) => it.rows?.length ?? 1)).toEqual([1, 2]);
    expect(out[0]).toMatchObject({ date: "2026-07-12", scheduledAt: AT });
  });

  test("a send that crossed the local midnight sits on its own day", () => {
    const plan = new Date(2026, 6, 15, 23, 59).toISOString();
    const same = row("x", { scheduledAt: plan, status: "published", publishedAt: new Date(2026, 6, 15, 23, 59, 20).toISOString() });
    const next = row("threads", { scheduledAt: plan, status: "published", publishedAt: new Date(2026, 6, 16, 0, 1).toISOString() });
    expect(groupCalendarItems([same, next])).toHaveLength(2);
  });

  test("another post at the same time stays apart", () => {
    expect(groupCalendarItems([row("x"), row("threads", { postId: "p2" })])).toHaveLength(2);
  });

  test("a lone row is returned untouched, and drafts never merge", () => {
    const single = row("x");
    const d1 = draftItem({ postId: "d" });
    const d2 = draftItem({ postId: "d", id: "draft:d-2" });
    const out = groupCalendarItems([single, d1, d2]);
    expect(out[0]).toBe(single);
    expect(out.slice(1)).toEqual([d1, d2]);
  });

  test("a group sits where its first row was", () => {
    const other = calendarPostItem({ postId: "p2" });
    const out = groupCalendarItems([row("x"), other, row("threads")]);
    expect(out.map((it) => it.postId)).toEqual(["p1", "p2"]);
  });
});

describe("worst status", () => {
  test.each([
    [["published", "failed", "pending"], "failed"],
    [["published", "publishing"], "publishing"],
    [["published", "pending"], "pending"],
    [["published", "reminded"], "reminded"],
    [["published", "cancelled"], "published"],
    [["cancelled", "cancelled"], "cancelled"],
    [["cancelled", "skipped"], "skipped"],
    // A failure the account got later is no failure.
    [["superseded", "published"], "published"],
    [["superseded", "cancelled"], "superseded"],
  ] as const)("%j reads %s", (statuses, expected) => {
    expect(worstStatus([...statuses])).toBe(expected);
  });

  test("a group takes the mode of the row its status came from", () => {
    const out = groupCalendarItems([
      row("x", { status: "published" }),
      row("threads", { status: "pending", mode: "reminder" }),
    ]);
    expect(out[0]).toMatchObject({ status: "pending", mode: "reminder" });
  });

  test("why it failed comes from the failed row, and Deleted only when every copy is", () => {
    const deletedX = row("x", { status: "published", platformDeleted: true, failureCode: null });
    const failedThreads = row("threads", { status: "failed", failureCode: "rate_limited", mediaReason: null });
    const [g] = groupCalendarItems([deletedX, failedThreads]);
    expect(g).toMatchObject({ status: "failed", failureCode: "rate_limited", platformDeleted: false });

    const [all] = groupCalendarItems([deletedX, row("bluesky", { status: "published", platformDeleted: true })]);
    expect(all.platformDeleted).toBe(true);
  });
});

describe("helpers", () => {
  test("rowsOf is a group's rows, else the item", () => {
    const single = row("x");
    expect(rowsOf(single)).toEqual([single]);
    expect(rowsOf(groupCalendarItems([row("x"), row("threads")])[0])).toHaveLength(2);
  });

  test("an account with its own copy is a variant", () => {
    const same = groupCalendarItems([row("x"), row("threads")])[0];
    const variant = groupCalendarItems([row("x"), row("bluesky", { contentPreview: "its own copy" })])[0];
    expect(hasAccountVariants(same)).toBe(false);
    expect(hasAccountVariants(variant)).toBe(true);
  });

  test("part 1 of a thread on a one-part network is no variant; another thread shape is", () => {
    const partOne = groupCalendarItems([row("x", { partCount: 3 }), row("linkedin")])[0];
    const shorter = groupCalendarItems([row("x", { partCount: 3 }), row("threads", { partCount: 2 })])[0];
    expect(hasAccountVariants(partOne)).toBe(false);
    expect(hasAccountVariants(shorter)).toBe(true);
  });

  test("cards sort by time of day", () => {
    const late = row("x", { startTime: "18:00:00", postId: "a" });
    const early = row("x", { startTime: "08:30:00", postId: "b" });
    expect([late, early].sort(byTimeOfDay)).toEqual([early, late]);
  });
});
