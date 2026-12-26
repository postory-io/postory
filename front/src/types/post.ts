/**
 * TypeScript types for posts matching backend Pydantic schemas
 */

import { baseTextLimit, hardTextLimit, networkCapability, threadMode } from "@/lib/networkLimits"
import type { components } from "@/types/api.generated"
import type { McpClientKind } from "@/types/mcpClient"
import type { PostLabel } from "@/types/postLabel"
import type { NextPart } from "@/types/scheduled-post"

export type PostStatus = "draft" | "scheduled" | "archived"

/** A file's kind: a photo (a GIF too), a video or an audio file. */
export type MediaKind = "image" | "video" | "audio"

export interface PostMedia {
  id: string
  publicUrl: string
  mediaType: MediaKind
  mimeType: string
  fileSize: number
  fileName: string
  status: "pending" | "uploaded" | "removed"
  position: number
  uploadedAt: string | null
  expiresAt: string | null
  /**
   * A video's facts from its moov, read by the backend at confirm;
   * present only when it could read them. Width/height as displayed.
   * The composer's Threads and TikTok checks read them (`lib/mediaTypes`).
   */
  durationSeconds?: number
  width?: number
  height?: number
  frameRate?: number
  /** The description sent with the image; absent: none. */
  altText?: string
  /** The library file it came from or went into; absent: not in the library. */
  assetId?: string
  /**
   * The composer only: the library image that takes this attachment's picture with the next save (put on a background,
   * or back off it). The fields above already show it; the post on the server keeps its own until then, so Discard
   * has nothing to undo and a × drops it with its tile.
   */
  stagedAssetId?: string
  /** A `removed` attachment: "retention" when the user's media auto-delete took its file. */
  removedReason?: string
}

/** Minimal media descriptor for a single thumbnail preview. */
export interface MediaPreview {
  url: string
  mediaType: MediaKind
}

export interface PerConnectionSettings {
  contentOverride?: string | null
  partsOverride?: string[] | null
  topicTag?: string | null
  communityId?: string | null
  shareWithFollowers?: boolean
  isGhost?: boolean
  /** The network's other per-account settings by their schema names (`reply_settings`, `reply_gate`, …). */
  networkSettings?: Record<string, unknown>
  /**
   * The draft goes to this account too (an AI app's one draft for
   * several accounts). The draft's accounts are its primary plus every marked one.
   */
  target?: boolean
  /** This account's own first comment; `""` = no comment on it. Absent = the post's. */
  commentOverride?: string
}

/**
 * The X reply this post answers, snapshotted when it was attached (an AI app
 * over MCP is the only thing that attaches one today — there is no web way to
 * set or edit it). Field names match the backend's `ReplyTargetResponse`
 * one-for-one, so the same shape is accepted straight from the generated types.
 *
 * `author` (a handle, no "@") and `text` are the TARGET's — third-party content.
 * Render them as plain text only; never as markup, never linkified.
 */
export interface ReplyTarget {
  id: string
  /** Permalink of the reply being answered, on X. */
  url: string
  author?: string | null
  text?: string | null
}

/**
 * Whether a platform takes a post's later parts (a reply chain or comments): its
 * network's `thread_mode` in the catalog (`GET /api/networks`).
 */
export function canThread(platform: string | null | undefined): boolean {
  const mode = threadMode(platform)
  return mode === "thread" || mode === "comment"
}

/**
 * Soft, single-post character target for the compose counter + amber warning:
 * the network's base limit (X 280 even though Premium posts up to 25,000),
 * from the network registry (`lib/networkLimits.ts`, `GET /api/networks`).
 */
export function postCharLimit(platform: string | null | undefined): number {
  return baseTextLimit(platform)
}

/**
 * Hard single-post ceiling the publisher enforces when the account's tier is
 * unknown: X's Premium 25,000 (a standard >280 X post is warned, not blocked),
 * every other network its one limit — from the network registry. An account's
 * own ceiling is its connector's `text_limits` (`sessionPostLimits.ts`).
 */
export function postCharHardLimit(platform: string | null | undefined): number {
  return hardTextLimit(platform)
}

