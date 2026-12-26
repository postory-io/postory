import type { IntlShape } from "react-intl"
import { fileChangedText } from "@/lib/apiErrorText"
import { FileChangedError } from "@/lib/fileChanged"
import { ApiError } from "@/services/api"
import { ALLOWED_IMAGE_TYPES, MAX_DOCUMENT_SIZE, MAX_IMAGE_SIZE } from "@/lib/mediaTypes"

/** Photos one chat message may carry (`MAX_CHAT_PHOTOS_PER_TURN` on the server). */
export const MAX_CHAT_PHOTOS = 10
/** Documents one chat message may carry (`SendMessageRequest.document_ids`), within `MAX_CHAT_PHOTOS` files. */
export const MAX_CHAT_DOCUMENTS = 5

/** Why a file is refused before any upload, or null when it may go. */
export type LocalRefusal = "heic" | "type" | "too_large" | "document_too_large"

const HEIC = /\.(heic|heif)$/i

/** The browser's own check of one file: type first, then size (after any resize). */
export function localRefusal(file: File): LocalRefusal | null {
  if (file.type === "image/heic" || file.type === "image/heif" || HEIC.test(file.name)) return "heic"
  if (!ALLOWED_IMAGE_TYPES.includes(file.type)) return "type"
  if (file.size > MAX_IMAGE_SIZE) return "too_large"
  return null
}

/** The browser's own check of one document (its type already resolved): its size; pages and text are the server's to read. */
export function localDocumentRefusal(file: File): LocalRefusal | null {
  return file.size > MAX_DOCUMENT_SIZE ? "document_too_large" : null
}

/** A failed upload the user may try again: a network blip or a server fault, never a refusal of the file. */
export function isRetryableUpload(err: unknown): boolean {
  if (err instanceof FileChangedError) return false
  if (!(err instanceof ApiError)) return true
  if (err.code === "chat_photo_timeout" || err.code === "upload_not_found") return true
  return !err.code && (err.status >= 500 || err.status === 429 || err.status === 0)
}

/** The strip's line for a refused or failed photo: by the refusal's code, never its words.
 *  A library file that failed to link was never uploaded: its failure says so (`fromLibrary`). */
export function photoRefusalMessage(reason: LocalRefusal | unknown, formatMessage: IntlShape["formatMessage"], fromLibrary = false): string {
  const code = reason === "heic" || reason === "type" || reason === "too_large" || reason === "document_too_large"
    ? reason
    : reason instanceof ApiError ? reason.code : null
  const changed = fileChangedText(reason, { formatMessage })
  if (changed) return changed
  switch (code) {
    case "heic":
      return formatMessage({ id: "chat.attach.error_heic", defaultMessage: "A HEIC photo can't be attached. Save it as JPEG first." })
    case "type":
    case "chat_photo_type":
      return formatMessage({ id: "chat.attach.error_type", defaultMessage: "Only JPEG, PNG, WebP or GIF images can be attached." })
    case "too_large":
    case "chat_photo_too_large":
      return formatMessage({ id: "chat.attach.error_too_large", defaultMessage: "This photo is larger than 8 MB." })
    case "chat_photo_too_many_pixels":
      return formatMessage({ id: "chat.attach.error_pixels", defaultMessage: "This photo is too big (40 megapixels at most)." })
    case "chat_photo_too_many_frames":
      return formatMessage({ id: "chat.attach.error_frames", defaultMessage: "This GIF is too long (60 frames at most)." })
    case "chat_photo_timeout":
      return formatMessage({ id: "chat.attach.error_timeout", defaultMessage: "This photo took too long to process." })
    case "chat_photo_unreadable":
      return formatMessage({ id: "chat.attach.error_unreadable", defaultMessage: "This file could not be read as an image." })
    case "chat_document_type":
      return formatMessage({ id: "chat.attach.error_document_type", defaultMessage: "Only PDF, DOCX, TXT or MD documents can be attached." })
    case "document_too_large":
    case "chat_document_too_large":
      return formatMessage({ id: "chat.attach.error_document_too_large", defaultMessage: "This document is larger than 10 MB." })
    case "chat_document_too_many_pages":
      return formatMessage({ id: "chat.attach.error_document_pages", defaultMessage: "This PDF has more than 30 pages." })
    case "chat_document_too_long":
      return formatMessage({ id: "chat.attach.error_document_too_long", defaultMessage: "This document is too long (about 30 pages of text at most)." })
    case "chat_document_no_text":
      return formatMessage({ id: "chat.attach.error_document_no_text", defaultMessage: "No text found. A scanned PDF can't be read yet." })
    case "chat_document_unreadable":
      return formatMessage({ id: "chat.attach.error_document_unreadable", defaultMessage: "Couldn't read this document. It may be damaged or password-protected." })
    case "upload_bytes_daily_limit":
      return formatMessage({ id: "chat.attach.error_quota", defaultMessage: "Upload limit reached. Try again later." })
    default:
      // A video or an audio over its cap: the library refuses it by status alone.
      if (reason instanceof ApiError && reason.status === 413) return formatMessage({ id: "composer.media.refused_too_large", defaultMessage: "This file is too large." })
      return fromLibrary
        ? formatMessage({ id: "chat.attach.error_attach", defaultMessage: "Couldn't attach." })
        : formatMessage({ id: "chat.attach.error_upload", defaultMessage: "Upload failed." })
  }
}
