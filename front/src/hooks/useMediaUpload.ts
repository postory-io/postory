"use client"

import { useCallback, useEffect, useRef } from "react"
import { toast } from "sonner"
import { useIntl } from "react-intl"
import { uploadFile, deleteMedia, reorderMedia } from "@/services/media"
import { studioMutationError } from "@/lib/studioMutationError"
import { useAccessState } from "@/hooks/useAccessState"
import { useAuth } from "@/hooks/useAuth"
import type { PostMedia } from "@/types/post"
import { useMediaUploadQueue } from "./media/useMediaUploadQueue"
import { useUploadModelState } from "./media/useUploadModelState"
import { liveMedia, mediaUploadFailure, placeMedia, prepareMediaUploadItems, retryLimitMessage, uploadedMediaToPostMedia, type LandedUpload, type UploadItem } from "./media/mediaUploadItems"
import { isFinalRefusal } from "@/lib/uploadRefusal"
export type { UploadItem } from "./media/mediaUploadItems"

/** The most files one post's uploader takes: the widest network's part (an
 *  Instagram carousel, a Threads post: 20); the toolbar caps the ticked
 *  networks' own limit at it. */
export const MAX_MEDIA_PER_POST = 35
export function useMediaUpload(
  postId: string,
  initialMedia: PostMedia[],
  sessionId?: string,
  /** The most files the post's network takes (a posts-list card's `postCardMediaMax`), never past the uploader's own cap. */
  maxMedia: number = MAX_MEDIA_PER_POST,
  /** The most videos the post's networks take (`composerVideoMax`, `postCardVideoMax`: an Instagram carousel's 20); one by default. */
  maxVideos = 1,
  /** A re-upload (`addFiles`' `standsInFor`) landed in place of an expired file. */
  onStandIn?: (newId: string, oldId: string) => void,
  /** A file the saved post holds, taken off here: true when only marked, to delete after the save. */
  deferDelete?: (mediaId: string) => boolean,
  /** A new order of a saved post's files: true when only shown here, sent by the save. */
  deferReorder?: () => boolean,
) {
  const cap = Math.min(maxMedia, MAX_MEDIA_PER_POST)
  const { user } = useAuth()
  const { planFirst } = useAccessState()
  const intl = useIntl()
  const { formatMessage } = intl
  const [media, setMedia, mediaModel] = useUploadModelState<PostMedia[]>(initialMedia)
  const [uploads, setUploads, uploadsModel] = useUploadModelState<UploadItem[]>([])

  const syncMedia = useCallback((newMedia: PostMedia[]) => { setMedia(newMedia) }, [setMedia])
  /** Files already on the post (copied from the library): add them after the rest. */
  /** Files already on the post join its media; `replacedId`: the one the first took the place of. */
  const appendMedia = useCallback((items: PostMedia[], replacedId?: string | null) => {
    setMedia((prev) => placeMedia(prev, items, replacedId))
  }, [setMedia])
  /** One attachment changed on the server (its alt text): take its new copy. */
  const updateMedia = useCallback((item: PostMedia) => {
    setMedia((prev) => prev.map((m) => (m.id === item.id ? item : m)))
  }, [setMedia])
  /** A file landed since the last check of the saved order (below). */
  const orderUnchecked = useRef(false)
  const standIn = useRef(onStandIn)
  useEffect(() => { standIn.current = onStandIn }, [onStandIn])
  const { enqueue, cancel, reset: resetQueue, abortAll } = useMediaUploadQueue<UploadItem>({
    upload: (item, progress, signal) => uploadFile(postId, item.file, progress, sessionId, signal),
    onProgress: (item, progress) => setUploads((prev) => prev.map((u) => u.id === item.id ? { ...u, progress } : u)),
    onSuccess: (item, result) => {
      setUploads((prev) => prev.filter((u) => u.id !== item.id))
      if (item.standsInFor) standIn.current?.(result.id, item.standsInFor)
      const newMedia = uploadedMediaToPostMedia(result)
      orderUnchecked.current = true
      setMedia((prev) => prev.some((m) => m.id === result.id)
        ? prev.map((m) => m.id === result.id ? newMedia : m)
        : [...prev, newMedia])
    },
    onError: (item, error) => {
      const message = mediaUploadFailure(error, item, intl)
      setUploads((prev) => prev.map((u) => u.id === item.id ? { ...u, status: "error", error: message, retryable: !isFinalRefusal(error) } : u))
    },
  })

  const addFiles = useCallback(
    /** `standsInFor`: the expired file the first one replaces (a re-upload). */
    (files: File[], standsInFor?: string) => {
      if (planFirst()) return
      const currentTotal = liveMedia(mediaModel.current).length + uploadsModel.current.filter((u) => u.status !== "error").length
      const remaining = cap - currentTotal

      if (remaining <= 0) {
        toast.error(formatMessage(
          { id: "composer.media.max_per_post", defaultMessage: "Maximum {max} media per post" },
          { max: cap },
        ))
        return
      }

      const toUpload = files.slice(0, remaining)
      if (toUpload.length < files.length) {
        toast.warning(formatMessage(
          { id: "composer.media.only_more_allowed", defaultMessage: "{dropped, plural, one {# file wasn't added} other {# files weren't added}}: only {count} more fit this post." },
          { count: remaining, dropped: files.length - toUpload.length },
        ))
      }

      const videosHeld = liveMedia(mediaModel.current).filter((m) => m.mediaType === "video").length +
        uploadsModel.current.filter((item) => item.isVideo && item.status !== "error").length
      const newItems = prepareMediaUploadItems(toUpload, videosHeld, user?.plan, formatMessage, maxVideos)
      if (standsInFor && newItems[0]) newItems[0] = { ...newItems[0], standsInFor }

      if (newItems.length > 0) {
        setUploads((prev) => [...prev, ...newItems])
        enqueue(newItems)
      }
    },
    [mediaModel, uploadsModel, enqueue, user?.plan, formatMessage, setUploads, cap, maxVideos]
  )

  const retryUpload = useCallback((uploadId: string) => {
    const item = uploadsModel.current.find((u) => u.id === uploadId)
    if (!item || item.status !== "error") return
    // The limits a normal add meets, against the post as it is now: the tile says which, nothing uploads.
    const refused = retryLimitMessage(item, mediaModel.current, uploadsModel.current, cap, maxVideos, formatMessage)
    if (refused) {
      toast.error(refused)
      setUploads((prev) => prev.map((u) => u.id === uploadId ? { ...item, error: refused } : u))
      return
    }
    const retry = { ...item, status: "uploading" as const, progress: 0, error: undefined }
    if (enqueue([retry]).length === 0) return
    setUploads((prev) => prev.map((u) => u.id === uploadId ? retry : u))
  }, [mediaModel, uploadsModel, enqueue, setUploads, cap, maxVideos, formatMessage, planFirst])

  const cancelUpload = useCallback((uploadId: string) => {
    cancel((item) => item.id === uploadId)
    setUploads((prev) => prev.filter((u) => u.id !== uploadId))
  }, [cancel, setUploads])

  const handleDeleteMedia = useCallback(
    /** `now`: delete it at once even from a saved post (a re-upload or restore stands in for it). */
    async (mediaId: string, now = false) => {
      if (!now && deferDelete?.(mediaId)) {
        setMedia((prev) => prev.filter((m) => m.id !== mediaId))
        return
      }
      try {
        await deleteMedia(postId, mediaId, sessionId)
        setMedia((prev) => prev.filter((m) => m.id !== mediaId))
      } catch (error) {
        toast.error(studioMutationError(
          error,
          formatMessage({ id: "composer.media.delete_failed", defaultMessage: "Failed to delete media" }),
          formatMessage,
        ))
      }
    },
    [postId, sessionId, formatMessage, setMedia, deferDelete]
  )

  const handleReorder = useCallback(
    async (mediaIds: string[]) => {
      // Optimistic update
      const ordered = mediaIds
        .map((id) => media.find((m) => m.id === id))
        .filter(Boolean) as PostMedia[]
      setMedia(ordered)
      if (deferReorder?.()) return

      try {
        const result = await reorderMedia(postId, mediaIds, sessionId)
        // The server answers every file of the post: one taken off here and
        // still on it until the save (`deferDelete`) stays off.
        const shown = new Set([...mediaIds, ...mediaModel.current.map((m) => m.id)])
        setMedia(result.filter((r) => shown.has(r.id)).map(uploadedMediaToPostMedia))
      } catch (error) {
        setMedia(media)
        toast.error(studioMutationError(
          error,
          formatMessage({ id: "composer.media.reorder_failed", defaultMessage: "Failed to reorder media" }),
          formatMessage,
        ))
      }
    },
    [postId, media, sessionId, formatMessage, setMedia, mediaModel, deferReorder]
  )

  const isUploading = uploads.some((u) => u.status === "uploading")

  // The server numbers each file when its upload starts, and image resizing
  // makes the starts race: files picked together can be saved in another order
  // than the one they show in (picked order, the queue's). Once they have all
  // landed, save the shown order if the server's disagrees — a reload, the
  // board card and the published carousel then keep the picked order.
  useEffect(() => {
    if (isUploading || !orderUnchecked.current || !postId) return
    orderUnchecked.current = false
    const saved = media.every((m, i) => i === 0 || m.position > media[i - 1].position)
    if (saved) return
    // A saved post's order goes with its save, or Discard keeps a new one.
    if (deferReorder?.()) return
    const ids = media.map((m) => m.id)
    reorderMedia(postId, ids, sessionId)
      .then((result) => {
        // The new numbers only: the shown order is already the saved one.
        const positions = new Map(result.map((r) => [r.id, r.position]))
        setMedia((prev) => prev.map((m) => positions.has(m.id) ? { ...m, position: positions.get(m.id)! } : m))
      })
      .catch((error) => toast.error(studioMutationError(
        error,
        formatMessage({ id: "composer.media.reorder_failed", defaultMessage: "Failed to reorder media" }),
        formatMessage,
      )))
  }, [isUploading, media, postId, sessionId, formatMessage, setMedia, deferReorder])

  const reset = useCallback(() => {
    setMedia([])
    setUploads([])
    resetQueue()
  }, [setMedia, setUploads, resetQueue])

  /** Discard: stop every upload; settles with the files that landed anyway (`abortAll`). */
  const abortUploads = useCallback(async () => {
    setUploads([])
    return (await abortAll()).map(({ item, media }): LandedUpload => ({ media, standsInFor: item.standsInFor }))
  }, [setUploads, abortAll])

  return {
    media,
    uploads,
    isUploading,
    addFiles,
    retryUpload,
    cancelUpload,
    deleteMedia: handleDeleteMedia,
    reorderMedia: handleReorder,
    syncMedia,
    appendMedia,
    updateMedia,
    reset,
    abortUploads,
  }
}
