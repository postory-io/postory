"use client"

import { useState } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import { PlatformAvatar } from "@/components/ui/platform-avatar"
import { cn } from "@/lib/utils"
import { approvedSendAhead, deliveryPartCount, isApprovedFrozen } from "@/lib/approvedDelivery"
import { ApprovedDeliveryNotice } from "@/components/post/ApprovedDeliveryNotice"
import { rowShownAt } from "@/lib/calendarTimelineItems"
import { resolvePostStatus } from "@/lib/postStatusStyle"
import {
  deleteScheduledPost,
  updateScheduledPost,
} from "@/services/scheduled-posts"
import type { ConnectorResponse } from "@/types/connector"
import type { Post } from "@/types/post"
import type { ScheduledPost } from "@/types/scheduled-post"

import { scheduledFailureMessage, stoppedPartwayMessage } from "./publishFailureMessage"
import { partCountFor, rowHoldReason } from "./scheduleRowInsight"
import { commentAtMessage, deliveryStageMessage, nextPartAtMessage } from "./publishing/threadWait"
import { apiErrorText } from "@/lib/apiErrorText"
import { ApiError } from "@/services/apiError"
import { Hint } from "@/components/ui/tooltip"
import { cloudLines } from "@/lib/cloudLines"

interface ScheduleRowChipProps {
  row: ScheduledPost
  /** The parent post — used to count this account's parts. */
  post?: Post
  /** The connection this row delivers to, when we know it. */
  connector?: ConnectorResponse
  /**
   * The parent post is archived: the row is history. It still says what
   * happened and why, but no action may touch it — PATCH scheduledAt re-arms a
   * failed row to `pending` without looking at the post's status, and the
   * scheduler would then deliver an archived post.
   */
  isHistory?: boolean
  /** Opens the composer on this account's delivery. */
  onOpen: () => void
  /** Reload the page's posts + rows after a row action. */
  onUpdated: () => void
  /** The card's own primary is Retry: the row keeps Remove only. */
  hideRetry?: boolean
}

/** Retry a failed delivery a minute out, so the worker picks it up right away. */
const RETRY_DELAY_MS = 60_000

const ACTION_CLASS =
  // ≥32px tall, 44px on touch: Retry and Remove sit side by side on a phone.
  "inline-flex min-h-8 items-center rounded-xl border border-border bg-background px-2.5 text-xs text-foreground transition-colors hover:bg-muted disabled:opacity-50 pointer-coarse:min-h-11"

/**
 * One delivery of one post to one account: the status chip plus, when the row
 * needs the user, a compact second line that says why and what to do — the
 * failure reason, a dead/paused connection, thread parts already posted, and
 * the reminder-mode close-out actions.
 */
