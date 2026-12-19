import { mediaRules, type MediaTarget } from "@/lib/networkLimits"
import type { IntlShape } from "react-intl"
import type { MediaAsset } from "@/services/mediaLibrary"
import type { MediaKind, PostMedia } from "@/types/post"
import { mediaRulesError, type AttachmentKinds } from "@/components/post/postMediaCompatibility"

type Kind = { mediaType: MediaKind; mimeType: string; fileSize?: number }

function kinds(items: Kind[]): AttachmentKinds {
  return {
    images: items.filter((item) => item.mediaType === "image").length,
    videos: items.filter((item) => item.mediaType === "video").length,
    gifs: items.filter((item) => item.mimeType === "image/gif").length,
    audios: items.filter((item) => item.mediaType === "audio").map((item) => ({ mimeType: item.mimeType, fileSize: item.fileSize ?? 0 })),
  }
}

const asKind = (asset: MediaAsset): Kind => ({ mediaType: asset.media_type, mimeType: asset.mime_type, fileSize: asset.file_size })

/**
 * How many files one pick may add: the post's (or part's) free places, held to
 * the strictest account cap less what the post already holds. A selected video
 * or GIF can narrow that cap on a network that sends it alone.
 */
export function libraryPickCap(
  freePlaces: number,
  existing: Pick<PostMedia, "status" | "mediaType" | "mimeType">[],
  platforms: MediaTarget[] = [],
  picked: MediaAsset[] = [],
): number {
  const live = existing.filter((item) => item.status !== "removed")
  const all: Kind[] = [...live, ...picked.map(asKind)]
  const caps = platforms.flatMap((platform) => {
    const rules = mediaRules(platform)
    if (!rules) return []
    let cap = rules.max_items_per_part
    if (!rules.mix_images_and_video && all.some((item) => item.mediaType === "video")) cap = Math.min(cap, rules.max_videos)
    if (rules.max_gifs > 0 && all.some((item) => item.mimeType === "image/gif")) cap = Math.min(cap, rules.max_gifs)
    // An audio file goes alone, where the network takes one (Mastodon, Telegram).
    if (rules.max_audios > 0 && all.some((item) => item.mediaType === "audio")) cap = Math.min(cap, rules.max_audios)
    return [cap - live.length]
  })
  return Math.min(freePlaces, ...caps)
}

/**
 * Why the library picker refuses `next` beside what the post (or part) already
 * holds and what is picked so far, or null when it may join: the composer's own
 * rules — one video per post (`prepareMediaUploadItems`) and each
 * destination's mix (`postMediaCompatibility`): an audio file where the
 * network takes none, or beside other files, is refused as a second video is.
 * A file already failing alone stays the composer's to report.
 */
export function libraryPickRefusal(
  intl: Pick<IntlShape, "formatMessage" | "locale">,
  existing: Pick<PostMedia, "mediaType" | "mimeType" | "status">[],
  picked: MediaAsset[],
  next: MediaAsset,
  platforms: MediaTarget[] = [],
): string | null {
  const before: Kind[] = [
    ...existing.filter((item) => item.status !== "removed"),
    ...picked.map(asKind),
  ]
  const after = [...before, asKind(next)]
  if (next.media_type === "video" && before.some((item) => item.mediaType === "video")
    && (!platforms.length || platforms.some((target) => (mediaRules(target)?.max_videos ?? 1) === 1))) {
    return intl.formatMessage({ id: "composer.media.one_video_only", defaultMessage: "Only one video per post" })
  }
  // Each destination's media rules, from the network catalog.
  const errorOf = (platform: MediaTarget, items: Kind[]) => mediaRulesError(intl, platform, kinds(items))
  for (const platform of new Set(platforms)) {
    // Only a pick that makes a fitting set unfit is refused.
    if (!errorOf(platform, before) && errorOf(platform, after)) return errorOf(platform, after)
  }
  return null
}

/**
 * Places a post (or part) has left for new AI videos (the Generate video window's Variants cap):
 * its free places, held to each ticked network's videos less the ones it holds — one where any takes
 * one, as `libraryPickRefusal`'s one video per post (no network known: one).
 */
export function videoFreePlaces(
  freePlaces: number,
  existing: Pick<PostMedia, "status" | "mediaType">[],
  platforms: MediaTarget[] = [],
): number {
  const videos = existing.filter((item) => item.status !== "removed" && item.mediaType === "video").length
  const perPost = !platforms.length || platforms.some((target) => (mediaRules(target)?.max_videos ?? 1) === 1)
    ? 1
    : Math.min(...platforms.map((target) => mediaRules(target)?.max_videos ?? 1))
  return Math.max(0, Math.min(freePlaces, perPost - videos))
}
