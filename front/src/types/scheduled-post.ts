/**
 * TypeScript types for scheduled posts matching backend Pydantic schemas
 */
import type { PostMedia, ReplyTarget } from "./post"
import type { McpClientKind } from "@/types/mcpClient"
import type { PostLabel } from "@/types/postLabel"
import type { components } from "@/types/api.generated"

/** A thread part-way out (`NextPartResponse`): `published` of its `parts` are live, the next goes out `at`. */
export interface NextPart {
  published: number
  parts: number
  at: string
}

/** What a delivery the network takes over several runs is doing (`back/app/services/networks/transfer.py` `TransferStage`). */
export type DeliveryStage = "uploading" | "processing" | "daily_limit" | "account_limit"

/** A note on a delivery that went out (`back/app/services/publish/async_delivery.py` `SHOWN_NOTES`). */
export type DeliveryNote = "thumbnail_refused"

export type ScheduledPostStatus =
  | "pending"
  | "publishing"
  | "published"
  | "failed"
  | "cancelled"
  | "skipped"
  // A reminder-mode post whose time passed and whose nudge was sent. Still active
  // (publish or skip it) — reads "Reminded" and is excluded from the badge count.
  | "reminded"
  // Web-only: a `failed` row whose account got the post later (the server's
  // `superseded`) — history, never retried or re-armed.
  | "superseded"

export type ScheduledPostMode = "auto" | "reminder"

export interface ScheduledPostSegment {
  content: string
  media: PostMedia[]
}

/** One part of the copy the user approved, in send order. */
export interface ApprovedDeliveryPart {
  content: string
  /** Attachments frozen with this part. */
  mediaIds: string[]
  /** Those attachments, in order, read by id (one since removed from the draft too). */
  media?: PostMedia[]
}

/**
 * What a FROZEN delivery will actually send, whatever the draft says now.
 *
 * Only a row whose copy was approved BEFORE it was queued carries this — today
 * the MCP preview handshake. The publisher sends this snapshot and ignores the
 * live draft, so anywhere we show "what goes out" we must show this and not
 * `postContent` / `postParts`, which stay the editable draft.
 *
 * `null` on every web-created row: there the draft IS what goes out.
 */
export interface ApprovedDelivery {
  /** When the user approved it; its presence is the "frozen" flag. */
  confirmedAt: string
  parts: ApprovedDeliveryPart[]
  /** Part 1's text. */
  content: string | null
  isThread: boolean
  topicTag: string | null
  communityId: string | null
  shareWithFollowers: boolean
  isGhost: boolean
  /** The row's `createdVia` — "mcp" today. */
  source: string | null
  /**
   * Who approved it: an AI app (label: its registered name) or an API key
   * (label: the key's name). Null when it can no longer be resolved.
   */
  clientKind: McpClientKind | null
  clientLabel: string | null
}

export interface ScheduledPost {
  id: string
  postId: string
  socialConnectionId: string
  userId: string
  scheduledAt: string
  status: ScheduledPostStatus
  mode: ScheduledPostMode
  retryCount: number
  /** Why a failed row failed (`back/app/services/publish_failure_codes.py`); never the raw error. */
  failureCode: string | null
  /** Why the platform refused the media, beside `client_error`; null when unknown. */
  mediaReason: string | null
  publishedAt: string | null
  platformPostId: string | null
  platformPostUrl: string | null
  nextRetryAt: string | null
  /** Set when cancellation was requested after platform publishing had begun. */
  cancelRequestedAt: string | null
  createdAt: string
  updatedAt: string
  // Joined fields
  postContent: string | null
  /** All ordered parts; single posts have 1 entry. */
  postParts: string[]
  isThread: boolean
  platformPostIds: string[]
  publishedPartCount: number
  postTopicTag: string | null
  postCommunityId: string | null
  postShareWithFollowers: boolean
  postIsGhost: boolean
  postMedia: PostMedia[]
  /** Full per-part structure for threads (part 1 first); empty for single posts. */
  postSegments: ScheduledPostSegment[]
  socialConnectionPlatform: string | null
  socialConnectionUsername: string | null
  /** The account's name: its label where it has no @handle (a Telegram chat). */
  socialConnectionDisplayName?: string | null
  socialConnectionAvatarUrl: string | null
  /** Write provenance: web | chat | duplicate | session | mcp. */
  createdVia: string | null
  /** The frozen copy + audience this row sends, or null when the draft is live. */
  approvedDelivery: ApprovedDelivery | null
  /**
   * The reply on X this delivery answers, when its post has one. Absent for
   * every ordinary delivery, so nothing downstream sees a new `replyTo: null`.
   */
  replyTo?: ReplyTarget | null
  /**
   * Calendar facts, each present only when it says something,
   * like `replyTo`: the post's labels, that the delivery was deleted from its
   * platform, the series a repeating origin runs, and who an agent row came from.
   */
  labels?: PostLabel[]
  platformDeleted?: boolean
  /** A TikTok upload delivered to the creator's TikTok inbox (published, no link): "Sent to your TikTok inbox". */
  tiktokInbox?: boolean
  /** A `publishing` upload the network takes over several runs: what it waits on ("Uploading to YouTube…"). */
  deliveryStage?: DeliveryStage
  /** A `publishing` thread part-way out, its next part waiting for its delay; on a `published` post, the comment added to it. */
  nextPart?: NextPart
  /** A published delivery's note for its owner: YouTube kept the video but refused its cover. */
  deliveryNote?: DeliveryNote
  /** A TikTok photo delivery's cover photo (a `postMedia` id; the media keep the delivered order). */
  photoCoverMediaId?: string
  videoCoverTimestampMs?: number
  repeatInterval?: string | null
  repeatUntil?: string | null
  clientKind?: McpClientKind | null
  clientLabel?: string | null
  /** Who wrote the post, which a card names; `createdVia` and the client above say who scheduled it. Absent on a post from before it was kept. */
  postAuthor?: { createdVia: string; clientKind: McpClientKind | null; clientLabel: string | null }
  /** The kind of post it sends where its network has several (catalog `post_types`). */
  postType?: string
  /** The post's latest client review; absent when none was asked. */
  clientReview?: components["schemas"]["ClientReviewSummary"]
}

