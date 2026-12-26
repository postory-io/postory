"use client"

import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { ApiError } from "@/services/api"
import { deleteMedia, uploadFile, type PartPlacement, type PostMediaResponse } from "@/services/media"
import { useMediaUploadQueue } from "./useMediaUploadQueue"
import { useUploadModelState } from "./useUploadModelState"
import { mediaUploadFailure, type LandedUpload, type UploadItem } from "./mediaUploadItems"
import { isFinalRefusal } from "@/lib/uploadRefusal"

/** A thread part's file on its way to the post (`key`: the editor's part). */
export type ThreadUploadItem = UploadItem & {
  key: string
  postId: string
  /** Where it goes if no editor holds its part when it starts. */
  placement?: PartPlacement
}

/** The thread editor shown now: a part's file lands in it while it lives. */
export interface ThreadUploadSink {
  /** Where part `key`'s file goes on the server; null: no such part here. */
  placementFor: (key: string) => PartPlacement | undefined | null
  /** Put a landed file on part `key` (one it no longer has: its last part). */
  land: (key: string, media: PostMediaResponse) => void
}

/** The longest a removed part's file holds the delivery back: past it the user is told, never left waiting. */
export const REMOVED_FILE_WAIT_MS = 60_000
/** Before the one more try at a removed part's file the server would not delete. */
export const REMOVED_FILE_RETRY_MS = 1500

/** A removed part's file off the post, with one more try; one already gone (404) is off it. */
async function deleteRemovedFile(postId: string, mediaId: string): Promise<void> {
  const attempt = () => deleteMedia(postId, mediaId).catch((error: unknown) => {
    if (!(error instanceof ApiError && error.status === 404)) throw error
  })
  try {
    await attempt()
  } catch {
    await new Promise((resolve) => setTimeout(resolve, REMOVED_FILE_RETRY_MS))
    await attempt()
  }
}

interface UseThreadUploadsArgs {
  sessionId?: string
  /** A re-upload landed in place of an expired file. */
  onStandIn?: (newId: string, oldId: string) => void
  /**
   * A file landed while no editor holds its part (the composer is on an
   * account's tab, or between two editors): `index` is its part's position in
   * the last editor, -1 when unknown.
   */
  onLandedAway?: (media: PostMediaResponse, index: number) => void
}

/**
 * A thread's uploads, keyed by part, owned above the editor:
 * the composer rebuilds its thread editor on a tab switch or a rewrite, and a
 * file still uploading then lands in the new editor's same part — or, with
 * none shown, on the composer's parts (`onLandedAway`) — never only on the
 * server. The next editor takes the last one's part keys by position
 * (`keyAt`), so its tiles show the uploads still running. A part the user
 * removed takes its files with it (`dropPart`): none lands on another part, and
 * until the last of them is off the post it counts as uploading (`isUploading`),
 * so nothing is published with it.
 */
