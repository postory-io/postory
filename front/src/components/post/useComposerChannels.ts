import { useEffect, useMemo, useRef } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"
import { accountTarget, reconnectChannel } from "@/components/connectors/reconnect"
import {
  MAX_DRAFT_ACCOUNTS, MAX_POST_CHANNELS, channelConnectors, channelState, openChannelSettings,
} from "@/components/post/composerChannels"
import { goesAgain, isBulkRetimable, isDeliveredHistory, isScheduleWrite, isSentDelivery, isSettledDelivery, sameScheduleInstant, scheduleToIso } from "@/components/post/composerScheduleDiff"
import { getDefaultSchedule, isoToSchedule } from "@/components/post/composerScheduleSeed"
import { savedPostMembers } from "@/components/post/composerPlan"
import type { AccountSchedule } from "@/components/post/accountSchedule"
import type { ComposerScheduleControlsStage } from "@/components/post/composerContext"
import type { ConnectorResponse } from "@/types/connector"
import type { PartInput } from "@/types/post"
import { resolveAccountParts } from "@/lib/accountParts"
import { accountLabel } from "@/lib/platformNames"

/**
 * The channel row and what hangs off it: ticking a channel is choosing a
 * destination; the footer's one time is every ticked channel's (unless the plan
 * has a time per channel); and each channel's own version of the text — made
 * on purpose ("Edit only for @handle"), undone on purpose ("Use shared text
 * again"), said when the shared text moved on after it, and dropped (with an
 * undo) when its channel leaves the post rather than coming back unannounced.
 */
