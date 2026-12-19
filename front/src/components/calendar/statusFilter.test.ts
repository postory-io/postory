import { describe, expect, it } from "vitest";

import { archivedItem, calendarPostItem, cancelledPost, draftItem, failedPost, publishedPost } from "@/test/factories/calendar";

import { STORAGE_KEYS } from "@/lib/storageKeys";
import { seedStorage } from "@/test/fakes/storage";

import { filterByStatus, parseStatusFilter, readRememberedStatus, rememberStatus, statusClassOf, statusCounts } from "./statusFilter";

const AT = "2027-01-13T09:00:00.000Z";

describe("the status filter", () => {
  it("parses its own values and the old ones in the shared vocabulary", () => {
    expect(parseStatusFilter("failed")).toBe("failed");
    expect(parseStatusFilter("published")).toBe("published");
    // The List's old `draft`, the Calendar's old `posted`.
    expect(parseStatusFilter("draft")).toBe("drafts");
    expect(parseStatusFilter("posted")).toBe("published");
    expect(parseStatusFilter("archived")).toBe("archived");
    expect(parseStatusFilter("bogus")).toBeNull();
    expect(parseStatusFilter(null)).toBeNull();
  });

  it("keeps one memory: an old Calendar value is rewritten, an old List tab moves in once", () => {
    seedStorage({ [STORAGE_KEYS.calendarStatusFilter]: "posted" });
    expect(readRememberedStatus()).toBe("published");
    expect(localStorage.getItem(STORAGE_KEYS.calendarStatusFilter)).toBe("published");

    localStorage.clear();
    seedStorage({ [STORAGE_KEYS.postsListTab]: "draft" });
    expect(readRememberedStatus()).toBe("drafts");
    expect(localStorage.getItem(STORAGE_KEYS.calendarStatusFilter)).toBe("drafts");
    expect(localStorage.getItem(STORAGE_KEYS.postsListTab)).toBeNull();

    // Both set: the shared one wins, the old List key goes.
    seedStorage({ [STORAGE_KEYS.calendarStatusFilter]: "failed", [STORAGE_KEYS.postsListTab]: "scheduled" });
    expect(readRememberedStatus()).toBe("failed");
    expect(localStorage.getItem(STORAGE_KEYS.postsListTab)).toBeNull();
  });

  it("files every row under one filter; cancelled and skipped show under All alone", () => {
    expect(statusClassOf(draftItem())).toBe("drafts");
    expect(statusClassOf(calendarPostItem({ status: "pending" }))).toBe("scheduled");
    expect(statusClassOf(calendarPostItem({ status: "reminded" }))).toBe("scheduled");
    expect(statusClassOf(calendarPostItem({ status: "publishing" }))).toBe("scheduled");
    expect(statusClassOf(publishedPost())).toBe("published");
    expect(statusClassOf(failedPost())).toBe("failed");
    expect(statusClassOf(cancelledPost())).toBeNull();
    expect(statusClassOf(calendarPostItem({ status: "skipped" }))).toBeNull();
    // An archived post is the Archive's alone, never a draft.
    expect(statusClassOf(archivedItem())).toBe("archived");
  });

  it("All never shows the Archive's posts; the Archive shows them alone", () => {
    const items = [draftItem({ postId: "d" }), archivedItem({ postId: "a" }), publishedPost(undefined, { id: "p", postId: "p" })];
    expect(filterByStatus(items, "all").map((i) => i.postId)).toEqual(["d", "p"]);
    expect(filterByStatus(items, "archived").map((i) => i.postId)).toEqual(["a"]);
    expect(filterByStatus(items, "drafts").map((i) => i.postId)).toEqual(["d"]);
  });

  it("never remembers the Archive: the last other pick stays, and an Archive stored by hand reads All", () => {
    rememberStatus("failed");
    rememberStatus("archived");
    expect(localStorage.getItem(STORAGE_KEYS.calendarStatusFilter)).toBe("failed");
    localStorage.clear();
    seedStorage({ [STORAGE_KEYS.calendarStatusFilter]: "archived" });
    expect(readRememberedStatus()).toBe("all");
  });

  it("counts cards, not rows: a post on two accounts at one time is one", () => {
    const items = [
      calendarPostItem({ id: "a1", postId: "p1", scheduledAt: AT, socialConnectionPlatform: "x" }),
      calendarPostItem({ id: "a2", postId: "p1", scheduledAt: AT, socialConnectionPlatform: "threads" }),
      failedPost("client_error", { id: "f", postId: "p2", scheduledAt: AT }),
      publishedPost(undefined, { id: "pp", postId: "p3", scheduledAt: AT }),
      draftItem({ postId: "p4" }),
      cancelledPost({ id: "c", postId: "p5", scheduledAt: AT }),
      archivedItem({ postId: "p6" }),
    ];
    expect(statusCounts(items)).toEqual({ all: 5, scheduled: 1, drafts: 1, published: 1, failed: 1, archived: 1 });
  });

  it("keeps a group's own rows: a post failed on one account and posted on another is in both", () => {
    const items = [
      failedPost("client_error", { id: "x", postId: "p1", scheduledAt: AT }),
      publishedPost(undefined, { id: "t", postId: "p1", scheduledAt: AT, socialConnectionPlatform: "threads" }),
    ];
    expect(filterByStatus(items, "failed").map((i) => i.id)).toEqual(["x"]);
    expect(statusCounts(items)).toMatchObject({ all: 1, failed: 1, published: 1 });
  });
});
