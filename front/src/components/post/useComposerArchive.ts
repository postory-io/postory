import { useCallback, useEffect, useMemo, useRef } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { deletePost, updatePostStatus } from "@/services/posts"
import { deleteMedia } from "@/services/media"
import { updateMediaAlt } from "@/services/mediaLibrary"
import type { ComposerAltLedger } from "@/components/post/composerAltLedger"
import { isOpeningTikTokPreview } from "@/services/api"
import { cancelScheduledPost } from "@/services/scheduled-posts"
import { keepBeforeCheckout } from "@/lib/beforeCheckout"
import { postsListPostUrl } from "@/lib/postsListUrl"
import { failedActionText } from "@/lib/apiErrorText"
import type { ComposerRowActionsStage } from "@/components/post/composerContext"
import type { Post } from "@/types/post"
import type { LandedUpload } from "@/hooks/media/mediaUploadItems"

/**
 * How long edit-mode Discard waits for the uploads it aborted to settle before
 * it closes; one that lands later is still taken off when it lands.
 */
export const DISCARD_LANDING_WAIT_MS = 8000

/**
 * The files this composer session put on a saved post: every media id it holds
 * now (any part, a part only it has too) that the post did not hold when it
 * opened. Edit-mode Discard takes them off, so the saved post stays as it was;
 * the library keeps its copies. A file standing in for one
 * the post opened with (`standIns`: new id → the one it replaced, which the
 * server took off at once — an AI edit's slot, a restore or re-upload of an
 * expired file) stays: it is in that one's part and slot, the nearest to
 * unchanged. One standing in for a file this session added goes like it.
 */
export function sessionAddedMediaIds(
  opened: Pick<Post, "media" | "segments"> | null | undefined,
  current: Iterable<string>,
  standIns: ReadonlyMap<string, string> = new Map(),
): string[] {
  const had = new Set([
    ...(opened?.media ?? []).map((item) => item.id),
    ...(opened?.segments ?? []).flatMap((segment) => segment.media.map((item) => item.id)),
  ])
  const original = (id: string) => {
    const seen = new Set<string>()
    let at = id
    while (standIns.has(at) && !seen.has(at)) {
      seen.add(at)
      at = standIns.get(at)!
    }
    return at
  }
  return [...new Set(current)].filter((id) => !had.has(id) && !had.has(original(id)))
}

