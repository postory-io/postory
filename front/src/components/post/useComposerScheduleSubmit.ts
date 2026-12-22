import { toast } from "sonner"
import { useIntl } from "react-intl"
import {
  buildDeliveryPlanDiff,
  isSettledDelivery,
  scheduleToIso,
} from "@/components/post/composerScheduleDiff"
import { toastReconnectRequired } from "@/components/post/composerReconnectToast"
import { MediaEditsNotSavedError, TextSavedError } from "@/components/post/composerApiMessage"
import { deletePost } from "@/services/posts"
import { scheduleDeliveries, updateDeliveryPlan } from "@/services/scheduled-posts"
import { setPostRepeat } from "@/services/postRepeat"
import { repeatUntilTooEarlyText } from "@/components/post/ComposerRepeatControl"
import { apiErrorText } from "@/lib/apiErrorText"
import { toastPaceWarnings } from "@/components/post/composerPaceWarnings"
import { formatChipTime } from "@/components/post/ComposerWhenControl"
import { ApiError, isLimitError, isXReauthError, notifyXReauth } from "@/services/api"
import type { ScheduleEntry } from "@/types/scheduled-post"
import type { ComposerSaveStage } from "@/components/post/composerContext"
import { accountTarget, reconnectChannel } from "@/components/connectors/reconnect"
import { blueskyVideoLimit } from "@/lib/mediaTypes"
import { wholeMb } from "@/lib/mediaLimitLabels"

