/**
 * Posts API service for managing saved posts
 */
import { apiRequest } from "./api"
import { mediaAltFacts, videoFacts } from "@/lib/mediaTypes"
import type { AutoPlug, AutoPlugRun, MediaKind, Post, PostStatus, PaginatedPostsResponse, PartInput, PerConnectionSettings } from "@/types/post"
import type { SessionDetail } from "@/types/session"
import { transformSessionDetail, type BackendSessionDetail } from "./sessions"
import { networkSettingsOf, serializeConnectionPlatformSettings, type BackendPerConnectionSettings } from "./networks"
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
  position: number
  uploaded_at: string | null
  expires_at: string | null
  duration_seconds?: number | null
  width?: number | null
  height?: number | null
  frame_rate?: number | null
  alt_text?: string | null
  asset_id?: string | null
  removed_reason?: string | null
}

interface BackendPostSegment {
  id: string
  content: string
  media: BackendPostMedia[]
  delay_seconds?: number | null
}

export interface BackendPost {
  id: string
  content: string
  segments?: BackendPostSegment[]
  is_thread?: boolean
  status: string
  model: string | null
  social_connection_id: string | null
  social_connection_platform: string | null
  social_connection_username: string | null
  social_connection_display_name?: string | null
  social_connection_avatar_url: string | null
  topic_tag: string | null
  community_id: string | null
  share_with_followers: boolean
  is_ghost?: boolean
  per_connection_settings?: Record<string, BackendPerConnectionSettings>
  media: BackendPostMedia[]
  created_at: string
  updated_at: string
  event_date: string
  edit_version?: string | null
  delivered_connection_ids?: string[]
  publishing_connection_ids?: string[]
  platform_deleted_connection_ids?: string[]
  published_at?: string | null
  /** `status=all` only: the day the post goes out, the page's sort key. */
  list_at?: string | null
  published_deliveries?: BackendPublishedDelivery[]
  failed_deliveries?: BackendFailedDelivery[]
  publishing_deliveries?: components["schemas"]["PublishingDeliveryResponse"][]
  created_via?: string | null
  mcp_client_kind?: McpClientKind | null
  mcp_client_label?: string | null
  publication_prices?: Post["publicationPrices"]
  reply_to?: BackendReplyTarget | null
  first_comment?: string | null
  first_comment_delay_seconds?: number | null
  labels?: PostLabel[]
  plug_min_likes?: number | null
  plug_window_minutes?: number | null
  plug_reply?: string | null
  plug_repost?: boolean
  auto_plug_runs?: BackendAutoPlugRun[]
  /** The latest client review's state; null when none was asked. */
  client_review?: components["schemas"]["ClientReviewSummary"] | null
}

/** `AutoPlugRunResponse` (`schemas/auto_plug.py`). */
interface BackendAutoPlugRun {
  id: string
  delivery_kind: AutoPlugRun["deliveryKind"]
  delivery_id: string
  social_connection_id: string
  platform: string
  status: AutoPlugRun["status"]
  likes?: number | null
  min_likes?: number | null
  likes_at_fire?: number | null
  deadline_at: string
  reply_status: AutoPlugRun["replyStatus"]
  reply_url?: string | null
  repost_status: AutoPlugRun["repostStatus"]
  error_code?: string | null
  reason?: string | null
  deleted?: boolean
}

function transformAutoPlugRun(r: BackendAutoPlugRun): AutoPlugRun {
  return {
    id: r.id,
    deliveryKind: r.delivery_kind,
    deliveryId: r.delivery_id,
    socialConnectionId: r.social_connection_id,
    platform: r.platform,
    status: r.status,
    likes: r.likes ?? null,
    minLikes: r.min_likes ?? null,
    likesAtFire: r.likes_at_fire ?? null,
    deadlineAt: r.deadline_at,
    replyStatus: r.reply_status,
    replyUrl: r.reply_url ?? null,
    repostStatus: r.repost_status,
    errorCode: r.error_code ?? null,
    reason: r.reason ?? null,
    deleted: r.deleted ?? false,
  }
}

