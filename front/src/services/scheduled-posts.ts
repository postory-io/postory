/**
 * Scheduled posts API service for managing post scheduling
 */
import { apiRequest, openTikTokPreview } from "./api"
import { videoFacts } from "@/lib/mediaTypes"
import { announceScheduledPosts } from "@/lib/calendarFeedEvents"
import type {
  ApprovedDelivery,
  DeliveryNote,
  DeliveryStage, NextPart,
  ScheduledPost,
  ScheduledPostStatus,
  ScheduledPostMode,
  ScheduledPostsListResponse,
  ScheduledCounts,
  ScheduleEntry,
  UpdateScheduledPostRequest,
  UpdateDeliveryPlanRequest,
  DeliveryPlanMutationResult,
  CancelScheduledPostResult,
  DeliveryWhen,
  PaceWarning,
} from "@/types/scheduled-post"
import type { MediaKind, PostMedia } from "@/types/post"
import type { McpClientKind } from "@/types/mcpClient"
import type { PostLabel } from "@/types/postLabel"
import type { components } from "@/types/api.generated"

interface BackendPostMedia {
  id: string
  public_url: string
  media_type: MediaKind
  mime_type: string
  file_size: number
  file_name: string
  status: "pending" | "uploaded" | "removed"
  /** Only on the app's own read of one delivery: "retention" for a file the media settings removed. */
  removed_reason?: string | null
  position: number
  uploaded_at: string | null
  expires_at: string | null
  duration_seconds?: number | null
  width?: number | null
  height?: number | null
  frame_rate?: number | null
}

interface BackendApprovedDelivery {
  confirmed_at: string
  parts?: { content: string; media_ids?: string[]; media?: BackendPostMedia[] }[]
  content?: string | null
  is_thread?: boolean
  topic_tag?: string | null
  community_id?: string | null
  share_with_followers?: boolean
  is_ghost?: boolean
  source?: string | null
  client_kind?: McpClientKind | null
  client_label?: string | null
}

export interface BackendScheduledPost {
  id: string
  post_id: string
  social_connection_id: string
  user_id: string
  scheduled_at: string
  status: string
  mode: ScheduledPostMode
  retry_count: number
  failure_code?: string | null
  media_reason?: string | null
  published_at: string | null
  platform_post_id: string | null
  platform_post_url: string | null
  next_retry_at: string | null
  cancel_requested_at: string | null
  created_at: string
  updated_at: string
  // Joined fields
  post_content: string | null
  post_parts?: string[]
  is_thread?: boolean
  platform_post_ids?: string[]
  published_part_count?: number
  /** A `publishing` upload the network takes over several runs (`async_delivery.stage`). */
  delivery_stage?: DeliveryStage | null
  next_part?: NextPart | null
  /** A published delivery's note for its owner (`async_delivery.note`): YouTube refused its cover. */
  delivery_note?: DeliveryNote | null
  post_topic_tag: string | null
  post_community_id: string | null
  post_share_with_followers: boolean
  post_is_ghost?: boolean
  post_media: BackendPostMedia[]
  post_segments?: { content: string; media: BackendPostMedia[] }[]
  social_connection_platform: string | null
  social_connection_username: string | null
  social_connection_display_name?: string | null
  social_connection_avatar_url: string | null
  created_via?: string | null
  /** Absent on a non-frozen row, which is every web-created delivery. */
  approved_delivery?: BackendApprovedDelivery | null
  /**
   * The reply on X the post behind this row answers. Hand-typed here like every
   * other field on this interface (the generated contract is regenerated
   * separately); `null`/absent on every ordinary delivery.
   */
  reply_to?: {
    id: string
    url: string
    author?: string | null
    text?: string | null
  } | null
  labels?: PostLabel[]
  platform_deleted?: boolean
  /** A failed row whose account got the post later (`delivery_supersede`). */
  superseded?: boolean
  tiktok_inbox?: boolean
  photo_cover_media_id?: string | null
  video_cover_timestamp_ms?: number | null
  repeat_interval?: string | null
  repeat_until?: string | null
  client_kind?: McpClientKind | null
  client_label?: string | null
  post_created_via?: string | null
  post_client_kind?: McpClientKind | null
  post_client_label?: string | null
  /** The kind of post it sends on a network with several (Instagram reel, story, …). */
  post_type?: string | null
  /** The post's latest client review; null when none was asked. */
  client_review?: components["schemas"]["ClientReviewSummary"] | null
}

