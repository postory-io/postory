import { apiRequest, getAuthToken } from "./api"
import { ApiError } from "./apiError"
import { confirmFailure, placementFields, type PartPlacement, type PostMediaResponse } from "./media"
import { reportR2UploadFailure } from "./mediaUploadTelemetry"
import { getApiBase } from "@/lib/apiBase"
import { FileChangedError } from "@/lib/fileChanged"
import { fileMd5 } from "@/lib/fileMd5"
import { processImage } from "@/lib/imageProcessing"
import { MAX_IMAGE_SIZE } from "@/lib/mediaTypes"
import { presignedPut } from "@/lib/presignedPut"
import type { components } from "@/types/api.generated"
import type { MediaKind } from "@/types/post"

/**
 * The user's media library and attachment alt text,
 * over `back/app/api/routes/media_library.py` and `media.py`'s PATCH. A library
 * file can be shared across posts and chats under one quota.
 *
 * The shapes mirror `back/app/schemas/media_library.py` by hand until the
 * contract regeneration brings them into `types/api.generated.ts`.
 */

export interface MediaAsset {
  id: string
  url: string
  media_type: MediaKind
  mime_type: string
  file_size: number
  file_name: string
  folder_id?: string | null
  width?: number | null
  height?: number | null
  duration_seconds?: number | null
  alt_text?: string | null
  created_at: string
  last_used_at?: string | null
  /** How many of the user's posts hold a copy of this file. */
  used_in_posts: number
  /** Up to 10 of those posts, most recently changed first (the library list only). */
  posts?: MediaAssetPost[]
  /** How the file arrived: a Media-page upload, a post file, a chat photo, an AI image, MCP or the API. */
  source?: MediaSource
  /** An upload or save that was already in the library (same bytes): this is that file, no room taken. */
  duplicate?: boolean
  /** True: put in the library (the library period); false: it came with a post or chat (the drafts and published periods). */
  keep_in_library?: boolean
  /** When the cleanup deletes it; null while a schedule, repeat or send holds it, or its period is "never". */
  auto_delete_at?: string | null
  /** The AI model that made it (an AI image); null for any other file. */
  ai?: MediaAssetAi | null
}

export type MediaAssetPost = components["schemas"]["MediaAssetPost"]
export type MediaAssetAi = components["schemas"]["MediaAssetAi"]
/** One file in full for its preview: every post it is on, its folder (null: General), the AI model and prompt. */
export type MediaAssetDetail = components["schemas"]["MediaAssetDetail"]
export type MediaSource = components["schemas"]["MediaAssetResponse"]["source"] & string
export type MediaSort = "newest" | "oldest" | "recently_used" | "largest" | "name"
export type MediaUsedIn = "draft" | "scheduled" | "published" | "unused"

/** The gallery's filters (`GET /api/media-library`): several values of one are any of them; filters combine. */
export interface MediaFilters {
  type: MediaKind | null
  usedIn: MediaUsedIn[]
  accountIds: string[]
  sources: MediaSource[]
}

export const NO_FILTERS: MediaFilters = { type: null, usedIn: [], accountIds: [], sources: [] }

export type MediaLibrarySettings = components["schemas"]["MediaLibrarySettings"]

/** Where new files from posts, chat, AI and the API land (null: General). */
export const getLibrarySettings = () => apiRequest<MediaLibrarySettings>("/api/media-library/settings")

export const saveLibrarySettings = (change: Partial<MediaLibrarySettings>) =>
  apiRequest<MediaLibrarySettings>("/api/media-library/settings", { method: "PATCH", body: change })

/** The auto-delete periods in days (0: never), `media_retention.Periods`. */
export type MediaRetention = components["schemas"]["MediaRetention"]
export type RetentionKind = keyof MediaRetention

export interface MediaImpact {
  files: number
  bytes: number
  posts: { id: string; title: string }[]
  /** A chat's title is "" until it has one. */
  chats: { id: string; title: string }[]
  /** The elements that lose an image. */
  elements?: { id: string; name: string }[]
  /** The skills that lose their cover. */
  skills?: { id: string; name: string }[]
}

export const getRetention = () => apiRequest<MediaRetention>("/api/media-library/retention")

