import type { IntlShape } from "react-intl"
import { audioFormatNames, threadsMaxVideoSeconds, threadsVideoTooLong, tiktokVideoSpecIssue } from "@/lib/mediaTypes"
import { audioNetworkLabels, commentMediaRules, mediaPlatform, networkLabel, mediaRules, postTypes, primaryPostType, type MediaTarget, type NetworkPostType } from "@/lib/networkLimits"
import { platformName } from "@/lib/platformNames"
import { networkName } from "@/lib/capabilities"
import type { PostMedia } from "@/types/post"

/** What the audio rule reads of one audio file (`publish_media_networks.audio_issues`). */
export interface AudioFact {
  mimeType: string
  fileSize: number
}

export interface AttachmentKinds {
  /** The photos, GIFs included (never an audio file). */
  images: number
  videos: number
  gifs: number
  /** The audio files; absent: none. */
  audios?: readonly AudioFact[]
}

type MediaIntl = Pick<IntlShape, "formatMessage" | "locale">

/** English lists take no serial comma (the house style, en-GB); any other language its own form. */
const listLocale = (intl: MediaIntl): string => (intl.locale.startsWith("en") ? "en-GB" : intl.locale)

/** Thread part `part` (1-based) appends " in thread part N" in en, as the backend's `{suffix}` does. */
function inPart(intl: MediaIntl, message: string, part?: number): string {
  if (part === undefined) return message
  return intl.formatMessage(
    { id: "composer.validation.in_thread_part", defaultMessage: "{message} in thread part {part}" },
    { message, part },
  )
}

/**
 * What a comment part refuses where `platform`'s catalog entry holds a comment
 * to less than a post (`comment_media`: Facebook's one photo, no video), as the
 * server's preflight does (`publish_media_meta`). The caller passes only parts
 * that go out as comments: 2+, or every part of an answer to a comment.
 */
export function commentMediaError(
  intl: MediaIntl,
  platform: string | null | undefined,
  { images, videos }: AttachmentKinds,
  part?: number,
): string | null {
  const rules = commentMediaRules(platform)
  if (!rules || (images <= rules.max_images && videos <= rules.max_videos)) return null
  return inPart(intl, intl.formatMessage(
    {
      id: "composer.validation.comment_media",
      defaultMessage: "A {network} comment takes {images, plural, =0 {no photo} one {one photo at most} other {# photos at most}}{videos, plural, =0 {, and no video} one {, and one video at most} other {, and # videos at most}}",
    },
    { network: networkName(platform), images: rules.max_images, videos: rules.max_videos },
  ), part)
}

/** A byte limit as the server writes it (`networks/base.size_label`): whole MB, or GB to one decimal. */
function sizeLabel(bytes: number): string {
  const GB = 1024 ** 3
  return bytes >= GB ? `${Math.floor((bytes * 10) / GB) / 10} GB` : `${Math.floor(bytes / 1024 ** 2)} MB`
}

/**
 * What `platform`'s network refuses of one part's audio files, from the
 * catalog's `max_audios`, `audio_mimes` and `max_audio_bytes` — the server's
 * `audio_issues` word for word in en: a network without audio names the ones
 * that take it, then more audio than it takes, an audio beside any other file,
 * a type it does not take, a file past its size.
 */
export function audioRulesError(
  intl: MediaIntl,
  platform: MediaTarget,
  { images, videos, audios = [] }: AttachmentKinds,
  part?: number,
): string | null {
  if (audios.length === 0) return null
  const rules = mediaRules(platform)
  if (!rules) return null
  // The catalog's label, as the server names it ("LinkedIn Personal").
  const network = networkLabel(mediaPlatform(platform)) ?? platformName(mediaPlatform(platform))
  const say = (message: string) => inPart(intl, message, part)
  const max = rules.max_audios ?? 0
  if (max <= 0) {
    return say(intl.formatMessage(
      { id: "composer.validation.audio_not_supported", defaultMessage: "{network} does not take audio files. Audio goes to: {networks}." },
      { network, networks: audioNetworkLabels().join(", ") },
    ))
  }
  if (audios.length > max) {
    return say(intl.formatMessage(
      { id: "composer.validation.audio_too_many", defaultMessage: "{network} takes {count} {count, plural, one {audio file} other {audio files}} a post." },
      { network, count: max },
    ))
  }
  if (images + videos > 0) {
    return say(intl.formatMessage(
      { id: "composer.validation.audio_not_alone", defaultMessage: "{network} takes an audio file alone in its post." },
      { network },
    ))
  }
  const mimes = rules.audio_mimes
  if (mimes && audios.some((audio) => !mimes.includes(audio.mimeType))) {
    // "MP3 or M4A", "MP3, M4A or WAV": no serial comma, as the server's `_either`.
    const types = new Intl.ListFormat(listLocale(intl), { type: "disjunction" }).format(audioFormatNames(mimes))
    return say(intl.formatMessage(
      { id: "composer.validation.audio_types", defaultMessage: "{network} takes {types} audio." },
      { network, types },
    ))
  }
  const cap = rules.max_audio_bytes
  if (cap && audios.some((audio) => audio.fileSize > cap)) {
    return say(intl.formatMessage(
      { id: "composer.validation.audio_too_large", defaultMessage: "{network} accepts audio files up to {size}." },
      { network, size: sizeLabel(cap) },
    ))
  }
  return null
}