interface BackendScheduledPostsListResponse {
  scheduled_posts: BackendScheduledPost[]
  total: number
  pace_warnings?: BackendPaceWarning[]
  /** TikTok was asked beside other accounts: those went ahead, TikTok waits here. */
  tiktok_preview_url?: string | null
}

interface BackendDeliveryPlanMutationResponse {
  scheduled_posts: BackendScheduledPost[]
  removed_ids: string[]
  pace_warnings?: BackendPaceWarning[]
  tiktok_preview_url?: string | null
}

interface BackendPaceWarning {
  social_connection_id: string
  scheduled_at: string
  code: PaceWarning["code"]
  next_allowed_at: string
}

function transformPaceWarnings(raw: BackendPaceWarning[] | undefined): PaceWarning[] {
  return (raw ?? []).map((w) => ({
    socialConnectionId: w.social_connection_id,
    scheduledAt: w.scheduled_at,
    code: w.code,
    nextAllowedAt: w.next_allowed_at,
  }))
}

function transformPostMedia(m: BackendPostMedia): PostMedia {
  return {
    id: m.id,
    publicUrl: m.public_url,
    mediaType: m.media_type,
    mimeType: m.mime_type,
    fileSize: m.file_size,
    fileName: m.file_name,
    status: m.status,
    position: m.position,
    uploadedAt: m.uploaded_at,
    expiresAt: m.expires_at,
    ...(m.removed_reason ? { removedReason: m.removed_reason } : {}),
    ...videoFacts(m),
  }
}

function transformApprovedDelivery(
  raw: BackendApprovedDelivery | null | undefined,
): ApprovedDelivery | null {
  if (!raw) return null
  const parts = (raw.parts || []).map((part) => ({
    content: part.content,
    mediaIds: part.media_ids ?? [],
    media: (part.media ?? []).map(transformPostMedia),
  }))
  return {
    confirmedAt: raw.confirmed_at,
    parts,
    content: raw.content ?? (parts[0]?.content ?? null),
    isThread: raw.is_thread ?? parts.length > 1,
    topicTag: raw.topic_tag ?? null,
    communityId: raw.community_id ?? null,
    shareWithFollowers: raw.share_with_followers ?? true,
    isGhost: raw.is_ghost ?? false,
    source: raw.source ?? null,
    clientKind: raw.client_kind ?? null,
    clientLabel: raw.client_label ?? null,
  }
}

