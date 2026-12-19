/**
 * Shared media type rules for uploads (single post, thread parts, chat).
 *
 * Mirrors the backend allowlist in `back/app/services/media.py`. Centralizing
 * this keeps the upload hooks (`useMediaUpload`, `useThreadComposer`,
 * `useSessionMediaUpload`) consistent for both images and videos.
 */
import { mediaRules } from "@/lib/networkLimits"
import type { MediaKind } from "@/types/post"

export const ALLOWED_IMAGE_TYPES = ["image/jpeg", "image/png", "image/webp", "image/gif"]
export const ALLOWED_VIDEO_TYPES = ["video/mp4", "video/quicktime"]
/** MP3, M4A, WAV and OGG/Opus under each name a browser gives them (`media_types.ALLOWED_AUDIO_TYPES`). */
export const ALLOWED_AUDIO_TYPES = [
  "audio/mpeg", "audio/mp3", "audio/mp4", "audio/x-m4a", "audio/m4a", "audio/wav", "audio/x-wav",
  "audio/wave", "audio/vnd.wave", "audio/ogg", "audio/opus",
]
/** Photos and videos: what the chat's own input and the feedback form take (no audio). */
export const VISUAL_TYPES = [...ALLOWED_IMAGE_TYPES, ...ALLOWED_VIDEO_TYPES]
/** The audio an AI video's model and a voice read (`references.AUDIO_MIMES`): MP3 or WAV. The chat takes any audio Media does. */
export const MODEL_AUDIO_TYPES = ["audio/mpeg", "audio/mp3", "audio/wav", "audio/x-wav", "audio/wave", "audio/vnd.wave"]
/** What the chat's attach tile takes: photos, videos and audio. */
export const CHAT_TYPES = [...VISUAL_TYPES, ...ALLOWED_AUDIO_TYPES]
/** The documents a chat message takes (the server's `documents.DOCUMENT_EXTENSIONS`), by type and extension. */
const DOCUMENT_EXT_TO_MIME: Record<string, string> = {
  pdf: "application/pdf",
  docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  txt: "text/plain",
  md: "text/markdown",
}
export const CHAT_DOCUMENT_TYPES = Object.values(DOCUMENT_EXT_TO_MIME)
/** One document's size cap (`documents.MAX_DOCUMENT_SIZE`); a PDF also takes at most 30 pages, checked by the server. */
export const MAX_DOCUMENT_SIZE = 10 * 1024 * 1024 // 10 MB
/** What the chat's file picker takes: its media and documents, their extensions too (a browser often names no type for .md). */
export const CHAT_ACCEPT = [...CHAT_TYPES, ...CHAT_DOCUMENT_TYPES, ...Object.keys(DOCUMENT_EXT_TO_MIME).map((ext) => `.${ext}`)].join(",")

