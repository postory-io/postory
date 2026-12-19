"use client"

import { useCallback, useEffect, useRef, useState, type FocusEvent, type RefObject } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import type { ThreadComposerHandle } from "@/components/post/ThreadComposer"
import { studioMutationError } from "@/lib/studioMutationError"
import { ApiError } from "@/services/api"
import type { PartInput } from "@/types/post"
import type { InitialPart } from "@/hooks/useThreadComposer"

/**
 * Thread editing shared by the drafts card (PostCard) and the chat card
 * (SessionPostCard). The hook owns the composer state and refs; each card
 * passes how it persists parts. It runs no effects — the "+ from the compact
 * preview" effect is `useAddPartOnExpand`, called where each card had it, so
 * effect order does not move.
 */
export interface PostCardThreadOptions<T> {
  /** The stored post is already a thread. */
  isThread: boolean
  /** Parts may be edited here, so the composer may mount. */
  editable: boolean
  /** Persists parts. Null means this card cannot save yet — every save is a no-op. */
  saveParts: ((parts: PartInput[]) => Promise<T>) | null
  /** Runs after a save or an unthread succeeded, with what `saveParts` returned. */
  onSaved: (result: T) => void
  /** Extra reset after an unthread (the session card drops its hydrated parts). */
  onUnthreaded?: () => void
  /**
   * True refuses the save and keeps editing (PostCard: the X link-in-part-1
   * rule); `silent` (a background save) must not open a dialog.
   */
  blocksFirstPart?: (content: string | undefined, opts?: { silent?: boolean }) => boolean
  /** A save also drops the manual seed (the session card does, PostCard does not). */
  clearSeedOnSave?: boolean
  /**
   * The card itself sits in a dialog (the Studio posts sheet below 2xl): focus
   * moving elsewhere in that dialog leaves the card and saves. Without it any
   * focus inside a dialog is skipped (PostCard's behaviour).
   */
  hostedInDialog?: boolean
  invalidPartMessage?: string
  saveFailedMessage?: string
  /**
   * Idle ms after a parts change before they are saved in the background, so a
   * reload right after typing loses nothing. The editor stays open and the
   * card hears of it (onSaved) at the next save or blur. Off when unset.
   */
  autosaveMs?: number
}

