import type { MediaPreview, Post, PostMedia } from "@/types/post";
import type { CalendarMedia } from "@/types/calendar";
import type { ScheduledPost } from "@/types/scheduled-post";

/** What a thumbnail can draw: a removed attachment (expired, or taken by the media settings) has no file. */
const live = (media: PostMedia[]) => media.filter((m) => m.status !== "removed");

/**
 * The single media item to preview for a scheduled post: the first media across
 * all parts (part-1 media first, then thread segments in order). Returns null
 * when the post has no media. Used both by card thumbnails and by the calendar
 * timeline projection, so every surface previews the same image.
 */
export function firstScheduledMedia(sp: ScheduledPost): MediaPreview | null {
  const m =
    live(sp.postMedia)[0] ?? sp.postSegments.flatMap((s) => live(s.media))[0] ?? null;
  return m
    ? {
        url: m.publicUrl,
        mediaType: m.mediaType,
      }
    : null;
}

/**
 * The single media item to preview for a draft Post: the first
 * media across part-1 then thread segments, mirroring `firstScheduledMedia` so a
 * draft card on the calendar previews the same image its scheduled twin would.
 */
/** One attachment as a calendar card draws it (`CalendarMedia`). */
function toCalendarMedia(m: PostMedia): CalendarMedia {
  return {
    url: m.publicUrl,
    mediaType: m.mediaType,
    ...(m.mimeType === "image/gif" ? { gif: true as const } : {}),
    ...(m.durationSeconds ? { durationSeconds: m.durationSeconds } : {}),
    ...(m.width && m.height ? { width: m.width, height: m.height } : {}),
    ...(m.mediaType === "audio" && m.fileName ? { name: m.fileName } : {}),
  };
}

/**
 * The attachments a calendar card's media block draws: part 1's, else the
 * first thread part that has any — the part `firstScheduledMedia` previews.
 * Undefined when there are none, so an item without media keeps its keys.
 */
export function calendarMediaOf(
  first: PostMedia[],
  parts: { media: PostMedia[] }[],
): CalendarMedia[] | undefined {
  const own = live(first);
  const set = own.length ? own : (parts.map((p) => live(p.media)).find((media) => media.length > 0) ?? []);
  return set.length ? set.map(toCalendarMedia) : undefined;
}

export function firstPostMedia(p: Post): MediaPreview | null {
  const m = live(p.media)[0] ?? p.segments.flatMap((s) => live(s.media))[0] ?? null;
  return m
    ? {
        url: m.publicUrl,
        mediaType: m.mediaType,
      }
    : null;
}