export function useThreadUploads({ sessionId, onStandIn, onLandedAway }: UseThreadUploadsArgs = {}) {
  const intl = useIntl()
  const [uploadsByKey, setUploadsByKey, uploadsModel] = useUploadModelState<Record<string, UploadItem[]>>({})
  const sink = useRef<ThreadUploadSink | null>(null)
  const partKeys = useRef<string[]>([])
  const latest = useRef({ onStandIn, onLandedAway })
  useEffect(() => { latest.current = { onStandIn, onLandedAway } }, [onStandIn, onLandedAway])
  // Whether the user removed a part. An upload holds its part's own record, so it
  // still knows after a reset or a close.
  const partRecords = useRef(new Map<string, { removed: boolean }>())
  const recordOf = useCallback((key: string) => {
    const record = partRecords.current.get(key) ?? { removed: false }
    partRecords.current.set(key, record)
    return record
  }, [])
  /** Each started upload until its file is handed to a part or fails, by its item's id. */
  const started = useRef(new Map<string, { item: ThreadUploadItem; upload: Promise<PostMediaResponse> }>())
  /** The removed parts' files not known to be off the post yet, with no tile of their own. */
  const [leaving, setLeaving] = useState<object[]>([])
  /** Counts as uploading until `work` is done; one that fails or takes too long is said, with a Retry. */
  const holdWhile = useCallback(function hold(work: () => Promise<unknown>) {
    const token = {}
    setLeaving((prev) => [...prev, token])
    let timer: ReturnType<typeof setTimeout> | undefined
    const limit = new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error("The removed file took too long")), REMOVED_FILE_WAIT_MS)
    })
    void Promise.race([work(), limit]).catch(() => {
      toast.error(intl.formatMessage({ id: "composer.media.delete_failed", defaultMessage: "Failed to delete media" }), {
        description: intl.formatMessage({ id: "composer.toast.failed_media_before_delivery", defaultMessage: "Retry or remove failed media before delivery." }),
        // The file may still be on the post, with no tile to say so: it stays until the user answers it.
        duration: Infinity,
        closeButton: true,
        action: { label: intl.formatMessage({ id: "common.retry", defaultMessage: "Retry" }), onClick: () => hold(work) },
      })
    }).finally(() => {
      clearTimeout(timer)
      setLeaving((prev) => prev.filter((item) => item !== token))
    })
  }, [intl])
  /** A removed part's file that is on the post: off it, the delivery held back until it is. */
  const takeOff = useCallback((postId: string, mediaId: string) => {
    holdWhile(() => deleteRemovedFile(postId, mediaId))
  }, [holdWhile])

  const { enqueue, cancel, reset: resetQueue, abortAll } = useMediaUploadQueue<ThreadUploadItem>({
    upload: (item, progress, signal) => {
      // Removed while it waited for its turn: it never starts.
      if (recordOf(item.key).removed) return Promise.reject(new DOMException("Part removed", "AbortError"))
      const shown = sink.current ? sink.current.placementFor(item.key) : null
      const upload = uploadFile(item.postId, item.file, progress, sessionId, signal, shown === null ? item.placement : shown)
      const run = { item, upload }
      started.current.set(item.id, run)
      upload.catch(() => { if (started.current.get(item.id) === run) started.current.delete(item.id) })
      return upload
    },
    onProgress: (item, progress) => setUploadsByKey((prev) => ({
      ...prev, [item.key]: (prev[item.key] || []).map((u) => u.id === item.id ? { ...u, progress } : u),
    })),
    onSuccess: (item, result) => {
      started.current.delete(item.id)
      if (recordOf(item.key).removed) return // `dropPart` takes it off the post
      setUploadsByKey((prev) => ({ ...prev, [item.key]: (prev[item.key] || []).filter((u) => u.id !== item.id) }))
      if (item.standsInFor) latest.current.onStandIn?.(result.id, item.standsInFor)
      if (sink.current) sink.current.land(item.key, result)
      else latest.current.onLandedAway?.(result, partKeys.current.indexOf(item.key))
    },
    onError: (item, error) => {
      const message = mediaUploadFailure(error, item, intl)
      setUploadsByKey((prev) => ({
        ...prev, [item.key]: (prev[item.key] || []).map((u) => u.id === item.id ? { ...u, status: "error", error: message, retryable: !isFinalRefusal(error) } : u),
      }))
    },
  })

  /** The editor shown now takes the landings; the returned cleanup lets go. */
  const attach = useCallback((next: ThreadUploadSink) => {
    sink.current = next
    return () => { if (sink.current === next) sink.current = null }
  }, [])

  /** The shown editor's parts, in order. */
  const setPartKeys = useCallback((keys: string[]) => { partKeys.current = keys }, [])
  /** The key the last editor gave the part at `index` (a new editor keeps it); never a removed part's. */
  const keyAt = useCallback((index: number): string | undefined => partKeys.current[index], [])

  const [drops, setDrops] = useState(0)
  /** The user removed part `key`: its tiles go, its uploads stop, and one that lands anyway is taken off the post. */
  const dropPart = useCallback((key: string) => {
    recordOf(key).removed = true
    for (const { item, upload } of started.current.values()) {
      if (item.key !== key) continue
      // Waited for on the upload itself: the queue tells nothing of one that settles after a reset, a save or a
      // close. One that fails or is stopped put nothing on the post; a Studio session's save syncs its own files.
      holdWhile(() => upload.then(
        (media) => (sessionId ? undefined : deleteRemovedFile(item.postId, media.id)),
        () => {},
      ))
    }
    partKeys.current = partKeys.current.filter((item) => item !== key)
    setUploadsByKey((prev) => Object.fromEntries(Object.entries(prev).filter(([item]) => item !== key)))
    setDrops((count) => count + 1)
  }, [recordOf, setUploadsByKey, holdWhile, sessionId])
  // Once the removal is on screen, never within it: stopping its uploads hands over the finished files that
  // waited behind them, and those land where their own part is shown now (a plain post, after an un-thread).
  useEffect(() => {
    if (drops > 0) cancel((item) => recordOf(item.key).removed)
  }, [drops, cancel, recordOf])
  /** Asks, after a wait too, whether part `key` was removed since. */
  const watchPart = useCallback((key: string) => {
    const part = recordOf(key)
    return () => part.removed
  }, [recordOf])

  /** The composer closed: late results reach nothing (as the plain uploader's reset). */
  const reset = useCallback(() => {
    setUploadsByKey({})
    resetQueue()
    partKeys.current = []
    partRecords.current = new Map()
    started.current = new Map()
    setLeaving([])
  }, [setUploadsByKey, resetQueue])

  /** Discard: stop every part's uploads; settles with the files that landed anyway (`abortAll`). */
  const abortUploads = useCallback(async () => {
    setUploadsByKey({})
    return (await abortAll()).map(({ item, media }): LandedUpload => ({ media, standsInFor: item.standsInFor }))
  }, [abortAll, setUploadsByKey])

  const isUploading = useMemo(
    () => leaving.length > 0 || Object.values(uploadsByKey).some((list) => list.some((u) => u.status === "uploading")),
    [uploadsByKey, leaving],
  )
  const hasUploadErrors = useMemo(
    () => Object.values(uploadsByKey).some((list) => list.some((u) => u.status === "error")),
    [uploadsByKey],
  )

  return useMemo(() => ({
    uploadsByKey, uploadsModel, setUploadsByKey, enqueue, cancel, attach, setPartKeys, keyAt, dropPart, takeOff, watchPart,
    reset, abortUploads, isUploading, hasUploadErrors,
  }), [uploadsByKey, uploadsModel, setUploadsByKey, enqueue, cancel, attach, setPartKeys, keyAt, dropPart, takeOff, watchPart, reset, abortUploads, isUploading, hasUploadErrors])
}

export type ThreadUploads = ReturnType<typeof useThreadUploads>
