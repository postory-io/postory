/**
 * A draft on the calendar carries where it is headed.
 *
 * Checking two accounts in the composer never sets a second primary connection,
 * so a draft written for X + Threads rendered as a single-account card — or, when
 * no primary was ever set, as "No account" with its Publish action gone. The
 * targets are recoverable from the post itself: where it already went, plus every
 * account the composer wrote a version for, plus the primary.
 */
import { afterEach, describe, expect, it } from "vitest";

import { setNetworksCatalog } from "@/lib/networkLimits";
import { networksCatalog } from "@/test/factories/networks";
import { makePost, makePostMedia } from "@/test/factories/posts";

import { makeScheduledPost } from "@/test/factories/scheduling";
import type { ScheduledPost } from "@/types/scheduled-post";

import { type DirectPublication, directFailureToTimelineItem, directPublicationToTimelineItem, draftPostToTimelineItem, draftTargetIds, scheduledPostToTimelineItem } from "./calendarTimelineItems";

const targetsOf = (post: Parameters<typeof draftPostToTimelineItem>[0]) =>
  draftTargetIds(draftPostToTimelineItem(post)).sort();

describe("draft delivery targets", () => {
  it("counts every account with its own version, primary or not", () => {
    const post = makePost({
      socialConnectionId: "conn-x",
      perConnectionSettings: {
        "conn-x": { contentOverride: "for X" },
        "conn-threads": { contentOverride: "for Threads" },
      },
    });

    expect(targetsOf(post)).toEqual(["conn-threads", "conn-x"]);
  });

  it("counts a multipart version too", () => {
    const post = makePost({
      socialConnectionId: null,
      perConnectionSettings: {
        "conn-threads": { partsOverride: ["hook", "part two"] },
        "conn-x": { partsOverride: ["hook for X"] },
      },
    });

    expect(targetsOf(post)).toEqual(["conn-threads", "conn-x"]);
  });

  it("ignores a settings entry that carries no version", () => {
    const post = makePost({
      socialConnectionId: "conn-x",
      perConnectionSettings: {
        "conn-x": { contentOverride: null },
        // Platform settings only — this account is not a delivery target.
        "conn-threads": { contentOverride: null, topicTag: "growth" },
      },
    });

    expect(targetsOf(post)).toEqual(["conn-x"]);
  });

  it("keeps accounts the post already went out to", () => {
    const post = makePost({
      socialConnectionId: null,
      deliveredConnectionIds: ["conn-a", "conn-b"],
    });

    expect(targetsOf(post)).toEqual(["conn-a", "conn-b"]);
  });

  it("counts the accounts an AI app marked as targets", () => {
    const post = makePost({
      socialConnectionId: "conn-x",
      perConnectionSettings: {
        "conn-threads": { target: true },
        "conn-bsky": { target: true },
        "conn-other": { target: false, topicTag: "growth" },
      },
    });

    expect(targetsOf(post)).toEqual(["conn-bsky", "conn-threads", "conn-x"]);
  });

  it("reports no target for a plain single-account draft", () => {
    const post = makePost({ socialConnectionId: "conn-x", deliveredConnectionIds: [] });

    expect(targetsOf(post)).toEqual(["conn-x"]);
  });
});

/**
 * S7-T12: an Instagram draft with no post type chosen reads
 * what part 1's media make it (the catalog's `auto_post_types`), as the
 * composer and the server do — two photos a Carousel, never the first type.
 */
describe("draft post type on the calendar", () => {
  afterEach(() => setNetworksCatalog(networksCatalog()));

  const instagramDraft = (mediaCount: number, postType?: string) =>
    makePost({
      socialConnectionId: "conn-ig",
      socialConnectionPlatform: "instagram",
      media: Array.from({ length: mediaCount }, (_, i) => makePostMedia({ id: `m${i}` })),
      perConnectionSettings: postType ? { "conn-ig": { networkSettings: { post_type: postType } } } : {},
    });

  it("an untyped draft follows part 1's media; a chosen type stays", () => {
    setNetworksCatalog(networksCatalog());
    expect(draftPostToTimelineItem(instagramDraft(2)).postType).toBe("carousel");
    expect(draftPostToTimelineItem(instagramDraft(1)).postType).toBe("post");
    expect(draftPostToTimelineItem(instagramDraft(0)).postType).toBe("post");
    expect(draftPostToTimelineItem(instagramDraft(2, "post")).postType).toBe("post");
    expect(draftPostToTimelineItem(instagramDraft(1, "reel")).postType).toBe("reel");
  });
});