/** What setting one period to `days` deletes now. */
export const retentionPreview = (kind: RetentionKind, days: number) =>
  apiRequest<MediaImpact>(`/api/media-library/retention/preview?kind=${kind}&days=${days}`)

/** Saves only the periods given; answers all three. */
export const saveRetention = (change: Partial<MediaRetention>) =>
  apiRequest<MediaRetention>("/api/media-library/retention", { method: "PUT", body: change })

export async function deletionImpact(ids: string[]): Promise<MediaImpact> {
  const result: MediaImpact = { files: 0, bytes: 0, posts: [], chats: [], elements: [], skills: [] }
  for (let i = 0; i < ids.length; i += BULK_DELETE_MAX) {
    const part = await apiRequest<MediaImpact>("/api/media-library/delete/preview", {
      method: "POST", body: { asset_ids: ids.slice(i, i + BULK_DELETE_MAX) },
    })
    result.files += part.files
    result.bytes += part.bytes
    result.posts.push(...part.posts.filter(p => !result.posts.some(existing => existing.id === p.id)))
    result.chats.push(...part.chats.filter(c => !result.chats.some(existing => existing.id === c.id)))
    result.elements?.push(...(part.elements ?? []).filter(b => !result.elements?.some(existing => existing.id === b.id)))
    result.skills?.push(...(part.skills ?? []).filter(s => !result.skills?.some(existing => existing.id === s.id)))
  }
  return result
}

/** The library's room. The file count is a hidden safety ceiling: never shown. */
export interface MediaLibraryUsage {
  files: number
  /** Confirmed files plus pending direct-upload reservations. */
  bytes: number
  /** The room in bytes; null when the user is not limited. */
  max_bytes: number | null
  /** More bytes stored than the plan allows: new files are refused until room is freed. */
  over_limit: boolean
}

export interface MediaLibraryPage {
  items: MediaAsset[]
  total: number
  usage: MediaLibraryUsage
}

export type MediaFolder = components["schemas"]["MediaFolderResponse"]
/** The files General (`root`) and each folder show when opened; a folder with none is absent. */
export type MediaFolderCounts = components["schemas"]["MediaFolderCounts"]
export type MediaPlacement = components["schemas"]["ReorderMediaAssetsRequest"]["placement"]

/** The attachment shape with the fields this feature added. */
export type AttachedMedia = PostMediaResponse & {
  alt_text?: string | null
  asset_id?: string | null
}

/** Every network takes this much alt (`media_library.ALT_TEXT_MAX`). */
export const ALT_TEXT_MAX = 1000

/** The refusal of deleting a file that posts, elements or skills hold (`delete_asset`). */
export const ASSET_IN_USE = "asset_in_use"

/** The library has no room for a file (`LimitExceeded`, metric `library_bytes`). */
export const MEDIA_LIBRARY_FULL = "media_library_full"

/** One bulk delete request takes at most this many ids. */
export const BULK_DELETE_MAX = 100

/** What `POST /api/media-library/delete` did with each id. */
export interface BulkDeleteResult {
  deleted: string[]
  /** Files posts, elements or skills hold, left in place because `force` was false. */
  in_use: { id: string; post_ids: string[]; elements?: { id: string; name: string }[]; skills?: { id: string; name: string }[] }[]
  /** Files the storage could not delete: they stay, and a retry may work. */
  failed: string[]
  /** Files already gone (deleted elsewhere): as good as deleted. */
  not_found: string[]
}

/** An image still over the composer's 8 MB after compression (`services/media.ts`'s cap). */
export class LibraryImageTooLarge extends Error {
  constructor(public fileName: string) {
    super(`${fileName} is over ${MAX_IMAGE_SIZE} bytes after compression`)
    this.name = "LibraryImageTooLarge"
  }
}