export function useComposerScheduleSubmit(ctx: ComposerSaveStage) {
  const intl = useIntl()
  const { formatMessage } = intl
  const {
    onOpenChange, connectors, onPostCreated, initialPost, onScheduledChange, suppressScheduleToast,
    onApplyContent, newPostContent, isThread, sessionId, setDraftPostId, draftPostIdRef,
    contentOverrides, partsOverrides, scheduleMode, selectedScheduleAccounts, schedules,
    existingRows, conflictingScheduleRows, setIsSubmittingSchedule, scheduleModeForAccount,
    resetState, hasBlueskyVideoBlock, scheduleMediaValid, scheduledDeliveryContentValid,
    allScheduleEntriesValid, hasPastScheduleWrite, buildSubmitParts, xLinkViolationForIds,
    writeContentToServer, ensureDeliveryMediaReady, showSaveError, repeatChoice, planResolved,
  } = ctx

  // A repeat chosen before the post had a delivery time starts now. The
  // schedule stands either way; a refusal only says the repeat was not set.
  const applyPendingRepeat = async (postId: string) => {
    if (!repeatChoice) return
    try {
      await setPostRepeat(postId, repeatChoice)
    } catch (err) {
      toast.error(formatMessage({ id: "composer.repeat.not_set", defaultMessage: "Scheduled, but the repeat wasn't set" }), {
        description: repeatUntilTooEarlyText(err, intl) ?? apiErrorText(err, intl),
      })
    }
  }

  // Every add/retime/removal the current selection implies. Untouched rows are
  // absent from it, and rows that are already live or in flight are never
  // updated or removed (the API refuses both, and one refusal used to lose the
  // whole save) — re-timing a published account creates a NEW delivery instead.
  const scheduleDiff = () =>
    buildDeliveryPlanDiff({
      selectedIds: selectedScheduleAccounts,
      schedules,
      existingRows,
      modeFor: scheduleModeForAccount,
    })

  const scheduleTitle = (ids: string[], kind: "create" | "update" | "saved", count = ids.length) => {
    const reminderCount = ids.filter((id) => scheduleModeForAccount(id) === "reminder").length
    const allReminder = reminderCount === ids.length && ids.length > 0
    const mixed = reminderCount > 0 && !allReminder
    if (kind === "saved") return formatMessage({ id: "post_studio.schedule.changes_saved", defaultMessage: "Changes saved" })
    if (kind === "update") {
      if (allReminder) return formatMessage({ id: "post_studio.schedule.reminder_updated", defaultMessage: "Reminder updated" })
      if (mixed) return formatMessage({ id: "post_studio.schedule.mixed_updated", defaultMessage: "Schedule and reminder updated" })
      return formatMessage({ id: "post_studio.schedule.schedule_updated", defaultMessage: "Schedule updated" })
    }
    if (allReminder) return formatMessage({ id: "post_studio.schedule.reminder_set", defaultMessage: "{count, plural, one {Reminder set} other {Reminders set for # channels}}" }, { count })
    if (mixed) return formatMessage({ id: "post_studio.schedule.mixed_set", defaultMessage: "Post scheduled and reminder set" })
    return formatMessage({ id: "post_studio.schedule.post_scheduled", defaultMessage: "{count, plural, one {Post scheduled!} other {Post scheduled for # channels!}}" }, { count })
  }

  // When it goes out, under the toast's title: a day outside the period on screen shows no card to say it.
  // Channels at different times name none.
  const scheduledFor = (ids: string[]) => {
    const times = new Set(ids.filter((id) => scheduleToIso(schedules[id])).map((id) => formatChipTime(schedules[id], intl)))
    return times.size === 1 ? { description: [...times][0] } : undefined
  }

  const prepareScheduleSubmission = (editing: boolean, resume?: () => void): string[] | null => {
    // An opened post's deliveries are still being read: nothing is planned on guesses.
    if (!planResolved) return null
    if (conflictingScheduleRows.length > 0) {
      toast.error(formatMessage({ id: "composer.toast.cancel_duplicate_delivery", defaultMessage: "Cancel the duplicate delivery before updating this schedule." }))
      return null
    }
    if (!ensureDeliveryMediaReady()) return null
    if (!scheduledDeliveryContentValid || !scheduleMediaValid || !allScheduleEntriesValid) return null
    if (hasPastScheduleWrite()) {
      toast.error(formatMessage({ id: "composer.toast.schedule_in_past", defaultMessage: "Scheduled time must be in the future" }))
      return null
    }

    const ids = Array.from(selectedScheduleAccounts)
    // Two different sets, and conflating them is what froze the composer.
    //  - CREDENTIALS are only needed by deliveries this save creates or re-arms.
    //    An untouched row on an account whose token died used to block moving
    //    another account's time, adding one, or dropping the dead delivery.
    //  - CONTENT limits apply to every row that will still deliver the text we
    //    are about to save, touched or not. Only settled rows are exempt: what
    //    they published is already out.
    const writeIds = scheduleDiff().writeConnectionIds
    const deliveringIds = ids.filter((id) => {
      const row = existingRows[id]
      return !row || !isSettledDelivery(row.status)
    })
    const needsXReauth = writeIds.some((id) => {
      const connector = connectors.find((item) => item.id === id)
      return scheduleModeForAccount(id) !== "reminder" && !!connector?.requires_reauth
    })
    if (needsXReauth) {
      notifyXReauth()
      return null
    }

    const autoPublishIds = writeIds.filter((id) => scheduleModeForAccount(id) === "auto")
    const autoDeliveringIds = deliveringIds.filter(
      (id) => scheduleModeForAccount(id) === "auto",
    )
    if (autoDeliveringIds.length > 0 && hasBlueskyVideoBlock) {
      toast.error(formatMessage(
        { id: "composer.validation.bluesky_video_block", defaultMessage: "Bluesky doesn't accept videos over {mb} MB, so this post can't go to Bluesky. Remove the video or deselect your Bluesky channel." },
        { mb: wholeMb(blueskyVideoLimit() ?? 0) },
      ))
      return null
    }
    if (autoPublishIds.length > 0) {
      const disconnected = autoPublishIds.filter((id) => {
        const connector = connectors.find((item) => item.id === id)
        return !connector || (!!connector.token_status && connector.token_status !== "valid")
      })
      if (disconnected.length > 0) {
        // One account: its own flow, over the composer; several: Channels.
        const only = disconnected.length === 1 ? connectors.find((item) => item.id === disconnected[0]) : undefined
        toast.error(
          editing
            ? formatMessage({ id: "composer.toast.reconnect_rescheduling", defaultMessage: "Reconnect the channels you're rescheduling, or drop them from the plan." })
            : formatMessage({ id: "composer.toast.reconnect_before_scheduling", defaultMessage: "Reconnect every selected channel before scheduling." }),
          {
            action: {
              label: formatMessage({ id: "posts.card.reconnect_now", defaultMessage: "Reconnect now" }),
              onClick: () => reconnectChannel(accountTarget(only), "composer"),
            },
          },
        )
        return null
      }
    }

    if (xLinkViolationForIds(deliveringIds)) {
      ctx.xLinkPrice.guard(resume)
      return null
    }
    return ids
  }

  const handleCreateAndSchedule = async () => {
    const validIds = prepareScheduleSubmission(false, () => void handleCreateAndSchedule())
    if (!validIds) return

    setIsSubmittingSchedule(true)
    // If we create a brand-new draft here (vs. scheduling an existing one) and
    // scheduling then fails, the draft would orphan into the library off-timeline.
    // Track it so we can roll it back on failure.
    const hadExistingDraft = !!draftPostIdRef.current
    let createdPostId: string | null = null
    try {
      const post = await writeContentToServer()
      if (!sessionId) await onApplyContent?.(
        newPostContent,
        isThread ? (buildSubmitParts() ?? null) : null,
        contentOverrides,
        partsOverrides,
      )
      createdPostId = hadExistingDraft ? null : post.id
      const entries: ScheduleEntry[] = validIds
        .map((id) => {
          const scheduledAt = scheduleToIso(schedules[id])
          return scheduledAt ? { socialConnectionId: id, scheduledAt } : null
        })
        .filter((e): e is ScheduleEntry => e !== null)
      const { paceWarnings } = await scheduleDeliveries(post.id, entries, "manual", scheduleMode)
      await applyPendingRepeat(post.id)
      const title = scheduleTitle(validIds, "create", entries.length)
      if (!suppressScheduleToast) {
        toast.success(title, scheduledFor(validIds))
      }
      toastPaceWarnings(paceWarnings, connectors, intl)
      resetState()
      onOpenChange(false)
      onPostCreated(post.id)
      onScheduledChange?.(post.id, { title })
    } catch (err) {
      // Scheduling failed after the draft was created — delete the just-created
      // orphan so it doesn't silently linger in the library off the timeline.
      // Not when TikTok waits on the creator's confirmation: the page just
      // opened (`openTikTokPreview`) reads this draft.
      if (createdPostId && !(err instanceof ApiError && err.code === "tiktok_consent_required")) {
        try {
          await deletePost(createdPostId)
          draftPostIdRef.current = null
          setDraftPostId(null)
        } catch {
          /* keep going — still surface the original scheduling error below */
        }
      }
      // A plan-limit 429 already triggered the global upgrade dialog — don't also
      // dump the raw API error into a toast. A dead account names itself.
      if (!isLimitError(err) && !isXReauthError(err) && !toastReconnectRequired(err, formatMessage)) {
        // The composer stays open with the text: a copy or delivery changed
        // elsewhere offers Reload, a broken server says the text is still here.
        showSaveError(err, formatMessage({ id: "composer.toast.schedule_failed", defaultMessage: "Failed to schedule post" }))
      }
    } finally {
      setIsSubmittingSchedule(false)
    }
  }

  const persistEditedScheduleRows = async (postId: string, validIds: string[]) => {
    const diff = buildDeliveryPlanDiff({
      selectedIds: validIds,
      schedules,
      existingRows,
      modeFor: scheduleModeForAccount,
    })

    if (!diff.isEmpty) {
      const result = await updateDeliveryPlan(postId, {
        create: diff.create,
        update: diff.update,
        removeIds: diff.removeIds,
        expectRemoved: diff.expectRemoved,
        source: "manual",
      })
      toastPaceWarnings(result.paceWarnings, connectors, intl)
    }
    return {
      addedCount: diff.create.length,
      writeConnectionIds: diff.writeConnectionIds,
      removedCount: diff.removeIds.length,
      isFirstSchedule: Object.keys(existingRows).length === 0,
      changedAnything: !diff.isEmpty,
    }
  }

  /**
   * Update's save of an opened post — its text, media edits and delivery plan
   * — with nothing after it: no toast, the composer stays open. A row's
   * Publish now runs it first, so what goes out is what the user sees.
   * Throws what the server refused — a `TextSavedError`
   * around it once the text went through (the post holds it now).
   */
  const saveEditedPost = async (postId: string, validIds: string[]) => {
    try {
      await writeContentToServer()
    } catch (err) {
      if (err instanceof MediaEditsNotSavedError) throw new TextSavedError(err, "files")
      throw err
    }
    try {
      if (!sessionId) await onApplyContent?.(
        newPostContent,
        isThread ? (buildSubmitParts() ?? null) : null,
        contentOverrides,
        partsOverrides,
      )
      const saved = await persistEditedScheduleRows(postId, validIds)
      if (saved.isFirstSchedule && saved.addedCount > 0) await applyPendingRepeat(postId)
      return saved
    } catch (err) {
      throw new TextSavedError(err, "schedule")
    }
  }

  // A save's failure, said once: a plan-limit 429 already opened the upgrade
  // dialog, an X re-auth and a dead account name themselves; the rest says why.
  // The title says what was saved: a save refused at its
  // first step saved nothing; one refused after its text went through says the
  // text is saved and what is not. `publishing`: a row's Publish now needed the
  // save, so nothing was published — said on every path, the dialogs' too.
  const reportSaveFailure = (err: unknown, publishing = false) => {
    const partial = err instanceof TextSavedError ? err : null
    const cause = partial ? partial.reason : err
    const title = partial
      ? partial.step === "files"
        ? publishing
          ? formatMessage({ id: "composer.toast.text_saved_files_not_published", defaultMessage: "Your text was saved, but the file changes weren't, so nothing was published" })
          : formatMessage({ id: "composer.toast.text_saved_files_not", defaultMessage: "Your text was saved, but the file changes weren't" })
        : publishing
          ? formatMessage({ id: "composer.toast.text_saved_schedule_not_published", defaultMessage: "Your text was saved, but the schedule wasn't, so nothing was published" })
          : formatMessage({ id: "composer.toast.text_saved_schedule_not", defaultMessage: "Your text was saved, but the schedule wasn't" })
      : publishing
        ? formatMessage({ id: "composer.toast.publish_save_failed", defaultMessage: "Your edits weren't saved, so nothing was published" })
        : undefined
    if (isLimitError(cause) || isXReauthError(cause)) {
      if (title) toast.error(title)
      return
    }
    if (toastReconnectRequired(cause, formatMessage, title)) return
    if (title) showSaveError(cause, title, title, !!partial)
    else showSaveError(cause, formatMessage({ id: "composer.toast.save_schedule_failed", defaultMessage: "Failed to save schedule" }))
  }

  const handleSaveSchedule = async () => {
    if (!initialPost) return
    const validIds = prepareScheduleSubmission(true, () => void handleSaveSchedule())
    if (!validIds) return

    setIsSubmittingSchedule(true)
    try {
      const { addedCount, writeConnectionIds, isFirstSchedule, changedAnything } = await saveEditedPost(
        initialPost.id,
        validIds,
      )
      const title = scheduleTitle(
        isFirstSchedule ? validIds : writeConnectionIds,
        isFirstSchedule && addedCount > 0 ? "create" : changedAnything ? "update" : "saved",
        addedCount,
      )
      if (!suppressScheduleToast) {
        toast.success(title, scheduledFor(writeConnectionIds))
      }
      resetState()
      onOpenChange(false)
      onPostCreated(initialPost.id)
      onScheduledChange?.(initialPost.id, { title })
    } catch (err) {
      // A 409 from the delivery plan says which delivery refused and why
      // (already live, parts already posted) — that sentence is the whole
      // value of the error. A copy or delivery changed in another tab offers
      // Reload; a broken server says the text is still here.
      reportSaveFailure(err)
    } finally {
      setIsSubmittingSchedule(false)
    }
  }

  return {
    prepareScheduleSubmission, handleCreateAndSchedule, persistEditedScheduleRows,
    saveEditedPost, reportSaveFailure, handleSaveSchedule, applyPendingRepeat,
  }
}
