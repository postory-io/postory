import { useEffect, useRef } from "react"
import { useIntl } from "react-intl"
import { eligibleMultiPublishConnectors } from "@/components/post/scheduleAccountAvailability"
import { requiresReconnectForAutoPublish } from "@/components/post/scheduleAccountAvailability"
import { publishNowTakes } from "@/components/post/composerScheduleDiff"
import type { ComposerFooterStage } from "@/components/post/composerContext"
import { useCancelSchedule } from "@/components/calendar/cards/useCancelSchedule"

/** One entry of the split button's menu. */
export interface SplitAction {
  /** `cancel`: the post's "Cancel schedule"; `archive`: Move to archive (a saved post) — both set apart, last;
   *  `save_set`: Save as set (`useSaveAsSet`), set apart too: it sends nothing. */
  key: "schedule" | "publish" | "queue" | "draft" | "cancel" | "archive" | "save_set"
  label: string
  onSelect: () => void
  disabled: boolean
}

/**
 * The split button's other ways out beside its primary action: Publish now…
 * (moves the ticked channels to publish-now, then the usual confirm — never
 * on hover), Add to queue (next free slots; none while a ticked channel has its
 * posting slots off), Save draft and, on a saved post still going out, Cancel
 * schedule. With a Publish now
 * intent the primary is Publish now… and Schedule takes its place here.
 * Publish now's move is held until the confirm: its Not now (or a guard that
 * stops it) puts the prior plan back.
 */
