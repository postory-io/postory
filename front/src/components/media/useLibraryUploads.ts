"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import { useIntl } from "react-intl"

import { useAccessState } from "@/hooks/useAccessState"
import { apiErrorText } from "@/lib/apiErrorText"
import { isFetchNetworkError } from "@/lib/reportClientError"
import { isFinalRefusal } from "@/lib/uploadRefusal"
import { ALL_ALLOWED_TYPES, MAX_AUDIO_SIZE, resolveMediaFile, videoSizeLimit } from "@/lib/mediaTypes"
import { audioTooLargeMessage } from "@/hooks/media/mediaUploadItems"
import { ApiError, isLimitError } from "@/services/api"
import { deleteMediaAsset, heldReservation, LibraryImageTooLarge, uploadLibraryFile, type MediaAsset } from "@/services/mediaLibrary"

export type UploadStatus = "queued" | "uploading" | "done" | "failed" | "cancelled"

export interface UploadItem {
  key: string
  name: string
  status: UploadStatus
  progress: number
  /** Uploading, but still reading the file (its MD5) before the first byte goes. */
  preparing?: boolean
  /** Why it failed, in the app's language. */
  error?: string
  /** The same file was already in the library: nothing new was stored. */
  duplicate?: boolean
  /** Failed for a reason a retry could change; a final refusal (too large, damaged, empty) offers removal only. */
  retryable?: boolean
  duplicateElsewhere?: boolean
}

interface Options {
  /** Each file as it lands in the library. */
  onUploaded: (asset: MediaAsset) => void
  /** The queue ran dry: re-read the list and its usage. */
  onBatchDone: () => void
}

let nextKey = 0

/**
 * The library's upload queue: one file at a time, each with its own progress
 * and its own failure. A failed file never stops the rest; a queued one can be
 * cancelled. The composer's checks run first (`lib/mediaTypes`: the allowed
 * types and the 4 GB video cap; the 8 MB image cap after compression is
 * `uploadLibraryFile`'s), so a file the server would refuse never uploads.
 */
