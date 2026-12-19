"use client"

import { useCallback, useEffect, useMemo, useRef } from "react"
import { useIntl } from "react-intl"
import { uploadFile, type PartPlacement, type PostMediaResponse } from "@/services/media"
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
 * (`keyAt`), so its tiles show the uploads still running.
 */
export function useThreadUploads({ sessionId, onStandIn, onLandedAway }: UseThreadUploadsArgs = {}) {
  const intl = useIntl()
  const [uploadsByKey, setUploadsByKey, uploadsModel] = useUploadModelState<Record<string, UploadItem[]>>({})
  const sink = useRef<ThreadUploadSink | null>(null)
  const partKeys = useRef<string[]>([])
  const latest = useRef({ onStandIn, onLandedAway })
  useEffect(() => { latest.current = { onStandIn, onLandedAway } }, [onStandIn, onLandedAway])

  const { enqueue, cancel, reset: resetQueue, abortAll } = useMediaUploadQueue<ThreadUploadItem>({
    upload: (item, progress, signal) => {
      const shown = sink.current ? sink.current.placementFor(item.key) : null
      return uploadFile(item.postId, item.file, progress, sessionId, signal, shown === null ? item.placement : shown)
    },
    onProgress: (item, progress) => setUploadsByKey((prev) => ({
      ...prev, [item.key]: (prev[item.key] || []).map((u) => u.id === item.id ? { ...u, progress } : u),
    })),
    onSuccess: (item, result) => {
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
  /** The key the last editor gave the part at `index` (a new editor keeps it). */
  const keyAt = useCallback((index: number): string | undefined => partKeys.current[index], [])

  /** The composer closed: late results reach nothing (as the plain uploader's reset). */
  const reset = useCallback(() => {
    setUploadsByKey({})
    resetQueue()
    partKeys.current = []
  }, [setUploadsByKey, resetQueue])

  /** Discard: stop every part's uploads; settles with the files that landed anyway (`abortAll`). */
  const abortUploads = useCallback(async () => {
    setUploadsByKey({})
    return (await abortAll()).map(({ item, media }): LandedUpload => ({ media, standsInFor: item.standsInFor }))
  }, [abortAll, setUploadsByKey])

  const isUploading = useMemo(
    () => Object.values(uploadsByKey).some((list) => list.some((u) => u.status === "uploading")),
    [uploadsByKey],
  )
  const hasUploadErrors = useMemo(
    () => Object.values(uploadsByKey).some((list) => list.some((u) => u.status === "error")),
    [uploadsByKey],
  )

  return useMemo(() => ({
    uploadsByKey, uploadsModel, setUploadsByKey, enqueue, cancel, attach, setPartKeys, keyAt,
    reset, abortUploads, isUploading, hasUploadErrors,
  }), [uploadsByKey, uploadsModel, setUploadsByKey, enqueue, cancel, attach, setPartKeys, keyAt, reset, abortUploads, isUploading, hasUploadErrors])
}

export type ThreadUploads = ReturnType<typeof useThreadUploads>