export function usePostCardThread<T>({
  isThread,
  editable,
  saveParts,
  onSaved,
  onUnthreaded,
  blocksFirstPart,
  clearSeedOnSave = false,
  hostedInDialog = false,
  invalidPartMessage: invalidPartOverride,
  saveFailedMessage: saveFailedOverride,
  autosaveMs,
}: PostCardThreadOptions<T>) {
  const { formatMessage } = useIntl()
  const invalidPartMessage = invalidPartOverride ??
    formatMessage({ id: "post_studio.thread.empty_part", defaultMessage: "Fill in or remove the empty post in the thread." })
  const saveFailedMessage = saveFailedOverride ??
    formatMessage({ id: "post_studio.thread.save_failed", defaultMessage: "Couldn't save the thread. Try again." })
  // Thread editing: true while the user is actively editing parts. A persisted
  // thread starts in read-preview; entering edit mode flips this.
  const [isEditingThread, setIsEditingThread] = useState(false)
  // Latest PartInput[] from the composer, flushed on blur.
  const pendingPartsRef = useRef<PartInput[] | null>(null)
  // What the mounted composer holds unedited: its seed (the first parts it
  // reports per mount key), then whatever a save persisted. A leave with
  // parts equal to it has nothing to write.
  const baselineRef = useRef<{ seedKey: string; parts: string } | null>(null)
  const threadSavePromiseRef = useRef<Promise<boolean> | null>(null)
  // Background save: its idle timer, the parts last known saved (or first
  // shown) so an unchanged editor writes nothing, and a saved result the card
  // has not been told of yet (the next save or blur hands it over).
  const autosaveTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const savedPartsKeyRef = useRef<string | null>(null)
  const unreportedRef = useRef<{ result: T } | null>(null)
  // Imperative handle to the composer so the footer "+" can add a part.
  const threadComposerRef = useRef<ThreadComposerHandle>(null)
  // Set when "+" is pressed from the compact preview: add a part once the
  // composer mounts (see useAddPartOnExpand).
  const wantAddPartRef = useRef(false)
  // True while a part's native file picker is open, so the blur it triggers
  // doesn't collapse (and unmount) the editor before the file is chosen.
  const filePickerOpenRef = useRef(false)
  const handleMediaPickerOpen = useCallback(() => {
    filePickerOpenRef.current = true
    window.addEventListener("focus", () => { filePickerOpenRef.current = false }, { once: true })
  }, [])
  // Live parts mirror (state) so the "Thread · N parts" badge reflects the
  // composer's current parts, not the stale initial seed. Null when not editing.
  const [liveParts, setLiveParts] = useState<PartInput[] | null>(null)
  const [isThreadSaving, setIsThreadSaving] = useState(false)
  const [threadValid, setThreadValid] = useState(true)
  const threadValidRef = useRef(true)
  const updateThreadValid = (valid: boolean) => {
    threadValidRef.current = valid
    setThreadValid(valid)
  }
  // Manual-mode initial parts (used when converting a single post to a thread).
  const [manualInitialParts, setManualInitialParts] = useState<InitialPart[] | null>(null)

  // Collapse back to the compact preview after saving.
  const collapseAfterSave = useCallback(() => {
    setIsEditingThread(false)
    baselineRef.current = null
    if (clearSeedOnSave) setManualInitialParts(null)
    setLiveParts(null)
    savedPartsKeyRef.current = null
  }, [clearSeedOnSave])

  // False means blocked or failed. Keep the pending parts so a retry can save
  // the same text and media after a concurrent Studio run finishes. A
  // background save (the idle timer) keeps the editor open, defers onSaved
  // (the card's re-render would rebuild the composer mid-typing) and stays
  // silent: a refusal waits for the next save or blur, which reports it.
  // `leaving`: the card is going away, so no editor remains to fix an empty
  // part or a blocked part 1 in — save what is there instead of refusing.
  const persistThread = useCallback(function persistPendingThread(mode: SaveMode): Promise<boolean> {
    const background = mode === "background"
    const leaving = mode === "leaving"
    if (!background && autosaveTimerRef.current) {
      clearTimeout(autosaveTimerRef.current)
      autosaveTimerRef.current = null
    }
    // A blur may have already started the PUT. Every action that needs the
    // persisted thread must wait for its result before reading the post.
    if (threadSavePromiseRef.current) {
      const inFlight = threadSavePromiseRef.current
      return inFlight.then((ok) => {
        if (!ok) return false
        if (threadSavePromiseRef.current === inFlight) threadSavePromiseRef.current = null
        return persistPendingThread(mode)
      })
    }
    if (!saveParts) return Promise.resolve(true)
    const parts = pendingPartsRef.current
    if (!parts) {
      // Saved in the background already: this save closes the editor and
      // tells the card, with no second write.
      const unreported = unreportedRef.current
      if (!background && unreported) {
        unreportedRef.current = null
        collapseAfterSave()
        onSaved(unreported.result)
      }
      return Promise.resolve(true)
    }
    if (leaving && baselineRef.current?.parts === partsKey(parts)) return Promise.resolve(true)
    if (!leaving && !threadValidRef.current) {
      if (background) return Promise.resolve(false)
      toast.error(invalidPartMessage)
      return Promise.resolve(false)
    }
    // Drop trailing fully-empty parts (no text, no media).
    const cleaned = parts.filter((p) => p.content.trim().length > 0 || p.mediaIds.length > 0)
    if (cleaned.length === 0) return Promise.resolve(true)
    // Keep editing so the user can fix part 1 (e.g. move an X link to a reply).
    // A background save checks silently (no dialog) and leaves a block to the blur.
    // Leaving, no editor remains to fix it in: save the parts as they are. The
    // backend keeps a draft editable and refuses the link at publish and on a
    // scheduled post (its 400 is the save-failed toast), so nothing is lost.
    if (!leaving && blocksFirstPart?.(cleaned[0]?.content, { silent: background })) return Promise.resolve(false)
    pendingPartsRef.current = null
    setIsThreadSaving(true)
    const task = (async () => {
      try {
        const result = await saveParts(cleaned)
        savedPartsKeyRef.current = JSON.stringify(parts)
        if (baselineRef.current) baselineRef.current = { ...baselineRef.current, parts: partsKey(parts) }
        if (background) {
          unreportedRef.current = { result }
          return true
        }
        unreportedRef.current = null
        if (pendingPartsRef.current === null) collapseAfterSave()
        onSaved(result)
        return true
      } catch (error) {
        // The card left because its post was removed: nothing left to save.
        if (leaving && error instanceof ApiError && error.status === 404) return false
        if (pendingPartsRef.current === null) pendingPartsRef.current = parts
        if (!background) toast.error(studioMutationError(error, saveFailedMessage, formatMessage))
        return false
      } finally {
        setIsThreadSaving(false)
      }
    })()
    threadSavePromiseRef.current = task
    void task.then(() => {
      if (threadSavePromiseRef.current === task) threadSavePromiseRef.current = null
    })
    return task
  }, [saveParts, blocksFirstPart, collapseAfterSave, onSaved, invalidPartMessage, saveFailedMessage, formatMessage])

  const saveThread = useCallback(() => persistThread("foreground"), [persistThread])
  // For a card that unmounts while editing (the Studio posts sheet closing):
  // flush the open edit, which no blur will.
  const saveThreadOnLeave = useCallback(() => persistThread("leaving"), [persistThread])

  // A card that unmounts inside the idle window (leaving the page) still saves.
  const persistRef = useRef(persistThread)
  useEffect(() => { persistRef.current = persistThread }, [persistThread])
  useEffect(() => () => {
    if (!autosaveTimerRef.current) return
    clearTimeout(autosaveTimerRef.current)
    autosaveTimerRef.current = null
    void persistRef.current("background")
  }, [])

  // Runs `run` on the post as the editor has it: what is unsaved is saved first (the editor stays open, as a
  // background save), and every later save waits for `run`, so none can write the parts as they were before it.
  const whileSaved = async (run: () => Promise<boolean>): Promise<boolean> => {
    if (threadSavePromiseRef.current) await threadSavePromiseRef.current
    const parts = pendingPartsRef.current
    if (saveParts && parts && JSON.stringify(parts) !== savedPartsKeyRef.current) {
      const saved = threadValidRef.current && await persistThread("background")
      if (!saved) {
        toast.error(threadValidRef.current ? saveFailedMessage : invalidPartMessage)
        return false
      }
    }
    const task = run()
    const settled = task.catch(() => false)
    threadSavePromiseRef.current = settled
    void settled.then(() => {
      if (threadSavePromiseRef.current === settled) threadSavePromiseRef.current = null
    })
    return task
  }

  // Removing the last thread part converts the post back to a plain single
  // post (is_thread=false): persist just the survivor and exit thread mode.
  const handleUnthread = useCallback(async (survivor: PartInput): Promise<boolean> => {
    if (!saveParts) return true
    if (autosaveTimerRef.current) clearTimeout(autosaveTimerRef.current)
    autosaveTimerRef.current = null
    const pendingParts = pendingPartsRef.current ?? liveParts ?? [survivor]
    pendingPartsRef.current = null
    setLiveParts(null)
    setIsThreadSaving(true)
    // Through the same queue as every thread save: a save still in flight (an
    // autosave of the parts before this removal) lands first, so it can never
    // finish after the survivor and bring the removed part back.
    const inFlight = threadSavePromiseRef.current
    const task = (async () => {
      if (inFlight) await inFlight
      pendingPartsRef.current = null
      try {
        const result = await saveParts([survivor])
        setIsEditingThread(false)
        baselineRef.current = null
        setManualInitialParts(null)
        savedPartsKeyRef.current = null
        unreportedRef.current = null
        onUnthreaded?.()
        onSaved(result)
        return true
      } catch (error) {
        if (pendingPartsRef.current === null) pendingPartsRef.current = pendingParts
        setLiveParts((current) => current ?? pendingParts)
        toast.error(studioMutationError(error, saveFailedMessage, formatMessage))
        return false
      } finally {
        setIsThreadSaving(false)
      }
    })()
    threadSavePromiseRef.current = task
    void task.then(() => {
      if (threadSavePromiseRef.current === task) threadSavePromiseRef.current = null
    })
    return task
  }, [saveParts, liveParts, onSaved, onUnthreaded, saveFailedMessage, formatMessage])

  // Show thread body when persisted thread OR user is actively building one.
  const showThreadBody = isThread || isEditingThread
  // Editable threads default to a COMPACT preview; the full composer is shown
  // only while actively editing.
  const threadEditing = editable && isEditingThread

  const startThread = (parts: InitialPart[]) => {
    setManualInitialParts(parts)
    pendingPartsRef.current = null
    savedPartsKeyRef.current = null
    setIsEditingThread(true)
  }

  const handleMakeThread = (firstPart: InitialPart) => {
    startThread([firstPart, { content: "", media: [] }])
  }

  // Dual-purpose "+" near the schedule button: start a thread, or (when already
  // threading) append a new part — expanding the composer first if collapsed.
  const handleAddPart = (firstPart: InitialPart) => {
    if (!showThreadBody) {
      handleMakeThread(firstPart)
      return
    }
    if (!threadEditing) {
      wantAddPartRef.current = true
      setIsEditingThread(true)
      return
    }
    threadComposerRef.current?.addPart()
  }

  // `seedKey`: the composer's mount key — its first report under a new key is
  // its unedited seed, for a leave and for the idle autosave alike.
  const handleComposerChange = (parts: PartInput[], seedKey?: string) => {
    if (seedKey !== undefined && baselineRef.current?.seedKey !== seedKey) {
      baselineRef.current = { seedKey, parts: partsKey(parts) }
      savedPartsKeyRef.current = JSON.stringify(parts)
    }
    pendingPartsRef.current = parts
    setLiveParts(parts)
    if (!autosaveMs || !saveParts) return
    // The composer reports its parts on mount too: that first report is the
    // baseline, so opening the editor writes nothing.
    const key = JSON.stringify(parts)
    if (savedPartsKeyRef.current === null) savedPartsKeyRef.current = key
    if (autosaveTimerRef.current) clearTimeout(autosaveTimerRef.current)
    autosaveTimerRef.current = null
    if (key === savedPartsKeyRef.current) return
    autosaveTimerRef.current = setTimeout(() => {
      autosaveTimerRef.current = null
      void persistThread("background")
    }, autosaveMs)
  }

  const expandThread = () => setIsEditingThread(true)

  // While editing, reflect the composer's live parts (not the stale initial
  // seed) so the "Thread · N parts" badge stays in sync as parts change.
  const threadMetaFor = (
    composerInitialParts: { content: string }[],
    previewParts: { content: string }[],
  ) => {
    const metaParts: { content: string }[] = threadEditing
      ? (liveParts ?? composerInitialParts)
      : previewParts
    return showThreadBody
      ? {
          partCount: metaParts.length,
          totalChars: metaParts.reduce((sum, p) => sum + p.content.length, 0),
        }
      : undefined
  }

  const onCardBlur = showThreadBody && threadEditing ? (e: FocusEvent<HTMLDivElement>) => {
    if (!threadValid) return
    // Don't collapse the editor when focus left for a part's file picker —
    // the upload completes into the still-mounted composer.
    if (filePickerOpenRef.current) return
    const next = e.relatedTarget as HTMLElement | null
    // Focus left to nothing — a media button was removed from the DOM
    // after delete/reorder, or the OS file dialog opened. Keep editing.
    if (!next) return
    // Focus stayed in the card, or moved into a portal we own (image
    // lightbox, account dropdown) — not a real "left the editor" event.
    if (e.currentTarget.contains(next)) return
    if (next.closest("[data-radix-popper-content-wrapper]")) return
    // A dialog opened from the card (a modal, the image lightbox) keeps it
    // editing. The dialog that holds the card is no such portal: focus moving
    // to another card or the header there leaves the card.
    const dialog = next.closest('[role="dialog"]')
    if (dialog && !(hostedInDialog && dialog.contains(e.currentTarget))) return
    void saveThread()
  } : undefined

  return {
    isEditingThread,
    showThreadBody,
    threadEditing,
    isThreadSaving,
    manualInitialParts,
    setManualInitialParts,
    setThreadValid: updateThreadValid,
    pendingPartsRef,
    /** The open editor's parts as typed, saved or not; null when it is closed. */
    liveParts,
    threadComposerRef,
    wantAddPartRef,
    handleMediaPickerOpen,
    saveThread,
    saveThreadOnLeave,
    whileSaved,
    handleUnthread,
    startThread,
    handleMakeThread,
    handleAddPart,
    handleComposerChange,
    expandThread,
    threadMetaFor,
    onCardBlur,
  }
}

type SaveMode = "foreground" | "background" | "leaving"

function partsKey(parts: PartInput[]): string {
  return JSON.stringify(parts.map((p) => [p.id ?? null, p.content, p.mediaIds, p.delaySeconds ?? null]))
}

/**
 * "+" pressed from the compact preview: once the composer has mounted (edit
 * mode), append the new part it was asked for. Called at the card's own
 * position for this effect so the cards' effect order is unchanged.
 */
export function useAddPartOnExpand(
  editable: boolean,
  isEditingThread: boolean,
  wantAddPartRef: RefObject<boolean>,
  threadComposerRef: RefObject<ThreadComposerHandle | null>,
) {
  useEffect(() => {
    if (editable && isEditingThread && wantAddPartRef.current) {
      wantAddPartRef.current = false
      threadComposerRef.current?.addPart()
    }
  }, [editable, isEditingThread, wantAddPartRef, threadComposerRef])
}
