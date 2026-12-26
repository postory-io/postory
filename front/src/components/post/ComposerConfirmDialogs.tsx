"use client"

import { Loader2 } from "lucide-react"
import { useIntl } from "react-intl"
import { Button } from "@/components/ui/button"
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogDescription,
} from "@/components/ui/alert-dialog"
import { PublishCostLine } from "@/components/post/PublishCostText"
import { XLinkBlockedDialog } from "@/components/post/XLinkBlockedDialog"
import { DeliveryPlanConfirmDialog } from "@/components/post/DeliveryPlanConfirmDialog"
import { TikTokDeclaration } from "@/components/post/TikTokDeclaration"
import { isBranded } from "@/components/post/tiktokAccount"
import { ArchiveScheduleWarning } from "@/components/post/ScheduleWarningDialogs"
import { isQueuedDelivery } from "@/components/post/composerScheduleDiff"
import type { ComposerView } from "@/components/post/composerContext"
import { containsLink } from "@/lib/xLinks"
import { publicationCost } from "@/lib/publicationCost"
import { platformName, accountLabel } from "@/lib/platformNames"
import { CancelScheduleDialog } from "@/components/calendar/cards/useCancelSchedule"
import type { ScheduledPost } from "@/types/scheduled-post"

/** Rows that keep a post out of Drafts when one delivery is cancelled (the server's `_has_active_or_published`; a superseded row is a failed one there). */
const KEEPS_POST = ["pending", "reminded", "publishing", "failed", "published", "superseded"]

/** No other delivery of the post is going out or out: cancelling `id` sends the post to Drafts. */
function isLastLiveRow(rows: ScheduledPost[], id: string): boolean {
  return !rows.some((row) => row.id !== id && KEEPS_POST.includes(row.status))
}

/** Every other delivery of the post already went out: cancelling `id` leaves it Published. */
function othersAllPosted(rows: ScheduledPost[], id: string): boolean {
  const others = rows.filter((row) => row.id !== id && KEEPS_POST.includes(row.status))
  return others.length > 0 && others.every((row) => row.status === "published" || row.status === "superseded")
}

