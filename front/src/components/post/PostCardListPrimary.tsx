"use client"

import { useEffect, useState } from "react"
import { ArrowLeft, CalendarX2, Loader2, RotateCcw } from "lucide-react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { Button } from "@/components/ui/button"
import { QueueSplitButton } from "@/components/studio/workspace/QueueSplitButton"
import { useNextFreeSlots } from "@/components/calendar/queueSlots"
import { Popover, PopoverAnchor, PopoverContent } from "@/components/ui/popover"
import { QuickReschedule, type RescheduleItem } from "@/components/calendar/move/QuickReschedule"
import { isApprovedCopyReview, isChanged, sayChanged, sendTimes, UNDO_MS, UNDO_TOAST_ID } from "@/components/calendar/move/useCalendarMove"
import type { MovePlan } from "@/components/calendar/move/dropTime"
import { moveLabel } from "@/components/calendar/move/moveLabel"
import { useRetryFailedRows } from "@/components/post/useRetryFailedRows"
import { composerErrorText } from "@/components/post/composerApiMessage"
import { refuseUnqueueable, toastReconnectRequired } from "@/components/post/composerReconnectToast"
import { formatSlotTime, toastPaceWarnings } from "@/components/post/composerPaceWarnings"
import { formatSlotTime as formatQueueTime } from "@/components/studio/workspace/placementText"
import { PUBLISH_BATCH_FINISHED_EVENT } from "@/components/post/publishing/publishingContext"
import type { PostCardActions } from "@/components/post/usePostCardActions"
import type { PostCardPrimaryAction } from "@/components/post/postCardActions"
import { apiErrorText } from "@/lib/apiErrorText"
import { queueOffered } from "@/lib/postingSlots"
import { xLinkInMain } from "@/lib/xLinks"
import { effectivePartsFor } from "@/components/post/scheduleRowInsight"
import { ApiError, isLimitError, isXReauthError } from "@/services/api"
import { scheduleDeliveries } from "@/services/scheduled-posts"
import type { ConnectorResponse } from "@/types/connector"
import type { Post } from "@/types/post"
import type { ScheduledPost } from "@/types/scheduled-post"

function announceChange(postId: string) {
  window.dispatchEvent(new CustomEvent(PUBLISH_BATCH_FINISHED_EVENT, { detail: { postId } }))
}

/**
 * The posts list card's one primary button, the chat card's
 * own (`QueueSplitButton`): a draft's "Queue · <slot> ▾" (Pick a time…, Publish
 * now…), a scheduled post's "Reschedule ▾" (Publish now…, Move to Drafts), a
 * failed one's Retry. Queue puts the post in each of its accounts' next free
 * slot, as the composer's Add to queue does; Reschedule opens the calendar's
 * quick time pick; Pick a time… and a several-account Publish now open the
 * composer, whose checks (the reconnect one first) every Publish now runs.
 */
