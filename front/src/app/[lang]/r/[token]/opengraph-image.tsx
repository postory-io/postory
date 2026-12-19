import { linkCard, noCard, postCard } from "@/lib/linkCard"
import { SHARE_CARD_SIZE } from "@/lib/shareCard"
import { loadReview } from "./loadReview"

export const alt = "The post to review"
export const size = { ...SHARE_CARD_SIZE }
export const contentType = "image/png"

/** The review link's picture in a messenger: the post to review. A link that is off or expired has none. */
export default async function Image({ params }: { params: Promise<{ token: string }> }) {
  const review = await loadReview((await params).token)
  if (!review) return noCard()
  return linkCard({ ...postCard(review.accounts), fallback: "Review this post", note: "Waiting for your review" })
}