export async function listMediaLibrary(params: {
  q?: string
  limit?: number
  offset?: number
  folderId?: string | null
  filters?: MediaFilters
  sort?: MediaSort
  /** Only the files this chat made (the post editor's Create image / Create video). */
  sessionId?: string
} = {}): Promise<MediaLibraryPage> {
  const query = new URLSearchParams()
  if (params.q?.trim()) query.set("q", params.q.trim())
  if (params.limit) query.set("limit", String(params.limit))
  if (params.offset) query.set("offset", String(params.offset))
  if (params.folderId !== undefined) query.set("folder", params.folderId ?? "root")
  const filters = params.filters
  if (filters?.type) query.set("type", filters.type)
  for (const value of filters?.usedIn ?? []) query.append("used_in", value)
  for (const value of filters?.accountIds ?? []) query.append("account_id", value)
  for (const value of filters?.sources ?? []) query.append("source", value)
  if (params.sort && params.sort !== "newest") query.set("sort", params.sort)
  if (params.sessionId) query.set("session_id", params.sessionId)
  const suffix = query.toString()
  return apiRequest<MediaLibraryPage>(`/api/media-library${suffix ? `?${suffix}` : ""}`)
}

export function listLibraryFolders(): Promise<MediaFolder[]> {
  return apiRequest<MediaFolder[]>("/api/media-library/folders")
}

export function getLibraryFolderCounts(): Promise<MediaFolderCounts> {
  return apiRequest<MediaFolderCounts>("/api/media-library/folders/counts")
}

export function createLibraryFolder(name: string, parentId: string | null): Promise<MediaFolder> {
  return apiRequest<MediaFolder>("/api/media-library/folders", {
    method: "POST",
    body: { name, parent_id: parentId },
  })
}

export function moveLibraryAssets(assetIds: string[], folderId: string | null): Promise<void> {
  return apiRequest<void>("/api/media-library/move", {
    method: "POST",
    body: { asset_ids: assetIds, folder_id: folderId },
  })
}

export function reorderLibraryAssets(assetIds: string[], folderId: string | null, anchorId: string, placement: MediaPlacement): Promise<void> {
  return apiRequest<void>("/api/media-library/reorder", {
    method: "POST",
    body: { asset_ids: assetIds, folder_id: folderId, anchor_id: anchorId, placement },
  })
}

export function renameLibraryFolder(folderId: string, name: string): Promise<MediaFolder> {
  return apiRequest<MediaFolder>(`/api/media-library/folders/${folderId}`, {
    method: "PATCH",
    body: { name },
  })
}

/** Delete a folder and the folders inside it; their files move to the library root, none is deleted. */
export async function deleteLibraryFolder(folderId: string): Promise<void> {
  await apiRequest<void>(`/api/media-library/folders/${folderId}`, { method: "DELETE" })
}

/** A failed resumable upload's reservation, kept so Retry resumes it (`heldReservation`). */
const held = new WeakMap<object, string>()

/** The reservation a failed resumable upload still holds (its id), to cancel when the user drops it. */
export function heldReservation(error: unknown): string | undefined {
  return typeof error === "object" && error !== null ? held.get(error) : undefined
}

/**
 * The bucket no longer knows a resumable upload (404). The same file picked twice, in two
 * tabs or two parts of a thread, shares one reservation: the other pick finished it, or
 * canceled it. Sending the part again never helps; the confirm tells which.
 */
class UploadOver extends Error {
  constructor(readonly failure: Error, readonly part: number, readonly tries: number) {
    super(failure.message, { cause: failure })
    this.name = "UploadOver"
  }
}
const isNotFound = (error: unknown) => error instanceof ApiError && error.status === 404

/**
 * Direct upload: no draft is needed, and confirmation makes the file reusable.
 * The file's MD5 goes first (and the picked file's, when compression changed
 * it): a file already in the library answers at once as that file
 * (`duplicate`), and its bytes are never sent. A resumable upload whose
 * reservation another pick of the file canceled starts again, once.
 */
