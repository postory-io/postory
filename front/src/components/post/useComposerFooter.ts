import { useIntl } from "react-intl"
import { composerIssues, focusIssue } from "@/components/post/composerIssues"
import { publishNowTakes, scheduleToIso } from "@/components/post/composerScheduleDiff"
import type { ComposerChannelsStage } from "@/components/post/composerContext"

/**
 * The footer's one primary action and what it says. Its label is stable —
 * "Schedule", "Set reminder" in reminder mode, "Update" for a planned post —
 * and never changes with hover or which channels are ticked; "Publish now…"
 * and "Add to queue" are the split menu's. Every reason it can't go out is in
 * one list beside it (the issues badge), each sending the user to its cause.
 */
export function useComposerFooter(ctx: ComposerChannelsStage) {
  const {
    addToDraftsMode, onApplyContent, isEditMode, isCreating, isPublishing, initialPublishNow,
    selectedPublishAccounts, scheduleMode, selectedScheduleAccounts, schedules, existingRows,
    conflictingScheduleRows, isSubmittingSchedule, mediaIsUploading, mediaHasUploadErrors,
    deliveryMediaReady, scheduleMediaValid, contentValid, scheduledDeliveryContentValid,
    allScheduleEntriesValid, handleApplyChanges, handleCreateAndSchedule, handleSaveSchedule,
    connectors, canonicalParts, partsOverrides, contentOverrides, publishTargetErrors,
    publishTargetParts, scheduleTargetErrors, scheduleTargetParts, activeCopyTarget,
    setActiveCopyTarget, setSharedCopyPinned, setWhenOpen, variantConnectionIds,
    scheduleModeForAccount, preserveExistingScheduleModes, firstComment, commentOverrides, setPhoneView,
    planResolved, planRowsFailed, initialPost, blankRootCopies, nothingToSchedule, settledState,
    publishTargetCodes, scheduleTargetCodes, autoPlug, repeatChoice, savedRepeat, convertLinkToThread,
  } = ctx
  const intl = useIntl()

  const hasExistingSchedule = Object.keys(existingRows).length > 0
  const hasChannels = variantConnectionIds.size > 0
  const busy = isCreating || isSubmittingSchedule || isPublishing
  // A post with no delivery left (a draft, or every send cancelled) may still hold a repeat its next
  // schedule starts again: with its read unanswered or failed, nothing is scheduled.
  const repeatHeld = Object.values(existingRows).every((row) => row.status === "cancelled")
  const repeatUnknown = repeatHeld && savedRepeat.load !== "ready"
  const heldRepeat = savedRepeat.state?.interval
    ? { interval: savedRepeat.state.interval, until: savedRepeat.state.until } : null

  const issues = composerIssues({
    intl, connectors, canonicalParts: canonicalParts(), partsOverrides, contentOverrides,
    publishIds: selectedPublishAccounts, publishErrors: publishTargetErrors, publishParts: publishTargetParts,
    scheduleIds: selectedScheduleAccounts, scheduleErrors: scheduleTargetErrors, scheduleParts: scheduleTargetParts,
    schedules, existingRows, modeFor: scheduleModeForAccount, conflictingRows: conflictingScheduleRows.length,
    firstComment, commentOverrides, blankRootCopies, publishCodes: publishTargetCodes, scheduleCodes: scheduleTargetCodes,
    autoPlugReply: autoPlug?.reply, pendingRepeat: repeatHeld ? repeatChoice ?? heldRepeat : null,
  })
  const focusOn = (key: string) => {
    const issue = issues.find((item) => item.key === key)
    if (!issue) return
    focusIssue(issue.focus, {
      activeCopyTarget, setActiveCopyTarget, setSharedCopyPinned, openWhen: () => setWhenOpen(true),
      showEditor: () => setPhoneView("editor"),
    })
  }

  // "Move link to a reply": the link leaves part 1 of the copy the issue is about.
  const moveLinkFor = (key: string) => {
    const issue = issues.find((item) => item.key === key)
    if (issue?.focus.kind !== "part") return
    convertLinkToThread(issue.focus.target)
  }

  // Chat, a post for no channel yet: its primary applies the text to the in-chat card.
  const showApplyMode = !!onApplyContent && !hasChannels && !hasExistingSchedule

  // An explicit Publish now opened the composer (the Studio card's "Publish to
  // N accounts…", the calendar's "Publish — choose accounts"): the primary is
  // that, through its confirm; Schedule moves to the menu. Not once every
  // channel's delivery is out or on its way.
  const publishIntent = !!initialPublishNow &&
    (!hasExistingSchedule || [...variantConnectionIds].some((id) => publishNowTakes(existingRows[id])))

  const reminder = scheduleMode === "reminder" && !preserveExistingScheduleModes
  // While its deliveries load, a scheduled post is labelled by its own state.
  const scheduledPostLoading = !planResolved && initialPost?.status === "scheduled"
  const scheduleLabel = hasExistingSchedule || scheduledPostLoading
    ? intl.formatMessage({ id: "composer.footer.update", defaultMessage: "Update" })
    : reminder
      ? intl.formatMessage({ id: "composer.footer.set_reminder", defaultMessage: "Set reminder" })
      : intl.formatMessage({ id: "composer.footer.schedule", defaultMessage: "Schedule" })
  // An opened post's deliveries are still being read: nothing is sent till they are.
  // Every ticked delivery is out or on its way and no new channel is ticked:
  // an Update would change nothing (re-timing these is refused), so it is off.
  const settledReason = settledState === "published"
    ? intl.formatMessage({ id: "composer.footer.reason_settled_published", defaultMessage: "Already published — nothing left to schedule" })
    : settledState === "tiktok_inbox"
      ? intl.formatMessage({ id: "composer.footer.reason_settled_tiktok_inbox", defaultMessage: "Sent to your TikTok inbox — nothing left to schedule" })
      : settledState === "sent"
        ? intl.formatMessage({ id: "composer.footer.reason_settled_sent", defaultMessage: "Already sent — nothing left to schedule" })
        : null
  const scheduleDisabled = busy || nothingToSchedule || !planResolved || repeatUnknown || !deliveryMediaReady || !scheduledDeliveryContentValid ||
    !scheduleMediaValid || !allScheduleEntriesValid || issues.length > 0 ||
    (!hasChannels && !hasExistingSchedule)
  const handleSchedule = isEditMode ? handleSaveSchedule : handleCreateAndSchedule

  // A delivery time the plan can't take: none picked, or one
  // this save would write at or before now.
  const timeReason = [...selectedScheduleAccounts].some((id) => !scheduleToIso(schedules[id]))
    ? intl.formatMessage({ id: "composer.blocker.pick_time", defaultMessage: "Pick a date and time" })
    : intl.formatMessage({ id: "composer.blocker.pick_future", defaultMessage: "Pick a time in the future" })
  // Why the primary is off, said on it (a tooltip) — the issues list has the detail.
  const primaryReason = busy
    ? null
    : settledReason
      ? settledReason
    : !planResolved
      ? planRowsFailed
        ? intl.formatMessage({ id: "composer.footer.reason_plan_failed", defaultMessage: "This post's deliveries didn't load — try again above" })
        : intl.formatMessage({ id: "composer.footer.reason_plan_loading", defaultMessage: "Loading this post's deliveries…" })
    : !hasChannels && !hasExistingSchedule
      ? intl.formatMessage({ id: "composer.footer.reason_no_channel", defaultMessage: "Choose at least one channel above" })
      : !contentValid && issues.length === 0
        ? intl.formatMessage({ id: "composer.footer.reason_no_text", defaultMessage: "Write your post first" })
        : mediaIsUploading
          ? intl.formatMessage({ id: "composer.footer.reason_uploading", defaultMessage: "Waiting for media to finish uploading" })
          : mediaHasUploadErrors
            ? intl.formatMessage({ id: "composer.footer.reason_media_failed", defaultMessage: "Retry or remove failed media first" })
            : issues.length === 1
              ? issues[0].message
              : issues.length > 1
              ? intl.formatMessage(
                  { id: "composer.footer.reason_issues", defaultMessage: "{count, plural, one {Fix the issue} other {Fix the # issues}} first" },
                  { count: issues.length },
                )
              : !allScheduleEntriesValid
                ? timeReason
                : repeatUnknown && savedRepeat.load === "error"
                  ? intl.formatMessage({ id: "composer.footer.reason_repeat_failed", defaultMessage: "This post's repeat didn't load. Press Retry beside it" })
                  : null

  const primaryButton = showApplyMode
    ? {
        label: mediaHasUploadErrors
          ? intl.formatMessage({ id: "composer.footer.apply_without_failed_media", defaultMessage: "Apply without failed media" })
          : intl.formatMessage({ id: "composer.footer.apply_changes", defaultMessage: "Apply changes" }),
        handler: handleApplyChanges,
        disabled: mediaIsUploading || !contentValid || busy,
        reason: null as string | null,
      }
    : { label: scheduleLabel, handler: handleSchedule, disabled: scheduleDisabled, reason: scheduleDisabled ? primaryReason : null }

  const saveDraftLabel = mediaHasUploadErrors
    ? addToDraftsMode
      ? intl.formatMessage({ id: "composer.footer.add_without_failed_media", defaultMessage: "Add without failed media" })
      : intl.formatMessage({ id: "composer.footer.save_without_failed_media", defaultMessage: "Save without failed media" })
    : addToDraftsMode
      ? intl.formatMessage({ id: "composer.footer.add_to_drafts", defaultMessage: "Add to Drafts" })
      // A sent post (a published row, a Publish now) saves its text only: nothing is armed again.
      : hasExistingSchedule || scheduledPostLoading || nothingToSchedule
        ? intl.formatMessage({ id: "composer.footer.save_text_only", defaultMessage: "Save text only" })
        : intl.formatMessage({ id: "composer.footer.save_draft", defaultMessage: "Save draft" })
  // Why Save draft is off, said on it: a draft saves any text but an empty part
  // (the first such issue names it), never while media uploads.
  const saveDraftDisabled = mediaIsUploading || !contentValid
  const saveDraftReason = mediaIsUploading
    ? intl.formatMessage({ id: "composer.footer.reason_uploading", defaultMessage: "Waiting for media to finish uploading" })
    : !contentValid
      ? issues.find((issue) => issue.key === "shared:empty" || issue.key.startsWith("empty:"))?.message
        ?? intl.formatMessage({ id: "composer.footer.reason_no_text", defaultMessage: "Write your post first" })
      : null
  const mediaActionStatus = mediaIsUploading
    ? "uploading" as const
    : hasChannels && mediaHasUploadErrors
      ? "error" as const
      : undefined

  return {
    issues, focusOn, moveLinkFor, showApplyMode, publishIntent, primaryButton, scheduleLabel, scheduleDisabled,
    handleSchedule, saveDraftLabel, saveDraftDisabled, saveDraftReason, mediaActionStatus, hasExistingSchedule,
    settledReason, repeatUnknown,
  }
}
