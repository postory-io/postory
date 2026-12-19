import { useCallback, useEffect, useLayoutEffect, useRef, useMemo } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { autoSizeTextarea } from "@/lib/autoSizeTextarea"
import { safeLocalStorage } from "@/lib/safeStorage"
import { STORAGE_KEYS } from "@/lib/storageKeys"
import { type AccountSchedule } from "@/components/post/accountSchedule"
import { requiresReconnectForAutoPublish } from "@/components/post/scheduleAccountAvailability"
import { scopeToLiveConnectors } from "@/components/post/composerVariantScope"
import { UNRESOLVED, openingPlan, reconcilePlan, type Plan, type PlanState } from "@/components/post/composerPlan"
import { isPublishableNetwork } from "@/components/post/composerChannels"
import type { PartInput, Post } from "@/types/post"
import type { InitialPart } from "@/hooks/useThreadComposer"
import { hydratePlatformSettings } from "@/components/post/useComposerPlatformSettings"
import {
  getDefaultSchedule,
  isoToSchedule,
  nowSchedule,
  seedSchedule,
} from "@/components/post/composerScheduleSeed"
import type { ComposerMediaStage } from "@/components/post/composerContext"
import { accountLabel } from "@/lib/platformNames"

/**
 * The footer's time when a composer opens: the clicked calendar slot, else a
 * dated draft's own date (an undated one's event date is its creation time),
 * else the next default slot.
 */
function openDeliveryTime(
  initialScheduledAt: string | undefined,
  post: Pick<Post, "eventDate" | "createdAt"> | null | undefined,
): AccountSchedule {
  const dated = !!post?.eventDate && !!post.createdAt &&
    new Date(post.eventDate).getTime() !== new Date(post.createdAt).getTime()
  const seedAt = initialScheduledAt ?? (dated ? post!.eventDate : null)
  return seedAt ? seedSchedule(seedAt) : getDefaultSchedule()
}

