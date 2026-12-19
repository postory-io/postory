"use client"

import { useCallback } from "react"
import { useIntl } from "react-intl"
import { toast } from "sonner"

import { isApprovedCopyReview, isChanged, sayChanged } from "@/components/calendar/move/useCalendarMove"
import { PUBLISH_BATCH_FINISHED_EVENT } from "@/components/post/publishing/publishingContext"
import { apiErrorText } from "@/lib/apiErrorText"
import { updateScheduledPost } from "@/services/scheduled-posts"
import type { ScheduledPost } from "@/types/scheduled-post"

/**
 * A post card's Retry of its failed scheduled deliveries, the
 * posts list's and the chat's: each failed row back in the queue a minute out,
 * as the calendar's Retry does. Resolves true when every row was re-queued;
 * `onReview` opens the composer when a row's AI-app approved copy must be
 * reviewed first; `onChanged` reads the post again.
 */
export function useRetryFailedRows() {
  const intl = useIntl()
  return useCallback(async (
    postId: string,
    rows: readonly ScheduledPost[],
    { onChanged, onReview }: { onChanged: () => void; onReview: () => void },
  ): Promise<boolean> => {
    const failed = rows.filter((row) => row.status === "failed")
    if (failed.length === 0) return false
    try {
      const when = new Date(Date.now() + 60_000).toISOString()
      for (const row of failed) {
        await updateScheduledPost(row.id, {
          scheduledAt: when,
          keepApprovedCopy: true,
          expectStatus: row.status,
          expectScheduledAt: row.scheduledAt,
        })
      }
      toast.success(intl.formatMessage({ id: "calendar.post_actions.retrying", defaultMessage: "Retrying — re-queued to publish shortly" }))
      window.dispatchEvent(new CustomEvent(PUBLISH_BATCH_FINISHED_EVENT, { detail: { postId } }))
      onChanged()
      return true
    } catch (err) {
      if (isChanged(err)) {
        sayChanged(intl)
        onChanged()
      } else if (isApprovedCopyReview(err)) {
        toast(intl.formatMessage({ id: "calendar.move.review_approved_copy", defaultMessage: "Open the post to review the copy before retrying" }))
        onReview()
      } else {
        toast.error(intl.formatMessage({ id: "calendar.post_actions.retry_failed", defaultMessage: "Couldn't retry post" }), {
          description: apiErrorText(err, intl),
        })
      }
      return false
    }
  }, [intl])
}
