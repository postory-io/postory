import type { IntlShape } from "react-intl"
import { toast } from "sonner"
import { ApiError, isLimitError } from "@/services/api"
import { fileChangedText, refusalText } from "@/lib/apiErrorText"
import { ImageProcessingError } from "@/lib/imageProcessing"
import type { PostMediaResponse } from "@/services/media"
import { MAX_AUDIO_SIZE, mediaAltFacts, resolveMediaFile, videoFacts } from "@/lib/mediaTypes"
import { checkVideoWithinPlan } from "@/lib/videoUpload"
import { studioMutationError } from "@/lib/studioMutationError"
import { uuidV4 } from "@/lib/uuid"
import type { PostMedia } from "@/types/post"

export interface UploadItem {
  id: string
  file: File
  progress: number
  status: "uploading" | "error" | "done"
  error?: string
  /** false: a final refusal (`isFinalRefusal`: too large, damaged, empty) — the tile offers removal only. */
  retryable?: boolean
  isVideo?: boolean
  /** An audio file: never a video, never a photo. */
  isAudio?: boolean
  /** A re-upload of an expired file: the id it takes the place of. */
  standsInFor?: string
}

/** A file on the post although its upload was aborted (`abortUploads`): it landed first. */
export interface LandedUpload {
  media: PostMediaResponse
  /** It was a re-upload of this expired file. */
  standsInFor?: string
}

/**
 * What a post really holds: an expired attachment (status "removed") takes no
 * place and is no video — the server counts only pending and uploaded files,
 * and replacing an expired video with a new one must not be refused.
 */
export function liveMedia<T extends Pick<PostMedia, "status">>(media: T[]): T[] {
  return media.filter((item) => item.status !== "removed")
}

/** Upload responses omit poster metadata; preserve that exact existing shape. */
export function uploadedMediaToPostMedia(
  media: PostMediaResponse & { alt_text?: string | null; asset_id?: string | null },
): PostMedia {
  return {
    id: media.id,
    publicUrl: media.public_url,
    mediaType: media.media_type,
    mimeType: media.mime_type,
    fileSize: media.file_size,
    fileName: media.file_name,
    status: media.status as PostMedia["status"],
    position: media.position,
    uploadedAt: media.uploaded_at,
    expiresAt: media.expires_at,
    ...videoFacts(media),
    ...mediaAltFacts(media),
  }
}

/**
 * `items` join `list` (one already there is skipped). With `replacedId` (an AI
 * image edit: the server put the new image in that media's place and took the
 * old one off the post) the first item takes the old one's slot and position
 * and the old one leaves; one not in `list` is simply appended.
 */
export function placeMedia(list: PostMedia[], items: PostMedia[], replacedId?: string | null): PostMedia[] {
  const fresh = items.filter((item) => !list.some((m) => m.id === item.id))
  const at = replacedId ? list.findIndex((m) => m.id === replacedId) : -1
  if (at < 0) return [...list, ...fresh]
  const [first, ...rest] = fresh
  if (!first) return list.filter((m) => m.id !== replacedId)
  const next = [...list]
  next.splice(at, 1, { ...first, position: list[at].position })
  return [...next, ...rest]
}

/** Capacity/slicing belongs to the post/part facade; file admission is identical. */
export function prepareMediaUploadItems(
  files: File[],
  /** Videos the post already holds (a boolean: one or none). */
  videosHeld: number | boolean,
  plan: string | undefined,
  formatMessage: IntlShape["formatMessage"],
  /** The most videos the post's networks take (`studioVideoMax`: an Instagram carousel's 20); one by default. */
  maxVideos = 1,
): UploadItem[] {
  const items: UploadItem[] = []
  const held = Number(videosHeld)
  for (const file of files) {
    const resolved = resolveMediaFile(file, { audio: true })
    if (!resolved) {
      toast.error(formatMessage(
        { id: "composer.media.unsupported_type", defaultMessage: "Unsupported file type: {name}" },
        { name: file.name },
      ))
      continue
    }
    if (file.size === 0) {
      // The server refuses an empty file with this text (422): say it before any request.
      toast.error(formatMessage(
        { id: "composer.media.upload_refused", defaultMessage: "{name}: {reason}" },
        { name: file.name, reason: formatMessage({ id: "media_library.upload_empty", defaultMessage: "Uploaded file is empty" }) },
      ))
      continue
    }
    if (resolved.isAudio && file.size > MAX_AUDIO_SIZE) {
      // The server's cap on every plan (413), said before any request.
      toast.error(audioTooLargeMessage(file.name, formatMessage))
      continue
    }
    if (resolved.isVideo && !checkVideoWithinPlan(resolved.file, plan, formatMessage)) continue
    if (resolved.isVideo && held + items.filter((item) => item.isVideo).length >= maxVideos) {
      toast.error(videoLimitMessage(maxVideos, formatMessage))
      continue
    }
    items.push({
      id: uuidV4(), file: resolved.file, progress: 0, status: "uploading", isVideo: resolved.isVideo,
      ...(resolved.isAudio && { isAudio: true }),
    })
  }
  return items
}