export function transformScheduledPost(raw: BackendScheduledPost): ScheduledPost {
  return {
    id: raw.id,
    postId: raw.post_id,
    socialConnectionId: raw.social_connection_id,
    userId: raw.user_id,
    scheduledAt: raw.scheduled_at,
    // A failure a later delivery to its account replaced is history: its own
    // status, so no Retry, re-arm or failure count reads it as failed.
    status: (raw.status === "failed" && raw.superseded ? "superseded" : raw.status) as ScheduledPostStatus,
    mode: raw.mode,
    retryCount: raw.retry_count,
    failureCode: raw.failure_code ?? null,
    mediaReason: raw.media_reason ?? null,
    publishedAt: raw.published_at,
    platformPostId: raw.platform_post_id,
    platformPostUrl: raw.platform_post_url,
    nextRetryAt: raw.next_retry_at,
    cancelRequestedAt: raw.cancel_requested_at,
    createdAt: raw.created_at,
    updatedAt: raw.updated_at,
    postContent: raw.post_content,
    postParts: raw.post_parts ?? (raw.post_content != null ? [raw.post_content] : []),
    isThread: raw.is_thread ?? false,
    platformPostIds: raw.platform_post_ids ?? [],
    publishedPartCount: raw.published_part_count ?? 0,
    postTopicTag: raw.post_topic_tag,
    postCommunityId: raw.post_community_id,
    postShareWithFollowers: raw.post_share_with_followers ?? true,
    postIsGhost: raw.post_is_ghost ?? false,
    postMedia: (raw.post_media || []).map(transformPostMedia),
    postSegments: (raw.post_segments || []).map((s) => ({
      content: s.content,
      media: (s.media || []).map(transformPostMedia),
    })),
    socialConnectionPlatform: raw.social_connection_platform,
    socialConnectionUsername: raw.social_connection_username,
    socialConnectionDisplayName: raw.social_connection_display_name ?? null,
    socialConnectionAvatarUrl: raw.social_connection_avatar_url,
    createdVia: raw.created_via ?? null,
    approvedDelivery: transformApprovedDelivery(raw.approved_delivery),
    // Conditional, like `Post.replyTo`: a delivery with no
    // reply target keeps exactly the keys it has today.
    ...(raw.reply_to
      ? {
          replyTo: {
            id: raw.reply_to.id,
            url: raw.reply_to.url,
            author: raw.reply_to.author ?? null,
            text: raw.reply_to.text ?? null,
          },
        }
      : {}),
    // The calendar's facts, conditional the same way: an ordinary row keeps
    // exactly the keys it had.
    ...(raw.labels?.length ? { labels: raw.labels } : {}),
    ...(raw.video_cover_timestamp_ms != null ? { videoCoverTimestampMs: raw.video_cover_timestamp_ms } : {}),
    ...(raw.tiktok_inbox ? { tiktokInbox: true } : {}),
    ...(raw.delivery_stage ? { deliveryStage: raw.delivery_stage } : {}),
    ...(raw.next_part ? { nextPart: raw.next_part } : {}),
    ...(raw.delivery_note ? { deliveryNote: raw.delivery_note } : {}),
    ...(raw.photo_cover_media_id ? { photoCoverMediaId: raw.photo_cover_media_id } : {}),
    ...(raw.platform_deleted ? { platformDeleted: true } : {}),
    ...(raw.repeat_interval
      ? { repeatInterval: raw.repeat_interval, repeatUntil: raw.repeat_until ?? null }
      : {}),
    ...(raw.client_kind || raw.client_label
      ? { clientKind: raw.client_kind ?? null, clientLabel: raw.client_label ?? null }
      : {}),
    ...(raw.post_created_via
      ? { postAuthor: { createdVia: raw.post_created_via, clientKind: raw.post_client_kind ?? null, clientLabel: raw.post_client_label ?? null } }
      : {}),
    ...(raw.post_type ? { postType: raw.post_type } : {}),
    ...(raw.client_review ? { clientReview: raw.client_review } : {}),
  }
}

/** Create scheduled posts for a given post */
export async function createScheduledPosts(
  postId: string,
  entries: ScheduleEntry[],
  source?: string,
  mode: ScheduledPostMode = "auto",
): Promise<ScheduledPost[]> {
  return (await scheduleDeliveries(postId, entries, source, mode)).scheduledPosts
}

/**
 * Create scheduled posts where each entry is a time or `when: "next_slot"`
 * (the account's next free posting slot — "Add to queue"). Answers the rows
 * (a queued one carries the slot it took) and any pace warnings.
 */
export async function scheduleDeliveries(
  postId: string,
  entries: DeliveryWhen[],
  source?: string,
  mode: ScheduledPostMode = "auto",
): Promise<{ scheduledPosts: ScheduledPost[]; paceWarnings: PaceWarning[] }> {
  const response = await apiRequest<BackendScheduledPostsListResponse>(
    "/api/v1/scheduled-posts/",
    {
      method: "POST",
      body: {
        post_id: postId,
        entries: entries.map((e) => (
          e.when
            ? { social_connection_id: e.socialConnectionId, when: e.when }
            : { social_connection_id: e.socialConnectionId, scheduled_at: e.scheduledAt }
        )),
        source,
        mode,
      },
    }
  )
  const created = response.scheduled_posts.map(transformScheduledPost)
  // Let a mounted calendar feed paint these before its own reload lands.
  announceScheduledPosts(created)
  // The other accounts are scheduled; TikTok waits on the creator's confirmation.
  openTikTokPreview(response.tiktok_preview_url)
  return { scheduledPosts: created, paceWarnings: transformPaceWarnings(response.pace_warnings) }
}

