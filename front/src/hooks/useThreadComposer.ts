"use client"

import { useCallback, useRef, useEffect, useLayoutEffect, useMemo, useState } from "react"
import { toast } from "sonner"
import { useIntl } from "react-intl"
import { deleteMedia as apiDeleteMedia, reorderMedia as apiReorderMedia, type PartPlacement, type PostMediaResponse } from "@/services/media"
import { studioMutationError } from "@/lib/studioMutationError"
import { useAccessState } from "@/hooks/useAccessState"
import { useAuth } from "@/hooks/useAuth"
import { type PostMedia, type PartInput } from "@/types/post"
import { uuidV4 } from "@/lib/uuid"
import { networkDescriptor } from "@/lib/networkLimits"
import { useUploadModelState } from "./media/useUploadModelState"
import { useThreadUploads, type ThreadUploads } from "./media/useThreadUploads"
import { liveMedia, placeMedia, prepareMediaUploadItems, uploadedMediaToPostMedia, type UploadItem } from "./media/mediaUploadItems"

/**
 * Max media items per thread part on `platform`: its network's
 * `max_items_per_part` from the catalog (X 4, Instagram 20, LinkedIn 1); while
 * the catalog is not loaded, Threads 10 and every other network 4. A video may
 * be combined with images up to this cap; how many videos a part takes is
 * checked separately when files are added.
 */
export function maxMediaPerPart(platform: string | null | undefined): number {
  const max = networkDescriptor(platform)?.media.max_items_per_part
  if (typeof max === "number" && max > 0) return max
  return platform === "threads" ? 10 : 4
}

/** One editable thread part with its own media. */
export interface EditorPart {
  key: string
  segmentId?: string
  content: string
  media: PostMedia[]
  /**
   * Wait before this part goes out (parts 2..N). `undefined` = the editor
   * never knew it (a surface without delays): the save omits it and the
   * server keeps the stored one. `null` = straight after the previous part.
   */
  delaySeconds?: number | null
}

export interface InitialPart {
  segmentId?: string
  content: string
  media: PostMedia[]
  delaySeconds?: number | null
}

interface UseThreadComposerArgs {
  /** The post_id all media uploads target. May be null until lazily created. */
  postId: string | null
  sessionId?: string
  platform: string | null
  /** Media per part on every destination of this text (the strictest); else the shown platform's. */
  mediaCap?: number
  /** Videos a part takes (`composerVideoMax`: an Instagram carousel's 20, X 1); one by default. */
  maxVideos?: number
  /** Initial ordered parts (part 1 first). */
  initialParts: InitialPart[]
  /** Lazily create/resolve a post_id before the first upload (mirrors shadow creation). */
  ensurePostId?: () => Promise<string>
  /**
   * Called when removing a part would drop the thread to a single part — the
   * post should stop being a thread and keep the surviving part as a plain post.
   */
  onUnthread?: (survivor: PartInput) => void
  /** A re-upload (`addFiles`' `standsInFor`) landed in place of an expired file. */
  onStandIn?: (newId: string, oldId: string) => void
  /**
   * The parts' uploads, owned above this editor so a rebuild keeps them:
   * the editor takes the last one's part keys by position and
   * its files land here. Unset: the editor's own, gone with it.
   */
  uploads?: ThreadUploads
  /**
   * A file the user takes off (a removed part's, a ×'d one) that the saved post
   * holds: true when the composer only marks it, to delete it after the save;
   * false or unset, it is deleted at once.
   */
  deferMediaRemoval?: (mediaId: string) => boolean
  /** A part's new file order on a saved post: true when only shown, the parts' save sends it. */
  deferMediaReorder?: () => boolean
  /**
   * Off: an account's own version (text only). Its part N shows — and publishes —
   * the shared part N's media, `initialParts[N].media` as it is now: a move or a
   * removal takes the text alone, and no file is ever deleted from here.
   */
  mediaEditable?: boolean
}

const NO_MEDIA: PostMedia[] = []

/** Each position's media, the same array while its files are the same (a parent's re-read makes new ones). */
function usePositionMedia(initialParts: InitialPart[]): PostMedia[][] {
  const media = initialParts.map((part) => part.media)
  const [held, setHeld] = useState(media)
  const same = held.length === media.length && held.every((files, index) =>
    files === media[index] || JSON.stringify(files) === JSON.stringify(media[index]))
  if (!same) setHeld(media)
  return same ? held : media
}