export interface ScheduledPostsListResponse {
  scheduledPosts: ScheduledPost[]
  total: number
}

/** Scheduled-tab badge counts (server-side, over posts still in Scheduled). */
export interface ScheduledCounts {
  pending: number
  publishing: number
  reminded: number
  failed: number
  /** Distinct posts behind those rows. */
  posts: number
  /** Distinct posts with a delivery still to go out (a fired reminder too): the list's Scheduled tab count. */
  waitingPosts: number
  /** Distinct posts with a live failed row: the list's Failed tab count. */
  failedPosts: number
}

export interface ScheduleEntry {
  socialConnectionId: string
  scheduledAt: string // ISO 8601 UTC
}

export interface CreateScheduledPostsRequest {
  postId: string
  entries: ScheduleEntry[]
}

export interface UpdateScheduledPostRequest {
  scheduledAt?: string
  // "published" = user manually posted a reminder; the BE records it without
  // dispatching to the platform.
  status?: "cancelled" | "skipped" | "published"
  mode?: ScheduledPostMode
  /**
   * With `status: "cancelled"` only: once no other delivery of the post is
   * queued or out, the post goes back to Drafts. The chip's "Cancel send" on an
   * AI app's approved delivery sends it.
   */
  returnToDraft?: boolean
  /** The caller's read, checked under the row's lock before any branch: 409 `delivery_changed` unless it still holds (every calendar move, Retry, Undo). */
  expectStatus?: ScheduledPostStatus
  expectScheduledAt?: string
  /** A time-only gesture: 409 `approved_copy_review` rather than release the copy approved in an AI app. */
  keepApprovedCopy?: boolean
}

export interface DeliveryPlanCreateEntry extends ScheduleEntry {
  mode: ScheduledPostMode
}

export interface DeliveryPlanUpdateEntry {
  scheduledPostId: string
  scheduledAt?: string
  mode?: ScheduledPostMode
  /** The caller's read of this row: one that no longer holds refuses the whole plan (409 `delivery_changed`). */
  expectStatus?: ScheduledPostStatus
  expectScheduledAt?: string
}

/** The caller's read of a row it removes (an id in `removeIds`): one that no longer holds refuses the whole plan (409 `delivery_changed`). */
export interface DeliveryPlanRemoveExpectation {
  scheduledPostId: string
  expectStatus?: ScheduledPostStatus
  expectScheduledAt?: string
}

export interface UpdateDeliveryPlanRequest {
  create: DeliveryPlanCreateEntry[]
  update: DeliveryPlanUpdateEntry[]
  /** What the plan removes; alone it removes with no precondition (the calendar). */
  removeIds: string[]
  expectRemoved?: DeliveryPlanRemoveExpectation[]
  source?: string
  /** A time-only gesture: 409 `approved_copy_review` rather than release the copy approved in an AI app. */
  keepApprovedCopy?: boolean
  /** The updated rows are every one of the post's at their time: 409 `delivery_changed` when another live one is there. */
  expectWholeGroup?: boolean
}

export interface DeliveryPlanMutationResult {
  scheduledPosts: ScheduledPost[]
  removedIds: string[]
  /** Explicit times that break the account's posting pace — saved anyway. */
  paceWarnings?: PaceWarning[]
}

/**
 * The web is warned (never refused) when an explicit time breaks an account's
 * posting pace (`schedule_when.pace_warning`); `nextAllowedAt` passes it.
 */
export interface PaceWarning {
  socialConnectionId: string
  scheduledAt: string
  code: "posting_too_often" | "daily_post_limit" | "duplicate_content"
  nextAllowedAt: string
}

/** One account and when: a time, or the account's next free posting slot. */
export type DeliveryWhen =
  | { socialConnectionId: string; scheduledAt: string; when?: undefined }
  | { socialConnectionId: string; when: "next_slot"; scheduledAt?: undefined }

export interface CancelScheduledPostResult {
  scheduledPost: ScheduledPost
  /** `requested` means publishing was already in flight and may still complete. */
  outcome: "cancelled" | "requested"
  detail?: string
}
