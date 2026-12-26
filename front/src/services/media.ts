/**
 * Media API service for managing post media uploads
 */
import { reportR2UploadFailure } from "./mediaUploadTelemetry"

import { apiRequest } from "./api"
import { ApiError } from "./apiError"
import { fileChangedOr } from "@/lib/fileChanged"
import { ImageProcessingError, processImage } from "@/lib/imageProcessing"
import { fileMd5 } from "@/lib/fileMd5"
import { presignedPut } from "@/lib/presignedPut"
import type { MediaKind } from "@/types/post"

export { reportR2UploadFailure } from "./mediaUploadTelemetry"

export interface PostMediaResponse {
  id: string
  public_url: string
  media_type: MediaKind
  mime_type: string
  file_size: number
  file_name: string
  status: "pending" | "uploaded" | "removed"
  position: number
  uploaded_at: string | null
  expires_at: string | null
  duration_seconds?: number | null
  width?: number | null
  height?: number | null
  frame_rate?: number | null
}

/**
 * The thread part a new file goes on: a saved part by its
 * segment id — on it at once — or `unplaced` for a part only the composer has
 * (on no part until the save lists it). Omitted: part 1.
 */
export interface PartPlacement {
  segmentId?: string
  unplaced?: boolean
}

/** The request fields of a placement (none for part 1). */
export function placementFields(placement?: PartPlacement): Record<string, unknown> {
  if (placement?.segmentId) return { segment_id: placement.segmentId }
  if (placement?.unplaced) return { unplaced: true }
  return {}
}

interface PresignedUploadResponse {
  media_id: string
  upload_url: string | null
  attached?: PostMediaResponse | null
  r2_key: string
  public_url: string
}

/** Request a presigned upload URL */
export async function requestUpload(
  postId: string,
  fileName: string,
  mimeType: string,
  fileSize: number,
  sessionId?: string,
  contentMd5?: string,
  placement?: PartPlacement,
): Promise<PresignedUploadResponse> {
  return apiRequest<PresignedUploadResponse>(
    `/api/posts/${postId}/media/upload${sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : ""}`,
    {
      method: "POST",
      body: {
        file_name: fileName, mime_type: mimeType, file_size: fileSize, content_md5: contentMd5,
        ...placementFields(placement),
      },
    }
  )
}

/** Confirm upload completion */
export async function confirmUpload(
  postId: string,
  mediaId: string
): Promise<PostMediaResponse> {
  return apiRequest<PostMediaResponse>(
    `/api/posts/${postId}/media/${mediaId}/confirm`,
    { method: "POST" }
  )
}

/** Delete a media item */
export async function deleteMedia(
  postId: string,
  mediaId: string,
  sessionId?: string,
): Promise<void> {
  await apiRequest<void>(`/api/posts/${postId}/media/${mediaId}${sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : ""}`, {
    method: "DELETE",
  })
}

/** The attached image shows the library image `assetId` at once: its place, part and alt text stay. */
export async function changeMediaPicture(
  postId: string,
  mediaId: string,
  assetId: string,
  sessionId?: string,
): Promise<PostMediaResponse> {
  return apiRequest<PostMediaResponse>(
    `/api/posts/${postId}/media/${mediaId}/picture${sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : ""}`,
    { method: "PUT", body: { asset_id: assetId } },
  )
}

/** Reorder media items */
export async function reorderMedia(
  postId: string,
  mediaIds: string[],
  sessionId?: string,
): Promise<PostMediaResponse[]> {
  return apiRequest<PostMediaResponse[]>(
    `/api/posts/${postId}/media/reorder${sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : ""}`,
    {
      method: "PUT",
      body: { media_ids: mediaIds },
    }
  )
}

const MAX_IMAGE_SIZE = 8 * 1024 * 1024

/** Why a confirm failed. Bytes the server can't read (422) of a file still being saved at the
 * pick are only its first part: said as that, not as a damaged file. */
export async function confirmFailure(error: unknown, file: File): Promise<unknown> {
  return error instanceof ApiError && error.status === 422 ? fileChangedOr(error, file) : error
}

/** Upload a file: process image → request presigned URL → PUT to R2 → confirm */
export async function uploadFile(
  postId: string,
  file: File,
  onProgress?: (percent: number) => void,
  sessionId?: string,
  signal?: AbortSignal,
  placement?: PartPlacement,
): Promise<PostMediaResponse> {
  // Progress only grows: a retried or re-read part never takes the bar back.
  let shown = 0
  const progress = onProgress && ((percent: number) => {
    if (percent <= shown) return
    shown = percent
    onProgress(percent)
  })
  if (file.type.startsWith("video/") && file.size > 16 * 1024 * 1024) {
    const { uploadLibraryFile, attachFromLibrary } = await import("./mediaLibrary")
    const asset = await uploadLibraryFile(file, progress, null, signal, false)
    signal?.throwIfAborted()
    return attachFromLibrary(postId, asset.id, { sessionId, placement })
  }
  // 0. Process images (resize to max 2160px, compress to 90% quality)
  let processed = file
  if (file.type.startsWith("image/")) {
    processed = await processImage(file)
    if (processed.size > MAX_IMAGE_SIZE) {
      throw new ImageProcessingError(
        "image_too_large",
        "Image is still too large after compression. Try a smaller image or upload directly on Threads."
      )
    }
  }

  // 1. Get presigned URL
  const { media_id, upload_url, attached } = await requestUpload(
    postId,
    processed.name,
    processed.type,
    processed.size,
    sessionId,
    await fileMd5(processed, signal),
    placement,
  )
  if (attached) return attached
  if (!upload_url) throw new Error("Upload started without an upload URL")

  // 2. Upload to R2 through the shared progress-capable transport.
  try {
    await presignedPut({
      signal, url: upload_url,
      body: processed,
      headers: { "Content-Type": processed.type },
      onProgress: progress,
      onError: (error, httpStatus) => reportR2UploadFailure(error, {
        http_status: httpStatus,
        mime_type: processed.type,
        file_size: processed.size,
        post_id: postId,
      }),
    })
  } catch (error) {
    if (signal?.aborted) await deleteMedia(postId, media_id, sessionId)
    throw error
  }

  // 3. Confirm upload
  try {
    return await confirmUpload(postId, media_id)
  } catch (error) {
    throw await confirmFailure(error, processed)
  }
}

/** Get all media for a post */
export async function getPostMedia(postId: string): Promise<PostMediaResponse[]> {
  return apiRequest<PostMediaResponse[]>(`/api/posts/${postId}/media`, {
    method: "GET",
  })
}