/** List scheduled posts with optional filters */
export async function listScheduledPosts(params?: {
  status?: ScheduledPostStatus
  dateFrom?: string
  dateTo?: string
  connectionId?: string
  postId?: string
  /** Only rows of these posts (the page's listed posts). Empty ⇒ no rows. */
  postIds?: string[]
  limit?: number
  /** Rows to skip (the next page: `offset += limit` while below `total`). */
  offset?: number
  /**
   * Also return rows of reply posts. Off by default: replies are shown under
   * the received reply on the account's Data page, not on the calendar. A
   * caller that must count every delivery (disconnect warning, re-arm offer)
   * turns it on.
   */
  includeReplies?: boolean
  /** Only rows of posts carrying any of these labels (the calendar's filter). */
  labelIds?: string[]
}): Promise<ScheduledPostsListResponse> {
  if (params?.postIds && params.postIds.length === 0) {
    return { scheduledPosts: [], total: 0 }
  }
  const searchParams = new URLSearchParams()
  if (params?.status) searchParams.append("status", params.status)
  if (params?.dateFrom) searchParams.append("date_from", params.dateFrom)
  if (params?.dateTo) searchParams.append("date_to", params.dateTo)
  if (params?.connectionId) searchParams.append("connection_id", params.connectionId)
  if (params?.postId) searchParams.append("post_id", params.postId)
  if (params?.postIds) searchParams.append("post_ids", params.postIds.join(","))
  if (params?.limit != null) searchParams.append("limit", String(params.limit))
  if (params?.offset) searchParams.append("offset", String(params.offset))
  if (params?.includeReplies) searchParams.append("include_replies", "true")
  for (const id of params?.labelIds ?? []) searchParams.append("label_id", id)

  const query = searchParams.toString()
  // No trailing slash: the dev front 308-redirects `/api/v1/scheduled-posts/`
  // to it on every read (Next's trailingSlash: false), and the backend
  // answers the bare path itself.
  const url = `/api/v1/scheduled-posts${query ? `?${query}` : ""}`

  const response = await apiRequest<BackendScheduledPostsListResponse>(url, {
    method: "GET",
  })

  return {
    scheduledPosts: response.scheduled_posts.map(transformScheduledPost),
    total: response.total,
  }
}

/** The route's largest page and its longest `post_ids` value. */
const ROWS_PAGE = 500
const POST_IDS_MAX_CHARS = 4000

/** Every row the query matches: page by page until the route's total is read. */
async function listEveryRow(params: { postId?: string; postIds?: string[] }): Promise<ScheduledPost[]> {
  const rows: ScheduledPost[] = []
  for (;;) {
    const page = await listScheduledPosts({ ...params, limit: ROWS_PAGE, offset: rows.length })
    rows.push(...page.scheduledPosts)
    if (page.scheduledPosts.length === 0 || rows.length >= page.total) return rows
  }
}

/** Every delivery row of one post (its whole plan, however many it has). */
export function listPostRows(postId: string): Promise<ScheduledPost[]> {
  return listEveryRow({ postId })
}

/**
 * Every delivery row of these posts: their ids in batches the route takes,
 * each batch read to its end. A failure rejects — a partial read is never
 * passed off as the posts' whole plan.
 */
export async function listRowsForPosts(postIds: readonly string[]): Promise<ScheduledPost[]> {
  const batches: string[][] = []
  let batch: string[] = []
  let length = 0
  for (const id of postIds) {
    const added = (batch.length > 0 ? 1 : 0) + id.length
    if (batch.length > 0 && length + added > POST_IDS_MAX_CHARS) {
      batches.push(batch)
      batch = []
      length = 0
    }
    length += (batch.length > 0 ? 1 : 0) + id.length
    batch.push(id)
  }
  if (batch.length > 0) batches.push(batch)
  const read = await Promise.all(batches.map((ids) => listEveryRow({ postIds: ids })))
  return read.flat()
}