/** Whether a platform has ghost posts: its network's `ghost` capability in the catalog. */
export function canGhost(platform: string | null | undefined): boolean {
  const ghost = networkCapability(platform, "ghost")
  return ghost !== null && ghost !== "unsupported"
}

/** A thread part 2..N as returned by the API, with its own media. */
export interface PostSegment {
  id: string
  content: string
  media: PostMedia[]
  /** Seconds after the previous part before this one goes out; null = straight after. */
  delaySeconds?: number | null
}

/** Request shape for one thread part. Part 1 has no `id`; new parts omit `id`. */
export interface PartInput {
  id?: string
  content: string
  mediaIds: string[]
  /** Wait before this part (parts 2..N); null = straight after. Omitted = keep the stored one. */
  delaySeconds?: number | null
}

export interface ConnectionPartInput {
  content: string
}

/** One Publish now still going out, as a list card shows it; `id` is its publish task. */
export interface PublishingDelivery {
  id: string
  socialConnectionId: string
  platform: string
  username: string | null
  displayName: string | null
  avatarUrl: string | null
  startedAt: string
  publishedPartCount: number
  nextPart?: NextPart
}

/**
 * A failed Publish now still waiting on the user (`FailedDeliveryResponse`, the
 * Failed tab's page only): the account it missed, when it was tried and why.
 * `id` is its publish task, the id a retry (`POST /publish-tasks/batch`) takes.
 */
export interface FailedDelivery {
  id: string
  socialConnectionId: string
  platform: string
  username: string | null
  displayName: string | null
  avatarUrl: string | null
  failedAt: string
  failureCode: string | null
  mediaReason: string | null
  publishedPartCount: number
}

/**
 * One copy of a post that went out (`PublishedDeliveryResponse`, Published page
 * only): `kind` is the table it came from — `scheduled` (a repeating post's copy
 * too) or `direct` (Publish now). `platformPostUrl` is its first part's
 * permalink, null when none was recorded or the copy was deleted from its
 * platform. `createdVia` / `clientKind` / `clientLabel` say who asked for it.
 * `failureCode` is set only on a thread that stopped part-way, after its first
 * `publishedPartCount` parts.
 */
export interface PublishedDelivery {
  kind: "scheduled" | "direct"
  id: string
  socialConnectionId: string
  platform: string
  username: string | null
  /** The account's name: its label where it has no @handle (a Telegram chat). */
  displayName?: string | null
  avatarUrl: string | null
  publishedAt: string
  platformPostUrl: string | null
  /** Postory deleted this copy from its platform: it reads "Deleted from X", with no link. */
  platformDeleted?: boolean
  createdVia: string | null
  clientKind: McpClientKind | null
  clientLabel: string | null
  publishedPartCount?: number
  failureCode?: string | null
  /** A TikTok upload delivered to the creator's TikTok inbox: "Sent to your TikTok inbox", no link. */
  tiktokInbox?: boolean
  /** A comment added to the live post, still to go out. */
  nextPart?: NextPart
}