/** `PublishedDeliveryResponse`: one copy of a post that went out. */
interface BackendPublishedDelivery {
  kind: "scheduled" | "direct"
  id: string
  social_connection_id: string
  platform: string
  username?: string | null
  display_name?: string | null
  avatar_url?: string | null
  published_at: string
  platform_post_url?: string | null
  platform_deleted?: boolean
  created_via?: string | null
  client_kind?: McpClientKind | null
  client_label?: string | null
  published_part_count?: number
  failure_code?: string | null
  tiktok_inbox?: boolean
}

/** `FailedDeliveryResponse`: a failed Publish now still waiting on the user (the Failed tab). */
interface BackendFailedDelivery {
  id: string
  social_connection_id: string
  platform: string
  username?: string | null
  display_name?: string | null
  avatar_url?: string | null
  failed_at: string
  failure_code?: string | null
  media_reason?: string | null
  published_part_count?: number
}

/** `ReplyTargetResponse` — same field names on both sides, so no renaming. */
interface BackendReplyTarget {
  id: string
  url: string
  author?: string | null
  text?: string | null
}

interface BackendPaginatedPostsResponse {
  posts: BackendPost[]
  next_cursor: string | null
  has_more: boolean
}


function transformPostMedia(m: BackendPostMedia) {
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
    ...videoFacts(m),
    ...mediaAltFacts(m),
  }
}