/** Get a single scheduled post by ID */
export async function getScheduledPost(id: string): Promise<ScheduledPost> {
  const response = await apiRequest<BackendScheduledPost>(
    `/api/v1/scheduled-posts/${id}`,
    { method: "GET" }
  )
  return transformScheduledPost(response)
}

/** Update a scheduled post (reschedule or cancel) */
export async function updateScheduledPost(
  id: string,
  data: UpdateScheduledPostRequest
): Promise<ScheduledPost> {
  const body: Record<string, unknown> = {}
  if (data.scheduledAt !== undefined) body.scheduled_at = data.scheduledAt
  if (data.status !== undefined) body.status = data.status
  if (data.mode !== undefined) body.mode = data.mode
  if (data.returnToDraft) body.return_to_draft = true
  if (data.expectStatus !== undefined) body.expect_status = data.expectStatus
  if (data.expectScheduledAt !== undefined) body.expect_scheduled_at = data.expectScheduledAt
  if (data.keepApprovedCopy) body.keep_approved_copy = true

  const response = await apiRequest<BackendScheduledPost>(
    `/api/v1/scheduled-posts/${id}`,
    { method: "PATCH", body }
  )
  return transformScheduledPost(response)
}

/** Atomically apply all additions, changes, and removals in a delivery plan. */
export async function updateDeliveryPlan(
  postId: string,
  data: UpdateDeliveryPlanRequest,
): Promise<DeliveryPlanMutationResult> {
  const response = await apiRequest<BackendDeliveryPlanMutationResponse>(
    `/api/v1/scheduled-posts/plans/${postId}`,
    {
      method: "PUT",
      body: {
        create: data.create.map((entry) => ({
          social_connection_id: entry.socialConnectionId,
          scheduled_at: entry.scheduledAt,
          mode: entry.mode,
        })),
        update: data.update.map((entry) => ({
          scheduled_post_id: entry.scheduledPostId,
          ...(entry.scheduledAt !== undefined
            ? { scheduled_at: entry.scheduledAt }
            : {}),
          ...(entry.mode !== undefined ? { mode: entry.mode } : {}),
          ...(entry.expectStatus !== undefined ? { expect_status: entry.expectStatus } : {}),
          ...(entry.expectScheduledAt !== undefined
            ? { expect_scheduled_at: entry.expectScheduledAt }
            : {}),
        })),
        remove_ids: data.removeIds,
        ...(data.expectRemoved?.length
          ? {
              expect_removed: data.expectRemoved.map((entry) => ({
                scheduled_post_id: entry.scheduledPostId,
                ...(entry.expectStatus !== undefined ? { expect_status: entry.expectStatus } : {}),
                ...(entry.expectScheduledAt !== undefined
                  ? { expect_scheduled_at: entry.expectScheduledAt }
                  : {}),
              })),
            }
          : {}),
        source: data.source,
        ...(data.keepApprovedCopy ? { keep_approved_copy: true } : {}),
        ...(data.expectWholeGroup ? { expect_whole_group: true } : {}),
      },
    },
  )
  const rows = response.scheduled_posts.map(transformScheduledPost)
  announceScheduledPosts(rows)
  openTikTokPreview(response.tiktok_preview_url)
  return {
    scheduledPosts: rows,
    removedIds: response.removed_ids,
    paceWarnings: transformPaceWarnings(response.pace_warnings),
  }
}

interface BackendCancellationAccepted {
  detail: string
  scheduled_post: BackendScheduledPost
}

/**
 * Cancel a schedule, distinguishing a completed cancellation from a
 * best-effort request made after platform publishing had already begun.
 *
 * `returnToDraft`: once no other delivery of the post is queued or out, the
 * post goes back to Drafts and its schedule rows are dropped (the cancelled one
 * too). Every web cancel of an AI app's approved row sends it;
 * a normal row's cancel keeps the post in Scheduled with its chip.
 */
