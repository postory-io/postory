import { useState, useCallback, useLayoutEffect, useMemo, useRef } from "react"
import { deliveryPartCount } from "@/lib/approvedDelivery"
import { type AccountSchedule, type ScheduleComposerMode } from "@/components/post/accountSchedule"
import { type ThreadComposerHandle } from "@/components/post/ThreadComposer"
import { usePublishTask } from "@/components/PublishTaskProvider"
import type { PartInput, Post, PostMedia } from "@/types/post"
import type { ScheduledPost, ScheduledPostMode } from "@/types/scheduled-post"
import type { InitialPart } from "@/hooks/useThreadComposer"
import { channelsToSend } from "@/components/post/composerScheduleDiff"
import { getDefaultSchedule, nowSchedule } from "@/components/post/composerScheduleSeed"
import type { ComposerBase } from "@/components/post/composerContext"
import { atHandle } from "@/lib/platformNames"
import { sessionAddedMediaIds } from "@/components/post/useComposerArchive"

export function useComposerState(ctx: ComposerBase) {
  const {
    connectors, initialPost, isEditMode, sessionId,
  } = ctx

  /* ─── Composer state ─── */
  const [newPostContent, setNewPostContent] = useState("")
  const [isCreating, setIsCreating] = useState(false)
  const [isDiscarding, setIsDiscarding] = useState(false)
  const [copied, setCopied] = useState(false)
  const [newPostConnectionId, setNewPostConnectionId] = useState<string | null>(null)

  const [hasPendingEdits, setHasPendingEdits] = useState(false)
  const [isThread, setIsThread] = useState(false)
  const threadPartsRef = useRef<PartInput[]>([])
  // Whether the STORED row is a thread. Un-threading is a local flip, so without
  // this the PUT omits `parts` and the server keeps is_thread + its segments.
  const serverIsThreadRef = useRef(false)
  const threadComposerRef = useRef<ThreadComposerHandle>(null)
  // Each file that took the place of one the server already took off the post
  // (an AI edit, a restore or re-upload of an expired file): new id → the one
  // it replaced. Edit-mode Discard keeps these.
  const mediaStandInsRef = useRef(new Map<string, string>())
  const noteMediaStandIn = useCallback((newId: string, oldId: string) => {
    mediaStandInsRef.current.set(newId, oldId)
  }, [])
  // The post as this opening's last text save left it on the server — set when
  // the text went through, though a later step of that save (the files'
  // changes, the delivery plan) failed and the composer stayed open on it. What
  // is "saved" from then on (Discard keeps it, a × on its file waits for the
  // next save) is this post, not the one the composer opened.
  // Held for the post it was saved from: a new `initialPost` (another post, a
  // refresh) starts from that one.
  const [saved, setSaved] = useState<{ from: Post | undefined; post: Post } | null>(null)
  const savedPost = saved && saved.from === initialPost ? saved.post : null
  const setSavedPost = useCallback((post: Post | null) => {
    setSaved(post ? { from: initialPost, post } : null)
  }, [initialPost])
  const savedBase = savedPost ?? initialPost
  // Files the saved post holds that the user took off in this opening (a
  // removed part's, a ×'d one): gone from the editor, still on the post until a
  // save succeeds; Discard drops the marks. A file this
  // opening added, a new post's or a Studio card's goes at once, as before.
  const pendingMediaRemovalsRef = useRef(new Set<string>())
  const deferMediaRemoval = useCallback((mediaId: string): boolean => {
    if (!isEditMode || !savedBase || sessionId) return false
    if (sessionAddedMediaIds(savedBase, [mediaId], mediaStandInsRef.current).length > 0) return false
    pendingMediaRemovalsRef.current.add(mediaId)
    setHasPendingEdits(true)
    return true
  }, [isEditMode, savedBase, sessionId])
  // A new order of the saved post's files waits for the save as well: the save
  // sends the order shown (a single post's `reorderMedia`, a thread's parts'
  // `media_ids`), Discard leaves the saved one.
  const deferMediaReorder = useCallback((): boolean => {
    if (!isEditMode || !initialPost || sessionId) return false
    setHasPendingEdits(true)
    return true
  }, [isEditMode, initialPost, sessionId])
  const contentTextareaRef = useRef<HTMLTextAreaElement>(null)
  // Flattened media across all thread parts. PartInput carries only media_ids,
  // so this is the only place the modal can see attachment sizes in thread mode.
  const [threadMedia, setThreadMedia] = useState<PostMedia[]>([])
  const [threadInitialParts, setThreadInitialParts] = useState<InitialPart[]>([])
  const [isPreparingMediaDraft, setIsPreparingMediaDraft] = useState(false)
  const [draftPostId, setDraftPostId] = useState<string | null>(null)
  const draftPostIdRef = useRef<string | null>(null)
  const pendingFilesRef = useRef<File[] | null>(null)
  const [isCancelConfirmOpen, setIsCancelConfirmOpen] = useState(false)
  const [discardAction, setDiscardAction] = useState<"close" | "pick">("close")
  // X penalizes links in the main tweet — block a link in part 1 when posting to X.
  const [xLinkBlockOpen, setXLinkBlockOpen] = useState(false)
  // Immediate "Publish" (pure-draft mode w/ composer account): save → publish now → archive.
  const { dispatchPublish, dispatchBatch } = usePublishTask()
  const [isPublishing, setIsPublishing] = useState(false)
  const [isPublishConfirmOpen, setIsPublishConfirmOpen] = useState(false)
  const [selectedPublishAccounts, setSelectedPublishAccounts] = useState<Set<string>>(new Set())
  // Accounts of the post outside this edit's deliveries, kept on save: one it
  // already went to directly (no schedule row), one Publish now leaves out.
  const [heldPostAccounts, setHeldPostAccounts] = useState<Set<string>>(new Set())
  // The user ticked or unticked a channel in this opening: a Studio card's
  // accounts follow only an explicit change (a review's one-off delivery keeps them).
  const [membershipEdited, setMembershipEdited] = useState(false)
  // The opened post's plan is known (its rows and accounts read): until then a
  // save leaves the post's accounts as they are.
  const [planResolved, setPlanResolved] = useState(true)
  const [contentOverrides, setContentOverrides] = useState<Record<string, string>>({})
  const [partsOverrides, setPartsOverrides] = useState<Record<string, PartInput[]>>({})
  // A channel's version has one form: once it is parts (made a thread, its
  // parts edited), the text it was made from goes — kept beside them it would
  // come back as the version when the parts match the shared text again and
  // are dropped (the server keeps neither then). Settled while rendering, so no
  // render ever sees both.
  const staleTextIds = Object.keys(partsOverrides).filter((id) => contentOverrides[id] !== undefined)
  if (staleTextIds.length > 0) {
    const next = { ...contentOverrides }
    for (const id of staleTextIds) delete next[id]
    setContentOverrides(next)
  }
  const [threadEditorRevision, setThreadEditorRevision] = useState(0)
  const [activeCopyTarget, setActiveCopyTarget] = useState<"shared" | string>("shared")
  // With one destination the variant tabs are hidden and a stored version is
  // shown silently. This is set when the user asks for the Original anyway, so
  // the reconcile below stops dragging them back to the account version.
  const [sharedCopyPinned, setSharedCopyPinned] = useState(false)
  const didFocusInitialCopyRef = useRef(false)

  const activeCopyContent = activeCopyTarget === "shared"
    ? newPostContent
    : partsOverrides[activeCopyTarget]?.[0]?.content
      ?? contentOverrides[activeCopyTarget]
      ?? newPostContent

  const setCopyContent = useCallback((target: "shared" | string, value: string) => {
    setHasPendingEdits(true)
    if (target === "shared") {
      setNewPostContent(value)
      return
    }
    // A version kept as parts shows and sends its parts, which win over a text
    // override: edit its first part there, or the new text never shows or ships.
    if (partsOverrides[target]) {
      setPartsOverrides((previous) => {
        const parts = previous[target]
        if (!parts) return previous
        return { ...previous, [target]: [{ ...parts[0], content: value }, ...parts.slice(1)] }
      })
      return
    }
    setContentOverrides((previous) => ({ ...previous, [target]: value }))
  }, [partsOverrides])

  // Snapshot for assistant responses, updated on every commit before the browser
  // paints (a layout effect: a ref is never written during render). A user can
  // move to another version while a request is in flight; that response must
  // never land in the newly selected version.
  const activeCopySnapshotRef = useRef({ target: activeCopyTarget, content: activeCopyContent })
  useLayoutEffect(() => {
    activeCopySnapshotRef.current = { target: activeCopyTarget, content: activeCopyContent }
  })

  /* ─── Schedule state ─── */
  // Request-level publish mode: "auto" = Postory publishes at the scheduled
  // time; "reminder" = we notify the user, they publish manually. One mode for
  // the whole schedule action (matches the backend), not per-account.
  const [scheduleMode, setScheduleMode] = useState<ScheduledPostMode>("auto")
  // Existing rows may legitimately have different modes across accounts. Keep
  // those modes until the user explicitly chooses a bulk mode in the UI.
  const [preserveExistingScheduleModes, setPreserveExistingScheduleModes] = useState(false)
  const [selectedScheduleAccounts, setSelectedScheduleAccounts] = useState<Set<string>>(new Set())
  const [schedules, setSchedules] = useState<Record<string, AccountSchedule>>({})
  // The footer's one delivery time: every selected channel gets it, unless the
  // plan has a time per channel (`perChannelTimes`, or an opened plan whose
  // channels already differ). It is also the date a draft lands on.
  const [deliveryTime, setDeliveryTime] = useState<AccountSchedule>(getDefaultSchedule)
  const [perChannelTimes, setPerChannelTimes] = useState(false)
  // The date chip's popover: opened by the chip, or on open by "Pick a time…".
  const [whenOpen, setWhenOpen] = useState(false)
  // The shared text each channel's own version was made from (its key), so a
  // later change to the shared text is said, never silently diverged from.
  const [versionBases, setVersionBases] = useState<Record<string, string>>({})
  // In edit mode: id-keyed by socialConnectionId for diff computation.
  const [existingRows, setExistingRows] = useState<Record<string, ScheduledPost>>({})
  const [conflictingScheduleRows, setConflictingScheduleRows] = useState<ScheduledPost[]>([])
  const [isSubmittingSchedule, setIsSubmittingSchedule] = useState(false)

  // The post's channels: the plan's (Publish now holds them while its confirm is open), one it already went to too.
  const postConnectionIds = useMemo<ReadonlySet<string>>(
    () => new Set([...selectedPublishAccounts, ...selectedScheduleAccounts]),
    [selectedPublishAccounts, selectedScheduleAccounts],
  )
  // The ones it still goes to: the editor's tabs, preview, counters and limits are theirs.
  const variantConnectionIds = useMemo(
    () => channelsToSend(postConnectionIds, existingRows, schedules),
    [postConnectionIds, existingRows, schedules],
  )

  const composerScheduleMode: ScheduleComposerMode = preserveExistingScheduleModes
    ? "mixed"
    : scheduleMode
  const scheduleModeForAccount = useCallback(
    (connectionId: string): ScheduledPostMode =>
      preserveExistingScheduleModes
        ? existingRows[connectionId]?.mode ?? scheduleMode
        : scheduleMode,
    [existingRows, preserveExistingScheduleModes, scheduleMode],
  )

  /* ─── Date-of-event state ─── */
  // The post's timeline anchor (independent of scheduling). Drives the posts-page
  // sort and where unscheduled draft cards land on the calendar.
  // The footer's date chip sets it with the delivery time; a schedule's own time wins on save.
  const [eventDate, setEventDate] = useState<AccountSchedule>(nowSchedule)

  /* ─── Per-row confirm dialogs ─── */
  const [rowActionPending, setRowActionPending] = useState<
    | {
        type: "publish" | "cancel" | "delete" | "markPublished" | "skip" | "detach"
        id: string
        /**
         * The user unticked the channel and this confirms it: on success the
         * channel leaves the post (a reminder's Skip too). Without it a Skip is
         * the row's history only and the channel stays.
         */
        leaving?: boolean
      }
    | null
  >(null)
  const [isRowActionLoading, setIsRowActionLoading] = useState(false)
  const rowActionScheduledPost = rowActionPending
    ? [...Object.values(existingRows), ...conflictingScheduleRows]
        .find((row) => row.id === rowActionPending.id)
    : undefined
  // The row's account as a sentence names it ("@name", a Page bare: the catalog's prefix).
  const rowActionConnector = rowActionScheduledPost
    ? connectors.find((item) => item.id === rowActionScheduledPost.socialConnectionId)
    : undefined
  const rowActionUsername = rowActionConnector?.platform_username ?? rowActionScheduledPost?.socialConnectionUsername
  const rowActionName = rowActionConnector?.platform_display_name ?? rowActionScheduledPost?.socialConnectionDisplayName
  const rowActionHandle = rowActionUsername || rowActionName
    ? atHandle(rowActionUsername, rowActionConnector?.platform ?? rowActionScheduledPost?.socialConnectionPlatform, rowActionName)
    : null
  const rowActionIsReminder = rowActionScheduledPost?.mode === "reminder"
  const rowActionLiveParts = rowActionScheduledPost?.status === "failed"
    ? rowActionScheduledPost.publishedPartCount ?? 0
    : 0
  const rowActionTotalParts = rowActionScheduledPost
    ? Math.max(deliveryPartCount(rowActionScheduledPost), rowActionLiveParts)
    : 0

  /* ─── Archive / remove post from edit modal ─── */
  const [showArchiveWarning, setShowArchiveWarning] = useState(false)
  const [isArchiveConfirmOpen, setIsArchiveConfirmOpen] = useState(false)
  const [isArchiveLoading, setIsArchiveLoading] = useState(false)

  const selectedConnector = connectors.find((c) => c.id === newPostConnectionId)

  const isBusy = isCreating || isSubmittingSchedule || isPublishing || isDiscarding

  return {
    newPostContent, setNewPostContent, isCreating, setIsCreating, isDiscarding, setIsDiscarding,
    copied, setCopied, newPostConnectionId, setNewPostConnectionId, hasPendingEdits,
    setHasPendingEdits, isThread, setIsThread, threadPartsRef, serverIsThreadRef, threadComposerRef,
    mediaStandInsRef, noteMediaStandIn, savedPost, setSavedPost, savedBase, pendingMediaRemovalsRef, deferMediaRemoval, deferMediaReorder, contentTextareaRef, threadMedia,
    setThreadMedia, threadInitialParts, setThreadInitialParts, isPreparingMediaDraft,
    setIsPreparingMediaDraft, draftPostId, setDraftPostId, draftPostIdRef, pendingFilesRef,
    isCancelConfirmOpen, setIsCancelConfirmOpen, discardAction, setDiscardAction, xLinkBlockOpen,
    setXLinkBlockOpen, dispatchPublish, dispatchBatch, isPublishing, setIsPublishing,
    isPublishConfirmOpen, setIsPublishConfirmOpen, selectedPublishAccounts,
    setSelectedPublishAccounts, heldPostAccounts, setHeldPostAccounts, membershipEdited, planResolved, setPlanResolved,
    setMembershipEdited,
    contentOverrides, setContentOverrides, partsOverrides, setPartsOverrides, threadEditorRevision,
    setThreadEditorRevision, activeCopyTarget, setActiveCopyTarget, sharedCopyPinned,
    setSharedCopyPinned, didFocusInitialCopyRef, activeCopyContent, setCopyContent,
    activeCopySnapshotRef, scheduleMode, setScheduleMode, preserveExistingScheduleModes,
    setPreserveExistingScheduleModes, selectedScheduleAccounts, setSelectedScheduleAccounts,
    schedules, setSchedules, deliveryTime, setDeliveryTime, perChannelTimes, setPerChannelTimes, whenOpen, setWhenOpen,
    versionBases, setVersionBases, existingRows, setExistingRows,
    postConnectionIds, variantConnectionIds,
    conflictingScheduleRows, setConflictingScheduleRows, isSubmittingSchedule,
    setIsSubmittingSchedule, composerScheduleMode, scheduleModeForAccount, eventDate, setEventDate,
    rowActionPending, setRowActionPending, isRowActionLoading, setIsRowActionLoading,
    rowActionScheduledPost, rowActionHandle, rowActionIsReminder, rowActionLiveParts,
    rowActionTotalParts, showArchiveWarning, setShowArchiveWarning, isArchiveConfirmOpen,
    setIsArchiveConfirmOpen, isArchiveLoading, setIsArchiveLoading, selectedConnector, isBusy,
  }
}