export function transformPost(d: BackendPost): Post {
  const rawMap = d.per_connection_settings || {}
  const perConnectionSettings: Record<string, PerConnectionSettings> = {}
  for (const [cid, entry] of Object.entries(rawMap)) {
    perConnectionSettings[cid] = {
      contentOverride: entry?.content_override ?? null,
      ...(entry?.parts_override !== undefined
        ? { partsOverride: entry.parts_override }
        : {}),
      topicTag: entry?.topic_tag ?? null,
      communityId: entry?.community_id ?? null,
      shareWithFollowers: entry?.share_with_followers ?? true,
      isGhost: entry?.is_ghost ?? false,
      ...networkSettingsOf(entry),
      // Conditional: an entry without the marker keeps exactly the keys it had.
      ...(entry?.target === true ? { target: true } : {}),
      ...(typeof entry?.comment_override === "string" ? { commentOverride: entry.comment_override } : {}),
    }
  }
  return {
    id: d.id,
    content: d.content,
    segments: (d.segments ?? []).map((s) => ({
      id: s.id,
      content: s.content,
      media: (s.media || []).map(transformPostMedia),
      delaySeconds: s.delay_seconds ?? null,
    })),
    isThread: d.is_thread ?? false,
    status: d.status as PostStatus,
    model: d.model,
    socialConnectionId: d.social_connection_id ?? null,
    socialConnectionPlatform: d.social_connection_platform ?? null,
    socialConnectionUsername: d.social_connection_username ?? null,
    socialConnectionDisplayName: d.social_connection_display_name ?? null,
    socialConnectionAvatarUrl: d.social_connection_avatar_url ?? null,
    topicTag: d.topic_tag ?? null,
    communityId: d.community_id ?? null,
    shareWithFollowers: d.share_with_followers ?? true,
    isGhost: d.is_ghost ?? false,
    perConnectionSettings,
    media: (d.media || []).map(transformPostMedia),
    createdAt: d.created_at,
    updatedAt: d.updated_at,
    eventDate: d.event_date,
    // Conditional: a post read without one keeps exactly the keys it had.
    ...(d.edit_version ? { editVersion: d.edit_version } : {}),
    deliveredConnectionIds: d.delivered_connection_ids ?? [],
    ...(d.publishing_connection_ids?.length ? { publishingConnectionIds: d.publishing_connection_ids } : {}),
    ...(d.platform_deleted_connection_ids?.length
      ? { platformDeletedConnectionIds: d.platform_deleted_connection_ids } : {}),
    ...(d.published_at ? { publishedAt: d.published_at } : {}),
    ...(d.list_at ? { listAt: d.list_at } : {}),
    ...(d.published_deliveries?.length
      ? {
          publishedDeliveries: d.published_deliveries.map((pd) => ({
            kind: pd.kind,
            id: pd.id,
            socialConnectionId: pd.social_connection_id,
            platform: pd.platform,
            username: pd.username ?? null,
            displayName: pd.display_name ?? null,
            avatarUrl: pd.avatar_url ?? null,
            publishedAt: pd.published_at,
            platformPostUrl: pd.platform_post_url ?? null,
            ...(pd.platform_deleted ? { platformDeleted: true } : {}),
            createdVia: pd.created_via ?? null,
            clientKind: pd.client_kind ?? null,
            clientLabel: pd.client_label ?? null,
            publishedPartCount: pd.published_part_count ?? 0,
            failureCode: pd.failure_code ?? null,
            ...(pd.tiktok_inbox ? { tiktokInbox: true } : {}),
          })),
        }
      : {}),
    ...(d.publishing_deliveries?.length
      ? {
          publishingDeliveries: d.publishing_deliveries.map((going) => ({
            id: going.id,
            socialConnectionId: going.social_connection_id,
            platform: going.platform,
            username: going.username ?? null,
            displayName: going.display_name ?? null,
            avatarUrl: going.avatar_url ?? null,
            startedAt: going.started_at,
            publishedPartCount: going.published_part_count ?? 0,
            ...(going.next_part ? { nextPart: going.next_part } : {}),
          })),
        }
      : {}),
    ...(d.failed_deliveries?.length
      ? {
          failedDeliveries: d.failed_deliveries.map((fd) => ({
            id: fd.id,
            socialConnectionId: fd.social_connection_id,
            platform: fd.platform,
            username: fd.username ?? null,
            displayName: fd.display_name ?? null,
            avatarUrl: fd.avatar_url ?? null,
            failedAt: fd.failed_at,
            failureCode: fd.failure_code ?? null,
            mediaReason: fd.media_reason ?? null,
            publishedPartCount: fd.published_part_count ?? 0,
          })),
        }
      : {}),
    createdVia: d.created_via ?? null,
    mcpClientKind: d.mcp_client_kind ?? null,
    mcpClientLabel: d.mcp_client_label ?? null,
    ...(d.publication_prices?.length ? { publicationPrices: d.publication_prices } : {}),
    firstComment: d.first_comment ?? null,
    firstCommentDelaySeconds: d.first_comment_delay_seconds ?? null,
    // Conditional: a post without tags keeps exactly the keys it had.
    ...(d.labels?.length ? { labels: d.labels } : {}),
    // Conditional too: a post with no Auto-plug keeps exactly its keys.
    ...(d.plug_min_likes != null
      ? { autoPlug: {
          minLikes: d.plug_min_likes,
          windowMinutes: d.plug_window_minutes ?? 1440,
          reply: d.plug_reply ?? "",
          repost: !!d.plug_repost,
        } }
      : {}),
    ...(d.auto_plug_runs?.length ? { autoPlugRuns: d.auto_plug_runs.map(transformAutoPlugRun) } : {}),
    // Conditional too: a post never sent for approval keeps exactly its keys.
    ...(d.client_review ? { clientReview: d.client_review } : {}),
    // Conditional: a post with no reply target keeps
    // exactly the keys it has today, so nothing downstream sees a new
    // `replyTo: null` in equality or serialisation.
    ...(d.reply_to
      ? {
          replyTo: {
            id: d.reply_to.id,
            url: d.reply_to.url,
            author: d.reply_to.author ?? null,
            text: d.reply_to.text ?? null,
          },
        }
      : {}),
  }
}


/** List posts filtered by status with pagination */
export async function listPosts(
  /** `published`: posts with a delivery that went out, newest delivery first; `all`: every
   *  draft, scheduled post and post that went out, by event date (the list's All tab). */
  status?: PostStatus | "published" | "all",
  limit: number = 20,
  cursor?: string,
  connectionId?: string,
  q?: string,
  dateFrom?: string,
  dateTo?: string,
  labelIds?: readonly string[],
  /** With `scheduled`: a delivery still to go out (`waiting`, the Scheduled tab) or failed (the Failed tab). */
  delivery?: "waiting" | "failed",
): Promise<PaginatedPostsResponse> {
  const params = new URLSearchParams({ limit: limit.toString() })
  if (status) params.append("status", status)
  if (delivery) params.append("delivery", delivery)
  if (cursor) params.append("cursor", cursor)
  if (connectionId) params.append("connection_id", connectionId)
  if (q) params.append("q", q)
  if (dateFrom) params.append("date_from", dateFrom)
  if (dateTo) params.append("date_to", dateTo)
  labelIds?.forEach(id => params.append("label_id", id))

  const response = await apiRequest<BackendPaginatedPostsResponse>(
    `/api/posts?${params.toString()}`,
    { method: "GET" }
  )

  return {
    posts: response.posts.map(transformPost),
    nextCursor: response.next_cursor,
    hasMore: response.has_more,
  }
}

