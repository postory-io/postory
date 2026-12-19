import type { IntlShape } from "react-intl"
import type { ClientReviewSummary, ReviewStatus } from "@/services/postReview"

/**
 * How a client review reads to the owner: one word set for the
 * composer's control, its panel, the calendar card's badge and the schedule
 * confirm. The tone is said in words too, never by colour alone.
 */

export type ReviewTone = "idle" | "good" | "warn"

/** The link still answers: the client can comment and decide. */
export function reviewLive(status: ReviewStatus | null | undefined): boolean {
  return status === "waiting" || status === "approved" || status === "changes_requested"
}

export function reviewTone(status: ReviewStatus, changedSince: boolean): ReviewTone {
  if (!reviewLive(status)) return "idle"
  if (changedSince || status === "changes_requested") return "warn"
  return status === "approved" ? "good" : "idle"
}

/** The dot's colour: lime for good, amber for a change to look at, grey otherwise. */
export const REVIEW_DOT: Record<ReviewTone, string> = {
  good: "var(--spot)",
  warn: "var(--wait)",
  idle: "var(--idle)",
}

/** The icon's tone as text colour (each at least 3:1 on the card chip and the header). */
export const REVIEW_ICON_TONE: Record<ReviewTone, string> = {
  good: "text-spot-text",
  warn: "text-wait-text",
  idle: "text-muted-foreground",
}

/** The status in full: "Approved — draft changed since". */
export function reviewStatusLabel(intl: IntlShape, status: ReviewStatus, changedSince: boolean): string {
  switch (status) {
    case "approved":
      return changedSince
        ? intl.formatMessage({ id: "client_review.owner.approved_changed", defaultMessage: "Approved — draft changed since" })
        : intl.formatMessage({ id: "client_review.owner.approved", defaultMessage: "Approved" })
    case "changes_requested":
      return changedSince
        ? intl.formatMessage({ id: "client_review.owner.changes_changed", defaultMessage: "Changes requested — draft changed since" })
        : intl.formatMessage({ id: "client_review.owner.changes", defaultMessage: "Changes requested" })
    case "waiting":
      return changedSince
        ? intl.formatMessage({ id: "client_review.owner.waiting_changed", defaultMessage: "Sent — draft changed since" })
        : intl.formatMessage({ id: "client_review.owner.waiting", defaultMessage: "Waiting for approval" })
    case "expired":
      return intl.formatMessage({ id: "client_review.owner.expired", defaultMessage: "Approval link expired" })
    case "revoked":
      return intl.formatMessage({ id: "client_review.owner.revoked", defaultMessage: "Approval link revoked" })
  }
}

/** The badge's word on a narrow card: "Approved", "Waiting", "Changes". */
export function reviewStatusWord(intl: IntlShape, status: ReviewStatus, changedSince = false): string {
  if (changedSince) return intl.formatMessage({ id: "client_review.word.changed", defaultMessage: "Changed" })
  switch (status) {
    case "approved":
      return intl.formatMessage({ id: "client_review.word.approved", defaultMessage: "Approved" })
    case "changes_requested":
      return intl.formatMessage({ id: "client_review.word.changes", defaultMessage: "Changes" })
    default:
      return intl.formatMessage({ id: "client_review.word.waiting", defaultMessage: "Waiting" })
  }
}

/**
 * Why scheduling or publishing this post deserves a second look, or null:
 * the client has not approved it, or approved an earlier version. A revoked
 * link is the owner's own call and asks nothing (nothing is pending on it).
 */
export function reviewConfirmReason(intl: IntlShape, review: ClientReviewSummary | null | undefined): string | null {
  if (!review || review.status === "revoked") return null
  if (review.status === "approved") {
    return review.changed_since
      ? intl.formatMessage({ id: "client_review.confirm.changed", defaultMessage: "The client approved an earlier version" })
      : null
  }
  if (review.status === "changes_requested") {
    return intl.formatMessage({ id: "client_review.confirm.changes", defaultMessage: "The client asked for changes" })
  }
  return intl.formatMessage({ id: "client_review.confirm.not_approved", defaultMessage: "The client hasn't approved this yet" })
}