export function PostCardListPrimary({
  action,
  post,
  rows,
  accountIds,
  connectors,
  actions,
  publishNow,
  onXLink,
  disabled = false,
}: {
  action: PostCardPrimaryAction
  post: Post
  rows: ScheduledPost[]
  /** The accounts the post goes to (a draft's targets, else its own). */
  accountIds: string[]
  connectors: ConnectorResponse[]
  actions: PostCardActions
  /** Publish now…: the card's own (`handleConfirmConnector`, its reconnect check first), or the composer's. */
  publishNow?: () => void
  /** A link in an X post's first part: the card's own block dialog. */
  onXLink: (resume?: () => void) => boolean | void
  disabled?: boolean
}) {
  const intl = useIntl()
  const { formatMessage } = intl
  const [busy, setBusy] = useState(false)
  const known = accountIds.filter((id) => connectors.some((c) => c.id === id))
  // A post placed anywhere (this card's Queue, another's, the composer) may have taken the slot: read again.
  const [placed, setPlaced] = useState(0)
  useEffect(() => {
    const bump = () => setPlaced((n) => n + 1)
    window.addEventListener(PUBLISH_BATCH_FINISHED_EVENT, bump)
    return () => window.removeEventListener(PUBLISH_BATCH_FINISHED_EVENT, bump)
  }, [])
  const slots = useNextFreeSlots(action === "queue" ? known : [], `${placed}:${rows.length}`)
  const slotTimes = known.flatMap((id) => (slots[id] ? [slots[id] as string] : []))
  // The chat card's words for the slot ("Fri 5:00 PM"), so both buttons read the same.
  const times = new Set(slotTimes.map((at) => formatQueueTime(at, intl)))
  const queueTime = known.length > 0 && slotTimes.length === known.length && times.size === 1 ? [...times][0] : null
  const queueHint = slotTimes.length > 0
    ? formatMessage({ id: "studio.work.queue_hint", defaultMessage: "Next free slot: {when}" }, { when: [...times].join(" · ") })
    : null
  const pickTime = () => actions.setIsScheduleOpen(true)

  const queue = async () => {
    if (busy) return
    // No account yet: the composer asks which.
    if (known.length === 0) {
      pickTime()
      return
    }
    const picked = known.map((id) => connectors.find((c) => c.id === id)).filter((c): c is ConnectorResponse => !!c)
    // The composer's Queue check: a channel paused over the plan's slots or one to reconnect refuses here.
    if (refuseUnqueueable(picked, formatMessage)) return
    // Each X account's own main post (its version's part 1, else the shared text's), as the composer checks.
    if (!post.replyTo && xLinkInMain(known, connectors, (id) => effectivePartsFor(post, id)[0]) && onXLink(() => void queue())) return
    await actions.guardReview(async () => {
      setBusy(true)
      try {
        const { scheduledPosts, paceWarnings } = await scheduleDeliveries(
          post.id,
          known.map((id) => ({ socialConnectionId: id, when: "next_slot" as const })),
          "manual",
          "auto",
        )
        const placed = scheduledPosts.filter((row) => !!row.scheduledAt).map((row) => formatSlotTime(row.scheduledAt, intl))
        toast.success(formatMessage({ id: "composer.queue.added", defaultMessage: "Added to queue" }), {
          description: [...new Set(placed)].join("\n") || undefined,
        })
        toastPaceWarnings(paceWarnings, connectors, intl)
        announceChange(post.id)
        actions.onPostChange()
      } catch (err) {
        if (!isLimitError(err) && !isXReauthError(err) && !toastReconnectRequired(err, formatMessage)) {
          toast.error(composerErrorText(err, formatMessage({ id: "composer.queue.failed", defaultMessage: "Couldn't add the post to the queue" }), formatMessage, intl.locale))
          // What it lacks (who can view a TikTok, a YouTube title) is chosen in the composer: it opens on it.
          if (err instanceof ApiError && err.code === "setting_required") pickTime()
        }
      } finally {
        setBusy(false)
      }
    })()
  }

  // Retry: each failed delivery back in the queue a minute out, as the calendar's Retry does.
  const retryRows = useRetryFailedRows()
  const retry = async () => {
    if (busy) return
    setBusy(true)
    try {
      await retryRows(post.id, rows, { onChanged: actions.onPostChange, onReview: pickTime })
    } finally {
      setBusy(false)
    }
  }

  // Reschedule: the calendar's quick time pick (`QuickReschedule`) on the post's
  // pending deliveries when they share one time, moved together as a calendar
  // card's are, Undo for six seconds. Queued at different times (Queue gives each
  // account its own slot), or none to move (rows not read yet, a reminder already
  // sent): the composer, with a time per account.
  const movable = rows.filter((row) => row.status === "pending")
  const sameTime = new Set(movable.map((row) => new Date(row.scheduledAt).getTime())).size <= 1
  const [rescheduleOpen, setRescheduleOpen] = useState(false)
  const rescheduleItem: RescheduleItem | null = movable.length > 0 && sameTime ? {
    scheduledAt: movable[0].scheduledAt,
    socialConnectionId: movable[0].socialConnectionId,
    rows: movable,
  } : null
  const undoMove = async (plan: MovePlan & { kind: "rows" }) => {
    toast.dismiss(UNDO_TOAST_ID)
    try {
      await sendTimes(plan, plan.from.map((row) => ({ id: row.id, at: row.at })), plan.ids.map((id) => ({ id, at: plan.to, status: "pending" as const })))
      announceChange(post.id)
    } catch {
      toast(formatMessage({ id: "calendar.move.undo_changed", defaultMessage: "Couldn't undo — the post changed" }))
    }
    actions.onPostChange()
  }
  const moveTo = async (at: Date): Promise<boolean> => {
    const plan: MovePlan & { kind: "rows" } = {
      kind: "rows",
      postId: post.id,
      ids: movable.map((row) => row.id),
      to: at.toISOString(),
      from: movable.map((row) => ({ id: row.id, at: row.scheduledAt, status: row.status })),
      undoable: true,
    }
    try {
      await sendTimes(plan, plan.ids.map((id) => ({ id, at: plan.to })), plan.from)
    } catch (err) {
      if (isChanged(err)) {
        sayChanged(intl)
        actions.onPostChange()
      } else if (isApprovedCopyReview(err)) {
        toast(formatMessage({ id: "calendar.move.review_approved_copy", defaultMessage: "Open the post to review the copy before retrying" }))
        setRescheduleOpen(false)
        pickTime()
      } else if (!isLimitError(err)) {
        toast.error(formatMessage({ id: "calendar.page.couldnt_move_post", defaultMessage: "Couldn't reschedule post" }), {
          description: apiErrorText(err, intl),
        })
      }
      return false
    }
    announceChange(post.id)
    actions.onPostChange()
    // Undo puts back only times still ahead (as the calendar's).
    const canUndo = plan.from.every((row) => new Date(row.at).getTime() > Date.now())
    toast.success(formatMessage({ id: "calendar.move.moved", defaultMessage: "Moved to {when}" }, { when: moveLabel(at, intl) }), {
      id: UNDO_TOAST_ID,
      duration: UNDO_MS,
      ...(canUndo
        ? { action: { label: formatMessage({ id: "calendar.move.undo", defaultMessage: "Undo" }), onClick: () => void undoMove(plan) } }
        : { action: undefined }),
    })
    return true
  }

  if (action === "retry") {
    return (
      <Button variant="accent" size="sm" data-testid="post-card-retry" className="pointer-coarse:h-11" disabled={disabled || busy} onClick={(e) => { e.stopPropagation(); void retry() }}>
        {busy ? <Loader2 className="size-3.5 animate-spin" /> : <RotateCcw className="size-3.5" />}
        {formatMessage({ id: "posts.card.retry", defaultMessage: "Retry" })}
      </Button>
    )
  }
  const toDraftsLabel = actions.cancelsSchedule
    ? formatMessage({ id: "calendar.post_actions.cancel_schedule", defaultMessage: "Cancel schedule" })
    : formatMessage({ id: "calendar.post_actions.move_to_drafts", defaultMessage: "Move to Drafts" })
  return (
    <Popover open={rescheduleOpen && !!rescheduleItem} onOpenChange={setRescheduleOpen}>
      <PopoverAnchor asChild>
        <span data-testid="post-card-primary" className="inline-flex" onClick={(e) => e.stopPropagation()}>
          <QueueSplitButton
            queued={action === "reschedule"}
            slotsOff={action === "queue" && known.length > 0 && !queueOffered(known, connectors)}
            queueTime={queueTime}
            queueHint={queueHint}
            disabled={disabled || busy}
            onQueue={() => void queue()}
            onPickTime={action === "reschedule" && rescheduleItem ? () => setRescheduleOpen(true) : pickTime}
            // No account to publish to: the composer asks which, as Queue does.
            onPublishNow={publishNow ?? (known.length === 0 ? pickTime : undefined)}
            onSaveDraft={action === "reschedule" ? actions.handleCancelScheduleClick : undefined}
            saveDraftLabel={toDraftsLabel}
            saveDraftIcon={actions.cancelsSchedule ? <CalendarX2 className="size-4" /> : <ArrowLeft className="size-4" />}
          />
        </span>
      </PopoverAnchor>
      <PopoverContent
        align="end"
        data-testid="quick-reschedule-popover"
        className="w-auto max-w-[calc(100vw-1rem)] p-3"
        // Portaled, yet React bubbles its events to the card: a click or key here never opens the composer.
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => e.stopPropagation()}
      >
        {rescheduleItem && (
          <QuickReschedule item={rescheduleItem} onMove={moveTo} onClose={() => setRescheduleOpen(false)} />
        )}
      </PopoverContent>
    </Popover>
  )
}