describe("directPublicationToTimelineItem — a Publish now thread stopped part-way", () => {
  const direct = (over: Partial<DirectPublication> = {}): DirectPublication => ({
    id: "t1", post_id: "p1", social_connection_id: "c1", social_connection_platform: "x",
    social_connection_username: "alice", social_connection_avatar_url: null, delivered_at: "2026-11-21T10:00:00Z",
    content: "1/3", is_thread: true, part_count: 3, published_part_count: 3, platform_post_url: null, has_platform_ids: true,
    platform_deleted: false, preview_media: null, created_via: "mcp", labels: [], ...over,
  });

  it("carries the delivery's code and part count, so the card can say it stopped", () => {
    const item = directPublicationToTimelineItem(direct({ published_part_count: 1, failure_code: "ai_app_not_authorized" }));
    expect(item).toMatchObject({ status: "published", delivery: "direct", failureCode: "ai_app_not_authorized", publishedPartCount: 1 });
  });

  it("leaves a whole delivery without a code", () => {
    expect(directPublicationToTimelineItem(direct()).failureCode).toBeNull();
    expect(directPublicationToTimelineItem(direct({ failure_code: null })).failureCode).toBeNull();
  });
  // The card's "N parts" chip reads the planned count, as a scheduled thread's does.
  it("carries a thread's planned parts for the card's chip, and none on a single post", () => {
    expect(directPublicationToTimelineItem(direct({ part_count: 3, published_part_count: 1 })).partCount).toBe(3);
    expect(directPublicationToTimelineItem(direct({ is_thread: false, part_count: 1 }))).not.toHaveProperty("partCount");
    expect(directPublicationToTimelineItem(direct({ part_count: undefined }))).not.toHaveProperty("partCount");
  });
});

describe("scheduledPostToTimelineItem — a TikTok photo delivery", () => {
  const photos = [makePostMedia({ id: "first", publicUrl: "https://cdn/first.jpg" }), makePostMedia({ id: "second", publicUrl: "https://cdn/second.jpg" })];
  const row = (o: Partial<ScheduledPost> = {}) => makeScheduledPost({
    status: "published",
    // The draft keeps its older order; the delivery sent the creator's.
    postMedia: [photos[1], photos[0]],
    approvedDelivery: {
      confirmedAt: "2026-11-22T21:30:00Z", parts: [{ content: "two photos", mediaIds: ["first", "second"], media: photos }],
      content: "two photos", isThread: false, topicTag: null, isGhost: false, communityId: null, shareWithFollowers: true,
      source: "web", clientKind: null, clientLabel: null,
    } as ScheduledPost["approvedDelivery"],
    photoCoverMediaId: "second",
    ...o,
  });

  it("keeps the delivered order and marks the cover where it sits", () => {
    const item = scheduledPostToTimelineItem(row());
    expect(item.media?.map((m) => m.url)).toEqual(["https://cdn/first.jpg", "https://cdn/second.jpg"]);
    expect(item.media?.map((m) => m.cover ?? false)).toEqual([false, true]);
  });

  it("carries the inbox receipt of a delivered upload", () => {
    expect(scheduledPostToTimelineItem(row({ tiktokInbox: true })).tiktokInbox).toBe(true);
    expect(scheduledPostToTimelineItem(row()).tiktokInbox).toBeUndefined();
  });
});

describe("a failed Publish now on the calendar", () => {
  it("is a Failed card on the account it missed, at its attempt, no schedule action", async () => {
    const { postScheduleEligibility } = await import("@/components/calendar/cards/postScheduleEligibility");
    const post = makePost({ id: "p1", content: "three networks", status: "archived" });
    const item = directFailureToTimelineItem(post, {
      id: "task-1", socialConnectionId: "conn-threads", platform: "threads", username: "me", displayName: null,
      avatarUrl: null, failedAt: "2026-12-04T06:43:00Z", failureCode: "client_error", mediaReason: null,
      publishedPartCount: 0,
    });
    expect(item).toMatchObject({
      id: "direct:task-1", postId: "p1", status: "failed", delivery: "direct", scheduledAt: "2026-12-04T06:43:00Z",
      socialConnectionId: "conn-threads", failureCode: "client_error", contentPreview: "three networks",
    });
    expect(item.postStatus).toBeUndefined();
    const can = postScheduleEligibility({ item });
    expect(can.canRetry).toBe(true);
    expect([can.canCancel, can.canReschedule, can.canRemove]).toEqual([false, false, false]);
  });

  it("shows a draft that reached no account once on All: its Failed card, the draft under Drafts", async () => {
    const { filterByStatus } = await import("@/components/calendar/statusFilter");
    const failure = {
      id: "task-2", socialConnectionId: "conn-x", platform: "x", username: "me", displayName: null,
      avatarUrl: null, failedAt: "2026-12-04T06:43:00Z", failureCode: "client_error", mediaReason: null,
      publishedPartCount: 0,
    };
    const post = makePost({ id: "p2", content: "all failed", status: "draft", failedDeliveries: [failure] });
    const draft = draftPostToTimelineItem(post);
    const failed = directFailureToTimelineItem(post, failure);
    expect(draft.draftFailed).toBe(true);
    expect(filterByStatus([draft, failed], "all").map((i) => i.id)).toEqual(["direct:task-2"]);
    expect(filterByStatus([draft, failed], "drafts").map((i) => i.id)).toEqual(["draft:p2"]);
    expect(filterByStatus([draft, failed], "failed").map((i) => i.id)).toEqual(["direct:task-2"]);
    // Dismissed or retried: the draft page carries no failure and the draft is back on All.
    const back = draftPostToTimelineItem(makePost({ id: "p2", content: "all failed", status: "draft" }));
    expect(back.draftFailed).toBeUndefined();
    expect(filterByStatus([back], "all").map((i) => i.id)).toEqual(["draft:p2"]);
  });
});