export function ComposerConfirmDialogs({ c }: { c: ComposerView }) {
  const {
    connectors, isEditMode, isDiscarding, isCancelConfirmOpen, setIsCancelConfirmOpen,
    xLinkBlockOpen, setXLinkBlockOpen, isPublishConfirmOpen, setIsPublishConfirmOpen,
    selectedPublishAccounts, versionedCopyIds, existingRows,
    rowActionPending, setRowActionPending, isRowActionLoading, rowActionScheduledPost,
    rowActionIsReminder, rowActionLiveParts, rowActionTotalParts, showArchiveWarning,
    setShowArchiveWarning, isArchiveConfirmOpen, setIsArchiveConfirmOpen, isArchiveLoading,
    mediaIsUploading, mediaHasUploadErrors, deliveryMediaReady, handleConfirmDelivery,
    handleRowConfirm, handleArchiveAndCancel, handleConfirmSimpleArchive, hasMedia,
    confirmCancelCreate, selectedConnector, convertLinkToThread,
    isBusy, cancelPublishConfirm, cancelSchedule, hasPendingEdits, conflictingScheduleRows, rowActionHandle,
    scheduleDisabled, primaryButton,
  } = c
  const intl = useIntl()
  const t = (id: string, defaultMessage: string, values?: Record<string, string | number>) =>
    intl.formatMessage({ id, defaultMessage }, values)
  const accountFallback = t("schedule_section.account_fallback", "Channel")
  const unsavedNote = hasPendingEdits ? t("composer.confirm.unsaved_edits_lost", "Your unsaved edits will be lost.") : null
  const publishingCount = Object.values(existingRows).filter((row) => row.status === "publishing").length
  // A row's Publish now over unsaved edits saves them first when Update could;
  // when it can't, Publish Now is off — it would send the
  // saved version and drop the edits — and the confirm says what to fix, or
  // Save text only (it keeps text and media).
  const publishOverEdits = rowActionPending?.type === "publish" && hasPendingEdits
  const publishSavesEdits = publishOverEdits && isEditMode && !scheduleDisabled
  const publishBlockedByEdits = publishOverEdits && !publishSavesEdits
  const blockedReason = primaryButton.reason
    ? /[.!?…]$/.test(primaryButton.reason) ? primaryButton.reason : `${primaryButton.reason}.`
    : null
  const publishEditsNote = !publishOverEdits
    ? null
    : publishSavesEdits
      ? t("composer.confirm.publish_saves_edits", "Your unsaved edits will be saved first.")
      : blockedReason
        ? t("composer.confirm.publish_blocked_by_edits", "Your unsaved edits can't be saved yet. {reason} Fix it first, or use Save text only.", { reason: blockedReason })
        : t("composer.confirm.publish_blocked_by_edits_no_reason", "Your unsaved edits can't be saved yet. Fix them first, or use Save text only.")
  // One channel's Cancel (not an untick, which keeps the composer's own plan):
  // names the channel, and says when it is the last one going out.
  const rowCancel = rowActionPending?.type === "cancel" && !rowActionPending.leaving
    && rowActionScheduledPost?.status !== "publishing"
    && Object.values(existingRows).some((row) => row.id === rowActionPending.id)
  const rowNetwork = platformName(rowActionScheduledPost?.socialConnectionPlatform, accountFallback)
  const rowIsLast = rowCancel && !!rowActionPending
    && isLastLiveRow([...Object.values(existingRows), ...conflictingScheduleRows], rowActionPending.id)
  const rowLeavesPosted = rowCancel && !!rowActionPending
    && othersAllPosted([...Object.values(existingRows), ...conflictingScheduleRows], rowActionPending.id)
  // Explicit Publish now adopts current pricing, even on a legacy automatic row.
  const rowPublishPrice = c.xLinkPrice.price && rowActionScheduledPost
    ? publicationCost(c.xLinkPrice.price, [{
        platform: rowActionScheduledPost.socialConnectionPlatform,
        parts: c.effectivePartsFor(rowActionScheduledPost.socialConnectionId).map((part) => part.content),
        isReply: !!c.initialPost?.replyTo,
      }])
    : null
  return (
    <>
      <DeliveryPlanConfirmDialog
        open={isPublishConfirmOpen}
        busy={isBusy}
        immediateTargets={(selectedPublishAccounts.size ? [...selectedPublishAccounts] : selectedConnector ? [selectedConnector.id] : []).flatMap((id) => {
          const connector = connectors.find((item) => item.id === id)
          return connector
            ? [{
                id,
                platform: connector.platform,
                parts: c.effectivePartsFor(id).map((part) => part.content),
                isReply: !!c.initialPost?.replyTo,
                replacesSchedule: isQueuedDelivery(existingRows[id]?.status),
                branded: isBranded(c.settingsForConnection(id).networkSettings),
                again: c.channelGoesAgain(id) && c.channelStateOf(connector) !== "deleted",
                username: connector.platform_username ?? null,
                name: connector.platform_display_name ?? accountFallback,
                // An account's own version may live in partsOverrides alone (a
                // thread or a Studio card's per-account parts): read the union.
                detail: versionedCopyIds.has(id)
                  ? t("composer.confirm.customized", "Customized")
                  : t("composer.confirm.original_copy", "Shared text"),
              }]
            : []
        })}
        fallbackTargetLabel={selectedConnector ? accountLabel(selectedConnector) : undefined}
        onOpenChange={(next) => {
          setIsPublishConfirmOpen(next)
          if (!next) cancelPublishConfirm()
        }}
        onConfirm={handleConfirmDelivery}
      />

      {/* Unsaved create/edit confirmation. */}
      <AlertDialog open={isCancelConfirmOpen} onOpenChange={setIsCancelConfirmOpen}>
        <AlertDialogContent>
          <AlertDialogTitle>
            {isEditMode
              ? t("composer.confirm.discard_changes_title", "Discard changes?")
              : t("composer.confirm.discard_post_title", "Discard post?")}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {isEditMode
              ? t("composer.confirm.discard_changes_desc", "Your unsaved changes will be lost. The saved post will stay unchanged.")
              : hasMedia
                ? t("composer.confirm.discard_post_media_desc", "Your unsaved post and uploaded media will be discarded.")
                : t("composer.confirm.discard_post_desc", "Your unsaved post will be discarded.")}
          </AlertDialogDescription>
          <AlertDialogFooter>
            {/* AlertDialogCancel, not a plain Button: Radix focuses an alert's
                Cancel on open and nothing else, so with a Button focus stayed
                on the composer's X behind the alert. It closes
                through onOpenChange, which is setIsCancelConfirmOpen. */}
            <AlertDialogCancel disabled={isDiscarding}>
              {t("composer.confirm.keep_editing", "Keep editing")}
            </AlertDialogCancel>
            <Button
              variant="destructive"
              onClick={confirmCancelCreate}
              disabled={isDiscarding}
            >
              {isDiscarding && <Loader2 className="size-4 animate-spin mr-1.5" />}
              {isEditMode
                ? t("composer.confirm.discard_changes", "Discard changes")
                : t("composer.confirm.discard_post", "Discard post")}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* Per-row action confirmation (publish now / cancel / delete) */}
      <AlertDialog
        open={!!rowActionPending}
        onOpenChange={(o) => {
          if (!o) setRowActionPending(null)
        }}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {rowActionPending?.type === "publish" &&
                (rowActionIsReminder
                  ? t("composer.confirm.publish_for_me_title", "Publish this for me now?")
                  : t("calendar.post_actions.publish_now_title", "Publish now?"))}
              {rowActionPending?.type === "markPublished" &&
                t("calendar.post_actions.mark_published_title", "Mark as published?")}
              {rowActionPending?.type === "skip" && t("calendar.post_actions.skip_title", "Skip this reminder?")}
              {rowActionPending?.type === "detach" &&
                t("composer.confirm.detach_title", "Drop this delivery from the plan?")}
              {rowActionPending?.type === "cancel" &&
                (rowActionScheduledPost?.status === "publishing"
                  ? t("composer.confirm.request_cancel_title", "Request cancellation?")
                  : rowActionHandle
                    ? t("composer.confirm.cancel_row_title", "Cancel the delivery to {handle} on {network}?", { handle: rowActionHandle, network: rowNetwork })
                    : t("calendar.post_actions.cancel_on_title", "Cancel the delivery on {network}?", { network: rowNetwork }))}
              {rowActionPending?.type === "delete" &&
                t("composer.confirm.remove_title", "Remove this scheduled post?")}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {rowActionPending?.type === "publish" &&
                (mediaIsUploading
                  ? t("composer.confirm.media_uploading_desc", "Media is still uploading. Publishing will be available when it finishes.")
                  : mediaHasUploadErrors
                    ? t("composer.confirm.media_failed_desc", "Retry or remove failed media before publishing.")
                    : [rowActionIsReminder
                      ? t("composer.confirm.publish_for_me_desc", "Postory will publish this reminder for you now.")
                      : t("calendar.post_actions.publish_now_desc", "This will publish the post immediately instead of at the scheduled time."),
                    publishEditsNote].filter(Boolean).join(" "))}
              {rowActionPending?.type === "markPublished" &&
                t("composer.confirm.mark_published_desc", "Records that you posted this yourself. Nothing is sent to the platform.")}
              {rowActionPending?.type === "skip" &&
                t("composer.confirm.skip_desc", "We'll record this reminder as skipped. Nothing is published.")}
              {rowActionPending?.type === "detach" &&
                t(
                  "composer.confirm.detach_desc",
                  "{live} of {total} parts are already live on the platform. Saving without this delivery deletes the record of them — the live parts stay up.",
                  { live: rowActionLiveParts, total: rowActionTotalParts },
                )}
              {rowActionPending?.type === "cancel" &&
                (rowActionScheduledPost?.status === "publishing"
                  ? t("composer.confirm.request_cancel_desc", "Publishing has already started. We'll record your request, but the post may still go live on the platform.")
                  : rowCancel
                    ? rowIsLast
                      ? [t("composer.confirm.cancel_last_desc", "This is the last scheduled channel, so the post moves to Drafts."), unsavedNote].filter(Boolean).join(" ")
                      : rowLeavesPosted
                        ? t("composer.confirm.cancel_others_posted_desc", "The other channels already posted, so the post moves to Published.")
                        : t("composer.confirm.cancel_others_stay_desc", "Other channels stay scheduled.")
                  // An AI app's approved row is cancelled back to Drafts
                  // (`returnToDraft`), so it is not kept marked.
                  : rowActionScheduledPost?.approvedDelivery
                    ? t("schedule_row.cancel_send_body", "Nothing will be published to this channel. If no other send of this post is queued or already out, the post goes back to Drafts.")
                    : t("composer.confirm.cancel_desc", "It won't be published at the scheduled time. The post stays on your calendar marked “cancelled” so you can remove or reschedule it whenever you like."))}
              {rowActionPending?.type === "delete" &&
                (rowActionLiveParts > 0
                  ? t(
                      "composer.confirm.remove_live_desc",
                      "{live} of {total} parts are already live on the platform. Removing this entry deletes the record of them — the live parts stay up.",
                      { live: rowActionLiveParts, total: rowActionTotalParts },
                    )
                  : t("composer.confirm.remove_desc", "This will permanently remove this scheduled entry. The original post will remain in your drafts."))}
            </AlertDialogDescription>
            {rowActionPending?.type === "publish" && rowPublishPrice !== null && <PublishCostLine total={rowPublishPrice} />}
            {rowActionPending?.type === "publish" && rowActionScheduledPost?.socialConnectionPlatform === "tiktok" && (
              <TikTokDeclaration branded={isBranded(c.settingsForConnection(rowActionScheduledPost.socialConnectionId).networkSettings)} />
            )}
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={isRowActionLoading}>{t("schedule_row.keep", "Keep it")}</AlertDialogCancel>
            <AlertDialogAction
              onClick={(e) => {
                e.preventDefault()
                handleRowConfirm({ saveEdits: publishSavesEdits })
              }}
              disabled={
                isRowActionLoading ||
                publishBlockedByEdits ||
                (rowActionPending?.type === "publish" && !c.xLinkPrice.price) ||
                (rowActionPending?.type === "publish" && !deliveryMediaReady)
              }
              className={
                rowActionPending?.type === "publish" ||
                rowActionPending?.type === "markPublished"
                  ? undefined
                  : "bg-destructive text-white hover:bg-destructive/90"
              }
            >
              {isRowActionLoading && <Loader2 className="size-4 animate-spin mr-1.5" />}
              {rowActionPending?.type === "publish" &&
                (rowActionIsReminder
                  ? t("composer.confirm.publish_for_me", "Publish for me")
                  : t("composer.confirm.publish_now", "Publish now"))}
              {rowActionPending?.type === "markPublished" && t("composer.confirm.mark_published", "Mark published")}
              {rowActionPending?.type === "skip" && t("schedule_row.skip_reminder", "Skip reminder")}
              {rowActionPending?.type === "detach" && t("composer.confirm.drop_delivery", "Drop delivery")}
              {rowActionPending?.type === "cancel" &&
                (rowActionScheduledPost?.status === "publishing"
                  ? t("composer.confirm.request_cancel", "Request Cancellation")
                  : t("composer.confirm.cancel_delivery", "Cancel delivery"))}
              {rowActionPending?.type === "delete" && t("schedule_row.remove", "Remove")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      {/* "Cancel schedule": the split menu's and the date popover's, the calendar's own confirm. */}
      <CancelScheduleDialog cancel={cancelSchedule} note={unsavedNote} />

      {/* Simple confirm for archive when no active schedules (edit mode trash) */}
      <AlertDialog open={isArchiveConfirmOpen} onOpenChange={setIsArchiveConfirmOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{t("composer.confirm.archive_title", "Move to archive?")}</AlertDialogTitle>
            <AlertDialogDescription>
              {t("composer.confirm.archive_desc", "This post will be moved to your Archive. You can find and restore it later from the Archive tab.")}
              {unsavedNote ? ` ${unsavedNote}` : ""}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel disabled={isArchiveLoading}>{t("common.cancel", "Cancel")}</AlertDialogCancel>
            <AlertDialogAction
              onClick={(e) => {
                e.preventDefault()
                handleConfirmSimpleArchive()
              }}
              disabled={isArchiveLoading}
              variant="danger"
            >
              {isArchiveLoading && <Loader2 className="size-4 animate-spin mr-1.5" />}
              {t("composer.confirm.archive", "Archive")}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <ArchiveScheduleWarning
        open={showArchiveWarning}
        onOpenChange={setShowArchiveWarning}
        scheduledCount={
          Object.values(existingRows).filter(
            (r) =>
              r.status === "pending" ||
              r.status === "publishing" ||
              r.status === "reminded"
          ).length
        }
        publishingCount={publishingCount}
        // One really on its way out keeps the post, and the edits, open here; one waiting for a retry stops at once.
        note={hasPendingEdits && publishingCount > 0
          ? t("composer.confirm.unsaved_edits_lost_if_archived", "If the post is archived, your unsaved edits will be lost.")
          : unsavedNote}
        onArchiveAndCancel={handleArchiveAndCancel}
        isLoading={isArchiveLoading}
      />

      <XLinkBlockedDialog
        open={xLinkBlockOpen}
        onOpenChange={setXLinkBlockOpen}
        pricing={c.xLinkPrice}
        onKeepLink={c.xLinkPrice.acknowledge}
        onMoveLinkToReply={
          c.xLinkPrice.eligibleCount > 0
            ? () => convertLinkToThread(containsLink(c.newPostContent) ? "shared" : c.xLinkPrice.eligibleIds[0])
            : undefined
        }
      />
    </>
  )
}
