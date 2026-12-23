import type { IntlShape } from "react-intl"
import { NETWORK_SETTING_WORDS } from "@/components/post/networkSettingsMessages"
import type { AttachmentKinds } from "@/components/post/postMediaCompatibility"
import type { MediaSize } from "@/components/post/useMediaSizes"
import type { NetworkPostType } from "@/lib/networkLimits"
import type { PostMedia } from "@/types/post"

type Intl = Pick<IntlShape, "formatMessage">

/** A post type's name as the composer shows it: its words, else the catalog's label. */
export function postTypeLabel(intl: Intl, platform: string, type: Pick<NetworkPostType, "id" | "label">): string {
  const words = NETWORK_SETTING_WORDS[`${platform}.post_type`]?.options?.[type.id]
  return words ? intl.formatMessage(words) : type.label
}

/** A width / height ratio as people write it: 0.8 → "4:5", 1.91 → "1.91:1". */
export function ratioLabel(ratio: number): string {
  for (let q = 1; q <= 5; q += 1) {
    const p = Math.round(ratio * q)
    if (p > 0 && Math.abs(p / q - ratio) < 0.001) return `${p}:${q}`
  }
  return `${Number(ratio.toFixed(2))}:1`
}

/** Rounding slack on a ratio, as the backend's `instagram.aspect_ok`. */
const ASPECT_SLACK = 0.01

export interface PostTypeIssueInput {
  /** Part 1's attachments, uploads in flight included. */
  kinds: AttachmentKinds
  /** Part 1's uploaded attachments (their shape is read from these). */
  items: readonly PostMedia[]
  sizeOf: (item: PostMedia) => MediaSize | null
  /** Later parts or a first comment go under the post. */
  hasComments: boolean
}

/**
 * What the chosen post type refuses, from its catalog entry alone (the front
 * mirror of `publish_media_meta`'s Instagram and Facebook checks and of the
 * server's `required_kind`, `networks/validation.py`): a kind of media it does
 * not take, a photo without the video it needs (YouTube's cover is a setting now), more or fewer items than it carries, a photo outside
 * the shape it takes, comments under a type that takes none. Media required
 * and the network's own counts are `postMediaCompatibility`'s.
 */
export function postTypeIssue(intl: Intl, platform: string, type: NetworkPostType | null, input: PostTypeIssueInput): string | null {
  if (!type) return null
  const { kinds, items, sizeOf, hasComments } = input
  const name = postTypeLabel(intl, platform, type)
  const count = kinds.images + kinds.videos
  if ((kinds.images > 0 && !type.media_kinds.includes("image")) || (kinds.videos > 0 && !type.media_kinds.includes("video"))) {
    const only = type.media_kinds.includes("image") ? (type.media_kinds.includes("video") ? "any" : "image") : "video"
    return intl.formatMessage(
      { id: "composer.validation.post_type_kinds", defaultMessage: "{type} takes {kinds, select, video {videos} image {photos} other {photos and videos}} only" },
      { type: name, kinds: only },
    )
  }
  if (type.required_kind === "video" && count > 0 && kinds.videos === 0) {
    return intl.formatMessage(
      { id: "composer.validation.post_type_needs_video", defaultMessage: "Add a video — set its cover in YouTube settings" },
    )
  }
  if (count > type.max_items) {
    return intl.formatMessage(
      { id: "composer.validation.post_type_max", defaultMessage: "{type} takes {kinds, select, video {{count, plural, one {one video} other {up to # videos}}} other {{count, plural, one {one photo or video} other {up to # photos or videos}}}}" },
      { type: name, count: type.max_items, kinds: type.media_kinds.includes("image") ? "any" : "video" },
    )
  }
  if (count > 0 && count < type.min_items) {
    return intl.formatMessage(
      { id: "composer.validation.post_type_min", defaultMessage: "{type} needs at least {count} photos or videos" },
      { type: name, count: type.min_items },
    )
  }
  const aspect = type.image_aspect
  if (aspect && aspect.length === 2) {
    const [low, high] = aspect
    const off = items.some((item) => {
      if (item.mediaType !== "image") return false
      const size = sizeOf(item)
      if (!size) return false
      const ratio = size.width / size.height
      return ratio < low - ASPECT_SLACK || ratio > high + ASPECT_SLACK
    })
    if (off) {
      return intl.formatMessage(
        { id: "composer.validation.post_type_aspect", defaultMessage: "{type}: photos must be between {low} and {high}" },
        { type: name, low: ratioLabel(low), high: ratioLabel(high) },
      )
    }
  }
  if (!type.comments && hasComments) {
    return intl.formatMessage(
      { id: "composer.validation.post_type_no_comments", defaultMessage: "{type} takes no comments: remove the other parts and the first comment" },
      { type: name },
    )
  }
  return null
}
