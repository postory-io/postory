import { FileDiff, UserCheck, UserPen, UserRound, UserSearch } from "lucide-react"
import type { ReviewStatus } from "@/services/postReview"
import { reviewLive } from "./clientReviewStatus"

/**
 * The status's own icon, so a phone's icon-only control and a narrow card say
 * it by shape, not by colour: none or a dead link, waiting, approved, changes
 * asked, and the draft changed since (whatever the answer).
 */
export function ReviewStatusIcon({
  status,
  changedSince = false,
  className,
  strokeWidth,
}: {
  status: ReviewStatus | null | undefined
  changedSince?: boolean
  className?: string
  strokeWidth?: number
}) {
  const props = { className, strokeWidth, "aria-hidden": true as const }
  if (!reviewLive(status)) return <UserRound {...props} />
  if (changedSince) return <FileDiff {...props} />
  if (status === "approved") return <UserCheck {...props} />
  if (status === "changes_requested") return <UserPen {...props} />
  return <UserSearch {...props} />
}
