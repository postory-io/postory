import type { FailedDelivery, Post, PublishingDelivery } from "@/types/post"
import type { ScheduledPost } from "@/types/scheduled-post"

/** The id prefix of a failed Publish now read as a row: no schedule endpoint takes it. */
const DIRECT = "direct:"

/**
 * A post's failed Publish now deliveries (`Post.failedDeliveries`, the Failed
 * tab's page) as failed delivery rows, so a list card's status, accounts and
 * day read them the way they read a failed schedule. For the
 * card's words only — never handed to an action: Retry and Dismiss are the
 * card's "Didn't reach" strip and the "failed publishes" dialog.
 */
export function directFailureRows(post: Post): ScheduledPost[] {
  return (post.failedDeliveries ?? []).map((d) => directFailureRow(post, d))
}

/**
 * A post's Publish now deliveries still going out (`Post.publishingDeliveries`),
 * as publishing rows: its card reads Publishing, and how far a thread waiting
 * between parts got, where it said Draft until the last part was out.
 */
export function directPublishingRows(post: Post): ScheduledPost[] {
  return (post.publishingDeliveries ?? []).map((d) => ({
    ...directFailureRow(post, { ...d, failedAt: d.startedAt, failureCode: null, mediaReason: null }),
    status: "publishing",
    ...(d.nextPart ? { nextPart: d.nextPart } : {}),
  }))
}

/** Whether a row is a failed Publish now read by `directFailureRows`. */
export function isDirectFailureRow(row: Pick<ScheduledPost, "id" | "status">): boolean {
  return row.id.startsWith(DIRECT) && row.status === "failed"
}

/**
 * Whether the post went out somewhere, read on a page with no Published dates:
 * a failed Publish now whose other accounts got the post (it then reads as a
 * record — no Back to Draft, no Archive).
 */
export function wentOutBesidesFailures(post: Post): boolean {
  return !!post.publishedAt || ((post.failedDeliveries?.length ?? 0) > 0 && (post.deliveredConnectionIds?.length ?? 0) > 0)
}

function directFailureRow(post: Post, d: FailedDelivery): ScheduledPost {
  return {
    id: `${DIRECT}${d.id}`,
    postId: post.id,
    socialConnectionId: d.socialConnectionId,
    userId: "",
    scheduledAt: d.failedAt,
    status: "failed",
    mode: "auto",
    retryCount: 0,
    failureCode: d.failureCode,
    mediaReason: d.mediaReason,
    publishedAt: null,
    platformPostId: null,
    platformPostUrl: null,
    nextRetryAt: null,
    cancelRequestedAt: null,
    createdAt: d.failedAt,
    updatedAt: d.failedAt,
    postContent: post.content,
    postParts: [],
    isThread: post.isThread,
    platformPostIds: [],
    publishedPartCount: d.publishedPartCount,
    postTopicTag: null,
    postCommunityId: null,
    postShareWithFollowers: false,
    postIsGhost: false,
    postMedia: [],
    postSegments: [],
    socialConnectionPlatform: d.platform,
    socialConnectionUsername: d.username,
    socialConnectionDisplayName: d.displayName,
    socialConnectionAvatarUrl: d.avatarUrl,
    createdVia: null,
    approvedDelivery: null,
  }
}