/** The upload endpoints' refusals whose fixed English detail says the reason (status, or code). */
const UPLOAD_REFUSAL_STATUSES = new Set([413, 422])
const UPLOAD_REFUSAL_CODES = new Set(["upload_not_found", "upload_link_expired"])

/** A file endpoint's refusal in our own words, for a reader of another language than the server's. */
function uploadRefusal(status: number, formatMessage: IntlShape["formatMessage"]): string {
  return status === 413
    ? formatMessage({ id: "composer.media.refused_too_large", defaultMessage: "This file is too large." })
    : formatMessage({ id: "composer.media.refused_file", defaultMessage: "This file can't be used. Try another one." })
}

/**
 * Why `item` didn't upload, naming the file: a file the browser can't read or
 * shrink (by its code), an upload endpoint's refusal (its detail), a coded
 * studio refusal, else a retry line. Toasted and shown on the tile alike, on
 * all three upload surfaces.
 */
export function mediaUploadFailure(error: unknown, item: UploadItem, intl: Pick<IntlShape, "locale" | "formatMessage">): string {
  const { formatMessage } = intl
  if (isLimitError(error)) {
    return formatMessage({ id: "composer.media.upload_limit_reached", defaultMessage: "Upload limit reached" })
  }
  const name = item.file.name
  const changed = fileChangedText(error, intl)
  const reason = changed
    ? formatMessage({ id: "composer.media.upload_refused", defaultMessage: "{name}: {reason}" }, { name, reason: changed })
    : error instanceof ImageProcessingError
    ? error.code === "image_unreadable"
      ? formatMessage({ id: "composer.media.upload_unreadable", defaultMessage: "{name} can't be read as an image — it may be damaged." }, { name })
      : formatMessage({ id: "composer.media.upload_too_large", defaultMessage: "{name} is still too large after compression. Try a smaller image." }, { name })
    : error instanceof ApiError && !error.detailData && error.detail
      && (UPLOAD_REFUSAL_STATUSES.has(error.status) || UPLOAD_REFUSAL_CODES.has(error.code ?? ""))
      ? formatMessage({ id: "composer.media.upload_refused", defaultMessage: "{name}: {reason}" }, { name, reason: refusalText(error, intl, error.detail, uploadRefusal(error.status, formatMessage)) })
      : studioMutationError(
        error,
        formatMessage({ id: "composer.media.upload_file_failed_retry", defaultMessage: "{name} didn't upload. Try again." }, { name }),
        formatMessage,
      )
  toast.error(reason)
  return reason
}

/** An audio file past the 50 MB every plan takes. */
export function audioTooLargeMessage(name: string, formatMessage: IntlShape["formatMessage"]): string {
  return formatMessage({ id: "composer.media.audio_too_large", defaultMessage: "{name} exceeds the 50 MB audio limit" }, { name })
}

function videoLimitMessage(maxVideos: number, formatMessage: IntlShape["formatMessage"]): string {
  return maxVideos === 0
    ? formatMessage({ id: "composer.media.no_videos", defaultMessage: "This destination does not accept videos." })
    : maxVideos > 1
    ? formatMessage({ id: "composer.media.max_videos_per_post", defaultMessage: "Maximum {max} videos per post" }, { max: maxVideos })
    : formatMessage({ id: "composer.media.one_video_only", defaultMessage: "Only one video per post" })
}

/**
 * Why a failed tile's Retry may not upload now, or null: the limits a new file
 * meets (`addFiles`), read against what the post holds at the moment of Retry —
 * other files may have filled its places since this one failed.
 */
export function retryLimitMessage(
  item: UploadItem,
  media: Pick<PostMedia, "status" | "mediaType">[],
  uploads: UploadItem[],
  cap: number,
  maxVideos: number,
  formatMessage: IntlShape["formatMessage"],
): string | null {
  const held = liveMedia(media)
  const others = uploads.filter((u) => u.id !== item.id && u.status !== "error")
  if (held.length + others.length >= cap) {
    return formatMessage({ id: "composer.media.max_per_post", defaultMessage: "Maximum {max} media per post" }, { max: cap })
  }
  if (item.isVideo && held.filter((m) => m.mediaType === "video").length + others.filter((u) => u.isVideo).length >= maxVideos) {
    return videoLimitMessage(maxVideos, formatMessage)
  }
  return null
}
