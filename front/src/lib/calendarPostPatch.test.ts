/**
 * "Move to Drafts" is post-wide: the server drops every non-published delivery
 * of the post, on every account. Patching only the clicked card left the sibling
 * accounts' cards on screen, so the user watched a card they never touched
 * disappear seconds later on another day, when the refetch landed.
 */
import { describe, expect, it } from "vitest";

import { calendarPostItem } from "@/test/factories/calendar";
import type { CalendarPostItem } from "@/types/calendar";

import { applyClientReview, applyPostPatch } from "./calendarPostPatch";

const POST = "post-1";

function feed(): CalendarPostItem[] {
  return [
    calendarPostItem({ id: "row-x", postId: POST }),
    calendarPostItem({ id: "row-threads", postId: POST, date: "2026-07-16" }),
    calendarPostItem({ id: "row-other", postId: "post-2" }),
  ];
}

describe("applyPostPatch", () => {
  it("removes every card of the post when the whole post moved", () => {
    const next = applyPostPatch(feed(), {
      id: "row-x",
      postId: POST,
      removed: true,
    });

    expect(next.map((it) => it.type === "post" && it.id)).toEqual(["row-other"]);
  });

  it("still removes just the clicked row when only that row went", () => {
    const next = applyPostPatch(feed(), { id: "row-x", removed: true });

    expect(next.map((it) => it.type === "post" && it.id)).toEqual([
      "row-threads",
      "row-other",
    ]);
  });

  it("repaints a status change on the clicked row only", () => {
    const next = applyPostPatch(feed(), { id: "row-x", status: "cancelled" });

    expect(next.map((it) => it.type === "post" && it.status)).toEqual([
      "cancelled",
      "pending",
      "pending",
    ]);
  });

  it("keeps the same array when the patch is about a row it does not hold", () => {
    const items = feed();
    expect(applyPostPatch(items, { id: "unknown", postId: POST, removed: true })).toBe(
      items,
    );
    expect(applyPostPatch(items, undefined)).toBe(items);
  });
});

describe("applyClientReview", () => {
  const waiting = { status: "waiting" as const, changed_since: false, decided_at: null };

  it("puts the post's new review on every card of that post, and no other", () => {
    const next = applyClientReview(feed(), POST, waiting);
    expect(next.filter((it) => it.postId === POST).map((it) => it.clientReview)).toEqual([waiting, waiting]);
    expect(next.find((it) => it.id === "row-other")?.clientReview).toBeUndefined();
  });

  it("drops the review when the request is gone", () => {
    const withReview = applyClientReview(feed(), POST, waiting);
    const next = applyClientReview(withReview, POST, null);
    expect(next.some((it) => "clientReview" in it)).toBe(false);
  });

  it("returns the same array when no card is the post's", () => {
    const items = feed();
    expect(applyClientReview(items, "post-9", waiting)).toBe(items);
  });
});