export function useComposerLifecycle(ctx: ComposerMediaStage) {
  const { formatMessage } = useIntl()
  const {
    open, connectors, filterConnectionId, initialContent, initialPost, initialActiveConnectionId,
    initialScheduleMode, initialScheduleAll, planRows,
    initialScheduledAt, initialConnectionIds, isEditMode, setNewPostContent,
    newPostContent, setCopied, setNewPostConnectionId,
    setConnectionPlatformSettings, setHasPendingEdits, setSavedPost, isThread, setIsThread, threadPartsRef,
    mediaStandInsRef, pendingMediaRemovalsRef, serverIsThreadRef, contentTextareaRef, threadUploads, setThreadMedia,
    setThreadInitialParts, setIsPreparingMediaDraft, setDraftPostId, draftPostIdRef,
    pendingFilesRef, setIsCancelConfirmOpen, setDiscardAction, setXLinkBlockOpen,
    setIsPublishConfirmOpen, setSelectedPublishAccounts, setHeldPostAccounts, setMembershipEdited,
    contentOverrides, setContentOverrides, setPartsOverrides, setThreadEditorRevision,
    activeCopyTarget, setActiveCopyTarget, setSharedCopyPinned, setAssistantOpen,
    setAssistantMessages, setAssistantInput, setAssistantBusy, setAssistantSelection, setAssistantSource,
    assistantSessionRef, setScheduleMode, setPreserveExistingScheduleModes,
    setSelectedScheduleAccounts, selectedScheduleAccounts, schedules, setSchedules, setDeliveryTime,
    setPerChannelTimes, setWhenOpen, setVersionBases, deliveryTime, perChannelTimes, scheduleMode,
    preserveExistingScheduleModes, setPlanResolved,
    setExistingRows, setConflictingScheduleRows, setEventDate, setRowActionPending,
    setIsRowActionLoading, setShowArchiveWarning, setIsArchiveConfirmOpen, syncNewPostMedia,
    resetMedia, ensureDraftPostPromiseRef, resetExtras, hydrateExtras,
  } = ctx
  const resetThreadUploads = threadUploads.reset

  // Prefill content when the modal opens with initialContent (profile audit fix deep-link).
  useEffect(() => {
    if (open && initialContent && !isEditMode) {
      setNewPostContent(initialContent)
    }
  }, [open, initialContent, isEditMode])

  // Auto-size the composer textarea to its content. Keyed on content (+ mount)
  // only — NOT run on every render. A previous inline ref reset the height on
  // every render, which momentarily collapsed it; scrolling down to the
  // schedule panel and then editing a time input (which re-renders) clamped
  // scrollTop and yanked the modal back up.
  //
  // The same clamp used to fire on plain typing too: this effect collapsed the
  // textarea on every content change, so a keystroke with the caret mid-post
  // scrolled the modal back to the top. `autoSizeTextarea` is the fix — the
  // `field-sizing-content` class on the textarea means modern browsers size it
  // in CSS and the helper no-ops entirely; older ones get the collapse with the
  // surrounding scroll positions restored.
  useLayoutEffect(() => {
    if (isThread) return
    autoSizeTextarea(contentTextareaRef.current)
  }, [newPostContent, contentOverrides, activeCopyTarget, isThread, open])

  // Caller-requested composer focus (clicked calendar card's account) — only
  // honored when it maps to a live connector. A boolean (not `connectors`) so
  // a connectors refetch mid-edit can't re-run the hydration effect below and
  // clobber in-progress edits.
  const initialActiveConnIdValid = useMemo(
    () =>
      !!initialActiveConnectionId &&
      connectors.some((c) => c.id === initialActiveConnectionId),
    [initialActiveConnectionId, connectors],
  )

  // Hydrate from initialPost when edit-mode modal opens.
  useEffect(() => {
    if (!open || !initialPost) return
    const hydratedSettings = hydratePlatformSettings(initialPost)
    draftPostIdRef.current = initialPost.id
    setDraftPostId(initialPost.id)
    setNewPostContent(initialPost.content)
    serverIsThreadRef.current = !!initialPost.isThread
    // Only versions for accounts that still exist. A disconnected account's
    // entry survives on the post forever, and re-sending it makes every save
    // fail with 400 "One or more variant accounts are unavailable".
    setContentOverrides(
      scopeToLiveConnectors(
        Object.fromEntries(
          Object.entries(initialPost.perConnectionSettings ?? {})
            // `""` too: an Instagram/Facebook account's own blank caption.
            .filter(([, settings]) => typeof settings.contentOverride === "string")
            .map(([id, settings]) => [id, settings.contentOverride as string]),
        ),
        connectors,
      ),
    )
    const canonicalInputs: PartInput[] = [
      { content: initialPost.content, mediaIds: (initialPost.media || []).map((item) => item.id) },
      ...initialPost.segments.map((segment) => ({
        id: segment.id,
        content: segment.content,
        mediaIds: segment.media.map((item) => item.id),
        delaySeconds: segment.delaySeconds ?? null,
      })),
    ]
    setPartsOverrides(
      scopeToLiveConnectors(
        Object.fromEntries(
          Object.entries(initialPost.perConnectionSettings ?? {})
            .filter(([, settings]) => (settings.partsOverride?.length ?? 0) > 0)
            .map(([id, settings]) => [
              id,
              settings.partsOverride!.map((content, index) => ({
                content,
                mediaIds: canonicalInputs[index]?.mediaIds ?? [],
              })),
            ]),
        ),
        connectors,
      ),
    )
    const activeId = initialActiveConnIdValid
      ? initialActiveConnectionId!
      : initialPost.socialConnectionId
    // Each account's settings, the saved one's too (its post-level fields read from here).
    setConnectionPlatformSettings(hydratedSettings)
    setNewPostConnectionId(activeId)
    syncNewPostMedia(initialPost.media || [])
    hydrateExtras(initialPost)
    const hasMultipartOverride = Object.values(initialPost.perConnectionSettings ?? {})
      .some((settings) => (settings.partsOverride?.length ?? 0) > 1)
    if (initialPost.isThread || hasMultipartOverride) {
      const seeded: InitialPart[] = [
        { content: initialPost.content, media: initialPost.media || [] },
        ...initialPost.segments.map((s) => ({
          segmentId: s.id, content: s.content, media: s.media, delaySeconds: s.delaySeconds ?? null,
        })),
      ]
      setThreadInitialParts(seeded)
      setIsThread(true)
      threadPartsRef.current = canonicalInputs
    }
  // `connectors` is intentionally represented by initialActiveConnIdValid so a
  // background connector refetch cannot clobber edits in progress.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initialPost, syncNewPostMedia, initialActiveConnectionId, initialActiveConnIdValid])

  // Every open starts with the channels the post is for, ticked: selecting a
  // channel IS choosing a destination, and the footer's one time is theirs.
  //  - an existing post with no delivery: its accounts — a multi-account draft's
  //    targets (a Studio chat's), else its one account (opened from a card, the account
  //    is shown ticked, never only named) — or, for a one-account post, the
  //    account a caller opened it on (a Studio card's "review before posting to B");
  //  - a post with deliveries: the rows (the effect below), plus an account it is
  //    for with no delivery yet (one that needed a reconnect when the rest were
  //    scheduled) — still its account;
  //  - an account the post already went to directly (a Publish now, rows or
  //    none) is held as a sent delivery, never planned again;
  //  - a new post: the account the calendar was filtered to (the effect below).
  // An account that needs a reconnect is ticked too: the footer names it as the
  // reason auto-publish is blocked (a reminder still goes), and it is never
  // silently dropped from the post (an X+Bluesky draft lost X that way).
  // Nothing is remembered across composers. The time is set at once; the
  // accounts once per open when they have loaded (a list still loading would
  // miss them for good), and never again, so a refetch can't redo a choice.
  const didSeedTimeRef = useRef(false)
  useEffect(() => {
    if (!open) {
      didSeedTimeRef.current = false
      return
    }
    if (didSeedTimeRef.current) return
    didSeedTimeRef.current = true
    setDeliveryTime(openDeliveryTime(initialScheduledAt, initialPost))
    setPerChannelTimes(false)
    setSelectedPublishAccounts(new Set())
    setHeldPostAccounts(new Set())
    setMembershipEdited(false)
    if (initialScheduleAll && initialScheduleMode) setWhenOpen(true)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open])

  // An opened post's plan — its channels, their times and modes, the accounts
  // it went to directly — is `reconcilePlan`'s, on every read: the first once
  // the post, its rows and the accounts are all known (a list that shows a post
  // before its rows, or the accounts before they load, plans nothing yet), and
  // each later one (the list's focus refresh, its poll while a delivery is in
  // flight) keeping what the user changed here and following the server on the
  // rest. A new post has no plan to read: it starts empty and resolved.
  //
  // The user's state is what this render holds — unless it is still the state
  // the last pass saw (that pass's writes not yet rendered: React runs an effect
  // twice on mount in development, and a previous opening's selection may still
  // be there): then it is what that pass left.
  const planRef = useRef<{ base: Plan; left: PlanState; seen: ReadonlySet<string> } | null>(null)
  useEffect(() => {
    if (!open) {
      planRef.current = null
      return
    }
    const openTime = openDeliveryTime(initialScheduledAt, initialPost)
    const memo = planRef.current
    const first = memo === null
    const base = memo?.base ?? openingPlan(openTime)
    planRef.current = { base, left: memo?.left ?? base, seen: selectedScheduleAccounts }
    if (!initialPost) {
      if (!first) return
      setExistingRows({})
      setConflictingScheduleRows([])
      setScheduleMode("auto")
      setPreserveExistingScheduleModes(false)
      setPlanResolved(true)
      return
    }
    // The opening's first pass reads the opening's state, not the last composer's.
    const current: PlanState = !memo || memo.seen === selectedScheduleAccounts ? memo?.left ?? base : {
      selected: selectedScheduleAccounts, schedules, deliveryTime, perChannelTimes, scheduleMode,
      mixedModes: preserveExistingScheduleModes,
    }
    const result = reconcilePlan({
      post: initialPost,
      rows: planRows,
      connectors: connectors.length > 0 ? connectors : UNRESOLVED,
      activeConnectionId: initialActiveConnIdValid ? initialActiveConnectionId : null,
      openTime,
    }, base, current)
    if (!result) {
      if (first) {
        setExistingRows({})
        setConflictingScheduleRows([])
        setScheduleMode("auto")
        setPreserveExistingScheduleModes(false)
        setPlanResolved(false)
      }
      return
    }
    planRef.current = { base: result.base, left: result.next, seen: selectedScheduleAccounts }
    const { next } = result
    setSelectedScheduleAccounts(new Set(next.selected))
    setSchedules({ ...next.schedules })
    setDeliveryTime(next.deliveryTime)
    setPerChannelTimes(next.perChannelTimes)
    setScheduleMode(next.scheduleMode)
    setPreserveExistingScheduleModes(next.mixedModes)
    setExistingRows(next.rows)
    setConflictingScheduleRows(next.conflictingRows)
    // Held by the plan, plus what this opening's Publish now set aside.
    setHeldPostAccounts((previous) => new Set([
      ...next.held, ...[...previous].filter((id) => !base.held.has(id) && !next.selected.has(id)),
    ]))
    setPlanResolved(true)
    for (const id of result.keptTimes) {
      const connector = connectors.find((item) => item.id === id)
      const handle = accountLabel(connector)
      toast.info(formatMessage(
        { id: "composer.toast.time_changed_elsewhere", defaultMessage: "{handle}'s time was changed elsewhere — yours is kept and saves over it." },
        { handle },
      ))
    }
    // The plan's own state is read, not followed: it is what the user changes.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initialPost, planRows, connectors])

  // A destination can have exactly one delivery mode in this composer. This
  // also resolves async hydration/seed overlaps (Publish now's moved picks
  // coming back onto the schedule).
  useEffect(() => {
    if (selectedScheduleAccounts.size === 0) return
    setSelectedPublishAccounts((previous) => {
      if (![...selectedScheduleAccounts].some((id) => previous.has(id))) return previous
      const next = new Set(previous)
      selectedScheduleAccounts.forEach((id) => next.delete(id))
      return next
    })
  }, [selectedScheduleAccounts])

  // Seed the date-of-event each time the modal opens: the edited post's value in
  // edit mode, the clicked calendar slot when creating from a cell, else now.
  useEffect(() => {
    if (!open) return
    if (initialPost) {
      setEventDate(isoToSchedule(initialPost.eventDate))
    } else if (initialScheduledAt) {
      setEventDate(isoToSchedule(initialScheduledAt))
    } else {
      setEventDate(nowSchedule())
    }
  }, [open, initialPost, initialScheduledAt])

  // A new post opens with the account the calendar (or the page) is filtered to
  // ticked, or the only account there is — at the clicked slot's time when a
  // cell opened it. One that needs a reconnect is left unticked: on a new post
  // it would only greet the user with a blocked button. Once per open, after the
  // accounts have loaded. A caller that names the accounts (`initialConnectionIds`)
  // gets those alone.
  const didTickOpenAccountRef = useRef(false)
  useEffect(() => {
    if (!open) {
      didTickOpenAccountRef.current = false
      return
    }
    if (didTickOpenAccountRef.current || connectors.length === 0 || isEditMode) return
    didTickOpenAccountRef.current = true
    const stored = filterConnectionId ?? safeLocalStorage.getItem(STORAGE_KEYS.calendarSelectedConnection)
    const picks = initialConnectionIds
      ? connectors.filter((c) => initialConnectionIds.includes(c.id))
      : [connectors.find((c) => c.id === stored) ?? (connectors.length === 1 ? connectors[0] : null)]
    const ids = picks.flatMap((pick) =>
      !pick || pick.suspended || !isPublishableNetwork(pick.platform) || requiresReconnectForAutoPublish(pick) ? [] : [pick.id])
    if (ids.length === 0) return
    const time = openDeliveryTime(initialScheduledAt, null)
    setSelectedScheduleAccounts((prev) => (ids.every((id) => prev.has(id)) ? prev : new Set([...prev, ...ids])))
    setSchedules((prev) => ids.reduce((next, id) => (next[id]?.date ? next : { ...next, [id]: time }), prev))
  }, [open, connectors, filterConnectionId, initialConnectionIds, isEditMode, initialScheduledAt])

  /* ─── Reset on close ─── */

  const resetState = useCallback(() => {
    setNewPostContent("")
    resetExtras()
    setCopied(false)
    setNewPostConnectionId(null)
    setConnectionPlatformSettings({})
    setHasPendingEdits(false)
    setSavedPost(null)
    setIsThread(false)
    threadPartsRef.current = []
    mediaStandInsRef.current.clear()
    pendingMediaRemovalsRef.current.clear()
    serverIsThreadRef.current = false
    resetThreadUploads()
    setThreadMedia([])
    setThreadInitialParts([])
    setIsPreparingMediaDraft(false)
    setDraftPostId(null)
    draftPostIdRef.current = null
    pendingFilesRef.current = null
    ensureDraftPostPromiseRef.current = null
    resetMedia()
    setScheduleMode("auto")
    setPreserveExistingScheduleModes(false)
    setSelectedScheduleAccounts(new Set())
    setSelectedPublishAccounts(new Set())
    setHeldPostAccounts(new Set())
    setMembershipEdited(false)
    setContentOverrides({})
    setPartsOverrides({})
    setThreadEditorRevision((value) => value + 1)
    setActiveCopyTarget("shared")
    setSharedCopyPinned(false)
    setSchedules({})
    setDeliveryTime(getDefaultSchedule())
    setPerChannelTimes(false)
    setWhenOpen(false)
    setVersionBases({})
    setExistingRows({})
    setConflictingScheduleRows([])
    setPlanResolved(true)
    setEventDate(nowSchedule())
    // Confirm dialogs and per-row prompts are per-composer too — a leftover one
    // would re-open over the next post.
    setIsPublishConfirmOpen(false)
    setIsCancelConfirmOpen(false)
    setDiscardAction("close")
    setXLinkBlockOpen(false)
    setRowActionPending(null)
    setIsRowActionLoading(false)
    setShowArchiveWarning(false)
    setIsArchiveConfirmOpen(false)
    // Post assistant is ephemeral — nothing survives a close. Invalidate any
    // in-flight request so its response can't repopulate the reset state.
    assistantSessionRef.current++
    setAssistantOpen(false)
    setAssistantSource("api")
    setAssistantMessages([])
    setAssistantInput("")
    setAssistantBusy(false)
    setAssistantSelection("")
  }, [resetMedia, resetExtras, resetThreadUploads])

  // The server's plan as this opening last read it: what the user's plan is
  // compared with to tell their edit from the composer's own fill.
  const openedPlan = useCallback((): PlanState | null => (planRef.current?.base.resolved ? planRef.current.base : null), [])

  return {
    resetState,
    openedPlan,
  }
}