export async function uploadLibraryFile(
  file: File, onProgress?: (percent: number) => void, folderId?: string | null, signal?: AbortSignal, keepInLibrary = true,
  /** A file not kept: a composer file ("post", the server's default) or a chat video ("chat"). */
  source?: "post" | "chat",
): Promise<MediaAsset> {
  const processed = file.type.startsWith("image/") ? await processImage(file) : file
  if (processed.type.startsWith("image/") && processed.size > MAX_IMAGE_SIZE) throw new LibraryImageTooLarge(file.name)
  const contentMd5 = await fileMd5(processed, signal)
  const original = processed === file ? {} : { original_md5: await fileMd5(file, signal), original_size: file.size }
  signal?.throwIfAborted()
  const reserve = () => apiRequest<components["schemas"]["LibraryUploadResponse"] & { multipart?: boolean }>("/api/media-library/upload", {
    method: "POST",
    body: {
      file_name: processed.name, mime_type: processed.type, file_size: processed.size, folder_id: folderId,
      content_md5: contentMd5, ...original, ...(!keepInLibrary && { keep_in_library: false, ...(source && { source }) }), ...(processed.size > 16 * 1024 * 1024 && { resumable: true }),
    },
  })
  const confirm = (assetId: string) => apiRequest<MediaAsset>(`/api/media-library/${assetId}/confirm`, { method: "POST" })
  let upload = await reserve()
  if (upload.duplicate && upload.asset) return { ...upload.asset, duplicate: true } as MediaAsset
  try {
    signal?.throwIfAborted()
    if (upload.multipart) {
      const sendAndConfirm = async () => {
        let over: unknown
        await sendUploadParts(upload.asset_id, processed, onProgress, signal).catch((error) => {
          if (!(error instanceof UploadOver) && !isNotFound(error)) throw error
          over = error
        })
        signal?.throwIfAborted()
        try {
          return await confirm(upload.asset_id)
        } catch (error) {
          throw over instanceof UploadOver && !isNotFound(error) ? over : error
        }
      }
      try {
        return await sendAndConfirm().catch(async (error) => {
          if (!isNotFound(error)) throw error
          signal?.throwIfAborted()
          upload = await reserve()
          if (upload.duplicate && upload.asset) return { ...upload.asset, duplicate: true } as MediaAsset
          return sendAndConfirm()
        })
      } catch (error) {
        if (!(error instanceof UploadOver)) throw await confirmFailure(error, processed)
        reportR2UploadFailure(error.failure, {
          http_status: 404, mime_type: processed.type, file_size: processed.size, source: "media_library",
          part: error.part, tries: error.tries,
        })
        throw error.failure
      }
    } else {
      if (!upload.upload_url) throw new Error("Library upload started without an upload URL")
      await presignedPut({
        url: upload.upload_url, body: processed, headers: { "Content-Type": processed.type }, onProgress, signal,
        onError: (error, httpStatus) => reportR2UploadFailure(error, {
          http_status: httpStatus, mime_type: processed.type, file_size: processed.size, source: "media_library",
        }),
      })
    }
    signal?.throwIfAborted()
    return await confirm(upload.asset_id)
      .catch(async (error) => { throw await confirmFailure(error, processed) })
  } catch (error) {
    // Release the reservation when PUT/confirm failed; the hourly sweep is the
    // fallback if connectivity also prevents the cancellation from reaching us.
    if (signal?.aborted || !upload.multipart) {
      try { await deleteMediaAsset(upload.asset_id, false, true) } catch (cleanupError) { console.error("Library upload cleanup failed", cleanupError) }
    } else if (typeof error === "object" && error !== null) {
      held.set(error, upload.asset_id)
    }
    throw error
  }
}

/** Tries per part before the upload fails (the first try and three retries). */
export const PART_TRIES = 4
/** Parts in flight at once. */
export const PART_CONCURRENCY = 3
/** Wait before retry n (1-based): 1 s, 2 s, 4 s. */
const partBackoffMs = (retry: number) => 1000 * 2 ** (retry - 1)

interface UploadParts { part_size: number; received: number[]; upload_urls: Record<string, string> }

function pause(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) return reject(new DOMException("Upload cancelled", "AbortError"))
    const timer = setTimeout(() => { signal.removeEventListener("abort", stop); resolve() }, ms)
    const stop = () => { clearTimeout(timer); reject(new DOMException("Upload cancelled", "AbortError")) }
    signal.addEventListener("abort", stop, { once: true })
  })
}

/**
 * Send a resumable upload's missing parts, `PART_CONCURRENCY` at a time. A part
 * that fails is retried with backoff (`PART_TRIES` in all); a 403 (its URL
 * expired) re-reads `/parts` for fresh URLs first, and a part the bucket already
 * holds counts as sent; a 404 (the upload is over) is not retried (`UploadOver`). Progress only grows. `signal` aborts every part in
 * flight; one part failing for good stops the others and rejects with its error.
 */
