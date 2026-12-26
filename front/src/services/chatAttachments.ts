/**
 * Photos in the Studio chat, over
 * `back/app/api/routes/chat_attachments.py`: presign → PUT → confirm, delete,
 * and the transform of a user message's photos (`ChatMessage.attachments`).
 *
 * The confirm re-encodes the file without its metadata into the chat's own key;
 * what it answers is what a turn sends (`SendMessageRequest.attachment_ids`).
 */
import { ApiError, apiRequest } from "./api"
import { reportR2UploadFailure } from "./media"
import { presignedPut } from "@/lib/presignedPut"
import { CHAT_DOCUMENT_TYPES } from "@/lib/mediaTypes"
import type { components } from "@/types/api.generated"
import type { ChatDocument, ChatPhoto } from "@/types/session"
import type { MediaAsset, MediaImpact } from "./mediaLibrary"

export type ConfirmedChatPhoto = components["schemas"]["ChatAttachmentResponse"]
const isChatDocumentType = (mime: string) => CHAT_DOCUMENT_TYPES.includes(mime)
type ChatPhotoRef = components["schemas"]["ChatPhotoRef"]
export type BackendChatPhotoRef = Omit<ChatPhotoRef, "media_type"> & { media_type?: string | null }
export type BackendChatDocumentRef = components["schemas"]["ChatDocumentRef"]
export type ChatDocumentText = components["schemas"]["ChatDocumentTextResponse"]

/** A confirmed photo as the chat shows it (no number until a turn sends it); a document marked as one. */
export function confirmedToChatPhoto(photo: ConfirmedChatPhoto): ChatPhoto {
  if (isChatDocumentType(photo.mime_type)) {
    return { id: photo.id, url: null, document: { name: photo.name ?? "", pages: photo.pages ?? null, chars: photo.chars ?? null } }
  }
  return { ...(photo.mime_type.startsWith("video/") && { video: true }), ...(photo.mime_type.startsWith("audio/") && { audio: true }), id: photo.id, url: photo.url, width: photo.width ?? null, height: photo.height ?? null }
}

/** A user message's photos from the wire; undefined when it has none. */
export function transformChatPhotos(refs: BackendChatPhotoRef[] | null | undefined): ChatPhoto[] | undefined {
  if (!refs?.length) return undefined
  return refs.map((ref) => ({
    id: ref.id,
    n: ref.n,
    ...("media_type" in ref && ref.media_type === "video" && { video: true }),
    ...("media_type" in ref && ref.media_type === "audio" && { audio: true }),
    ...("seconds" in ref && ref.seconds != null && { seconds: ref.seconds }),
    url: ref.expired ? null : (ref.url ?? null),
    width: ref.width ?? null,
    height: ref.height ?? null,
    expired: Boolean(ref.expired),
    ...(ref.element ? { element: { slug: ref.element.slug, name: ref.element.name } } : {}),
  }))
}

/** A user message's documents from the wire; undefined when it has none. */
export function transformChatDocuments(refs: BackendChatDocumentRef[] | null | undefined): ChatDocument[] | undefined {
  if (!refs?.length) return undefined
  return refs.map((ref) => ({ id: ref.id, n: ref.n, name: ref.name, pages: ref.pages ?? null, chars: ref.chars, expired: Boolean(ref.expired) }))
}

/** A sending bubble's documents: those riding with its photos (`ChatPhoto.document`). */
export function pendingChatDocuments(photos: ChatPhoto[] | undefined): ChatDocument[] {
  return (photos ?? []).flatMap((photo) => (photo.document ? [{ id: photo.id, n: photo.n, ...photo.document }] : []))
}

/** The text the server read from one of the user's chat documents; 404 once it is deleted or expired. */
export async function getChatDocumentText(id: string): Promise<ChatDocumentText> {
  return apiRequest<ChatDocumentText>(`/api/chat-attachments/${id}/text`, { method: "GET" })
}

/**
 * Delete a chat photo or video: an unsent one at once; a sent one also leaves its chat (409 `generation_in_progress`
 * mid-turn). `everywhere`: its library file goes too, from Media and every post using it (409 `asset_in_use` unless
 * `force`).
 */