/**
 * What `platform`'s network refuses in one part's media, from its rules in the
 * catalog (`media`: how many images, GIFs and videos, whether they mix), the
 * same as the backend's publish boundary — in en the X and Bluesky texts match
 * the backend's word for word. A network that counts a GIF on its own
 * (`max_gifs` > 0, X) takes one GIF alone; elsewhere a GIF is an image. A network
 * with no catalog entry yet is checked at the server.
 */
export function mediaRulesError(
  intl: MediaIntl,
  platform: MediaTarget,
  attached: AttachmentKinds,
  part?: number,
): string | null {
  const { images, videos, gifs } = attached
  const rules = mediaRules(platform)
  if (!rules) return null
  // Audio's own rule first: alone, and only where the network takes it.
  const audio = audioRulesError(intl, platform, attached, part)
  if (audio) return audio
  const network = platformName(mediaPlatform(platform))
  const say = (message: string) => inPart(intl, message, part)
  const gifEntity = rules.max_gifs > 0
  const still = gifEntity ? images - gifs : images
  for (const [kind, count, max] of [
    ["image", still, rules.max_images], ["gif", gifEntity ? gifs : 0, rules.max_gifs], ["video", videos, rules.max_videos],
  ] as const) {
    if (count > 0 && max === 0) {
      return say(intl.formatMessage(
        { id: "composer.validation.media_kind_none", defaultMessage: "{network} doesn't take {kind, select, image {images} gif {GIFs} other {videos}}" },
        { network, kind },
      ))
    }
  }
  const counts = { network, images: rules.max_images, gifs: rules.max_gifs, videos: rules.max_videos }
  if (gifEntity) {
    if (videos > rules.max_videos) {
      return say(intl.formatMessage(
        { id: "composer.validation.media_max_videos", defaultMessage: "{network} supports at most {count, plural, one {# video} other {# videos}}" },
        { network, count: rules.max_videos },
      ))
    }
    if (gifs > rules.max_gifs || (gifs > 0 && (still > 0 || videos > 0))) {
      return say(intl.formatMessage(
        { id: "composer.validation.media_entity", defaultMessage: "{network} supports up to {images} images, {gifs} GIF, or {videos} video" },
        counts,
      ))
    }
    if (!rules.mix_images_and_video && videos > 0 && still > 0) {
      return say(intl.formatMessage(
        { id: "composer.validation.media_entity_mixed", defaultMessage: "{network} supports up to {images} images, {gifs} GIF, or {videos} video, not mixed media" },
        counts,
      ))
    }
    if (still > rules.max_images) {
      return say(intl.formatMessage(
        { id: "composer.validation.media_max_images", defaultMessage: "{network} supports at most {count, plural, one {# image} other {# images}}" },
        { network, count: rules.max_images },
      ))
    }
    if (images + videos > rules.max_items_per_part) return say(tooManyItems(intl, network, rules.max_items_per_part))
  } else if (!rules.mix_images_and_video) {
    if (still > rules.max_images || videos > rules.max_videos || (still > 0 && videos > 0)) {
      return say(intl.formatMessage(
        { id: "composer.validation.media_one_kind", defaultMessage: "{network} supports up to {images} images or {videos} video, not mixed media" },
        counts,
      ))
    }
  } else if (still + videos > rules.max_items_per_part) {
    return say(tooManyItems(intl, network, rules.max_items_per_part))
  }
  return null
}

function tooManyItems(intl: MediaIntl, network: string, count: number): string {
  return intl.formatMessage(
    { id: "composer.validation.media_max_items", defaultMessage: "{network} supports up to {count} media items per post" },
    { network, count },
  )
}