/** Serialize PartInput[] (camelCase) → backend `{id, content, media_ids, delay_seconds?}[]`. */
function serializeParts(parts: PartInput[]): Array<{ id?: string; content: string; media_ids: string[]; delay_seconds?: number | null }> {
  return parts.map((p, index) => ({
    ...(p.id !== undefined ? { id: p.id } : {}),
    content: p.content,
    media_ids: p.mediaIds,
    // Part 1 waits for nothing; an omitted delay keeps the stored one.
    ...(index > 0 && p.delaySeconds !== undefined ? { delay_seconds: p.delaySeconds } : {}),
  }))
}

/** The composer's fields beside the parts (create and update alike). */
export interface PostPartsExtras {
  /** The first comment; "" removes it. */
  firstComment?: string
  firstCommentDelaySeconds?: number | null
  /** An account's own comment ("" = none there); null = the post's again. */
  connectionCommentOverrides?: Record<string, string | null>
  /** Every account the draft is for; each but the primary is marked so a reopen selects it. */
  targetConnectionIds?: string[]
  /** The Auto-plug; null removes it. */
  autoPlug?: AutoPlug | null
}

/** The Auto-plug's request fields; null removes the plug. */
function serializeAutoPlug(plug: AutoPlug | null): Record<string, unknown> {
  if (!plug) return { plug_min_likes: null }
  return {
    plug_min_likes: plug.minLikes,
    plug_window_minutes: plug.windowMinutes,
    plug_reply: plug.reply,
    plug_repost: plug.repost,
  }
}

function serializeExtras(extras: PostPartsExtras | undefined): Record<string, unknown> {
  if (!extras) return {}
  return {
    ...(extras.firstComment !== undefined ? { first_comment: extras.firstComment } : {}),
    ...(extras.firstCommentDelaySeconds !== undefined
      ? { first_comment_delay_seconds: extras.firstCommentDelaySeconds }
      : {}),
    ...(extras.connectionCommentOverrides !== undefined
      ? { connection_comment_overrides: extras.connectionCommentOverrides }
      : {}),
    ...(extras.targetConnectionIds !== undefined
      ? { target_connection_ids: extras.targetConnectionIds }
      : {}),
    ...(extras.autoPlug !== undefined ? serializeAutoPlug(extras.autoPlug) : {}),
  }
}

/** Change or remove the Auto-plug of a post that already went out, while a
 *  delivery still watches its likes (409 `auto_plug_settled` after). */
export async function updateAutoPlug(postId: string, plug: AutoPlug | null): Promise<Post> {
  const response = await apiRequest<BackendPost>(`/api/posts/${postId}/auto-plug`, {
    method: "PUT",
    body: serializeAutoPlug(plug),
  })
  return transformPost(response)
}

export interface ConnectionPlatformSettingsInput {
  topicTag?: string | null
  communityId?: string | null
  shareWithFollowers?: boolean
  isGhost?: boolean
  /** The network's other settings by their schema names (`reply_settings`, …); null = its default. */
  networkSettings?: Record<string, unknown>
}

