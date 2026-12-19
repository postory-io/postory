/**
 * Scheduled-post factories (FE domain shape).
 *
 * Every timestamp goes through `backendIso` so fixtures reproduce the wire
 * format (`2026-07-22T10:00:00Z`, no milliseconds). Using `Date#toISOString()`
 * here would emit `.000Z` — a shape the backend never sends — and silently mask
 * any parsing bug on the real format.
 */
import type {
  ScheduledPost,
  ScheduledPostMode,
  ScheduledPostSegment,
  ScheduledPostStatus,
} from "@/types/scheduled-post";

import { backendIso, AT_DATE } from "../support/time";
import { uuid } from "../support/ids";

export function makeScheduledPost(overrides: Partial<ScheduledPost> = {}): ScheduledPost {
  return {
    id: uuid(),
    postId: uuid(),
    socialConnectionId: uuid(),
    userId: uuid(),
    scheduledAt: backendIso(AT_DATE),
    status: "pending" as ScheduledPostStatus,
    mode: "auto" as ScheduledPostMode,
    retryCount: 0,
    failureCode: null,
    mediaReason: null,
    publishedAt: null,
    platformPostId: null,
    platformPostUrl: null,
    nextRetryAt: null,
    cancelRequestedAt: null,
    createdAt: backendIso(AT_DATE),
    updatedAt: backendIso(AT_DATE),
    postContent: "hello world",
    postParts: ["hello world"],
    isThread: false,
    platformPostIds: [],
    publishedPartCount: 0,
    postTopicTag: null,
    postCommunityId: null,
    postShareWithFollowers: true,
    postIsGhost: false,
    postMedia: [],
    postSegments: [],
    socialConnectionPlatform: "x",
    socialConnectionUsername: "tester",
    socialConnectionAvatarUrl: null,
    createdVia: null,
    approvedDelivery: null,
    ...overrides,
  };
}

/** §28 spells it `makeScheduledRow`. Same builder. */
export const makeScheduledRow = makeScheduledPost;
export const scheduledPostFixture = makeScheduledPost;

export const publishingScheduledPost = (o: Partial<ScheduledPost> = {}) =>
  makeScheduledPost({ status: "publishing", ...o });

export const publishedScheduledPost = (o: Partial<ScheduledPost> = {}) =>
  makeScheduledPost({
    status: "published",
    publishedAt: backendIso(AT_DATE),
    platformPostId: "1234567890",
    platformPostUrl: "https://x.com/tester/status/1234567890",
    ...o,
  });

export const failedScheduledPost = (
  failureCode: string | null = "client_error",
  o: Partial<ScheduledPost> = {},
) => makeScheduledPost({ status: "failed", failureCode, retryCount: 3, ...o });

/** A failure that is still inside the retry window — renders "Retrying". */
export const retryingScheduledPost = (o: Partial<ScheduledPost> = {}) =>
  makeScheduledPost({
    status: "pending",
    retryCount: 1,
    failureCode: null,
    mediaReason: null,
    nextRetryAt: backendIso(new Date(AT_DATE.getTime() + 5 * 60_000)),
    ...o,
  });

export const cancelledScheduledPost = (o: Partial<ScheduledPost> = {}) =>
  makeScheduledPost({ status: "cancelled", ...o });

/** Cancel requested after the platform call started — may still land. */
export const cancelRequestedScheduledPost = (o: Partial<ScheduledPost> = {}) =>
  makeScheduledPost({
    status: "publishing",
    cancelRequestedAt: backendIso(AT_DATE),
    ...o,
  });

/** Reminder mode whose time passed and whose nudge was sent. Still actionable. */
export const remindedScheduledPost = (o: Partial<ScheduledPost> = {}) =>
  makeScheduledPost({ mode: "reminder", status: "reminded", ...o });

export const reminderScheduledPost = (o: Partial<ScheduledPost> = {}) =>
  makeScheduledPost({ mode: "reminder", ...o });

export function makeScheduledSegment(
  overrides: Partial<ScheduledPostSegment> = {},
): ScheduledPostSegment {
  return { content: "part", media: [], ...overrides };
}

/** A thread delivery: `postParts` and `postSegments` must agree part-for-part. */
export function makeThreadScheduledPost(
  parts: string[] = ["part one", "part two"],
  overrides: Partial<ScheduledPost> = {},
): ScheduledPost {
  return makeScheduledPost({
    isThread: true,
    postContent: parts[0] ?? null,
    postParts: parts,
    postSegments: parts.map((content) => makeScheduledSegment({ content })),
    ...overrides,
  });
}