export function useComposerArchive(ctx: ComposerRowActionsStage) {
  const {
    open, onOpenChange, onPostCreated, initialPost, onScheduledChange, onPickExistingPost, isEditMode,
    newPostContent, setIsDiscarding, setCopied, hasPendingEdits, draftPostIdRef, pendingFilesRef,
    setIsCancelConfirmOpen, setDiscardAction, discardAction, setSelectedScheduleAccounts,
    setSchedules, existingRows, setExistingRows, setShowArchiveWarning, setIsArchiveConfirmOpen,
    setIsArchiveLoading, ensureDraftPostPromiseRef, resetState, displayedContent, hasMedia, isBusy,
    newPostMedia, threadMedia, threadPartsRef, sessionId, abortMediaUploads, threadUploads,
    mediaStandInsRef, setHasPendingEdits, savedPost, savedBase, saveDraftQuietly, stopAutosave,
  } = ctx
  const intl = useIntl()

  // An opened post's attachments whose alt text this session changed, each with
  // the alt it had before: Discard puts them back, a Save keeps them — one that
  // closes, and one whose text went through before a later step failed (the
  // composer stays open on `savedPost`).
  const altOriginalsRef = useRef(new Map<string, string | null>())
  const openedPostId = initialPost?.id
  useEffect(() => { altOriginalsRef.current = new Map() }, [open, openedPostId, savedPost])
  const altLedger = useMemo<ComposerAltLedger>(() => ({
    record: (postId, mediaId, previous) => {
      if (!isEditMode || postId !== openedPostId) return
      if (!altOriginalsRef.current.has(mediaId)) altOriginalsRef.current.set(mediaId, previous)
      setHasPendingEdits(true)
    },
  }), [isEditMode, openedPostId, setHasPendingEdits])

  /* ─── Archive / remove (trash in edit header) ─── */
  const handleArchiveClick = useCallback(() => {
    if (!initialPost) return
    const activeCount = Object.values(existingRows).filter(
      (r) =>
        r.status === "pending" ||
        r.status === "publishing" ||
        r.status === "reminded"
    ).length
    if (activeCount > 0) {
      setShowArchiveWarning(true)
    } else {
      setIsArchiveConfirmOpen(true)
    }
  }, [initialPost, existingRows])

  const performArchive = useCallback(
    async (cancelSchedules: boolean) => {
      if (!initialPost?.id) return
      setIsArchiveLoading(true)
      try {
        if (cancelSchedules) {
          const toCancel = Object.values(existingRows).filter(
            (r) =>
              r.status === "pending" ||
              r.status === "publishing" ||
              r.status === "reminded"
          )
          const cancellations = await Promise.all(
            toCancel.map((sp) => cancelScheduledPost(sp.id))
          )
          const stillPublishing = cancellations.filter(
            (result) => result.outcome === "requested",
          )
          if (stillPublishing.length > 0) {
            const cancelledRowIds = new Set(
              cancellations
                .filter((result) => result.outcome === "cancelled")
                .map((result) => result.scheduledPost.id),
            )
            const cancelledConnectionIds = new Set(
              Object.entries(existingRows)
                .filter(([, row]) => cancelledRowIds.has(row.id))
                .map(([connectionId]) => connectionId),
            )
            setExistingRows((prev) => {
              const next = { ...prev }
              for (const result of cancellations) {
                const connectionId = Object.entries(prev).find(
                  ([, row]) => row.id === result.scheduledPost.id,
                )?.[0]
                if (!connectionId) continue
                if (result.outcome === "requested") {
                  next[connectionId] = result.scheduledPost
                } else {
                  delete next[connectionId]
                }
              }
              return next
            })
            setSelectedScheduleAccounts((prev) => {
              const next = new Set(prev)
              for (const connectionId of cancelledConnectionIds) next.delete(connectionId)
              return next
            })
            setSchedules((prev) => {
              const next = { ...prev }
              for (const connectionId of cancelledConnectionIds) delete next[connectionId]
              return next
            })
            toast.warning(intl.formatMessage({ id: "posts.card.cancel_requested", defaultMessage: "Cancellation requested" }), {
              description: intl.formatMessage({ id: "composer.toast.archive_still_publishing", defaultMessage: "{count, plural, one {One delivery is already publishing and may still go live. The post was not archived.} other {# deliveries are already publishing and may still go live. The post was not archived.}}" }, { count: stillPublishing.length }),
            })
            onScheduledChange?.(initialPost.id)
            return
          }
        }
        await updatePostStatus(initialPost.id, "archived")
        toast.success(intl.formatMessage({ id: "composer.toast.moved_to_archive", defaultMessage: "Post moved to archive" }))
        onScheduledChange?.(initialPost.id)
        onPostCreated(initialPost.id)
        resetState()
        onOpenChange(false)
      } catch (err) {
        console.error("Failed to archive post:", err)
        // A refusal (409 `delivery_publishing`: a delivery is mid-publish) reads
        // its line in the user's language; a broken server, the fallback.
        toast.error(failedActionText(
          err,
          intl,
          intl.formatMessage({ id: "composer.toast.archive_failed", defaultMessage: "Failed to move post to archive" }),
        ))
      } finally {
        setIsArchiveLoading(false)
        setShowArchiveWarning(false)
        setIsArchiveConfirmOpen(false)
      }
    },
    [initialPost, existingRows, onScheduledChange, onPostCreated, resetState, onOpenChange, intl]
  )

  const handleArchiveAndCancel = useCallback(() => {
    performArchive(true)
  }, [performArchive])

  const handleConfirmSimpleArchive = useCallback(() => {
    performArchive(false)
  }, [performArchive])

  /* ─── Cancel flow ─── */

  // What Cancel asks "discard?" about: an edit not saved, or a new post's text
  // or media. A reload or a closed tab would lose it too, so while the composer
  // is open with it the browser asks before leaving; a save or a close (both
  // reset the composer) takes the question away.
  const hasUnsavedWork = hasPendingEdits || (!isEditMode && (!!newPostContent.trim() || hasMedia))
  useEffect(() => {
    if (!open || !hasUnsavedWork) return
    const warn = (event: BeforeUnloadEvent) => {
      // Saved and on its way to TikTok's confirmation (`openTikTokPreview`).
      if (isOpeningTikTokPreview()) return
      event.preventDefault()
      // Chrome before 119 and older Safari ask only when returnValue is set.
      event.returnValue = ""
    }
    window.addEventListener("beforeunload", warn)
    return () => window.removeEventListener("beforeunload", warn)
  }, [open, hasUnsavedWork])

  // A plan or a credit pack bought over the open composer: the new post becomes a draft
  // first, so nothing asks "Leave site?" on the way to the payment and the text is kept; a pack's
  // payment comes back to that draft.
  useEffect(() => {
    if (!open || !hasUnsavedWork || isEditMode || sessionId) return
    return keepBeforeCheckout(async () => {
      const id = await saveDraftQuietly()
      return id ? postsListPostUrl(id, "drafts") : undefined
    })
  })

  const handleCancelCreate = () => {
    if (isBusy) return
    if (hasUnsavedWork) {
      setDiscardAction("close")
      setIsCancelConfirmOpen(true)
      return
    }
    confirmCancelCreate()
  }

  const handlePickExistingPost = () => {
    if (!onPickExistingPost || isBusy) return
    if (hasPendingEdits || !!newPostContent.trim() || hasMedia) {
      setDiscardAction("pick")
      setIsCancelConfirmOpen(true)
      return
    }
    const savedId = savedPostId()
    resetState()
    onPickExistingPost()
    reportSaved(savedId)
  }

  // A save that kept the composer open (its text went through, a later step
  // failed) changed the post on the server: a close of any kind tells the host
  // once the composer is shut, so its list and the next Edit show the saved
  // text, not the one this opening started from. Only
  // onPostCreated (a refresh): onScheduledChange means "scheduled" to the
  // Studio host (a success toast, the draft unlinked), and the
  // schedule did not go through.
  const savedPostId = () => (isEditMode ? savedPost?.id : undefined)
  const reportSaved = (postId: string | undefined) => {
    if (postId) onPostCreated(postId)
  }

  const confirmCancelCreate = async () => {
    const savedId = savedPostId()
    setIsCancelConfirmOpen(false)
    setIsDiscarding(true)
    // Stop the upload effect before awaiting a draft that may still be created.
    // Otherwise closing immediately after choosing a file can upload into a
    // hidden orphan draft after the modal has already reset.
    pendingFilesRef.current = null
    // Stop every upload; one the server took before its abort did (a confirm or
    // a library attach in flight) lands anyway and is taken off below.
    const landing = Promise.all([
      abortMediaUploads(),
      threadUploads.abortUploads(),
    ]).then((lists) => lists.flat())
    const standIns = new Map(mediaStandInsRef.current)
    if (!isEditMode) {
      await stopAutosave()
      try {
        const pendingId = ensureDraftPostPromiseRef.current
          ? await ensureDraftPostPromiseRef.current
          : draftPostIdRef.current
        if (pendingId) await deletePost(pendingId)
      } catch {
        // The create/delete may already have failed; the local draft still closes.
      }
    } else if (initialPost?.id) {
      const postId = initialPost.id
      // What the server holds: the post as it opened, or as a save that kept
      // the composer open left it (its text and files stay).
      const opened = savedBase ?? initialPost
      const takeOff = (ids: string[]) => Promise.allSettled(ids.map((id) => deleteMedia(postId, id, sessionId)))
      const added = sessionAddedMediaIds(opened, [
        ...newPostMedia.map((item) => item.id),
        ...threadMedia.map((item) => item.id),
        ...threadPartsRef.current.flatMap((part) => part.mediaIds ?? []),
      ], standIns)
      const late = landing.then((landed: LandedUpload[]) => {
        for (const { media, standsInFor } of landed) if (standsInFor) standIns.set(media.id, standsInFor)
        return takeOff(sessionAddedMediaIds(opened, landed.map(({ media }) => media.id), standIns))
      })
      // Alt text saved on the post's own files goes back as it was; best effort.
      const taken = new Set(added)
      const altBack = [...altOriginalsRef.current].filter(([id]) => !taken.has(id))
      altOriginalsRef.current = new Map()
      await Promise.allSettled(altBack.map(([id, alt]) => updateMediaAlt(postId, id, alt, sessionId)))
      // Best effort, as the create-mode delete: one that fails leaves its file
      // where it is (an unplaced one is still swept after 24 h). A hung upload
      // never holds the composer open: past the wait, `late` goes on alone.
      await takeOff(added)
      await Promise.race([late, new Promise((resolve) => setTimeout(resolve, DISCARD_LANDING_WAIT_MS))])
    }
    resetState()
    if (discardAction === "pick") {
      onPickExistingPost?.()
    } else {
      onOpenChange(false)
    }
    setIsDiscarding(false)
    reportSaved(savedId)
  }

  const handleCopyNewPost = async () => {
    await navigator.clipboard.writeText(displayedContent)
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }

  return {
    handleArchiveClick, handleArchiveAndCancel, handleConfirmSimpleArchive, handleCancelCreate,
    handlePickExistingPost, confirmCancelCreate, handleCopyNewPost, altLedger,
  }
}
