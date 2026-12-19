import { useIntl } from "react-intl"
import { toast } from "sonner"
import { apiErrorMessage } from "@/components/post/composerApiMessage"
import { isApprovedFrozen } from "@/lib/approvedDelivery"
import { platformName } from "@/lib/platformNames"
import { isLimitError, isXReauthError } from "@/services/api"
import {
  cancelDelivery,
  cancelScheduledPost,
  deleteScheduledPost,
  publishNow,
  updateScheduledPost,
} from "@/services/scheduled-posts"
import type { ComposerPublishStage } from "@/components/post/composerContext"
import type { ScheduledPost } from "@/types/scheduled-post"

export function useComposerRowActions(ctx: ComposerPublishStage) {
  const {
    onOpenChange, onPostCreated, onScheduledChange, setHasPendingEdits, setSelectedScheduleAccounts,
    setSchedules, existingRows, setExistingRows, conflictingScheduleRows,
    setConflictingScheduleRows, rowActionPending, setRowActionPending, setIsRowActionLoading,
    rowActionHandle, resetState, ensureDeliveryMediaReady, setMembershipEdited,
    initialPost, prepareScheduleSubmission, saveEditedPost, reportSaveFailure,
  } = ctx
  const intl = useIntl()

  /**
   * Drop the rows the server no longer has. A cancel with `returnToDraft` that
   * takes the post back to Drafts deletes every schedule row of it — the
   * cancelled one and any settled sibling the composer still holds — so a
   * later save must not name them. Read once after the cancel; a failed read
   * keeps the local state as it is (the cancelled row is removed anyway).
   */
  const pruneRowsGoneFromServer = (rowsLeft: ScheduledPost[] | null): number | null => {
    if (!rowsLeft) return null
    const kept = new Set(rowsLeft.map((row) => row.id))
    const gone = Object.entries(existingRows)
      .filter(([, row]) => !kept.has(row.id))
      .map(([connId]) => connId)
    if (gone.length === 0) return kept.size
    setExistingRows((prev) => {
      const next = { ...prev }
      for (const connId of gone) delete next[connId]
      return next
    })
    setSelectedScheduleAccounts((prev) => {
      const next = new Set(prev)
      for (const connId of gone) next.delete(connId)
      return next
    })
    setSchedules((prev) => {
      const next = { ...prev }
      for (const connId of gone) delete next[connId]
      return next
    })
    setConflictingScheduleRows((prev) => prev.filter((row) => kept.has(row.id)))
    return kept.size
  }

  /**
   * A confirmed cancel, delete or detach of a channel's delivery (or a Skip
   * that came from unticking it) takes the channel out of the post: unticked,
   * and the post's accounts changed by the user — so a save says so, and its
   * own version goes with an undo (useComposerChannels' membership watch).
   */
  const leavePost = (connId: string) => {
    setSelectedScheduleAccounts((prev) => {
      if (!prev.has(connId)) return prev
      const next = new Set(prev)
      next.delete(connId)
      return next
    })
    setMembershipEdited(true)
  }

  /* ─── Per-row management actions ─── */

  /**
   * `saveEdits`: the composer holds unsaved edits Update could save, so a
   * Publish now saves them first through Update's own save — its checks, the
   * deferred media removals and order, the edit-version guard — and publishes
   * only once it went through: what goes out is what the user sees.
   * A refused save publishes nothing and says why and what it saved.
   */
  const handleRowConfirm = async ({ saveEdits = false }: { saveEdits?: boolean } = {}) => {
    if (!rowActionPending) return
    if (rowActionPending.type === "publish" && (!ensureDeliveryMediaReady() || ctx.xLinkPrice.guard())) return
    const savePostId = rowActionPending.type === "publish" && saveEdits ? initialPost?.id ?? null : null
    const saveIds = savePostId ? prepareScheduleSubmission(true) : null
    if (savePostId && !saveIds) {
      // Its own toast said why; the confirm closes so it is readable.
      setRowActionPending(null)
      return
    }
    setIsRowActionLoading(true)
    try {
      if (rowActionPending.type === "publish") {
        if (savePostId && saveIds) {
          try {
            await saveEditedPost(savePostId, saveIds)
          } catch (err) {
            // Its toast says what was saved: nothing, or the text alone (the
            // composer stays open on it, a Discard keeps it).
            setRowActionPending(null)
            reportSaveFailure(err, true)
            return
          }
        }
        let published: Awaited<ReturnType<typeof publishNow>>
        try {
          published = await publishNow(rowActionPending.id)
        } catch (err) {
          if (!savePostId) throw err
          // The edits are saved: the post is the server's now, so the composer
          // closes on it rather than keep a plan a second save would repeat.
          // A plan limit or an X re-auth opened its own dialog: the toast only
          // says the edits were kept, never the refusal's raw body.
          const reason = isLimitError(err) || isXReauthError(err) ? "" : apiErrorMessage(err, "", intl)
          toast.error(
            intl.formatMessage({ id: "composer.toast.saved_publish_failed", defaultMessage: "Edits saved, but publishing failed" }),
            reason ? { description: reason } : undefined,
          )
          setRowActionPending(null)
          onScheduledChange?.()
          onPostCreated(savePostId)
          resetState()
          onOpenChange(false)
          return
        }
        // Publishing has been ACCEPTED, not finished — the worker still has to
        // reach the platform, and it can fail. Claiming "Post published!" here
        // is how a user ended up believing a post went out that never did; the
        // page shows the row's real outcome.
        toast.success(rowActionHandle
          ? intl.formatMessage({ id: "composer.toast.publishing_to", defaultMessage: "Publishing to {handle}…" }, { handle: rowActionHandle })
          : intl.formatMessage({ id: "composer.toast.publishing", defaultMessage: "Publishing…" }))
        setRowActionPending(null)
        onScheduledChange?.()
        // Report the published post's id to the caller (publish-now used to
        // report no id).
        onPostCreated(published.postId)
        resetState()
        onOpenChange(false)
      } else if (
        rowActionPending.type === "markPublished" ||
        rowActionPending.type === "skip"
      ) {
        // Reminder bookkeeping: the user posted it by hand, or let it go. Both
        // are recorded on the row, nothing is sent to the platform.
        const nextStatus = rowActionPending.type === "markPublished" ? "published" : "skipped"
        const updated = await updateScheduledPost(rowActionPending.id, { status: nextStatus })
        toast.success(nextStatus === "published"
          ? intl.formatMessage({ id: "calendar.post_actions.marked_published", defaultMessage: "Marked as published" })
          : intl.formatMessage({ id: "calendar.post_actions.reminder_skipped", defaultMessage: "Reminder skipped" }))
        const connId = Object.entries(existingRows).find(
          ([, row]) => row.id === rowActionPending.id,
        )?.[0]
        if (connId) {
          setExistingRows((prev) => ({ ...prev, [connId]: updated }))
          // Skipped by unticking the channel: it leaves the post like any
          // other channel the user takes out (its version goes, with an undo).
          if (rowActionPending.type === "skip" && rowActionPending.leaving) leavePost(connId)
        }
        setRowActionPending(null)
        onScheduledChange?.()
      } else if (rowActionPending.type === "detach") {
        // No API call: the row leaves the plan on the next save, which is when
        // the backend gets its say about the parts already live.
        const connId = Object.entries(existingRows).find(
          ([, row]) => row.id === rowActionPending.id,
        )?.[0]
        if (connId) {
          setHasPendingEdits(true)
          leavePost(connId)
        }
        setRowActionPending(null)
      } else if (rowActionPending.type === "cancel") {
        // Cancel: stay open. This row's status flips to "cancelled" (kept in DB
        // for calendar history as a "cancelled" delivery). We also deselect it
        // locally and remove from existingRows/schedules so:
        //  - the checkbox becomes unchecked and its time inputs collapse
        //  - if it was the last active schedule, hasExistingSchedule becomes false
        //    and the bottom bar can show the clickable event date + "Save as Draft"
        //    (user can persist content/eventDate without any ScheduledPost rows)
        //  - the row disappears from the "Publish schedule" list (no stale
        //    cancelled rows cluttering the active controls)
        // This unifies the outcome whether the cancel was triggered by the Ban
        // icon or by unchecking the checkbox for a scheduled account (see the
        // early return guard in toggleScheduleAccount).
        const cancelledId = rowActionPending.id
        const conflictingRow = conflictingScheduleRows.find((row) => row.id === cancelledId)
        const cancelledConnId = Object.entries(existingRows).find(
          ([, row]) => row.id === cancelledId,
        )?.[0]
        // Back to Drafts once nothing else of the post is queued or out: the
        // row's own Cancel (cancelling the last channel left a
        // "scheduled" post whose rows were all cancelled), and an AI app's
        // approved row however it is cancelled, like the planner's "Cancel
        // send". The last channel's Cancel closes the composer
        // on the draft; an approved row unticked keeps it open and the rows the
        // server dropped leave the schedule list. An untick of a normal row
        // keeps the composer's plan (the user may tick another channel).
        const cancelledRow = conflictingRow
          ?? (cancelledConnId ? existingRows[cancelledConnId] : undefined)
        const frozen = !!cancelledRow && isApprovedFrozen(cancelledRow)
        const toDrafts = frozen || (!rowActionPending.leaving && !conflictingRow)
        // The calendar card's Cancel on {network} is the same call (`cancelDelivery`).
        const cancellation = toDrafts && cancelledRow
          ? await cancelDelivery(cancelledId, cancelledRow.postId)
          : { ...(await cancelScheduledPost(cancelledId)), rowsLeft: null }
        if (cancellation.outcome === "requested") {
          toast.warning(intl.formatMessage({ id: "posts.card.cancel_requested", defaultMessage: "Cancellation requested" }), {
            description: intl.formatMessage({ id: "composer.toast.cancel_requested_desc", defaultMessage: "Publishing is already in progress, so the post may still go live." }),
          })
          if (cancelledConnId) {
            setExistingRows((prev) => ({
              ...prev,
              [cancelledConnId]: cancellation.scheduledPost,
            }))
          }
          if (conflictingRow) {
            setConflictingScheduleRows((previous) => previous.map((row) =>
              row.id === cancelledId ? cancellation.scheduledPost : row,
            ))
          }
          setRowActionPending(null)
          onScheduledChange?.()
          return
        }

        const rowsLeft = pruneRowsGoneFromServer(cancellation.rowsLeft)
        // One delivery stopped: name its network.
        const cancelledNetwork = platformName(
          cancelledRow?.socialConnectionPlatform,
          intl.formatMessage({ id: "schedule_section.account_fallback", defaultMessage: "Channel" }),
        )
        if (rowsLeft === 0 && !rowActionPending.leaving && !conflictingRow && cancelledRow) {
          // The last channel: the post is a draft now, at the same time.
          toast.success(intl.formatMessage({ id: "calendar.post_actions.cancelled_on_to_drafts", defaultMessage: "Cancelled on {network} — moved to Drafts" }, { network: cancelledNetwork }))
          setRowActionPending(null)
          onScheduledChange?.(cancelledRow.postId)
          resetState()
          onOpenChange(false)
          return
        }
        toast.success(intl.formatMessage({ id: "calendar.post_actions.cancelled_on", defaultMessage: "Cancelled on {network}" }, { network: cancelledNetwork }))
        if (conflictingRow) {
          setConflictingScheduleRows((previous) =>
            previous.filter((row) => row.id !== cancelledId),
          )
          setRowActionPending(null)
          onScheduledChange?.()
          return
        }
        if (cancelledConnId) {
          setExistingRows((prev) => {
            const next = { ...prev }
            delete next[cancelledConnId]
            return next
          })
          leavePost(cancelledConnId)
          setSchedules((prev) => {
            const next = { ...prev }
            delete next[cancelledConnId]
            return next
          })
        }
        setRowActionPending(null)
        onScheduledChange?.()
      } else {
        // Remove: stay open so the user can keep editing other rows.
        const removedId = rowActionPending.id
        await deleteScheduledPost(removedId)
        toast.success(intl.formatMessage({ id: "composer.toast.scheduled_post_removed", defaultMessage: "Scheduled post removed" }))
        const removedConnId = Object.entries(existingRows).find(
          ([, row]) => row.id === removedId,
        )?.[0]
        if (removedConnId) {
          setExistingRows((prev) => {
            const next = { ...prev }
            delete next[removedConnId]
            return next
          })
          leavePost(removedConnId)
          setSchedules((prev) => {
            const next = { ...prev }
            delete next[removedConnId]
            return next
          })
        }
        setRowActionPending(null)
        onScheduledChange?.()
      }
    } catch (err) {
      // A 409 here is the backend explaining WHY (needs reconnect, parts already
      // live). `message` is prefixed for error tracking — show `detail`. The
      // row's confirm closes so the toast is readable over the composer.
      setRowActionPending(null)
      // A plan limit or an X re-auth opened its own dialog, which says it.
      if (isLimitError(err) || isXReauthError(err)) return
      toast.error(apiErrorMessage(err, intl.formatMessage({ id: "composer.toast.action_failed", defaultMessage: "Action failed" }), intl))
    } finally {
      setIsRowActionLoading(false)
    }
  }

  return {
    handleRowConfirm,
  }
}