export async function sendUploadParts(assetId: string, file: File, onProgress?: (percent: number) => void, signal?: AbortSignal) {
  const readParts = () => apiRequest<UploadParts>(`/api/media-library/${assetId}/parts`)
  const parts = await readParts()
  const length = (number: number) => Math.min(parts.part_size, file.size - (number - 1) * parts.part_size)
  const urls = new Map(Object.entries(parts.upload_urls).map(([n, url]) => [Number(n), url]))
  const queue = [...urls.keys()].sort((a, b) => a - b)
  const received = new Set<number>()
  let sent = parts.received.reduce((sum, number) => sum + length(number), 0)
  const inFlight = new Map<number, number>()
  let shown = -1
  const progress = () => {
    let bytes = sent
    for (const partial of inFlight.values()) bytes += partial
    const percent = Math.min(100, Math.floor(bytes / file.size * 100))
    if (percent > shown) { shown = percent; onProgress?.(percent) }
  }
  progress()
  // One controller for every part: the caller's cancel, or a part that failed for good.
  const stop = new AbortController()
  const cancel = () => stop.abort()
  signal?.addEventListener("abort", cancel, { once: true })
  let refreshing: Promise<void> | null = null
  const refreshUrls = () => refreshing ??= readParts().then((fresh) => {
    for (const [n, url] of Object.entries(fresh.upload_urls)) urls.set(Number(n), url)
    for (const n of fresh.received) received.add(n)
  }).finally(() => { refreshing = null })

  async function sendPart(number: number) {
    const start = (number - 1) * parts.part_size
    const size = length(number)
    for (let attempt = 1; ; attempt++) {
      if (received.has(number)) break
      let httpStatus = 0
      const url = urls.get(number)!
      inFlight.set(number, 0)
      try {
        await presignedPut({
          url, body: file.slice(start, start + size), signal: stop.signal,
          onProgress: (percent) => { inFlight.set(number, size * percent / 100); progress() },
          onError: (_error, status) => { httpStatus = status },
        })
        break
      } catch (error) {
        inFlight.delete(number)
        // A changed file fails every try alike.
        if (stop.signal.aborted || error instanceof FileChangedError) throw error
        if (httpStatus === 404) throw new UploadOver(error as Error, number, attempt)
        if (attempt >= PART_TRIES) {
          reportR2UploadFailure(error as Error, {
            http_status: httpStatus, mime_type: file.type, file_size: file.size, source: "media_library", part: number,
            tries: attempt,
          })
          throw error
        }
        await pause(partBackoffMs(attempt), stop.signal)
        // Expired: fresh URLs, unless a part beside it already fetched them. A
        // failed re-read leaves the old URL: the next try spends an attempt on it.
        if (httpStatus === 403 && urls.get(number) === url) await refreshUrls().catch(() => undefined)
      }
    }
    inFlight.delete(number)
    sent += size
    progress()
  }

  try {
    await Promise.all(Array.from({ length: Math.min(PART_CONCURRENCY, queue.length) }, async () => {
      for (let next = queue.shift(); next !== undefined; next = queue.shift()) await sendPart(next)
    }).map((worker) => worker.catch((error) => { stop.abort(); throw error })))
  } finally {
    signal?.removeEventListener("abort", cancel)
  }
}

/** Delete a library file; `force` after the user saw the posts holding it. */
export async function deleteMediaAsset(assetId: string, force = false, pendingOnly = false): Promise<void> {
  const query = force ? "?force=true" : pendingOnly ? "?pending_only=true" : ""
  await apiRequest<void>(`/api/media-library/${assetId}${query}`, {
    method: "DELETE",
  })
}

/**
 * Delete many library files at once, `BULK_DELETE_MAX` per request. `force`
 * removes files from the posts, elements and skills that use them; without it they
 * come back in `in_use`. A file the storage refused stays and comes back in `failed`.
 */