/** A chat document's MIME type: its own when the server takes it, else its extension's (".md" often comes with none); null when it is no document. */
export function chatDocumentType(file: File): string | null {
  if (CHAT_DOCUMENT_TYPES.includes(file.type)) return file.type
  // A blank or other type ("text/x-markdown", "application/zip") falls back; a photo, video or audio stays what the browser says.
  if (/^(image|video|audio)\//.test(file.type)) return null
  const ext = file.name.split(".").pop()?.toLowerCase() ?? ""
  return DOCUMENT_EXT_TO_MIME[ext] ?? null
}

/** Every file a post or the library takes. */
export const ALL_ALLOWED_TYPES = [...VISUAL_TYPES, ...ALLOWED_AUDIO_TYPES]
/** A file picker's `accept` for every type: the audio extensions too, for a system that names an .m4a or .opus its own way. */
export const ALL_ACCEPT = [...ALL_ALLOWED_TYPES, ".mp3", ".m4a", ".wav", ".ogg", ".opus"].join(",")

export const MAX_IMAGE_SIZE = 8 * 1024 * 1024 // 8 MB
export const MAX_VIDEO_SIZE = 100 * 1024 * 1024 // 100 MB (feedback flow; free-plan base)
/** One audio file on every plan (`media_types.MAX_AUDIO_SIZE`: Telegram's bot ceiling). */
export const MAX_AUDIO_SIZE = 50 * 1024 * 1024 // 50 MB

// Post video upload cap — ONE cap for everyone since the 2026-08 pay-as-you-go
// sunset (there are no plan tiers left to differ by). Mirrors the single
// `max_video_bytes` in `back/app/plans.py`.
export const FREE_MAX_VIDEO_SIZE = 4 * 1024 * 1024 * 1024 // 4 GB
export const PAID_MAX_VIDEO_SIZE = FREE_MAX_VIDEO_SIZE

/** Video upload cap in bytes. Plan-independent post-sunset; the parameter
 *  survives so legacy plan slugs on stale sessions change nothing. */
export function videoSizeLimit(plan?: string | null): number {
  void plan
  return FREE_MAX_VIDEO_SIZE
}

/** Bluesky's video cap (a publish cap, not an upload cap), from the network
 *  catalog: `GET /api/networks`, the provider's number. Null until it arrives. */
export function blueskyVideoLimit(): number | null {
  return mediaRules("bluesky")?.max_video_bytes ?? null
}

/**
 * Largest video in `sizes` over `max`, or null when all fit (or no cap is known).
 * Pass raw byte sizes (PostMedia.fileSize, or File.size for in-flight uploads).
 */
export function oversizedVideo(sizes: number[], max: number | null | undefined): number | null {
  if (!max) return null
  const over = sizes.filter((s) => s > max)
  return over.length > 0 ? Math.max(...over) : null
}

/** Threads' longest video, from the network catalog (null until it arrives). */
export function threadsMaxVideoSeconds(): number | null {
  return mediaRules("threads")?.max_video_seconds ?? null
}

const FRAME_RATE_SLACK = 0.5

interface VideoFactsInput {
  mediaType: string
  durationSeconds?: number
  width?: number
  height?: number
  frameRate?: number
}

/**
 * A video longer than Threads takes, checked before a Threads
 * target is scheduled or published; publish_media_preflight.py enforces the
 * same on every publish path. A length the backend could not read is absent
 * and never blocks. No width or frame-rate limit: Threads fits those itself.
 */
export function threadsVideoTooLong(media: VideoFactsInput[]): boolean {
  const maxSeconds = threadsMaxVideoSeconds()
  return !!maxSeconds && media.some((item) =>
    item.mediaType === "video" && item.durationSeconds !== undefined && item.durationSeconds > maxSeconds)
}

/**
 * TikTok's video spec (Content Posting API media transfer guide): 23-60 fps and
 * 360-4096 px on each side. Mirrors `MIN_FRAME_RATE` & co. in
 * back/app/services/networks/tiktok.py, which every publish path enforces;
 * TikTok itself refuses a breach only at publish.
 */
export const TIKTOK_MIN_FRAME_RATE = 23
export const TIKTOK_MAX_FRAME_RATE = 60
export const TIKTOK_MIN_VIDEO_SIDE = 360
export const TIKTOK_MAX_VIDEO_SIDE = 4096

export type TikTokVideoIssue = "frame_rate" | "dimensions"

/** The first TikTok video limit any of `media` breaks, or null. A fact the
 *  backend could not read is absent and never blocks. */
export function tiktokVideoSpecIssue(media: VideoFactsInput[]): TikTokVideoIssue | null {
  const videos = media.filter((item) => item.mediaType === "video")
  if (videos.some((v) => v.frameRate !== undefined && (
    v.frameRate < TIKTOK_MIN_FRAME_RATE - FRAME_RATE_SLACK ||
    v.frameRate > TIKTOK_MAX_FRAME_RATE + FRAME_RATE_SLACK
  ))) {
    return "frame_rate"
  }
  const outside = (side?: number) => side !== undefined && (side < TIKTOK_MIN_VIDEO_SIDE || side > TIKTOK_MAX_VIDEO_SIDE)
  if (videos.some((v) => outside(v.width) || outside(v.height))) {
    return "dimensions"
  }
  return null
}

/** The backend's video facts as `PostMedia` keys; only the facts it sent, so an
 *  image (or a video it could not read) keeps exactly its existing shape. */
export function videoFacts(m: {
  duration_seconds?: number | null
  width?: number | null
  height?: number | null
  frame_rate?: number | null
}): { durationSeconds?: number; width?: number; height?: number; frameRate?: number } {
  return {
    ...(m.duration_seconds != null ? { durationSeconds: m.duration_seconds } : {}),
    ...(m.width != null ? { width: m.width } : {}),
    ...(m.height != null ? { height: m.height } : {}),
    ...(m.frame_rate != null ? { frameRate: m.frame_rate } : {}),
  }
}

/** An attachment's alt text, library file and why its file went as `PostMedia`
 *  keys, only when set, so an upload without them keeps exactly its existing shape. */
export function mediaAltFacts(m: {
  alt_text?: string | null
  asset_id?: string | null
  removed_reason?: string | null
}): { altText?: string; assetId?: string; removedReason?: string } {
  return {
    ...(m.alt_text ? { altText: m.alt_text } : {}),
    ...(m.asset_id ? { assetId: m.asset_id } : {}),
    ...(m.removed_reason ? { removedReason: m.removed_reason } : {}),
  }
}

/** File-extension → MIME fallback for files the browser tags with no/blank type. */
const EXT_TO_MIME: Record<string, string> = {
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  png: "image/png",
  webp: "image/webp",
  gif: "image/gif",
  mp4: "video/mp4",
  m4v: "video/mp4",
  mov: "video/quicktime",
  qt: "video/quicktime",
  mp3: "audio/mpeg",
  m4a: "audio/mp4",
  wav: "audio/wav",
  ogg: "audio/ogg",
  oga: "audio/ogg",
  opus: "audio/opus",
}

export function isVideoType(mime: string): boolean {
  return ALLOWED_VIDEO_TYPES.includes(mime)
}

export function isAudioType(mime: string): boolean {
  return ALLOWED_AUDIO_TYPES.includes(mime)
}

/** How the audio types read in a refusal, in the order a list names them (the server's `_AUDIO_FORMAT_NAMES`). */
const AUDIO_FORMAT_NAMES: readonly (readonly [string, readonly string[]])[] = [
  ["MP3", ["audio/mpeg", "audio/mp3"]], ["M4A", ["audio/mp4", "audio/x-m4a", "audio/m4a"]],
  ["WAV", ["audio/wav", "audio/x-wav", "audio/wave", "audio/vnd.wave"]], ["OGG", ["audio/ogg"]], ["Opus", ["audio/opus"]],
]

/** The audio formats `mimes` holds, by name ("MP3", "M4A"); every one an upload takes when null. */
export function audioFormatNames(mimes: readonly string[] | null | undefined): string[] {
  return AUDIO_FORMAT_NAMES.filter(([, types]) => !mimes || types.some((type) => mimes.includes(type))).map(([name]) => name)
}

/** A wire file's kind: its `media_type` when it names one, else its MIME type's; a photo otherwise. */
export function mediaKindOf(mediaType: string | null | undefined, mime?: string | null): MediaKind {
  if (mediaType === "video" || mediaType === "audio" || mediaType === "image") return mediaType
  if (mime?.startsWith("video/")) return "video"
  if (mime?.startsWith("audio/")) return "audio"
  return "image"
}

/**
 * Normalize a picked File to an allowed media type.
 *
 * Browsers sometimes report an empty or non-standard `file.type` (common for
 * `.mov` and some `.mp4`s). We fall back to the file extension, and — when the
 * File's own `type` doesn't match the resolved MIME — re-wrap it so the upload
 * (presigned URL + PUT `Content-Type`) and the backend allowlist agree.
 *
 * Returns null when the file isn't a supported image or video — or audio,
 * where the caller takes it (`audio`: a post's and the library's uploads; the
 * feedback form takes photos and videos only).
 */
export function resolveMediaFile(
  file: File,
  { audio = false }: { audio?: boolean } = {},
): { file: File; isVideo: boolean; isAudio: boolean; mime: string } | null {
  const allowed = audio ? ALL_ALLOWED_TYPES : VISUAL_TYPES
  let mime = file.type
  if (!allowed.includes(mime)) {
    const ext = file.name.split(".").pop()?.toLowerCase() ?? ""
    const guessed = EXT_TO_MIME[ext]
    if (guessed) mime = guessed
  }
  if (!allowed.includes(mime)) return null

  const out = file.type === mime ? file : new File([file], file.name, { type: mime })
  return { file: out, isVideo: isVideoType(mime), isAudio: isAudioType(mime), mime }
}