export function ScheduleRowChip({
  row,
  post,
  connector,
  isHistory = false,
  onOpen,
  onUpdated,
  hideRetry = false,
}: ScheduleRowChipProps) {
  const intl = useIntl()
  const [isBusy, setIsBusy] = useState(false)
  const [confirmRemove, setConfirmRemove] = useState(false)
  const [confirmCancelSend, setConfirmCancelSend] = useState(false)

  const st = resolvePostStatus(row.status, undefined, row.mode, row.failureCode)
  const StatusIcon = st.Icon
  const rawLabel = row.status === "published" && row.tiktokInbox ? intl.formatMessage({ id: "tiktok.review.done_inbox", defaultMessage: "Sent to your TikTok inbox" }) : intl.formatMessage({ id: st.labelKey, defaultMessage: st.defaultLabel })
  const statusLabel = rawLabel.charAt(0).toUpperCase() + rawLabel.slice(1)

  const isFailed = row.status === "failed"
  // Actions only on a card that is still a queue. On an archived post the same
  // rows are history: the reason and the part count stay, the buttons go.
  const showFailureActions = isFailed && !isHistory
  const isReminderRow =
    !isHistory &&
    row.mode === "reminder" &&
    (row.status === "pending" || row.status === "reminded")
  const hold = rowHoldReason(connector)
  const holdLabel =
    hold?.kind === "reconnect"
      ? intl.formatMessage({ id: "schedule_row.hold.reconnect", defaultMessage: "Needs reconnect" })
      : hold?.kind === "suspended"
        ? intl.formatMessage({ id: "schedule_row.hold.suspended", defaultMessage: "Held · channel paused" })
        : cloudLines.rowHoldPlanPaused?.(intl.formatMessage)
          ?? intl.formatMessage({ id: "schedule_row.hold.suspended", defaultMessage: "Held · channel paused" })
  const showHold =
    hold != null &&
    !isHistory &&
    (row.status === "pending" || row.status === "reminded" || isFailed)
  const partsPosted = row.publishedPartCount > 0 && isFailed
  // A published row with a code: its chain stopped part-way (the rest refused).
  const stopped = stoppedPartwayMessage(row, intl.formatMessage)
  // An AI-app row is frozen: the worker sends the copy the app scheduled, and
  // the AI app's own later edits do not change it. The owner's edit in Postory
  // (the composer's save, a media change) releases the freeze and its edit goes
  // out instead (`delivery_rearm.release_for_owner_edit`). "Cancel
  // send" stops it outright — and takes the post back to Drafts once nothing
  // else of it is queued or out (`return_to_draft`), so a post
  // whose approved sends were all cancelled no longer sits in Scheduled looking
  // queued.
  const isFrozen = isApprovedFrozen(row)
  // Only while the approved send is still ahead: a cancelled, skipped or
  // published row's chip already says what happened.
  const showApproved = isFrozen && !isHistory && approvedSendAhead(row.status)
  const canCancelSend =
    showApproved && (row.status === "pending" || row.status === "reminded")
  // Those live parts are the only thing recording what went out, so
  // DELETE /scheduled-posts/{id} refuses the row (409) and says to cancel it
  // instead. Offering Remove here could therefore only ever end in an error —
  // under a confirm that promised the opposite. Offer the action that works.
  const holdsPublishedParts = partsPosted
  // A frozen row's part count is the APPROVED one — the draft may have gained
  // or lost parts since, and none of that is going out.
  const totalParts = isFrozen
    ? deliveryPartCount(row)
    : post
      ? partCountFor(post, row.socialConnectionId, row.socialConnectionPlatform)
      : row.postParts.length

  const run = async (action: () => Promise<unknown>, failureMessage: string) => {
    if (isBusy) return
    setIsBusy(true)
    try {
      await action()
      onUpdated()
    } catch (err) {
      toast.error(failureMessage, {
        description: apiErrorText(err, intl),
      })
      // A later delivery replaced this failed row since the card loaded: the
      // server now shows it as "Posted later", so reload the card and its stale
      // Retry goes.
      if (err instanceof ApiError && err.code === "delivery_superseded") onUpdated()
    } finally {
      setIsBusy(false)
    }
  }

  const retry = () =>
    run(
      () =>
        updateScheduledPost(row.id, {
          scheduledAt: new Date(Date.now() + RETRY_DELAY_MS).toISOString(),
        }),
      intl.formatMessage({ id: "schedule_row.retry_error", defaultMessage: "Couldn’t retry that delivery" }),
    )

  const remove = () =>
    run(
      () => deleteScheduledPost(row.id),
      intl.formatMessage({ id: "schedule_row.remove_error", defaultMessage: "Couldn’t remove that delivery" }),
    )

  /** Stop the rest of a part-published thread without dropping its record. */
  const cancel = () =>
    run(
      () => updateScheduledPost(row.id, { status: "cancelled" }),
      intl.formatMessage({ id: "schedule_row.cancel_error", defaultMessage: "Couldn’t cancel that delivery" }),
    )

  const markPublished = () =>
    run(
      () => updateScheduledPost(row.id, { status: "published" }),
      intl.formatMessage({ id: "schedule_row.mark_published_error", defaultMessage: "Couldn’t update that reminder" }),
    )

  const skip = () =>
    run(
      () => updateScheduledPost(row.id, { status: "skipped" }),
      intl.formatMessage({ id: "schedule_row.skip_error", defaultMessage: "Couldn’t skip that reminder" }),
    )

  const cancelSend = () =>
    run(
      () => updateScheduledPost(row.id, { status: "cancelled", returnToDraft: true }),
      intl.formatMessage({
        id: "schedule_row.cancel_send_error",
        defaultMessage: "Couldn’t cancel that send",
      }),
    )

  // A stop asked for while it was already publishing says so; else an upload
  // the network takes over several runs says what it waits on now.
  const stageMessage = row.status !== "publishing"
    ? row.status === "published" && row.nextPart ? commentAtMessage(intl, row.nextPart) : null
    : row.cancelRequestedAt
      ? intl.formatMessage({ id: "schedule_row.cancellation_requested", defaultMessage: "Cancellation requested. Publishing was already in progress, so this post may still go live." })
      : row.nextPart
        ? nextPartAtMessage(intl, row.nextPart)
        : deliveryStageMessage(intl, row.deliveryStage, row.socialConnectionPlatform)
  const hasDetail = showHold || isFailed || isReminderRow || showApproved || stopped != null || stageMessage != null

  return (
    <div className="flex min-w-0 flex-col gap-1">
      <button
        type="button"
        onClick={onOpen}
        className={cn(
          "inline-flex min-h-8 max-w-full items-center gap-1.5 self-start rounded-xl border pl-1 pr-2.5 py-1 text-[11px] tabular-nums transition-colors hover:border-spot-text cursor-pointer pointer-coarse:min-h-11",
          st.badgeClass,
          st.borderClass,
        )}
      >
        <PlatformAvatar
          platform={row.socialConnectionPlatform}
          avatarUrl={row.socialConnectionAvatarUrl}
          username={row.socialConnectionUsername ?? ""}
          displayName={row.socialConnectionDisplayName}
          size={18}
        />
        <StatusIcon className={cn("size-3 shrink-0", st.iconClass, st.spin && "animate-spin")} />
        <span className="text-ink">{statusLabel}</span>
        <span className="opacity-60">·</span>
        <span>
          {intl.formatDate(new Date(rowShownAt(row)), { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })}
        </span>
      </button>

      {hasDetail && (
        <div className="flex min-w-0 flex-wrap items-center gap-1.5 pl-1">
          {stageMessage && (
            <span data-testid="schedule-chip-stage" className="text-[11px] text-muted-foreground">{stageMessage}</span>
          )}
          {showApproved && (
            // With the copy: the card above it shows the DRAFT, so this block is
            // the only place the user can read what will actually be sent.
            <ApprovedDeliveryNotice row={row} showCopy className="basis-full" />
          )}

          {canCancelSend && (
            <button
              type="button"
              onClick={() => setConfirmCancelSend(true)}
              disabled={isBusy}
              className={ACTION_CLASS}
            >
              {intl.formatMessage({
                id: "schedule_row.cancel_send",
                defaultMessage: "Cancel send",
              })}
            </button>
          )}

          {showHold && hold && (
            hold.href ? (
              <a
                href={hold.href}
                className="inline-flex min-h-8 items-center rounded-xl border border-wait/50 bg-wait/10 px-2.5 text-xs text-ink hover:underline pointer-coarse:min-h-11"
              >
                {holdLabel}
              </a>
            ) : (
              <span className="rounded-xl border border-wait/50 bg-wait/10 px-1.5 py-0.5 text-[11px] text-ink">
                {holdLabel}
              </span>
            )
          )}

          {partsPosted && (
            <span className="bg-muted px-1.5 py-0.5 text-[11px] text-muted-foreground">
              {intl.formatMessage(
                { id: "schedule_row.parts_posted", defaultMessage: "{posted} of {total} parts posted" },
                { posted: row.publishedPartCount, total: totalParts },
              )}
            </span>
          )}

          {isFailed && (
            <Hint content={scheduledFailureMessage(row.failureCode, row.mediaReason, intl.formatMessage)} clipped>
              <span className="min-w-0 max-w-[16rem] truncate text-[11px] text-muted-foreground">
                {scheduledFailureMessage(row.failureCode, row.mediaReason, intl.formatMessage)}
              </span>
            </Hint>
          )}

          {stopped && (
            <Hint content={stopped} clipped>
              <span className="min-w-0 max-w-[16rem] truncate text-[11px] text-muted-foreground">{stopped}</span>
            </Hint>
          )}

          {showFailureActions && (
            <>
              {!hideRetry && (
                <button type="button" onClick={retry} disabled={isBusy} className={ACTION_CLASS}>
                  {intl.formatMessage({ id: "schedule_row.retry", defaultMessage: "Retry" })}
                </button>
              )}
              <button
                type="button"
                onClick={() => setConfirmRemove(true)}
                disabled={isBusy}
                className={ACTION_CLASS}
              >
                {holdsPublishedParts
                  ? intl.formatMessage({ id: "schedule_row.cancel", defaultMessage: "Cancel" })
                  : intl.formatMessage({ id: "schedule_row.remove", defaultMessage: "Remove" })}
              </button>
            </>
          )}

          {isReminderRow && (
            <>
              <button
                type="button"
                onClick={markPublished}
                disabled={isBusy}
                className={ACTION_CLASS}
              >
                {intl.formatMessage({ id: "calendar.post_actions.mark_published", defaultMessage: "Mark as published" })}
              </button>
              <button type="button" onClick={skip} disabled={isBusy} className={ACTION_CLASS}>
                {intl.formatMessage({ id: "schedule_row.skip", defaultMessage: "Skip" })}
              </button>
            </>
          )}
        </div>
      )}

      <AlertDialog open={confirmRemove} onOpenChange={setConfirmRemove}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {holdsPublishedParts
                ? intl.formatMessage({ id: "schedule_row.stop_rest_title", defaultMessage: "Stop the rest of this thread?" })
                : intl.formatMessage({ id: "schedule_row.remove_title", defaultMessage: "Remove this delivery?" })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {holdsPublishedParts
                ? intl.formatMessage(
                    {
                      id: "schedule_row.stop_rest_description",
                      defaultMessage:
                        "{count, plural, one {# part is already live on the platform and stays up.} other {# parts are already live on the platform and stay up.}} The rest won’t be sent, and the delivery keeps the record of what did go out.",
                    },
                    { count: row.publishedPartCount },
                  )
                : intl.formatMessage({
                    id: "schedule_row.remove_description",
                    defaultMessage: "The failed delivery and its error are deleted. The post itself stays.",
                  })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>
              {intl.formatMessage({ id: "schedule_row.keep", defaultMessage: "Keep it" })}
            </AlertDialogCancel>
            <AlertDialogAction onClick={holdsPublishedParts ? cancel : remove}>
              {holdsPublishedParts
                ? intl.formatMessage({ id: "schedule_row.stop_rest", defaultMessage: "Stop the rest" })
                : intl.formatMessage({ id: "schedule_row.remove", defaultMessage: "Remove" })}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <AlertDialog open={confirmCancelSend} onOpenChange={setConfirmCancelSend}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>
              {intl.formatMessage({
                id: "schedule_row.cancel_send_title",
                defaultMessage: "Cancel this approved send?",
              })}
            </AlertDialogTitle>
            <AlertDialogDescription>
              {intl.formatMessage({
                id: "schedule_row.cancel_send_body",
                defaultMessage:
                  "Nothing will be published to this channel. If no other send of this post is queued or already out, the post goes back to Drafts.",
              })}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>
              {intl.formatMessage({
                id: "schedule_row.cancel_send_keep",
                defaultMessage: "Keep the send",
              })}
            </AlertDialogCancel>
            <AlertDialogAction onClick={cancelSend}>
              {intl.formatMessage({
                id: "schedule_row.cancel_send_confirm",
                defaultMessage: "Cancel send",
              })}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  )
}