export async function deleteMediaAssets(assetIds: string[], force = false): Promise<BulkDeleteResult> {
  const result: BulkDeleteResult = { deleted: [], in_use: [], failed: [], not_found: [] }
  for (let start = 0; start < assetIds.length; start += BULK_DELETE_MAX) {
    const part = await apiRequest<BulkDeleteResult>("/api/media-library/delete", {
      method: "POST",
      body: { asset_ids: assetIds.slice(start, start + BULK_DELETE_MAX), force },
    })
    result.deleted.push(...part.deleted)
    result.in_use.push(...part.in_use)
    result.failed.push(...part.failed)
    result.not_found.push(...(part.not_found ?? []))
  }
  return result
}

/** Set or clear (null or "") a library file's own alt text. */
export async function getLibraryAsset(assetId: string): Promise<MediaAssetDetail> {
  return apiRequest<MediaAssetDetail>(`/api/media-library/${assetId}`)
}

export async function updateLibraryAlt(assetId: string, altText: string | null): Promise<MediaAsset> {
  return apiRequest<MediaAsset>(`/api/media-library/${assetId}`, {
    method: "PATCH",
    body: { alt_text: altText },
  })
}

/** Give a library file a new name (without its extension, which stays). */
export async function renameLibraryFile(assetId: string, name: string): Promise<MediaAsset> {
  return apiRequest<MediaAsset>(`/api/media-library/${assetId}`, {
    method: "PATCH",
    body: { file_name: name },
  })
}

/** Keep a file in the library for good, or let the cleanup delete it once nothing uses it. */
export async function setLibraryKeep(assetId: string, keep: boolean): Promise<MediaAsset> {
  return apiRequest<MediaAsset>(`/api/media-library/${assetId}`, {
    method: "PATCH",
    body: { keep_in_library: keep },
  })
}

/** Save frame, where the browser could not take it: the library video's still at `atSeconds` as a library file beside it. */
export async function saveLibraryVideoFrame(assetId: string, atSeconds: number): Promise<MediaAsset> {
  return apiRequest<MediaAsset>(`/api/media-library/${assetId}/frame`, {
    method: "POST",
    suppressLimitHandler: true,
    body: { at_seconds: atSeconds },
  })
}

/** Save frame's Download, where the browser could not take it: the library video's still as an image, saved nowhere. */
export async function libraryVideoFrameImage(assetId: string, atSeconds: number): Promise<Blob> {
  const endpoint = `/api/media-library/${assetId}/frame/image`
  const token = getAuthToken()
  const response = await fetch(`${getApiBase()}${endpoint}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(token && { Authorization: `Bearer ${token}` }) },
    body: JSON.stringify({ at_seconds: atSeconds }),
  })
  if (!response.ok) {
    const data = await response.json().catch(() => null) as Record<string, unknown> | null
    const detail = (data?.detail ?? response.statusText) as string | Record<string, unknown>
    throw new ApiError(response.status, detail, { endpoint, method: "POST", body: data })
  }
  return response.blob()
}

/** Copy a library file onto a post (part 1 unless `part` or the composer's `placement` says otherwise). */
export async function attachFromLibrary(
  postId: string,
  assetId: string,
  options: { part?: number; placement?: PartPlacement; altText?: string | null; sessionId?: string } = {},
): Promise<AttachedMedia> {
  const body: Record<string, unknown> = { asset_id: assetId, ...placementFields(options.placement) }
  if (options.part) body.part = options.part
  if (options.altText !== undefined) body.alt_text = options.altText
  const session = options.sessionId ? `?session_id=${encodeURIComponent(options.sessionId)}` : ""
  return apiRequest<AttachedMedia>(`/api/posts/${postId}/media/from-library${session}`, {
    method: "POST",
    body,
    retryIdempotent: false,
  })
}

/** Put one of the user's attachments in the library (429 `media_library_full` when there is no room). */
export async function saveToLibrary(mediaId: string): Promise<MediaAsset> {
  return apiRequest<MediaAsset>("/api/media-library", {
    method: "POST",
    body: { media_id: mediaId },
  })
}

/** Set or clear (null or "") one attachment's alt text. */
export async function updateMediaAlt(
  postId: string,
  mediaId: string,
  altText: string | null,
  sessionId?: string,
): Promise<AttachedMedia> {
  const session = sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : ""
  return apiRequest<AttachedMedia>(`/api/posts/${postId}/media/${mediaId}${session}`, {
    method: "PATCH",
    body: { alt_text: altText },
  })
}