/**
 * Owns the editable parts + per-part media for ONE post_id.
 *
 * Media for all parts uploads to the single `postId`, each file born on its
 * part (`placementFor`): the post's own part 1, a saved part by its segment, or
 * — for a part only the composer has — `unplaced`, on no part until the save
 * (`toPartInputs()`, each part's `media_ids`) places it.
 */
export function useThreadComposer({ postId, sessionId, platform, mediaCap, maxVideos = 1, initialParts, ensurePostId, onUnthread, onStandIn, uploads, deferMediaRemoval, deferMediaReorder, mediaEditable = true }: UseThreadComposerArgs) {
  const partMediaCap = mediaCap ?? maxMediaPerPart(platform)
  const { user } = useAuth()
  const { formatMessage } = useIntl()
  const { planFirst } = useAccessState()
  const ownUploads = useThreadUploads({ sessionId, onStandIn })
  const store = uploads ?? ownUploads
  const { uploadsByKey, uploadsModel, setUploadsByKey, enqueue, cancel, keyAt, setPartKeys, attach, dropPart, takeOff, watchPart } = store
  const [ownParts, setParts, partsModel] = useUploadModelState<EditorPart[]>(() =>
    initialParts.length > 0
      ? initialParts.map((p, index) => ({
          key: keyAt(index) ?? uuidV4(), segmentId: p.segmentId, content: p.content, media: p.media,
          ...(p.delaySeconds !== undefined ? { delaySeconds: p.delaySeconds } : {}),
        }))
      : [{ key: keyAt(0) ?? uuidV4(), content: "", media: [] }],
  )
  const positionMedia = usePositionMedia(initialParts)
  const parts = useMemo(
    () => mediaEditable ? ownParts : ownParts.map((part, index) => ({ ...part, media: positionMedia[index] ?? NO_MEDIA })),
    [mediaEditable, ownParts, positionMedia],
  )
  // The next editor on the same uploads takes these keys by position.
  useEffect(() => { setPartKeys(parts.map((part) => part.key)) }, [parts, setPartKeys])
  // The part that IS the post (part 1 on the server: no segment) for as long as
  // this composer lives, wherever it is moved to before the save.
  const postPartKey = useRef<string | null>(parts[0] && parts[0].segmentId === undefined ? parts[0].key : null)

  const resolvedPostId = useRef<string | null>(postId)
  const ensurePromise = useRef<Promise<string> | null>(null)

  useEffect(() => {
    if (postId) resolvedPostId.current = postId
  }, [postId])

  // ── parts editing ────────────────────────────────────────────────
  const setContent = useCallback((key: string, text: string) => {
    setParts((prev) => prev.map((p) => (p.key === key ? { ...p, content: text } : p)))
  }, [setParts])

  const setDelay = useCallback((key: string, delaySeconds: number | null) => {
    setParts((prev) => prev.map((p) => (p.key === key ? { ...p, delaySeconds } : p)))
  }, [setParts])

  const addPart = useCallback(() => {
    setParts((prev) => [...prev, { key: uuidV4(), content: "", media: [] }])
  }, [setParts])

  const removePart = useCallback(
    (key: string) => {
      const target = parts.find((p) => p.key === key)
      if (!target) return
      const pid = resolvedPostId.current

      const toPartInput = (p: EditorPart): PartInput => ({
        ...(p.segmentId !== undefined ? { id: p.segmentId } : {}),
        content: p.content.trim(),
        mediaIds: p.media.map((m) => m.id),
      })

      // Removing the only remaining part isn't a delete — it un-threads, keeping
      // this part's content + media as a plain single post (media is preserved).
      if (parts.length <= 1) {
        onUnthread?.(toPartInput(target))
        return
      }

      // Studio saves the reduced parts list through one leased session PUT;
      // its shadow sync removes discarded-part media after that write. Deleting
      // each file here could partly succeed before another tab starts a run.
      // A file the saved post holds is only marked: Discard keeps it.
      // An account's own version shows the shared parts' files: they stay.
      if (pid && !sessionId && mediaEditable) {
        for (const m of target.media) {
          if (deferMediaRemoval?.(m.id)) continue
          takeOff(pid, m.id)
        }
      }

      // Its files still on their way (or failed) go with it, before an un-thread too.
      if (mediaEditable) dropPart(key)

      const remaining = parts.filter((p) => p.key !== key)
      // Dropping to a single part means it's no longer a thread → un-thread,
      // keeping the survivor (with its media) as a plain post.
      // With no un-thread (an account's version on a post card) the one left is edited on.
      if (remaining.length === 1 && onUnthread) {
        onUnthread(toPartInput(mediaEditable ? remaining[0] : { ...remaining[0], media: parts[0].media }))
        return
      }
      setParts(remaining)
    },
    [parts, onUnthread, sessionId, setParts, deferMediaRemoval, mediaEditable, dropPart, takeOff],
  )

  const movePart = useCallback((key: string, dir: -1 | 1) => {
    setParts((prev) => {
      const index = prev.findIndex((p) => p.key === key)
      const target = index + dir
      if (index < 0 || target < 0 || target >= prev.length) return prev
      const next = [...prev]
      ;[next[index], next[target]] = [next[target], next[index]]
      return next
    })
  }, [setParts])

  // ── media uploads (keyed by part) ────────────────────────────────
  const ensurePostIdResolved = useCallback(async (): Promise<string | null> => {
    if (resolvedPostId.current) return resolvedPostId.current
    if (!ensurePostId) return null
    if (ensurePromise.current) return ensurePromise.current
    const promise = (async () => {
      const id = await ensurePostId()
      resolvedPostId.current = id
      return id
    })()
    ensurePromise.current = promise
    try {
      return await promise
    } finally {
      ensurePromise.current = null
    }
  }, [ensurePostId])

  /**
   * Files already on the post (copied from the library, generated) join part `key`'s
   * media; `replacedId` (an AI image edit): the first takes that one's slot, in
   * whichever part holds it, and the old one leaves.
   */
  const appendMedia = useCallback((key: string, items: PostMedia[], replacedId?: string | null) => {
    setParts((prev) => {
      const holder = replacedId ? prev.find((p) => p.media.some((m) => m.id === replacedId))?.key : undefined
      const target = holder ?? key
      return prev.map((p) => (p.key === target ? { ...p, media: placeMedia(p.media, items, replacedId) } : p))
    })
  }, [setParts])

  /** One attachment changed on the server (its alt text), whichever part holds it. */
  const updateMedia = useCallback((item: PostMedia) => {
    setParts((prev) => prev.map((p) => (p.media.some((m) => m.id === item.id)
      ? { ...p, media: p.media.map((m) => (m.id === item.id ? item : m)) }
      : p)))
  }, [setParts])

  /**
   * Where a new file for part `key` lands on the server: a saved
   * part on its segment at once; the post's own part on part 1; any other part —
   * one only this composer has — unplaced, so nothing reads it as part 1 before
   * the save lists it. A Studio session keeps its own shadow sync: unchanged.
   */
  const placementFor = useCallback((key: string): PartPlacement | undefined => {
    if (sessionId) return undefined
    const part = partsModel.current.find((p) => p.key === key)
    if (part?.segmentId) return { segmentId: part.segmentId }
    if (key === postPartKey.current) return undefined
    return { unplaced: true }
  }, [sessionId, partsModel])

  // While this editor lives, a part's file lands in its tile (a part it no
  // longer has: its last part), wherever the upload was started.
  useLayoutEffect(() => attach({
    placementFor: (key) => partsModel.current.some((p) => p.key === key) ? placementFor(key) : null,
    land: (key: string, result: PostMediaResponse) => {
      const newMedia = uploadedMediaToPostMedia(result)
      setParts((prev) => {
        const target = prev.some((part) => part.key === key) ? key : prev[prev.length - 1]?.key
        return prev.map((part) => part.key === target && !part.media.some((m) => m.id === newMedia.id)
          ? { ...part, media: [...part.media, newMedia] } : part)
      })
    },
  }), [attach, partsModel, placementFor, setParts])

  // A part's free media slots, read live: its media plus every upload holding a
  // slot (a failed tile holds none until it is retried).
  const roomOn = useCallback((key: string) => {
    const part = partsModel.current.find((p) => p.key === key)
    if (!part) return null
    const pendingUploads = (uploadsModel.current[key] || []).filter((u) => u.status !== "error").length
    return partMediaCap - (liveMedia(part.media).length + pendingUploads)
  }, [partsModel, uploadsModel, partMediaCap])

  const addFiles = useCallback(
    /** `standsInFor`: the expired file the first one replaces (a re-upload). */
    async (key: string, files: File[], standsInFor?: string) => {
      if (planFirst()) return
      const part = partsModel.current.find((p) => p.key === key)
      const remaining = roomOn(key)
      if (!part || remaining === null) return

      if (remaining <= 0) {
        toast.error(formatMessage({ id: "composer.media.part_limit_reached", defaultMessage: "Media limit reached for this part" }))
        return
      }

      const toUpload = files.slice(0, remaining)
      if (toUpload.length < files.length) {
        toast.warning(formatMessage(
          { id: "composer.media.part_only_more_allowed", defaultMessage: "{dropped, plural, one {# file wasn't added} other {# files weren't added}}: only {count} more fit this part." },
          { count: remaining, dropped: files.length - toUpload.length },
        ))
      }

      const videosHeld = liveMedia(part.media).filter((m) => m.mediaType === "video").length +
        (uploadsModel.current[key] || []).filter((upload) => upload.isVideo && upload.status !== "error").length
      const newItems = prepareMediaUploadItems(toUpload, videosHeld, user?.plan, formatMessage, maxVideos)
      if (standsInFor && newItems[0]) newItems[0] = { ...newItems[0], standsInFor }

      if (newItems.length === 0) return

      setUploadsByKey((prev) => ({ ...prev, [key]: [...(prev[key] || []), ...newItems] }))
      const partRemoved = watchPart(key)
      try {
        const pid = await ensurePostIdResolved()
        if (!pid) throw new Error("Post is not ready for media uploads")
      } catch (error) {
        // The tile names no route or raw dump: a known server detail reads in
        // the user's locale, anything else the localised fallback.
        const message = studioMutationError(
          error,
          formatMessage({ id: "composer.media.start_upload_failed", defaultMessage: "Couldn't start upload" }),
          formatMessage,
        )
        const failedIds = new Set(newItems.map((item) => item.id))
        setUploadsByKey((prev) => ({
          ...prev,
          [key]: (prev[key] || []).map((upload) =>
            failedIds.has(upload.id) ? { ...upload, status: "error", error: message } : upload,
          ),
        }))
        toast.error(formatMessage({ id: "composer.media.start_media_upload_failed", defaultMessage: "Couldn't start media upload" }))
        return
      }

      // Removed while the draft was being made: nothing to upload.
      if (partRemoved()) return
      enqueue(newItems.map((item) => ({ ...item, key, postId: resolvedPostId.current!, placement: placementFor(key) })))
    },
    [partsModel, uploadsModel, roomOn, ensurePostIdResolved, enqueue, user?.plan, formatMessage, setUploadsByKey, maxVideos, placementFor, watchPart],
  )

  const deleteMedia = useCallback(
    /** `now`: delete it at once even from a saved post (a re-upload or restore stands in for it). */
    async (key: string, mediaId: string, now = false) => {
      const pid = resolvedPostId.current
      if (!pid) return
      if (!now && deferMediaRemoval?.(mediaId)) {
        setParts((prev) =>
          prev.map((p) => (p.key === key ? { ...p, media: p.media.filter((m) => m.id !== mediaId) } : p)),
        )
        return
      }
      try {
        await apiDeleteMedia(pid, mediaId, sessionId)
        setParts((prev) =>
          prev.map((p) => (p.key === key ? { ...p, media: p.media.filter((m) => m.id !== mediaId) } : p)),
        )
      } catch (error) {
        toast.error(studioMutationError(
          error,
          formatMessage({ id: "composer.media.delete_failed", defaultMessage: "Failed to delete media" }),
          formatMessage,
        ))
      }
    },
    [sessionId, formatMessage, setParts, deferMediaRemoval],
  )

  const reorderMedia = useCallback(
    async (key: string, ids: string[]) => {
      const pid = resolvedPostId.current
      setParts((prev) =>
        prev.map((p) => {
          if (p.key !== key) return p
          const ordered = ids.map((id) => p.media.find((m) => m.id === id)).filter(Boolean) as PostMedia[]
          return { ...p, media: ordered }
        }),
      )
      if (!pid || deferMediaReorder?.()) return
      try {
        // Reorder the full post media list with this part's ids ordered as requested,
        // keeping other parts' media after them (positions are re-homed on save anyway).
        await apiReorderMedia(pid, ids, sessionId)
      } catch (error) {
        setParts((prev) => prev.map((p) => p.key === key ? { ...p, media: parts.find((part) => part.key === key)?.media ?? p.media } : p))
        toast.error(studioMutationError(
          error,
          formatMessage({ id: "composer.media.reorder_failed", defaultMessage: "Failed to reorder media" }),
          formatMessage,
        ))
      }
    },
    [sessionId, parts, formatMessage, setParts, deferMediaReorder],
  )

  const retryUpload = useCallback(
    async (key: string, uploadId: string) => {
      const item = (uploadsModel.current[key] || []).find((upload) => upload.id === uploadId)
      if (!item || item.status !== "error") return
      // A retry takes a slot like a new file: with the part full it waits (the
      // tile stays, to retry once a slot is free).
      if ((roomOn(key) ?? 0) <= 0) {
        toast.error(formatMessage({ id: "composer.media.part_limit_reached", defaultMessage: "Media limit reached for this part" }))
        return
      }

      const retryItem: UploadItem = {
        ...item,
        status: "uploading",
        progress: 0,
        error: undefined,
      }
      setUploadsByKey((prev) => ({
        ...prev,
        [key]: (prev[key] || []).map((upload) =>
          upload.id === uploadId ? retryItem : upload,
        ),
      }))
      const partRemoved = watchPart(key)
      try {
        const pid = await ensurePostIdResolved()
        if (!pid) throw new Error("Post is not ready for media uploads")
      } catch (error) {
        // The tile names no route or raw dump: a known server detail reads in
        // the user's locale, anything else the localised fallback.
        const message = studioMutationError(
          error,
          formatMessage({ id: "composer.media.start_upload_failed", defaultMessage: "Couldn't start upload" }),
          formatMessage,
        )
        setUploadsByKey((prev) => ({
          ...prev,
          [key]: (prev[key] || []).map((upload) =>
            upload.id === uploadId ? { ...upload, status: "error", error: message } : upload,
          ),
        }))
        toast.error(formatMessage({ id: "composer.media.start_media_upload_failed", defaultMessage: "Couldn't start media upload" }))
        return
      }
      if (partRemoved()) return
      enqueue([{ ...retryItem, key, postId: resolvedPostId.current!, placement: placementFor(key) }])
    },
    [uploadsModel, roomOn, ensurePostIdResolved, enqueue, formatMessage, setUploadsByKey, placementFor, watchPart],
  )

  const cancelUpload = useCallback((key: string, uploadId: string) => {
    cancel((item) => item.key === key && item.id === uploadId)
    setUploadsByKey((prev) => ({
      ...prev,
      [key]: (prev[key] || []).filter((upload) => upload.id !== uploadId),
    }))
  }, [cancel, setUploadsByKey])

  // ── output / validity ────────────────────────────────────────────
  const toPartInputs = useCallback((): PartInput[] => {
    return parts.map((p) => ({
      ...(p.segmentId !== undefined ? { id: p.segmentId } : {}),
      content: p.content.trim(),
      mediaIds: p.media.map((m) => m.id),
      ...(p.delaySeconds !== undefined ? { delaySeconds: p.delaySeconds } : {}),
    }))
  }, [parts])

  const isValid = useMemo(
    () =>
      parts.length > 0 &&
      parts.every((p) => {
        const hasText = p.content.trim().length > 0
        // A version's part needs words: its media is the shared part's.
        const hasMedia = mediaEditable && p.media.length > 0
        return hasText || hasMedia
      }),
    [parts, mediaEditable],
  )

  const { isUploading, hasUploadErrors } = store

  return {
    parts,
    uploadsByKey,
    setContent,
    setDelay,
    addPart,
    removePart,
    movePart,
    addFiles,
    retryUpload,
    cancelUpload,
    deleteMedia,
    reorderMedia,
    appendMedia,
    updateMedia,
    ensurePostIdResolved,
    placementFor,
    /** The parts as they are now, for a caller that waited (never the render's copy). */
    currentParts: () => partsModel.current,
    toPartInputs,
    isValid,
    isUploading,
    hasUploadErrors,
    platform,
  }
}
