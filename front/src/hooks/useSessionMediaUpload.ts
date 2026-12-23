"use client"

import { useState, useCallback, useEffect, useRef } from "react"
import { toast } from "sonner"
import { useIntl } from "react-intl"
import { createSessionShadow } from "@/services/posts"
import { changeMediaPicture, uploadFile, deleteMedia, reorderMedia } from "@/services/media"
import { getPostMedia, type PostMediaResponse } from "@/services/media"
import { studioMutationError } from "@/lib/studioMutationError"
import { useAccessState } from "@/hooks/useAccessState"
import { useAuth } from "@/hooks/useAuth"
import type { PostMedia } from "@/types/post"
import { useMediaUploadQueue } from "./media/useMediaUploadQueue"
import { useUploadModelState } from "./media/useUploadModelState"
import { liveMedia, mediaUploadFailure, prepareMediaUploadItems, retryLimitMessage, uploadedMediaToPostMedia, type UploadItem } from "./media/mediaUploadItems"
import { MAX_MEDIA_PER_POST } from "./useMediaUpload"
import { isFinalRefusal } from "@/lib/uploadRefusal"
export type { UploadItem } from "./media/mediaUploadItems"

/**
 * Media upload hook for session posts with lazy shadow post creation.
 */
export function useSessionMediaUpload(
  sessionId: string,
  sessionPostId: string,
  dbPostId: string | null,
  onShadowCreated: (dbPostId: string) => void,
  /** A change re-reads the post's media (an editor elsewhere changed it). */
  reloadKey: unknown = null,
  /** The most files the card's networks take on one post (`studioMediaMax`), never past the uploader's own cap. */
  maxMedia: number = MAX_MEDIA_PER_POST,
  /** The most videos the card's networks take on one post (`studioVideoMax`): one unless every network takes more. */
  maxVideos = 1,
  /** A file was taken off or moved on the server: where the chat's images are changed. */
  onChanged?: () => void,
  /** A read-only view: the owner's media the session read returned — shown as is, never
   *  read from the owner-only media route. */
  readOnlyMedia?: readonly PostMediaResponse[],
) {
  const cap = Math.min(maxMedia, MAX_MEDIA_PER_POST)
  const { user } = useAuth()
  const intl = useIntl()
  const { formatMessage } = intl
  const { planFirst } = useAccessState()
  const [media, setMedia, mediaModel] = useUploadModelState<PostMedia[]>([])
  const [uploads, setUploads, uploadsModel] = useUploadModelState<UploadItem[]>([])
  const [isCreatingShadow, setIsCreatingShadow] = useState(false)
  const resolvedPostIdRef = useRef<string | null>(dbPostId)
  const shadowPromise = useRef<Promise<string> | null>(null)
  /** A file landed since the last check of the saved order (below). */
  const orderUnchecked = useRef(false)

  // Sync ref when prop changes
  useEffect(() => {
    if (dbPostId) resolvedPostIdRef.current = dbPostId
  }, [dbPostId])

  // Load existing media when dbPostId is provided
  useEffect(() => {
    if (readOnlyMedia) {
      setMedia(readOnlyMedia.map(uploadedMediaToPostMedia))
      return
    }
    if (!dbPostId) return
    getPostMedia(dbPostId).then((list) => {
      setMedia(list.map(uploadedMediaToPostMedia))
    }).catch(() => {})
  }, [dbPostId, setMedia, reloadKey, readOnlyMedia])

  const ensureShadowPost = useCallback(async (): Promise<string> => {
    if (resolvedPostIdRef.current) return resolvedPostIdRef.current
    if (shadowPromise.current) return shadowPromise.current

    const promise = (async () => {
      setIsCreatingShadow(true)
      try {
        const result = await createSessionShadow(sessionId, sessionPostId)
        resolvedPostIdRef.current = result.db_post_id
        onShadowCreated(result.db_post_id)
        return result.db_post_id
      } finally {
        setIsCreatingShadow(false)
        shadowPromise.current = null
      }
    })()

    shadowPromise.current = promise
    return promise
  }, [sessionId, sessionPostId, onShadowCreated])

  const { enqueue, cancel } = useMediaUploadQueue<UploadItem>({
    upload: (item, progress, signal) => uploadFile(resolvedPostIdRef.current!, item.file, progress, sessionId, signal),
    onProgress: (item, progress) => setUploads((prev) => prev.map((u) => u.id === item.id ? { ...u, progress } : u)),
    onSuccess: (item, result) => {
      setUploads((prev) => prev.filter((u) => u.id !== item.id))
      const newMedia = uploadedMediaToPostMedia(result)
      orderUnchecked.current = true
      setMedia((prev) => prev.some((m) => m.id === result.id)
        ? prev.map((m) => m.id === result.id ? newMedia : m)
        : [...prev, newMedia])
    },
    onError: (item, error) => {
      console.error(`Media upload failed for ${item.file.name}:`, error)
      const message = mediaUploadFailure(error, item, intl)
      setUploads((prev) => prev.map((u) => u.id === item.id ? { ...u, status: "error", error: message, retryable: !isFinalRefusal(error) } : u))
    },
  })

  const addFiles = useCallback(
    async (files: File[]) => {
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

      if (newItems.length === 0) return

      setUploads((prev) => [...prev, ...newItems])

      // Queue only after the shadow post exists: a failed creation must not
      // leave entries for the next successful drop to upload silently.
      try {
        await ensureShadowPost()
      } catch (error) {
        const failedIds = new Set(newItems.map((i) => i.id))
        setUploads((prev) =>
          prev.map((u) =>
            failedIds.has(u.id)
              ? { ...u, status: "error" as const, error: studioMutationError(
                  error,
                  formatMessage({ id: "composer.media.start_upload_failed", defaultMessage: "Couldn't start upload" }),
                  formatMessage,
                ) }
              : u
          )
        )
        toast.error(studioMutationError(
          error,
          formatMessage({ id: "composer.media.start_media_upload_failed", defaultMessage: "Couldn't start media upload" }),
          formatMessage,
        ))
        return
      }

      enqueue(newItems)
    },
    [mediaModel, uploadsModel, ensureShadowPost, enqueue, user?.plan, formatMessage, setUploads, cap, maxVideos]
  )

  /** A failed tile's Retry (a final refusal offers none, `retryable: false`): the shadow first,
   *  if its creation was what failed. */
  const retryUpload = useCallback(async (uploadId: string) => {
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
    setUploads((prev) => prev.map((u) => u.id === uploadId ? retry : u))
    try {
      await ensureShadowPost()
    } catch (error) {
      setUploads((prev) => prev.map((u) => u.id === uploadId ? { ...item, error: studioMutationError(
        error,
        formatMessage({ id: "composer.media.start_upload_failed", defaultMessage: "Couldn't start upload" }),
        formatMessage,
      ) } : u))
      return
    }
    if (enqueue([retry]).length === 0) setUploads((prev) => prev.map((u) => u.id === uploadId ? item : u))
  }, [mediaModel, uploadsModel, ensureShadowPost, enqueue, setUploads, formatMessage, cap, maxVideos])

  /** A tile's Cancel: its upload stops (queued or in flight) and the tile goes. */
  const cancelUpload = useCallback((uploadId: string) => {
    cancel((item) => item.id === uploadId)
    setUploads((prev) => prev.filter((u) => u.id !== uploadId))
  }, [cancel, setUploads])

  const handleDeleteMedia = useCallback(
    async (mediaId: string) => {
      const postId = resolvedPostIdRef.current
      if (!postId) return
      try {
        await deleteMedia(postId, mediaId, sessionId)
        setMedia((prev) => prev.filter((m) => m.id !== mediaId))
        onChanged?.()
      } catch (error) {
        toast.error(studioMutationError(
          error,
          formatMessage({ id: "composer.media.delete_failed", defaultMessage: "Failed to delete media" }),
          formatMessage,
        ))
      }
    },
    [sessionId, formatMessage, setMedia, onChanged]
  )

  const handleReorder = useCallback(
    async (mediaIds: string[]) => {
      const postId = resolvedPostIdRef.current
      if (!postId) return

      const ordered = mediaIds
        .map((id) => media.find((m) => m.id === id))
        .filter(Boolean) as PostMedia[]
      setMedia(ordered)

      try {
        const result = await reorderMedia(postId, mediaIds, sessionId)
        setMedia(result.map(uploadedMediaToPostMedia))
        onChanged?.()
      } catch (error) {
        setMedia(media)
        toast.error(studioMutationError(
          error,
          formatMessage({ id: "composer.media.reorder_failed", defaultMessage: "Failed to reorder media" }),
          formatMessage,
        ))
      }
    },
    [media, sessionId, formatMessage, setMedia, onChanged]
  )

  /** A file already stored on the shadow (an AI image), shown like an upload. */
  const appendMedia = useCallback(
    (stored: Parameters<typeof uploadedMediaToPostMedia>[0]) => {
      const added = uploadedMediaToPostMedia(stored)
      setMedia((prev) => prev.some((m) => m.id === added.id) ? prev : [...prev, added])
    },
    [setMedia]
  )

  /** An AI image that took the place of `replacedId` on the post (an "Edit with AI"): shown where the old one was. */
  const replaceMedia = useCallback(
    (replacedId: string, stored: Parameters<typeof uploadedMediaToPostMedia>[0]) => {
      const added = uploadedMediaToPostMedia(stored)
      setMedia((prev) => {
        const rest = prev.filter((m) => m.id !== added.id)
        const at = rest.findIndex((m) => m.id === replacedId)
        if (at < 0) return [...rest, added]
        return [...rest.slice(0, at), added, ...rest.slice(at + 1)]
      })
    },
    [setMedia]
  )

  /** An attached image shows another library image from now on (Put on a background). Throws: its window says why. */
  const putPicture = useCallback(async (mediaId: string, assetId: string): Promise<PostMedia> => {
    const saved = uploadedMediaToPostMedia(await changeMediaPicture(resolvedPostIdRef.current ?? "", mediaId, assetId, sessionId))
    setMedia((prev) => prev.map((m) => m.id === saved.id ? saved : m))
    onChanged?.()
    return saved
  }, [sessionId, setMedia, onChanged])

  const isUploading = uploads.some((u) => u.status === "uploading")

  // As in useMediaUpload: the server numbers each file when its upload starts,
  // and those starts race, so files picked together can be saved in another
  // order than the shown (picked) one. Once they have all landed, save the
  // shown order if the server's disagrees.
  useEffect(() => {
    const postId = resolvedPostIdRef.current
    if (isUploading || !orderUnchecked.current || !postId) return
    orderUnchecked.current = false
    const saved = media.every((m, i) => i === 0 || m.position > media[i - 1].position)
    if (saved) return
    reorderMedia(postId, media.map((m) => m.id), sessionId)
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
  }, [isUploading, media, sessionId, formatMessage, setMedia])

  return {
    media,
    uploads,
    isUploading,
    isCreatingShadow,
    addFiles,
    retryUpload,
    cancelUpload,
    deleteMedia: handleDeleteMedia,
    reorderMedia: handleReorder,
    appendMedia,
    replaceMedia,
    putPicture,
    /** Lazily create (or return) the shadow post id. Used by the thread composer. */
    ensureShadowPost,
    /** Currently-resolved shadow post id, if any. */
    resolvedDbPostId: resolvedPostIdRef.current,
    /** The most media this post takes (its networks' cap): the upload button and the library read it. */
    maxMedia: cap,
  }
}