export interface Post {
  id: string
  content: string
  /** Thread parts 2..N (ordered), each with its own media. Part 1 is `content` + `media`. */
  segments: PostSegment[]
  isThread: boolean
  status: PostStatus
  model: string | null
  socialConnectionId: string | null
  socialConnectionPlatform: string | null
  socialConnectionUsername: string | null
  /** The account's name: its label where it has no @handle (a Telegram chat). */
  socialConnectionDisplayName?: string | null
  socialConnectionAvatarUrl: string | null
  topicTag: string | null
  communityId: string | null
  shareWithFollowers: boolean
  isGhost: boolean
  perConnectionSettings?: Record<string, PerConnectionSettings>
  media: PostMedia[]
  createdAt: string
  updatedAt: string
  /** User-controllable timeline anchor (ISO). Drives posts-page sort + calendar draft placement. */
  eventDate: string
  /** A fingerprint of what a save writes (text, versions, comments, settings): a
   *  text save sends back the one it was edited from (`expectEditVersion`). */
  editVersion?: string
  /**
   * Accounts this post has really gone out to (published schedule rows and
   * successful direct publishes), oldest first. Identity for settled posts:
   * an archived or restored multi-account post keeps reading as one.
   */
  deliveredConnectionIds?: string[]
  /** Accounts a Publish now of this post is still out to (a thread waiting on its next
   *  part too, read on load): no Post to or Edit & Schedule meanwhile — the server refuses (409). */
  publishingConnectionIds?: string[]
  /** Accounts the post went to directly (Publish now) whose every such copy Postory
   *  deleted from its platform: the composer says "Deleted from {network}" there. */
  platformDeletedConnectionIds?: string[]
  /** When the post last went out — set only on the posts list's Published page (`status=published`). */
  publishedAt?: string
  /** Each copy that went out, newest first — set only on the Published page. */
  publishedDeliveries?: PublishedDelivery[]
  /** The posts list: each Publish now still going out (a thread waiting on its next part too). */
  publishingDeliveries?: PublishingDelivery[]
  /** The Failed tab only: each failed Publish now still waiting on the user, newest first. */
  failedDeliveries?: FailedDelivery[]
  /** The day the post goes out — set only on the All page (`status=all`), which sorts,
   *  pages and groups by it: its latest delivery, its next pending one, or a draft's event date. */
  listAt?: string
  /**
   * What created this post: `"mcp"` for a connected AI app, `null`/absent for
   * the app itself. Provenance only — nothing branches on it but the card's
   * chip, so a value we do not know renders no chip rather than a wrong one.
   */
  createdVia?: string | null
  /**
   * Who wrote it through its grant: an AI app or an API key
   * (`mcpClientLabel`: the app's self-declared name, e.g. "Claude Code
   * (postory-local)", or the key's name). `null` when unknown — grant or
   * client registration gone, or a row older than the grant link.
   */
  mcpClientKind?: McpClientKind | null
  mcpClientLabel?: string | null
  /**
   * Set only when this post is a reply to a reply the user received on X
   * (attached by an AI app over MCP). The key is absent otherwise, so an
   * ordinary post's shape is unchanged.
   */
  publicationPrices?: {
    connection_id: string
    pricing_version: number
    base_credits: number
    x_root_link_surcharge: number
    credits_per_delivery: number
    pricing_reply_to?: string | null
  }[]
  replyTo?: ReplyTarget | null
  /** The first comment (a reply to part 1) and its wait after the last part. */
  firstComment?: string | null
  firstCommentDelaySeconds?: number | null
  /** The user's tags on this post; absent when it has none. */
  labels?: PostLabel[]
  /** The Auto-plug; absent when the post has none. */
  autoPlug?: AutoPlug
  /** Each delivery's Auto-plug run; absent before one went out with a plug. */
  autoPlugRuns?: AutoPlugRun[]
  /** The latest client review's state; absent when none was asked. */
  clientReview?: components["schemas"]["ClientReviewSummary"]
}

/** When the post gets `minLikes` likes within `windowMinutes`: reply and/or repost. */
export interface AutoPlug {
  minLikes: number
  windowMinutes: number
  /** "" = no reply. */
  reply: string
  repost: boolean
}

export type AutoPlugRunStatus = "watching" | "firing" | "fired" | "not_reached" | "failed" | "canceled"
export type AutoPlugActionStatus = "none" | "pending" | "sending" | "done" | "failed" | "unknown"

/** One delivery's Auto-plug: watching its likes, or what it did. */
export interface AutoPlugRun {
  id: string
  deliveryKind: "scheduled" | "direct"
  deliveryId: string
  socialConnectionId: string
  platform: string
  status: AutoPlugRunStatus
  /** Likes at the last check; null before the first. */
  likes: number | null
  minLikes: number | null
  likesAtFire: number | null
  deadlineAt: string
  replyStatus: AutoPlugActionStatus
  replyUrl: string | null
  repostStatus: AutoPlugActionStatus
  errorCode: string | null
  reason: string | null
  /** Its delivery's part 1 was deleted from the platform: the chip shows nothing. */
  deleted: boolean
}

export interface PaginatedPostsResponse {
  posts: Post[]
  nextCursor: string | null
  hasMore: boolean
}