/** Create a new post manually. Pass `parts` (full ordered list, part 1 first) to create a thread. */
export async function createPost(
  content: string,
  model?: string,
  socialConnectionId?: string,
  topicTag?: string,
  communityId?: string,
  shareWithFollowers?: boolean,
  parts?: PartInput[],
  isGhost?: boolean,
  eventDate?: string,
  connectionContentOverrides?: Record<string, string | null>,
  connectionPartsOverrides?: Record<string, Array<{ content: string }> | null>,
  connectionPlatformSettings?: Record<string, ConnectionPlatformSettingsInput>,
  extras?: PostPartsExtras,
): Promise<Post> {
  const body: Record<string, unknown> = { ...serializeExtras(extras), content, model, social_connection_id: socialConnectionId || undefined, topic_tag: topicTag || undefined, community_id: communityId || undefined }
  if (shareWithFollowers !== undefined) {
    body.share_with_followers = shareWithFollowers
  }
  if (parts !== undefined) {
    body.parts = serializeParts(parts)
  }
  if (isGhost !== undefined) {
    body.is_ghost = isGhost
  }
  if (eventDate !== undefined) {
    body.event_date = eventDate
  }
  if (connectionContentOverrides !== undefined) {
    body.connection_content_overrides = connectionContentOverrides
  }
  if (connectionPartsOverrides !== undefined) {
    body.connection_parts_overrides = connectionPartsOverrides
  }
  if (connectionPlatformSettings !== undefined) {
    body.connection_platform_settings = serializeConnectionPlatformSettings(
      connectionPlatformSettings,
    )
  }
  const response = await apiRequest<BackendPost>("/api/posts", {
    method: "POST",
    body,
  })
  return transformPost(response)
}

/** Fetch a single post (hydrates thread parts + per-part media). */
export async function getPost(postId: string): Promise<Post> {
  const response = await apiRequest<BackendPost>(`/api/posts/${postId}`, { method: "GET" })
  return transformPost(response)
}

/** Duplicate a post into a new independent draft (content + parts + media). */
export async function duplicatePost(postId: string): Promise<Post> {
  const response = await apiRequest<BackendPost>(`/api/posts/${postId}/duplicate`, {
    method: "POST",
  })
  return transformPost(response)
}

/** Create a post from a session post (duplicates post to drafts) */
export async function createPostFromSession(
  sessionId: string,
  postId: string
): Promise<{ post: Post; session: SessionDetail }> {
  const response = await apiRequest<{
    post: BackendPost
    session: BackendSessionDetail
  }>("/api/posts/from-session", {
    method: "POST",
    body: { session_id: sessionId, post_id: postId },
  })
  return {
    post: transformPost(response.post),
    session: transformSessionDetail(response.session),
  }
}

/** A library image that takes an attachment's picture (`services/posts/media_swap.py`). */
export type MediaSwap = components["schemas"]["MediaSwap"]

export interface UpdatePostInput extends PostPartsExtras {
  content?: string
  /** Replace-all: full new ordered list of parts (with per-part media). 1 entry converts a thread back to a single post. */
  parts?: PartInput[]
  topicTag?: string | null
  communityId?: string | null
  socialConnectionId?: string | null
  shareWithFollowers?: boolean
  isGhost?: boolean
  /** ISO datetime — the user-controllable timeline anchor. */
  eventDate?: string
  /** Per-account copy; null removes the override and inherits shared content. */
  connectionContentOverrides?: Record<string, string | null>
  /** Full ordered account-specific copy; null restores Original inheritance. */
  connectionPartsOverrides?: Record<string, Array<{ content: string }> | null>
  /** Per-account Threads/X publishing options. */
  connectionPlatformSettings?: Record<string, ConnectionPlatformSettingsInput>
  /** Images that take an attachment's picture with this save; the attachment stays the same one. */
  mediaSwaps?: MediaSwap[]
  /** Refuse (409 `post_status_changed`) unless the post is still in this status — a stale calendar card's guard. */
  expectStatus?: PostStatus
  /** Refuse (409 `post_changed`) unless the post's date is still this one — a calendar draft's move and Undo. */
  expectEventDate?: string
  /** Refuse (409 `post_changed`) unless the post's `editVersion` is still this one — a stale tab's save. */
  expectEditVersion?: string
}

