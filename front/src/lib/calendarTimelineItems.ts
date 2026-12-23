/**
 * Pure row -> timeline-item mappers.
 *
 * They live outside `services/calendarTimeline` so modules that only need the
 * mapping (the schedule-created broadcast in `calendarFeedEvents`) don't have to
 * import the service that fetches — which imports `services/scheduled-posts`
 * and would close an import cycle. `calendarTimeline` re-exports both, so every
 * existing call site is unchanged.
 */
import { approvedMedia, deliveryContent, deliveryIsThread, deliveryPartCount } from "@/lib/approvedDelivery";
import { calendarMediaOf, firstPostMedia, firstScheduledMedia } from "@/lib/postMedia";
import { postTypeFor, postTypes } from "@/lib/networkLimits";
import { mediaKindOf } from "@/lib/mediaTypes";
import type { McpClientKind } from "@/types/mcpClient";
import type { FailedDelivery, Post } from "@/types/post";
import type { NextPart, ScheduledPost } from "@/types/scheduled-post";
import type { CalendarPostItem } from "@/types/calendar";
import type { PostLabel } from "@/types/postLabel";

/**
 * How much of a post's copy a timeline item keeps: enough for the richest
 * card (Day, four lines across a wide column), never the whole post.
 */
export const CONTENT_PREVIEW_CHARS = 280;

/** The media list and part count a card draws, each only when it says something. */
function cardFacts(media: CalendarPostItem["media"], parts: number) {
  return {
    ...(media ? { media } : {}),
    ...(parts > 1 ? { partCount: parts } : {}),
  };
}