export function useComposerChannels(ctx: ComposerScheduleControlsStage) {
  const intl = useIntl()
  const {
    open, initialPost, connectors, postConnectionIds, existingRows, selectedScheduleAccounts,
    setSelectedScheduleAccounts, selectedPublishAccounts, setSelectedPublishAccounts, schedules,
    setSchedules, deliveryTime, setDeliveryTime, perChannelTimes, setPerChannelTimes, setEventDate,
    setHasPendingEdits, toggleScheduleAccountAt, preserveExistingScheduleModes, contentOverrides,
    partsOverrides, setContentOverrides, setPartsOverrides, setActiveCopyTarget, setSharedCopyPinned,
    versionBases, setVersionBases, canonicalParts, newPostContent, isThread, setThreadEditorRevision,
    versionedCopyIds, resetContentOverride, heldPostAccounts, setMembershipEdited,
    commentOverrides, setCommentOverride, planResolved, activeCopyTarget, sessionId,
  } = ctx
  // A Studio post (the editor opened on a chat card) goes to a draft's 10 accounts, as its card's picker and
  // the agent; a Calendar post keeps the API's 20.
  const maxChannels = sessionId ? MAX_DRAFT_ACCOUNTS : MAX_POST_CHANNELS

  const channels = useMemo(
    () => channelConnectors(connectors, postConnectionIds),
    [connectors, postConnectionIds],
  )
  // An opened post whose deliveries are still being read: the channels it was
  // saved for, shown ticked but pending — nothing to click till its plan lands
  // (it showed none ticked and every network's counter).
  const pendingChannelIds = useMemo(
    () => (initialPost && !planResolved ? savedPostMembers(initialPost, channels) : new Set<string>()),
    [initialPost, planResolved, channels],
  )
  // An account the post went to directly, or is going to (a Publish now, no
  // row of its own): shown published or publishing, planned again only when the
  // user picks it — read from the post's delivery facts, not its target marks.
  const directState = (id: string) => {
    if (existingRows[id]) return null
    if (initialPost?.deliveredConnectionIds?.includes(id)) {
      // Its copy deleted from the platform by Postory: said, as the calendar's card says it.
      return initialPost.platformDeletedConnectionIds?.includes(id) ? "deleted" as const : "published" as const
    }
    if (initialPost?.publishingConnectionIds?.includes(id)) return "publishing" as const
    return null
  }
  const deliveredHeld = (id: string) => heldPostAccounts.has(id) && directState(id) !== null
  const stateOf = (connector: ConnectorResponse) =>
    (deliveredHeld(connector.id) ? directState(connector.id) : null)
      ?? channelState(connector, existingRows[connector.id])
  /** A delivery already out (or going out) stays part of the post, picked to go out again or not. */
  const isLocked = (id: string) => {
    const row = existingRows[id]
    return (!!row && isSettledDelivery(row.status)) || deliveredHeld(id)
  }
  /** The post already went there and this save sends it nothing more: its avatar keeps its check, not the ring. */
  const isSent = (id: string) => isLocked(id) && (deliveredHeld(id)
    ? !postConnectionIds.has(id)
    : isSentDelivery(existingRows[id], schedules[id]))
  /** It already went there and goes there once more: ticked by the user, and said beside the row. */
  const goesOutAgain = (id: string) => isLocked(id) && !isSent(id)
  /**
   * A selected channel the footer's one time moves: a new destination, one
   * picked to go out again, or a delivery still planned. A cancelled, skipped, failed or reminded one keeps
   * its time until the user re-times that row itself.
   */
  const timeEditable = (id: string) => {
    if (!selectedScheduleAccounts.has(id)) return false
    const row = existingRows[id]
    return !row || isBulkRetimable(row.status) || goesAgain(row, schedules[id])
  }

  /* ─── Versions ─── */

  // The shared text as one key: what a version was made from, and compared with now.
  const sharedKey = JSON.stringify(
    isThread ? canonicalParts().map((part) => part.content) : [newPostContent],
  )

  // A version that came with the post (or survived a reload) is taken as made
  // from the shared text it opened with.
  useEffect(() => {
    const missing = [...versionedCopyIds].filter((id) => versionBases[id] === undefined)
    if (missing.length === 0) return
    setVersionBases((previous) => {
      const next = { ...previous }
      for (const id of missing) if (next[id] === undefined) next[id] = sharedKey
      return next
    })
  }, [versionedCopyIds, versionBases, sharedKey, setVersionBases])

  const staleVersionIds = new Set(
    [...versionedCopyIds].filter((id) => versionBases[id] !== undefined && versionBases[id] !== sharedKey),
  )

  /** What the channel sends now: every part, or part 1 alone where the network posts one part (LinkedIn), or its save
   *  is refused for the parts it never takes. */
  const copyOfShared = (id: string): { content?: string; parts?: PartInput[] } => isThread
    ? {
      parts: resolveAccountParts(canonicalParts(), {}, connectors.find((item) => item.id === id)?.platform)
        .map((part) => ({ content: part.content, mediaIds: part.mediaIds })),
    }
    : { content: newPostContent }

  const writeVersion = (id: string, copy: { content?: string; parts?: PartInput[] }) => {
    if (copy.parts) {
      const parts = copy.parts
      setPartsOverrides((previous) => ({ ...previous, [id]: parts }))
    } else {
      setContentOverrides((previous) => ({ ...previous, [id]: copy.content ?? "" }))
    }
    setVersionBases((previous) => ({ ...previous, [id]: sharedKey }))
    setThreadEditorRevision((value) => value + 1)
  }

  /** "Edit only for @handle": the channel gets its own copy of the shared text to change. */
  const customizeFor = (id: string) => {
    setHasPendingEdits(true)
    writeVersion(id, copyOfShared(id))
    setSharedCopyPinned(false)
    setActiveCopyTarget(id)
  }

  /** "Use shared text again": the channel's own version goes. */
  const revertToShared = (id: string) => {
    resetContentOverride(id)
    setVersionBases((previous) => {
      const next = { ...previous }
      delete next[id]
      return next
    })
  }

  /**
   * The stale banner's "Update": the channel takes the shared text as it is now
   * — and so follows it again, as a save would make it (the server keeps no
   * version equal to the shared text).
   */
  const refreshVersionFromShared = (id: string) => {
    revertToShared(id)
  }

  /** The stale banner's "Keep mine": this version stays as it is. */
  const keepVersion = (id: string) => {
    setVersionBases((previous) => ({ ...previous, [id]: sharedKey }))
  }

  /* ─── Leaving the post ─── */

  // Every way a channel leaves the post (its avatar, the date popover's row, a
  // confirmed cancel or skip of its delivery) drops its own version with it,
  // with an undo for a slip. The undo belongs to this opening: closing the
  // composer, another post, or the channel coming back retires it.
  const membership = new Set([...postConnectionIds, ...heldPostAccounts])
  const membershipKey = [...membership].sort().join(",")
  const previousMembershipRef = useRef<Set<string>>(new Set())
  // The membership an Undo, clicked later, checks its room against.
  const membershipRef = useRef(membership)
  useEffect(() => { membershipRef.current = membership })
  const openingRef = useRef(0)
  const undoToastsRef = useRef(new Map<string, string | number>())
  const retireUndo = (id: string) => {
    if (!undoToastsRef.current.has(id)) return
    const toastId = undoToastsRef.current.get(id)
    undoToastsRef.current.delete(id)
    if (toastId !== undefined) toast.dismiss(toastId)
  }

  // A channel taken out in this opening keeps its own time for its return, by
  // Undo or by ticking it again once the toast is gone (X's 19:30 came
  // back as the footer's time).
  const leftTimesRef = useRef(new Map<string, AccountSchedule>())

  useEffect(() => {
    openingRef.current += 1
    for (const toastId of undoToastsRef.current.values()) if (toastId !== undefined) toast.dismiss(toastId)
    undoToastsRef.current.clear()
    leftTimesRef.current.clear()
  }, [open, initialPost?.id])

  const dropVersionOf = (id: string) => {
    const version = {
      content: contentOverrides[id], parts: partsOverrides[id], base: versionBases[id], comment: commentOverrides[id],
    }
    if (version.content === undefined && version.parts === undefined && version.comment === undefined) return
    const schedule = schedules[id]
    if (version.content !== undefined || version.parts !== undefined) resetContentOverride(id)
    setVersionBases((previous) => {
      const next = { ...previous }
      delete next[id]
      return next
    })
    // Its own first comment goes too: a save keeps no comment for an account it
    // no longer goes to (the server checks every one it keeps against its limit).
    if (version.comment !== undefined) setCommentOverride(id, undefined)
    const opening = openingRef.current
    const dropped = connectors.find((item) => item.id === id)
    const handle = accountLabel(dropped)
    const onlyComment = version.content === undefined && version.parts === undefined
    const toastId = toast(onlyComment
      ? intl.formatMessage(
        { id: "composer.channels.comment_dropped", defaultMessage: "{handle}'s own first comment was removed with the channel" },
        { handle },
      )
      : intl.formatMessage(
        { id: "composer.channels.version_dropped", defaultMessage: "{handle}'s own text was removed with the channel" },
        { handle },
      ), {
      action: {
        label: intl.formatMessage({ id: "composer.channels.undo", defaultMessage: "Undo" }),
        onClick: () => {
          const live = undoToastsRef.current
          if (openingRef.current !== opening || !live.has(id) || live.get(id) !== toastId) return
          // Back only into a free slot: a post goes to at most the API's 20 channels.
          const members = membershipRef.current
          if (!members.has(id) && members.size >= maxChannels) {
            toast.error(intl.formatMessage(
              { id: "composer.channels.undo_needs_room", defaultMessage: "Remove a channel first: a post can go to up to {max} channels" },
              { max: maxChannels },
            ))
            return
          }
          undoToastsRef.current.delete(id)
          setSelectedScheduleAccounts((previous) => new Set([...previous, id]))
          setSchedules((previous) => ({ ...previous, [id]: schedule ?? deliveryTime }))
          if (version.content !== undefined) {
            const content = version.content
            setContentOverrides((previous) => ({ ...previous, [id]: content }))
          }
          if (version.parts !== undefined) {
            const parts = version.parts
            setPartsOverrides((previous) => ({ ...previous, [id]: parts }))
          }
          if (version.base !== undefined) {
            const base = version.base
            setVersionBases((previous) => ({ ...previous, [id]: base }))
          }
          if (version.comment !== undefined) setCommentOverride(id, version.comment)
          setThreadEditorRevision((value) => value + 1)
        },
      },
      onDismiss: () => { if (undoToastsRef.current.get(id) === toastId) undoToastsRef.current.delete(id) },
      onAutoClose: () => { if (undoToastsRef.current.get(id) === toastId) undoToastsRef.current.delete(id) },
    })
    undoToastsRef.current.set(id, toastId)
  }

  const wasOpenRef = useRef(open)
  useEffect(() => {
    const previous = previousMembershipRef.current
    previousMembershipRef.current = membership
    const reopened = open && !wasOpenRef.current
    wasOpenRef.current = open
    if (!open || reopened) return
    for (const id of membership) if (!previous.has(id)) retireUndo(id)
    for (const id of previous) {
      if (membership.has(id)) continue
      if (schedules[id]) leftTimesRef.current.set(id, schedules[id])
      dropVersionOf(id)
    }
  // `membership` is new every render; its key says when it changed.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [membershipKey, open])

  /* ─── Selection ─── */

  /** Room for `count` more channels under the API's cap; says the cap when there isn't. */
  const roomFor = (count: number) => {
    if (membership.size + count <= maxChannels) return true
    toast.error(intl.formatMessage(
      { id: "composer.channels.max_reached", defaultMessage: "A post can go to up to {max} channels" },
      { max: maxChannels },
    ))
    return false
  }

  /**
   * A channel the post already went to: ticked, it goes out there once more, at the
   * footer's time; unticked, it is only sent, as before. Its check stays either way.
   */
  const togglePublished = (id: string) => {
    const row = existingRows[id]
    if (goesOutAgain(id)) {
      setHasPendingEdits(true)
      if (row) setSchedules((previous) => ({ ...previous, [id]: isoToSchedule(row.scheduledAt) }))
      else toggleScheduleAccountAt(id)
      return
    }
    // A sent post's footer may still hold the time it went out at.
    const wanted = scheduleToIso(deliveryTime)
    const usable = wanted && new Date(wanted) > new Date() && !sameScheduleInstant(wanted, row?.scheduledAt)
    const at = usable ? deliveryTime : getDefaultSchedule()
    if (row) {
      setHasPendingEdits(true)
      setSchedules((previous) => ({ ...previous, [id]: at }))
    } else if (!toggleScheduleAccountAt(id, at)) return
    if (!usable && editableTimeIds.length === 0) setDeliveryTime(at)
    if (activeCopyTarget !== "shared") {
      setSharedCopyPinned(false)
      setActiveCopyTarget(id)
    }
  }

  const toggleChannel = (id: string) => {
    if (isLocked(id)) {
      if (existingRows[id]?.status === "publishing" || (!existingRows[id] && directState(id) === "publishing")) {
        toast.info(intl.formatMessage({ id: "composer.channels.state_publishing", defaultMessage: "Publishing now" }))
        return
      }
      togglePublished(id)
      return
    }
    if (!postConnectionIds.has(id)) {
      if (!roomFor(1)) return
      // Its own time comes back while each channel has one; else the footer's.
      const ownTime = showPerChannelTimes ? leftTimesRef.current.get(id) : undefined
      if (toggleScheduleAccountAt(id, ownTime ?? deliveryTime)) {
        setMembershipEdited(true)
        // On an account's tab, the account just ticked opens on its own tab;
        // All channels stays where it is.
        if (activeCopyTarget !== "shared") {
          setSharedCopyPinned(false)
          setActiveCopyTarget(id)
        }
      }
      return
    }
    setMembershipEdited(true)
    if (selectedPublishAccounts.has(id) && !selectedScheduleAccounts.has(id)) {
      setSelectedPublishAccounts((previous) => {
        const next = new Set(previous)
        next.delete(id)
        return next
      })
      return
    }
    toggleScheduleAccountAt(id)
  }

  /**
   * "Select all" in the overflow list: the ones of `ids` not ticked yet, in
   * list order, at the footer's time — as many as the cap leaves room for
   * (its note says so; 22 channels added none).
   */
  const selectChannels = (ids: string[]) => {
    const candidates = ids.filter((id) => !membership.has(id) && !isLocked(id))
    if (candidates.length === 0) return
    if (preserveExistingScheduleModes) {
      toast.error(intl.formatMessage({ id: "composer.toast.choose_mode_before_adding", defaultMessage: "Choose Auto-publish or Remind to post before adding another channel." }))
      return
    }
    // No free slot: says the cap and adds nothing.
    if (!roomFor(1)) return
    const adding = candidates.slice(0, maxChannels - membership.size)
    setHasPendingEdits(true)
    setMembershipEdited(true)
    setSelectedScheduleAccounts((previous) => new Set([...previous, ...adding]))
    setSchedules((previous) => {
      const next = { ...previous }
      for (const id of adding) next[id] = deliveryTime
      return next
    })
  }

  /* ─── Time ─── */

  const editableTimeIds = [...selectedScheduleAccounts].filter(timeEditable)
  /**
   * Every ticked channel's delivery is already out or on its way (published,
   * publishing — a TikTok one waiting in the user's inbox too) and no new
   * channel is ticked: nothing is left to schedule, so the footer offers no
   * time and no Update (the API refuses re-timing these; signal 11-22: a
   * TikTok-inbox post showed the opening's time and a live Update). A
   * published channel given a new time in its own row is planned again.
   */
  const settledIds = [...selectedScheduleAccounts].filter((id) => {
    const row = existingRows[id]
    return !!row && isSettledDelivery(row.status)
  })
  // An account the post went to directly (a Publish now) is such a delivery
  // too, held off the ticked ones.
  const directSettledIds = [...heldPostAccounts].filter(deliveredHeld)
  const postsAgain = settledIds.some(goesOutAgain)
  const nothingToSchedule = planResolved && settledIds.length + directSettledIds.length > 0 &&
    settledIds.length === postConnectionIds.size && !postsAgain
  const settledKinds = [
    ...settledIds.map((id) => existingRows[id]).map((row) =>
      !isDeliveredHistory(row.status) ? "sent" : row.tiktokInbox ? "tiktok_inbox" : "published"),
    ...directSettledIds.map((id) => directState(id) === "publishing" ? "sent" : "published"),
  ]
  const settledState: "published" | "tiktok_inbox" | "sent" | null = !nothingToSchedule
    ? null
    : settledKinds.every((kind) => kind === "tiktok_inbox")
      ? "tiktok_inbox"
      : settledKinds.every((kind) => kind !== "sent")
        ? "published"
        : "sent"
  // The chip reads the channels' own times: the planned ones, or the settled ones' real times.
  const timeIds = nothingToSchedule ? settledIds : editableTimeIds
  const timesDiffer = new Set(
    timeIds.map((id) => `${schedules[id]?.date ?? ""}T${schedules[id]?.time ?? ""}`),
  ).size > 1
  const showPerChannelTimes = (perChannelTimes && !nothingToSchedule) || timesDiffer
  /** The chip's time: the channels' one time, or null while they differ. */
  const sharedTime: AccountSchedule | null = showPerChannelTimes
    ? null
    : (timeIds[0] ? schedules[timeIds[0]] : undefined) ?? deliveryTime
  /**
   * The date chip's time: the one time of the selected channels' planned
   * deliveries (a channel re-timed in its own row counts — a published one
   * posted again too), null only while two of them differ. One channel always
   * reads its own time, whatever the per-channel switch says.
   */
  const chipIds = nothingToSchedule
    ? settledIds
    : [...selectedScheduleAccounts].filter((id) =>
      timeEditable(id) || isScheduleWrite(existingRows[id], scheduleToIso(schedules[id])))
  const chipTimes = new Map(chipIds.filter((id) => schedules[id]).map((id) =>
    [`${schedules[id].date}T${schedules[id].time}`, schedules[id]] as const))
  const chipTime: AccountSchedule | null = chipTimes.size > 1
    ? null
    : [...chipTimes.values()][0] ?? sharedTime ?? deliveryTime

  /** The footer's time: every selected channel's (unless each has its own), and the draft's date. */
  const setSharedTime = (next: AccountSchedule) => {
    if (nothingToSchedule) return
    setHasPendingEdits(true)
    setDeliveryTime(next)
    setEventDate(next)
    if (showPerChannelTimes) return
    setSchedules((previous) => {
      const updated = { ...previous }
      for (const id of editableTimeIds) updated[id] = next
      return updated
    })
  }

  /** "Different time per channel" on, or off again (every channel back on the footer's time). */
  const setTimePerChannel = (on: boolean) => {
    setPerChannelTimes(on)
    if (on) return
    const time = sharedTime ?? deliveryTime
    setHasPendingEdits(true)
    setSchedules((previous) => {
      const updated = { ...previous }
      for (const id of editableTimeIds) updated[id] = time
      return updated
    })
  }

  return {
    channels, maxChannels, pendingChannelIds, channelStateOf: stateOf, isChannelLocked: isLocked, isChannelSent: isSent, channelGoesAgain: goesOutAgain, toggleChannel, selectChannels,
    // An account's Reconnect: its connect flow over the composer; none named → Channels.
    openReconnect: (connectionId?: string | null) =>
      reconnectChannel(accountTarget(connectors.find((item) => item.id === connectionId)), "composer"),
    openConnectChannel: () => openChannelSettings(),
    customizeFor, revertToShared, refreshVersionFromShared, keepVersion, staleVersionIds,
    editableTimeIds, showPerChannelTimes, sharedTime, chipTime, setSharedTime, setTimePerChannel, nothingToSchedule, settledState,
  }
}