/** Update post content and/or per-account settings. Only provided fields are sent. */
export async function updatePost(
  postId: string,
  input: UpdatePostInput,
): Promise<Post> {
  const body: Record<string, unknown> = serializeExtras(input)
  if (input.content !== undefined) body.content = input.content
  if (input.parts !== undefined) body.parts = serializeParts(input.parts)
  if (input.topicTag !== undefined) body.topic_tag = input.topicTag
  if (input.communityId !== undefined) body.community_id = input.communityId
  if (input.socialConnectionId !== undefined) body.social_connection_id = input.socialConnectionId
  if (input.shareWithFollowers !== undefined) body.share_with_followers = input.shareWithFollowers
  if (input.isGhost !== undefined) body.is_ghost = input.isGhost
  if (input.eventDate !== undefined) body.event_date = input.eventDate
  if (input.mediaSwaps?.length) body.media_swaps = input.mediaSwaps
  if (input.expectStatus !== undefined) body.expect_status = input.expectStatus
  if (input.expectEventDate !== undefined) body.expect_event_date = input.expectEventDate
  if (input.expectEditVersion !== undefined) body.expect_edit_version = input.expectEditVersion
  if (input.connectionContentOverrides !== undefined) {
    body.connection_content_overrides = input.connectionContentOverrides
  }
  if (input.connectionPartsOverrides !== undefined) {
    body.connection_parts_overrides = input.connectionPartsOverrides
  }
  if (input.connectionPlatformSettings !== undefined) {
    body.connection_platform_settings = serializeConnectionPlatformSettings(
      input.connectionPlatformSettings,
    )
  }
  const response = await apiRequest<BackendPost>(`/api/posts/${postId}`, {
    method: "PUT",
    body,
  })
  return transformPost(response)
}

/** Change post status; with `expectStatus`, only while the post is still in it (else 409 `post_status_changed`). */
export async function updatePostStatus(postId: string, status: PostStatus, expectStatus?: PostStatus): Promise<Post> {
  const response = await apiRequest<BackendPost>(`/api/posts/${postId}/status`, {
    method: "PATCH",
    body: expectStatus ? { status, expect_status: expectStatus } : { status },
  })
  return transformPost(response)
}

/**
 * Move a scheduled post back to Drafts (the Scheduled-tab back-arrow).
 * Drops every non-published schedule row server-side and flips the status.
 */
export async function unschedulePost(
  postId: string,
  /** The rows the user confirmed dropping: any other set → 409 `delivery_changed`. */
  expectDeliveryIds?: string[],
): Promise<Post> {
  const response = await apiRequest<BackendPost>(`/api/posts/${postId}/unschedule`, {
    method: "POST",
    ...(expectDeliveryIds ? { body: { expect_delivery_ids: expectDeliveryIds } } : {}),
  })
  return transformPost(response)
}

/** Delete a post permanently. `undeliveredOnly` (the Archive's delete): the server
 *  refuses (409 `post_not_archived`) a post no longer archived (restored or
 *  rescheduled since the list loaded), and (409 `post_delivered`) a post Published
 *  shows, or one whose delete would
 *  drop a delivery record (a scheduled delivery that went live). A post sent only
 *  to an account since disconnected deletes; its direct-publish record outlives it. */
export async function deletePost(postId: string, opts?: { undeliveredOnly?: boolean }): Promise<void> {
  const query = opts?.undeliveredOnly ? "?undelivered_only=true" : ""
  await apiRequest<void>(`/api/posts/${postId}${query}`, { method: "DELETE" })
}

/** Delete the whole Archive for good. It takes no filter: the server refuses any other parameter or status. */
export async function deleteAllPostsByStatus(status: "archived"): Promise<void> {
  await apiRequest<void>(`/api/posts?status=${status}`, { method: "DELETE" })
}

/** Create a new session from a post (for customization) */
export async function customizePost(postId: string): Promise<string> {
  const response = await apiRequest<{ id: string }>("/api/posts/customize", {
    method: "POST",
    body: { post_id: postId },
  })
  return response.id
}

/** Create a shadow DB post for a session post to enable media uploads */
export async function createSessionShadow(
  sessionId: string,
  sessionPostId: string
): Promise<{ db_post_id: string }> {
  return apiRequest<{ db_post_id: string }>("/api/posts/session-shadow", {
    method: "POST",
    body: { session_id: sessionId, session_post_id: sessionPostId },
  })
}