export async function deleteChatPhoto(id: string, options: { everywhere?: boolean; force?: boolean } = {}): Promise<void> {
  const query = options.everywhere ? `?everywhere=true${options.force ? "&force=true" : ""}` : ""
  await apiRequest<void>(`/api/chat-attachments/${id}${query}`, { method: "DELETE" })
}

/**
 * What "Delete everywhere" on these chat photos and videos takes: the library files they show and the
 * posts, chats, elements and skills that lose them — the Media library's delete preview, read by chat photo id.
 */
export async function deleteEverywhereImpact(ids: string[]): Promise<MediaImpact> {
  return apiRequest<MediaImpact>("/api/chat-attachments/delete/preview", { method: "POST", body: { attachment_ids: ids } })
}

/**
 * Upload one photo, or one document (the server reads its text at confirm): presign, PUT with progress,
 * confirm. A refusal throws the server's coded `ApiError` (`chat_photo_type`, `chat_document_too_many_pages`, …).
 * A failed PUT or confirm releases its pending row (a coded 422 refusal at
 * confirm has already removed it); the server's sweep is the fallback when that
 * delete cannot reach it either. `temporary`: the photo stays out of the media library (a video's still).
 */
export async function uploadChatPhoto(file: File, onProgress?: (percent: number) => void, { temporary = false }: { temporary?: boolean } = {}): Promise<ConfirmedChatPhoto> {
  const upload = await apiRequest<components["schemas"]["ChatAttachmentUploadResponse"]>("/api/chat-attachments/upload", {
    method: "POST",
    // The strip words a refusal (the daily quota too); no global dialog over it.
    suppressLimitHandler: true,
    body: { file_name: file.name || (isChatDocumentType(file.type) ? "document" : "photo"), mime_type: file.type, file_size: file.size },
  })
  try {
    await presignedPut({
      url: upload.upload_url,
      body: file,
      headers: { "Content-Type": file.type },
      onProgress,
      onError: (error, httpStatus) => reportR2UploadFailure(error, {
        http_status: httpStatus, mime_type: file.type, file_size: file.size, source: isChatDocumentType(file.type) ? "chat_document" : "chat_photo",
      }),
    })
    return await apiRequest<ConfirmedChatPhoto>(`/api/chat-attachments/${upload.attachment_id}/confirm${temporary ? "?temporary=true" : ""}`, { method: "POST" })
  } catch (error) {
    // A coded refusal at confirm (422 `chat_photo_*`) has already forgotten the row and
    // its objects, so there is nothing to release; any other failure releases it.
    if (!isCodedConfirmRefusal(error)) deleteChatPhoto(upload.attachment_id).catch(() => {})
    throw error
  }
}

function isCodedConfirmRefusal(error: unknown): boolean {
  return error instanceof ApiError && error.status === 422 && Boolean(error.code)
}

/**
 * A library image copied into the chat as an unsent photo (re-encoded like an
 * upload). A refusal throws the coded `ApiError` (`chat_photo_type`, the daily quota…).
 */
export async function chatPhotoFromLibrary(assetId: string): Promise<ConfirmedChatPhoto> {
  return apiRequest<ConfirmedChatPhoto>("/api/chat-attachments/from-library", {
    method: "POST",
    suppressLimitHandler: true,
    body: { asset_id: assetId },
    retryIdempotent: false,
  })
}

/**
 * The frame of a chat video at `atSeconds`, taken by the server, as an unsent chat photo (Save frame's fallback when
 * the browser could not take it). Refusals: 404 `video_not_found`, 422 `frame_time_out_of_range` / `frame_unreadable`.
 */
export async function chatVideoFrame(videoId: string, atSeconds: number): Promise<ConfirmedChatPhoto> {
  return apiRequest<ConfirmedChatPhoto>(`/api/chat-attachments/${videoId}/frame`, {
    method: "POST",
    suppressLimitHandler: true,
    body: { at_seconds: atSeconds },
    retryIdempotent: false,
  })
}

/**
 * A chat photo copied into the media library; `duplicate` when those bytes are
 * already there. No room: 429 `media_library_full` (the caller words it).
 */
export async function saveChatPhotoToLibrary(id: string): Promise<MediaAsset> {
  return apiRequest<MediaAsset>(`/api/chat-attachments/${id}/save-to-library`, {
    method: "POST",
    suppressLimitHandler: true,
    retryIdempotent: false,
  })
}