export async function cancelScheduledPost(
  id: string,
  options?: { returnToDraft?: boolean },
): Promise<CancelScheduledPostResult> {
  const body: Record<string, unknown> = { status: "cancelled" }
  if (options?.returnToDraft) body.return_to_draft = true
  const response = await apiRequest<BackendScheduledPost | BackendCancellationAccepted>(
    `/api/v1/scheduled-posts/${id}`,
    { method: "PATCH", body }
  )

  if ("scheduled_post" in response) {
    return {
      scheduledPost: transformScheduledPost(response.scheduled_post),
      outcome: "requested",
      detail: response.detail,
    }
  }

  return {
    scheduledPost: transformScheduledPost(response),
    outcome: "cancelled",
  }
}

/**
 * One delivery's Cancel — the calendar card's and the composer row's one path:
 * the row stops and, once nothing else of the post is queued or out, the post
 * goes back to Drafts at the same time (`return_to_draft`; the
 * last channel's cancel left a "scheduled" post whose rows were all cancelled).
 * `rowsLeft`: every row the post still has after it — none means it is a draft
 * now; null when the cancel was only requested or the read failed.
 */
export async function cancelDelivery(
  id: string,
  postId: string,
): Promise<CancelScheduledPostResult & { rowsLeft: ScheduledPost[] | null }> {
  const cancellation = await cancelScheduledPost(id, { returnToDraft: true })
  if (cancellation.outcome !== "cancelled") return { ...cancellation, rowsLeft: null }
  const rowsLeft = await listPostRows(postId).catch(() => null)
  return { ...cancellation, rowsLeft }
}

/** Publish a scheduled post immediately */
export async function publishNow(
  id: string,
  opts?: {
    /** A gesture that never shows the copy (the calendar): 409 `approved_copy_review` rather than release the copy approved in an AI app. */
    keepApprovedCopy?: boolean
  },
): Promise<ScheduledPost> {
  const response = await apiRequest<BackendScheduledPost>(
    `/api/v1/scheduled-posts/${id}/publish-now${opts?.keepApprovedCopy ? "?keep_approved_copy=true" : ""}`,
    { method: "POST" }
  )
  return transformScheduledPost(response)
}

/** Delete a scheduled post (cancelled/failed only) */
export async function deleteScheduledPost(id: string): Promise<void> {
  await apiRequest<void>(`/api/v1/scheduled-posts/${id}`, { method: "DELETE" })
}

interface BackendScheduledCounts {
  pending: number
  publishing: number
  reminded: number
  failed: number
  posts: number
  waiting_posts?: number
  failed_posts?: number
}

/**
 * Delivery counts behind the Scheduled tab badge — rows that still need to go
 * out or need attention, over posts that are still in the Scheduled tab.
 * Server-side and unpaginated, so the badge can never disagree with the list.
 */
export async function getScheduledCounts(connectionId?: string | null): Promise<ScheduledCounts> {
  const query = connectionId ? `?connection_id=${encodeURIComponent(connectionId)}` : ""
  const response = await apiRequest<BackendScheduledCounts>(
    `/api/v1/scheduled-posts/counts${query}`,
    { method: "GET" },
  )
  return {
    pending: response.pending ?? 0,
    publishing: response.publishing ?? 0,
    reminded: response.reminded ?? 0,
    failed: response.failed ?? 0,
    posts: response.posts ?? 0,
    waitingPosts: response.waiting_posts ?? 0,
    failedPosts: response.failed_posts ?? 0,
  }
}

/**
 * Put this account's failed deliveries back in the queue.
 *
 * Reconnecting fixed the cause (a dead token), but the rows stayed `failed`
 * forever and nothing on /accounts led back to them — the user had to find each
 * post by hand. The server re-arms them (and flips their posts back to
 * "scheduled"); the rows come back so a mounted calendar can paint them.
 */
export async function reArmFailedDeliveries(
  connectionId: string,
): Promise<ScheduledPostsListResponse> {
  const response = await apiRequest<BackendScheduledPostsListResponse>(
    "/api/v1/scheduled-posts/re-arm",
    { method: "POST", body: { connection_id: connectionId } },
  )
  const rows = response.scheduled_posts.map(transformScheduledPost)
  announceScheduledPosts(rows)
  openTikTokPreview(response.tiktok_preview_url)
  return {
    scheduledPosts: rows,
    total: response.total,
  }
}
