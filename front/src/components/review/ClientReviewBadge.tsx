"use client"

import { useIntl } from "react-intl"
import { Hint } from "@/components/ui/tooltip"
import { cn } from "@/lib/utils"
import type { ClientReviewSummary } from "@/services/postReview"
import { ReviewStatusIcon } from "./ReviewStatusIcon"
import { REVIEW_ICON_TONE, reviewLive, reviewStatusLabel, reviewStatusWord, reviewTone } from "./clientReviewStatus"

/**
 * A calendar card's client review mark: the status's own icon
 * in its tone (a changed draft has its own icon too) and a short word — Waiting, Approved, Changes — in the card's
 * small chip look; a narrow card keeps the mark alone (`wordClassName`). The
 * full status on hover and for a screen reader. Only while the link is live:
 * an expired or revoked request says nothing on a card.
 */
export function ClientReviewBadge({
  review,
  className,
  wordClassName,
}: {
  review?: ClientReviewSummary | null
  className?: string
  wordClassName?: string
}) {
  const intl = useIntl()
  if (!review || !reviewLive(review.status)) return null
  const full = reviewStatusLabel(intl, review.status, review.changed_since)
  return (
    <Hint content={full} tapToOpen={false}>
      <span
        data-testid="card-client-review"
        data-status={review.status}
        data-changed={review.changed_since || undefined}
        aria-label={full}
        className={cn(
          "inline-flex shrink-0 items-center gap-0.5 rounded bg-mass px-0.5 text-[10px] font-semibold leading-[15px] text-dim",
          className,
        )}
      >
        <ReviewStatusIcon status={review.status} changedSince={review.changed_since} className={cn("size-3 shrink-0", REVIEW_ICON_TONE[reviewTone(review.status, review.changed_since)])} strokeWidth={2.5} />
        <span className={cn("pr-0.5", wordClassName)}>{reviewStatusWord(intl, review.status, review.changed_since)}</span>
      </span>
    </Hint>
  )
}