/**
 * A network whose post type needs media (`media_required`; the account's chosen
 * type, else the network's first) with none attached: what it needs, from the
 * kinds it takes (a video, an image). `chosen` is the type the user picked: with
 * none, the media decide the type, so any type's kinds will do (TikTok: a photo or
 * a video). Said under the account (its row, or the issues list's
 * "{network} {handle}:" prefix), so it names no network again.
 */
export function mediaRequiredError(
  intl: MediaIntl,
  platform: string | null | undefined,
  { images, videos, audios }: AttachmentKinds,
  type: NetworkPostType | null = primaryPostType(platform),
  chosen?: unknown,
): string | null {
  if (!type?.media_required || images + videos + (audios?.length ?? 0) > 0) return null
  const all = postTypes(platform)
  const picked = all.length === 0 || all.some((item) => item.id === chosen)
  // The kind of file each open type starts from: its required one, else any it takes.
  const kinds = (picked ? [type] : all).flatMap((item) => item.required_kind ? [item.required_kind] : item.media_kinds)
  const kind = kinds.every((item) => item === "video") ? "video"
    : kinds.every((item) => item !== "video") ? "image" : "any"
  return intl.formatMessage(
    { id: "composer.validation.media_required", defaultMessage: "Needs {kind, select, video {a video} image {an image} other {a photo or video}}" },
    { kind },
  )
}

/**
 * Threads' longest video, named on the Threads target before it is scheduled or
 * published; in en the text matches the backend's word for word.
 * Threads refused a 393 s video at publish while X and Bluesky took it, so the
 * Threads account alone is blocked, as for Bluesky's video cap.
 */
export function threadsVideoSpecError(intl: MediaIntl, media: PostMedia[]): string | null {
  if (!threadsVideoTooLong(media)) return null
  return intl.formatMessage(
    { id: "composer.validation.threads_video_too_long", defaultMessage: "Threads doesn't accept videos longer than {minutes, plural, one {# minute} other {# minutes}}" },
    { minutes: Math.floor((threadsMaxVideoSeconds() ?? 0) / 60) },
  )
}

/**
 * TikTok's video limits, named on the TikTok target before it is scheduled or
 * published; in en the text matches the backend's word for word.
 * TikTok refused a 15 fps video only at publish, so the TikTok account alone is blocked.
 */
export function tiktokVideoSpecError(intl: MediaIntl, media: PostMedia[]): string | null {
  const issue = tiktokVideoSpecIssue(media)
  if (issue === "frame_rate") {
    return intl.formatMessage({ id: "composer.validation.tiktok_video_frame_rate", defaultMessage: "TikTok needs videos at 23-60 frames per second" })
  }
  if (issue === "dimensions") {
    return intl.formatMessage({ id: "composer.validation.tiktok_video_dimensions", defaultMessage: "TikTok needs videos 360-4096 px wide and tall" })
  }
  return null
}

/** How an image type is named to people, in the order they are listed. */
const IMAGE_TYPE_NAMES: readonly (readonly [string, string])[] = [
  ["image/jpeg", "JPEG"], ["image/png", "PNG"], ["image/gif", "GIF"], ["image/webp", "WebP"],
]

function imageTypeName(mime: string): string {
  return IMAGE_TYPE_NAMES.find(([type]) => type === mime)?.[1] ?? mime.replace(/^image\//, "").toUpperCase()
}

/**
 * The image types `platform`'s catalog entry takes (`media.image_mimes`), when
 * an attached image is of another: a GIF on Instagram, a WebP on LinkedIn — the
 * backend's `unsupported_image_type`. In en a LinkedIn refusal reads as the
 * backend's word for word ("LinkedIn accepts JPEG, PNG and GIF images only": no
 * serial comma, the house style). `imageMimes`: the attached images' MIME types.
 */
export function imageTypeError(intl: MediaIntl, platform: string | null | undefined, imageMimes: readonly string[]): string | null {
  const allowed = mediaRules(platform)?.image_mimes
  if (!allowed || imageMimes.every((mime) => allowed.includes(mime))) return null
  const ordered = [...allowed].sort((a, b) => rank(a) - rank(b))
  const types = new Intl.ListFormat(listLocale(intl), { type: "conjunction" })
    .format(ordered.map(imageTypeName))
  return intl.formatMessage(
    { id: "composer.validation.image_types", defaultMessage: "{network} accepts {types} images only" },
    { network: networkName(platform), types },
  )
}

function rank(mime: string): number {
  const index = IMAGE_TYPE_NAMES.findIndex(([type]) => type === mime)
  return index === -1 ? IMAGE_TYPE_NAMES.length : index
}