/** Convert a UTC ISO timestamp into local "YYYY-MM-DD" and "HH:MM:SS". */
function splitLocal(iso: string): { date: string; time: string } {
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  const date = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  const time = `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
  return { date, time };
}

/**
 * A draft card also carries where the post is headed, which a `ScheduledPost`
 * row would answer on its own.
 *
 * Kept as an extra field on the item instead of a new member of
 * `CalendarPostItem` so the timeline types stay the shape of a schedule row;
 * read it through `draftTargetIds`.
 */
type DraftTargets = { draftTargetIds?: string[] };

/**
 * Accounts a draft is meant for: where it has already gone out, plus every
 * account the composer wrote a per-account version for, plus every account an
 * AI app marked as a target, plus its primary.
 *
 * Without this a draft composed for X + Threads rendered as a single-account (or
 * "No account") card, and its own Publish-now button disappeared.
 */
function draftTargetsOf(p: Post): string[] {
  const ids = new Set<string>();
  for (const id of p.deliveredConnectionIds ?? []) ids.add(id);
  for (const [id, entry] of Object.entries(p.perConnectionSettings ?? {})) {
    const hasVersion =
      typeof entry?.contentOverride === "string" ||
      (Array.isArray(entry?.partsOverride) && entry.partsOverride.length > 0);
    // An AI app's draft for several accounts marks each extra account as a
    // target (`draftTargetConnectionIds` in components/post/draftTargets).
    if (hasVersion || entry?.target === true) ids.add(id);
  }
  if (p.socialConnectionId) ids.add(p.socialConnectionId);
  return [...ids];
}

/**
 * A draft's labels, when the post read carries them (`PostResponse.labels`);
 * undefined when the client's `Post` does not map them (yet).
 */
export function labelsOf(p: Post): PostLabel[] | undefined {
  const labels = (p as Post & { labels?: PostLabel[] }).labels;
  return Array.isArray(labels) ? labels : undefined;
}

/** Who wrote it, for the card's header: only what is known. */
function sourceOf(
  createdVia: string | null | undefined,
  clientKind: McpClientKind | null | undefined,
  clientLabel: string | null | undefined,
): Pick<CalendarPostItem, "createdVia" | "clientKind" | "clientLabel"> {
  return {
    ...(createdVia ? { createdVia } : {}),
    ...(clientKind || clientLabel ? { clientKind: clientKind ?? null, clientLabel: clientLabel ?? null } : {}),
  };
}

/** The draft's delivery targets, for a card that only has the timeline item. */
export function draftTargetIds(item: CalendarPostItem): string[] {
  const ids = (item as CalendarPostItem & DraftTargets).draftTargetIds;
  return Array.isArray(ids) ? ids : [];
}

export function scheduledPostToTimelineItem(sp: ScheduledPost): CalendarPostItem {
  const { date, time } = splitLocal(sp.scheduledAt);
  // What the row will SEND: a frozen row's approved attachments in their
  // approved order (a TikTok confirmation's reordered photos), else the draft's.
  const frozen = approvedMedia(sp);
  const sent = frozen
    ? { postMedia: frozen[0] ?? [], postSegments: frozen.slice(1).map((media) => ({ content: "", media })) }
    : { postMedia: sp.postMedia, postSegments: sp.postSegments };
  const media = calendarMediaOf(sent.postMedia, sent.postSegments);
  // The card names who wrote the post, not who scheduled it: the row's own only where the post kept none.
  const author = sp.postAuthor ?? sp;
  if (media?.[0] && sp.videoCoverTimestampMs != null) {
    media[0].coverTimestampMs = sp.videoCoverTimestampMs;
  }
  // A TikTok photo delivery keeps its delivered order; the cover is marked where it sits.
  const coverAt = sp.photoCoverMediaId ? sent.postMedia.filter((m) => m.status !== "removed").findIndex((m) => m.id === sp.photoCoverMediaId) : -1;
  if (media?.[coverAt]) media[coverAt].cover = true;
  return {
    type: "post",
    id: sp.id,
    postId: sp.postId,
    date,
    startTime: time,
    scheduledAt: sp.scheduledAt,
    mode: sp.mode,
    status: sp.status,
    // What the row will SEND, not what the draft currently says: an AI-app row
    // is frozen on the copy the user approved, and the draft stays editable.
    contentPreview: (deliveryContent(sp) ?? "").slice(0, CONTENT_PREVIEW_CHARS),
    isThread: deliveryIsThread(sp),
    // …and the card has to SAY so, or the approved copy above reads as the
    // draft and editing the draft looks like it would change this send.
    approvedDelivery: sp.approvedDelivery
      ? {
          clientKind: sp.approvedDelivery.clientKind,
          clientLabel: sp.approvedDelivery.clientLabel,
          source: sp.approvedDelivery.source,
        }
      : null,
    // …and if the copy is an ANSWER, the card has to say that too: the preview
    // alone reads as a stand-alone post next to an inline Publish now.
    // Conditional spread, so an ordinary item keeps exactly the keys it had.
    ...(sp.replyTo ? { replyTo: sp.replyTo } : {}),
    failureCode: sp.failureCode,
    mediaReason: sp.mediaReason,
    publishedPartCount: sp.publishedPartCount,
    platformPostUrl: sp.platformPostUrl,
    previewMedia: firstScheduledMedia({ ...sp, ...sent }),
    socialConnectionId: sp.socialConnectionId,
    socialConnectionPlatform: sp.socialConnectionPlatform,
    socialConnectionUsername: sp.socialConnectionUsername,
    socialConnectionDisplayName: sp.socialConnectionDisplayName ?? null,
    socialConnectionAvatarUrl: sp.socialConnectionAvatarUrl,
    // The calendar's own facts, each only when it says
    // something, so an ordinary row keeps exactly the keys it had.
    ...sourceOf(author.createdVia, author.clientKind, author.clientLabel),
    ...(sp.labels?.length ? { labels: sp.labels } : {}),
    ...(sp.tiktokInbox ? { tiktokInbox: true } : {}),
    ...(sp.deliveryStage ? { deliveryStage: sp.deliveryStage } : {}),
    ...(sp.nextPart ? { nextPart: sp.nextPart } : {}),
    ...(sp.platformDeleted ? { platformDeleted: true } : {}),
    ...((sp.platformPostIds ?? []).some(Boolean) || sp.platformPostId
      ? { hasPlatformIds: true as const }
      : {}),
    ...(sp.repeatInterval
      ? { repeatInterval: sp.repeatInterval, repeatUntil: sp.repeatUntil ?? null }
      : {}),
    ...(sp.postType ? { postType: sp.postType } : {}),
    ...(sp.clientReview ? { clientReview: sp.clientReview } : {}),
    ...cardFacts(media, deliveryPartCount(sp)),
  };
}

/**
 * The moment a scheduled row is shown at: one that went out, when it did
 * (`publishedAt`), not its planned slot — a reminder marked published days
 * early, or a send that crossed midnight, reads and sits on its real day.
 * Any other row, and one with no recorded delivery time, at
 * its slot. Display and order only: every action reads `scheduledAt`.
 */
export function rowShownAt(sp: Pick<ScheduledPost, "status" | "publishedAt" | "scheduledAt">): string {
  return (sp.status === "published" && sp.publishedAt) || sp.scheduledAt;
}

/** A scheduled row where the calendar draws it (`rowShownAt`). */
export function shownScheduledPostToTimelineItem(sp: ScheduledPost): CalendarPostItem {
  const item = scheduledPostToTimelineItem(sp);
  if (sp.status !== "published" || !sp.publishedAt) return item;
  const { date, time } = splitLocal(sp.publishedAt);
  return { ...item, date, startTime: time, publishedAt: sp.publishedAt };
}

/**
 * The kind of post a draft is set to send from its primary account, where
 * that network has several (an Instagram reel): its stored setting, else what
 * part 1's media make it (`postTypeFor`: Instagram's 2+ a carousel), as the
 * composer and the server read it.
 */
function draftPostType(p: Post): { postType?: string } {
  if (postTypes(p.socialConnectionPlatform).length < 2) return {};
  const stored = p.socialConnectionId ? p.perConnectionSettings?.[p.socialConnectionId]?.networkSettings?.post_type : undefined;
  const id = postTypeFor(p.socialConnectionPlatform, stored, p.media.length, p.media[0]?.mediaType)?.id;
  return id ? { postType: id } : {};
}

/**
 * The title a draft's primary account settings give it, where its kind has one
 * (catalog `title_field`: a YouTube video's title, a Pin's).
 */
function draftTitle(p: Post): { title?: string } {
  const settings = p.socialConnectionId ? p.perConnectionSettings?.[p.socialConnectionId]?.networkSettings : undefined;
  if (!settings) return {};
  const kind = postTypeFor(p.socialConnectionPlatform, settings.post_type, p.media.length, p.media[0]?.mediaType);
  const field = kind?.title_field ?? postTypes(p.socialConnectionPlatform).find((t) => t.title_field)?.title_field;
  const value = field ? settings[field] : undefined;
  return typeof value === "string" && value.trim() ? { title: value.trim() } : {};
}

/**
 * Project a draft onto the timeline, anchored to its eventDate. The resulting
 * card renders neutral with a Draft badge; its namespaced id cannot collide
 * with a ScheduledPost id.
 */
export function draftPostToTimelineItem(p: Post): CalendarPostItem {
  const { date, time } = splitLocal(p.eventDate);
  const item: CalendarPostItem & DraftTargets = {
    type: "post",
    id: `draft:${p.id}`,
    postId: p.id,
    date,
    startTime: time,
    scheduledAt: p.eventDate,
    mode: "auto", // filler — not read once postStatus is set
    status: "pending", // filler — not read once postStatus is set
    postStatus: "draft",
    contentPreview: (p.content ?? "").slice(0, CONTENT_PREVIEW_CHARS),
    isThread: p.isThread,
    failureCode: null,
    mediaReason: null,
    platformPostUrl: null,
    previewMedia: firstPostMedia(p),
    socialConnectionId: p.socialConnectionId ?? "",
    socialConnectionPlatform: p.socialConnectionPlatform,
    socialConnectionUsername: p.socialConnectionUsername,
    socialConnectionDisplayName: p.socialConnectionDisplayName ?? null,
    socialConnectionAvatarUrl: p.socialConnectionAvatarUrl,
    draftTargetIds: draftTargetsOf(p),
    ...draftPostType(p),
    ...draftTitle(p),
    ...(p.replyTo ? { replyTo: p.replyTo } : {}),
    ...(labelsOf(p)?.length ? { labels: labelsOf(p) } : {}),
    ...sourceOf(p.createdVia, p.mcpClientKind, p.mcpClientLabel),
    ...(p.clientReview ? { clientReview: p.clientReview } : {}),
    ...(p.mcpClientKind || p.mcpClientLabel
      ? { clientKind: p.mcpClientKind ?? null, clientLabel: p.mcpClientLabel ?? null }
      : {}),
    ...cardFacts(calendarMediaOf(p.media, p.segments), p.isThread ? 1 + p.segments.length : 1),
    ...(p.status === "draft" && p.failedDeliveries?.length ? { draftFailed: true } : {}),
  };
  return item;
}

/**
 * A post in the Archive on the timeline, at its event date as a draft is: no
 * delivery, its own id prefix (a restored draft's card is another card).
 */
export function archivedPostToTimelineItem(p: Post): CalendarPostItem {
  return { ...draftPostToTimelineItem(p), id: `archived:${p.id}`, postStatus: "archived" };
}

/**
 * A failed Publish now still waiting on the user (`Post.failedDeliveries`, read
 * from the posts list's Failed page), as a Failed card at the moment it was
 * tried, on the account it missed. A "Publish now" delivery like
 * the History cards (`direct:` id, `delivery: "direct"`): no schedule action
 * takes it; its Retry is a Publish now retry of that delivery.
 */
export function directFailureToTimelineItem(p: Post, d: FailedDelivery): CalendarPostItem {
  const { date, time } = splitLocal(d.failedAt);
  return {
    type: "post",
    id: `direct:${d.id}`,
    postId: p.id,
    date,
    startTime: time,
    scheduledAt: d.failedAt,
    mode: "auto",
    status: "failed",
    delivery: "direct",
    contentPreview: (p.content ?? "").slice(0, CONTENT_PREVIEW_CHARS),
    isThread: p.isThread,
    failureCode: d.failureCode,
    mediaReason: d.mediaReason,
    publishedPartCount: d.publishedPartCount,
    platformPostUrl: null,
    previewMedia: firstPostMedia(p),
    socialConnectionId: d.socialConnectionId,
    socialConnectionPlatform: d.platform,
    socialConnectionUsername: d.username,
    socialConnectionDisplayName: d.displayName,
    socialConnectionAvatarUrl: d.avatarUrl,
    ...(labelsOf(p)?.length ? { labels: labelsOf(p) } : {}),
    ...sourceOf(p.createdVia, p.mcpClientKind, p.mcpClientLabel),
    ...cardFacts(calendarMediaOf(p.media, p.segments), p.isThread ? 1 + p.segments.length : 1),
  };
}

/** One "Publish now" delivery as `GET /calendar/history/publications` sends it. */
export interface DirectPublication {
  id: string;
  post_id: string;
  social_connection_id: string;
  social_connection_platform: string | null;
  social_connection_username: string | null;
  social_connection_display_name?: string | null;
  social_connection_avatar_url: string | null;
  delivered_at: string;
  content: string | null;
  is_thread: boolean;
  /** The thread's planned parts (the card's "N parts" chip). */
  part_count?: number;
  published_part_count: number;
  /** Still going out: `delivered_at` is when it started, `next_part` its thread's wait between parts. */
  publishing?: boolean;
  next_part?: NextPart | null;
  failure_code?: string | null;
  platform_post_url: string | null;
  has_platform_ids: boolean;
  platform_deleted: boolean;
  preview_media: { url: string; media_type: string | null } | null;
  /** Who wrote the post. */
  created_via: string | null;
  client_kind?: McpClientKind | null;
  client_label?: string | null;
  labels: PostLabel[];
  post_type?: string | null;
}

/** The delivery id a card stands for (a `ScheduledPost` row's, or a direct publication's without its prefix). */
export function deliveryIdOf(item: CalendarPostItem): string {
  return item.delivery === "direct" ? item.id.replace(/^direct:/, "") : item.id;
}

/**
 * A "Publish now" delivery as a History card (D02), placed at the time it went
 * out. Its id is prefixed so no schedule action or feed key can take it for a
 * `ScheduledPost` row.
 */
export function directPublicationToTimelineItem(d: DirectPublication): CalendarPostItem {
  const { date, time } = splitLocal(d.delivered_at);
  return {
    type: "post",
    id: `direct:${d.id}`,
    postId: d.post_id,
    date,
    startTime: time,
    scheduledAt: d.delivered_at,
    mode: "auto",
    status: d.publishing ? "publishing" : "published",
    ...(d.next_part ? { nextPart: d.next_part } : {}),
    delivery: "direct",
    contentPreview: (d.content ?? "").slice(0, CONTENT_PREVIEW_CHARS),
    isThread: d.is_thread,
    ...((d.part_count ?? 1) > 1 ? { partCount: d.part_count } : {}),
    failureCode: d.failure_code ?? null,
    mediaReason: null,
    publishedPartCount: d.published_part_count,
    platformPostUrl: d.platform_post_url,
    previewMedia: d.preview_media
      ? { url: d.preview_media.url, mediaType: mediaKindOf(d.preview_media.media_type) }
      : null,
    socialConnectionId: d.social_connection_id,
    socialConnectionPlatform: d.social_connection_platform,
    socialConnectionUsername: d.social_connection_username,
    socialConnectionDisplayName: d.social_connection_display_name ?? null,
    socialConnectionAvatarUrl: d.social_connection_avatar_url,
    ...sourceOf(d.created_via, d.client_kind, d.client_label),
    ...(d.labels?.length ? { labels: d.labels } : {}),
    ...(d.platform_deleted ? { platformDeleted: true } : {}),
    ...(d.has_platform_ids ? { hasPlatformIds: true as const } : {}),
    ...(d.post_type ? { postType: d.post_type } : {}),
  };
}