export function useComposerSplitActions(ctx: ComposerFooterStage) {
  const { formatMessage } = useIntl()
  const {
    isBusy, contentValid, mediaIsUploading, existingRows, connectors, variantConnectionIds,
    planResolved, selectedPublishAccounts, setSelectedPublishAccounts,
    selectedScheduleAccounts, setSelectedScheduleAccounts, hasPendingEdits, setHasPendingEdits,
    handlePublishClick, handleAddToQueue, canQueue, queueAllowed, isPublishConfirmOpen, publishIntent,
    scheduleLabel, scheduleDisabled, handleSchedule, saveDraftLabel, handleSaveDraft,
    handleAddToDrafts, addToDraftsMode, primaryButton, heldPostAccounts, setHeldPostAccounts,
    initialPost, onScheduledChange, resetState, onOpenChange, isEditMode, handleArchiveClick, issues, repeatUnknown,
  } = ctx
  const publishPendingRef = useRef(false)
  // The plan before Publish now moved it, until the confirm settles.
  const priorPlanRef = useRef<{
    publish: Set<string>; schedule: Set<string>; held: Set<string>; pending: boolean
  } | null>(null)

  const restorePriorPlan = () => {
    const prior = priorPlanRef.current
    if (!prior) return
    priorPlanRef.current = null
    setSelectedPublishAccounts(prior.publish)
    setSelectedScheduleAccounts(prior.schedule)
    setHeldPostAccounts(prior.held)
    setHasPendingEdits(prior.pending)
  }

  const publishable = new Set(
    eligibleMultiPublishConnectors(connectors)
      .filter((connector) => !requiresReconnectForAutoPublish(connector))
      .map((connector) => connector.id),
  )
  // The ticked channels that can publish now (never the post's primary account
  // in their place, never one it already went to). One scheduled goes out now
  // instead: the server cancels its schedule with the publish.
  const publishIds = [...variantConnectionIds].filter((id) =>
    publishable.has(id) && !heldPostAccounts.has(id) && publishNowTakes(existingRows[id]))

  const handlePublishNowInstead = () => {
    if (!planResolved) return
    const sameSelection = publishIds.length === selectedPublishAccounts.size &&
      publishIds.every((id) => selectedPublishAccounts.has(id))
    if (sameSelection) {
      handlePublishClick()
      return
    }
    priorPlanRef.current = {
      publish: selectedPublishAccounts,
      schedule: selectedScheduleAccounts,
      held: heldPostAccounts,
      pending: hasPendingEdits,
    }
    setHasPendingEdits(true)
    // A ticked channel Publish now can't send to (one that needs a reconnect)
    // stays an account of the post, its schedule too: the save before the dispatch keeps it.
    const left = [...variantConnectionIds].filter((id) => !publishIds.includes(id))
    if (left.length > 0) setHeldPostAccounts(new Set([...heldPostAccounts, ...left]))
    setSelectedScheduleAccounts(new Set())
    publishPendingRef.current = true
    setSelectedPublishAccounts(new Set(publishIds))
  }

  // The confirm opens once the new selection has rendered (its checks read it).
  useEffect(() => {
    if (!publishPendingRef.current) return
    publishPendingRef.current = false
    if (!handlePublishClick()) restorePriorPlan()
  // Runs on the selection the menu set; handlePublishClick is new every render.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedPublishAccounts])

  // A confirm that closed any other way (published, failed) keeps its plan.
  useEffect(() => {
    if (!isPublishConfirmOpen && !publishPendingRef.current) priorPlanRef.current = null
  }, [isPublishConfirmOpen])

  /** The confirm's own Not now / Escape: the plan goes back as it was. */
  const cancelPublishConfirm = () => {
    restorePriorPlan()
  }

  // "Cancel schedule": every pending delivery of a saved post stops and it
  // returns to Drafts at the same time (the calendar card's act, one name). Only
  // while something still goes out; the composer closes on the server's answer.
  const postId = initialPost?.id ?? null
  const canCancelSchedule = !!postId &&
    Object.values(existingRows).some((row) => row.status === "pending" || row.status === "reminded")
  const cancelSchedule = useCancelSchedule({
    postId,
    onDone: () => {
      onScheduledChange?.(postId ?? undefined)
      resetState()
      onOpenChange(false)
    },
    onStale: () => onScheduledChange?.(postId ?? undefined),
  })
  const startCancelSchedule = () => {
    if (isBusy || !canCancelSchedule) return
    void cancelSchedule.start()
  }

  // An Auto-plug reply over a channel's limit is refused by the server: off, as Schedule is (Add to queue too).
  const plugIssue = issues.some((issue) => issue.focus.kind === "plug")
  const publishDisabled = isBusy || !planResolved || publishIds.length === 0 || !contentValid ||
    plugIssue
  const publishLabel = formatMessage({ id: "composer.split.publish_now", defaultMessage: "Publish now…" })
  const splitActions: SplitAction[] = [
    publishIntent
      ? { key: "schedule", label: scheduleLabel, onSelect: () => { void handleSchedule() }, disabled: scheduleDisabled }
      : { key: "publish", label: publishLabel, onSelect: handlePublishNowInstead, disabled: publishDisabled },
    // None while a ticked channel has its posting slots off.
    ...(queueAllowed ? [{
      key: "queue" as const,
      label: formatMessage({ id: "composer.split.queue", defaultMessage: "Add to queue" }),
      onSelect: () => { void handleAddToQueue() },
      disabled: isBusy || !planResolved || repeatUnknown || !canQueue || mediaIsUploading || !contentValid || plugIssue,
    }] : []),
    {
      key: "draft",
      label: saveDraftLabel,
      onSelect: () => { void (addToDraftsMode ? handleAddToDrafts() : handleSaveDraft()) },
      disabled: isBusy || mediaIsUploading || !contentValid,
    },
    ...(canCancelSchedule ? [{
      key: "cancel" as const,
      label: formatMessage({ id: "calendar.post_actions.cancel_schedule", defaultMessage: "Cancel schedule" }),
      onSelect: startCancelSchedule,
      disabled: isBusy || cancelSchedule.busy,
    }] : []),
    // Moved from the header's bare trash icon beside close.
    ...(isEditMode ? [{
      key: "archive" as const,
      label: formatMessage({ id: "posts.card.move_to_archive", defaultMessage: "Move to Archive" }),
      onSelect: handleArchiveClick,
      disabled: isBusy,
    }] : []),
  ]

  /** The footer's primary: Publish now… under a Publish now intent, else the plan's own. */
  const primary = publishIntent
    ? { label: publishLabel, handler: handlePublishNowInstead, disabled: publishDisabled, reason: primaryButton.reason }
    : primaryButton

  return { splitActions, cancelPublishConfirm, primary, canCancelSchedule, cancelSchedule, startCancelSchedule }
}