export function useLibraryUploads({ onUploaded, onBatchDone }: Options) {
  const intl = useIntl()
  const { planFirst } = useAccessState()
  const [items, setItems] = useState<UploadItem[]>([])
  const pending = useRef<{ key: string; file: File; folderId: string | null }[]>([])
  const failed = useRef(new Map<string, { key: string; file: File; folderId: string | null; reservation?: string }>())
  const active = useRef(new Map<string, AbortController>())
  const cancelled = useRef(new Set<string>())
  const running = useRef(false)
  const callbacks = useRef({ onUploaded, onBatchDone })
  useEffect(() => {
    callbacks.current = { onUploaded, onBatchDone }
  })

  const patch = useCallback((key: string, change: Partial<UploadItem>) => {
    setItems((prev) => prev.map((item) => (item.key === key ? { ...item, ...change } : item)))
  }, [])

  const failure = useCallback((err: unknown, name: string): string => {
    if (err instanceof LibraryImageTooLarge) {
      return intl.formatMessage(
        { id: "media_library.image_too_large", defaultMessage: "{name} is over 8 MB even after compression" },
        { name },
      )
    }
    // The browser's own words for a dead connection ("Failed to fetch") say nothing to a user.
    if (isFetchNetworkError(err)) {
      return intl.formatMessage({ id: "api_error.network", defaultMessage: "Couldn't reach Postory. Check your connection and try again." })
    }
    const failed = intl.formatMessage({ id: "media_library.upload_failed", defaultMessage: "Couldn't upload that file" })
    // A server fault with no sentence of its own (a refusal carries its code).
    if (err instanceof ApiError && err.status >= 500 && !err.code) return failed
    return apiErrorText(err, intl) ?? failed
  }, [intl])

  const drain = useCallback(async () => {
    if (running.current) return
    running.current = true
    let uploaded = 0
    try {
      for (let next = pending.current.shift(); next; next = pending.current.shift()) {
        const { key, file, folderId } = next
        if (cancelled.current.has(key)) continue
        patch(key, { status: "uploading", progress: 0, preparing: true })
        const controller = new AbortController()
        active.current.set(key, controller)
        try {
          const asset = await uploadLibraryFile(file, (progress) => patch(key, { progress, preparing: false }), folderId, controller.signal)
          uploaded += 1
          patch(key, {
            status: "done", progress: 100, preparing: false, duplicate: asset.duplicate === true,
            duplicateElsewhere: asset.duplicate === true && (asset.folder_id ?? null) !== folderId,
          })
          callbacks.current.onUploaded(asset)
        } catch (err) {
          // The batch goes on; the error still reaches Analytics. A limit refusal
          // already opened the global dialog, and a final refusal is the file's: no defect.
          if (controller.signal.aborted) continue
          const final = isFinalRefusal(err)
          if (!final && !isLimitError(err)) console.error("Library upload failed", err)
          failed.current.set(key, { ...next, reservation: heldReservation(err) })
          patch(key, { status: "failed", preparing: false, retryable: !final, error: failure(err, file.name) })
        } finally {
          active.current.delete(key)
        }
      }
    } finally {
      running.current = false
      callbacks.current.onBatchDone()
      // Every file made it as a new one: the grid shows them, the queue has nothing to say.
      setItems((prev) => (uploaded && prev.every((item) => item.status === "done" && !item.duplicate) ? [] : prev))
    }
  }, [failure, patch])

  const add = useCallback((files: File[], folderId: string | null) => {
    if (files.length > 0 && planFirst()) return
    const added: UploadItem[] = files.map((picked) => {
      const key = `upload-${++nextKey}`
      // A type the browser left blank or named its own way (an .m4a, an .opus) is read from its extension.
      const file = resolveMediaFile(picked, { audio: true })?.file ?? picked
      if (!ALL_ALLOWED_TYPES.includes(file.type)) {
        return {
          key, name: file.name, status: "failed", progress: 0,
          error: intl.formatMessage({ id: "composer.media.unsupported_type", defaultMessage: "Unsupported file type: {name}" }, { name: file.name }),
        }
      }
      if (file.size === 0) {
        // The server's own refusal (422), said before any request.
        return {
          key, name: file.name, status: "failed", progress: 0,
          error: intl.formatMessage({ id: "media_library.upload_empty", defaultMessage: "Uploaded file is empty" }),
        }
      }
      if (file.type.startsWith("audio/") && file.size > MAX_AUDIO_SIZE) {
        return { key, name: file.name, status: "failed", progress: 0, error: audioTooLargeMessage(file.name, intl.formatMessage) }
      }
      if (file.type.startsWith("video/") && file.size > videoSizeLimit(null)) {
        return {
          key, name: file.name, status: "failed", progress: 0,
          error: intl.formatMessage({ id: "composer.media.video_too_large", defaultMessage: "{name} exceeds the 4 GB video limit" }, { name: file.name }),
        }
      }
      pending.current.push({ key, file, folderId })
      return { key, name: file.name, status: "queued", progress: 0 }
    })
    setItems((prev) => [...prev, ...added])
    void drain()
  }, [drain, intl, planFirst])

  const retry = useCallback((key: string) => {
    const item = failed.current.get(key)
    if (!item) return
    failed.current.delete(key)
    // The same file resumes its kept reservation (the server matches it by MD5).
    pending.current.push({ key: item.key, file: item.file, folderId: item.folderId })
    patch(key, { status: "queued", retryable: false, error: undefined })
    void drain()
  }, [drain, patch])

  const cancel = useCallback((key: string) => {
    active.current.get(key)?.abort()
    cancelled.current.add(key)
    pending.current = pending.current.filter((entry) => entry.key !== key)
    patch(key, { status: "cancelled" })
  }, [patch])

  /** Drop every file still waiting; the one uploading finishes. */
  const cancelQueued = useCallback(() => {
    for (const { key } of pending.current) cancelled.current.add(key)
    pending.current = []
    setItems((prev) => prev.map((item) => (item.status === "queued" ? { ...item, status: "cancelled" } : item)))
  }, [])

  /** Cancel failed uploads' kept reservations, so their space returns at once —
   * and the list and its usage are re-read once the space is back. */
  const release = useCallback((keys: string[]) => {
    const released = keys.flatMap((key) => {
      const reservation = failed.current.get(key)?.reservation
      failed.current.delete(key)
      return reservation
        ? [deleteMediaAsset(reservation, false, true).catch((error) => console.error("Library upload cleanup failed", error))]
        : []
    })
    if (released.length) void Promise.all(released).then(() => callbacks.current.onBatchDone())
  }, [])

  /** Clear the finished rows (done, failed, cancelled). */
  const clearFinished = useCallback(() => {
    release([...failed.current.keys()])
    setItems((prev) => prev.filter((item) => item.status === "queued" || item.status === "uploading"))
  }, [release])

  /** Drop one failed row. */
  const remove = useCallback((key: string) => {
    release([key])
    setItems((prev) => prev.filter((item) => item.key !== key))
  }, [release])

  return {
    items,
    busy: items.some((item) => item.status === "queued" || item.status === "uploading"),
    add,
    cancel,
    retry,
    remove,
    cancelQueued,
    clearFinished,
  }
}
