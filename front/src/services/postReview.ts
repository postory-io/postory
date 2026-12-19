import { apiRequest } from "./api"
import type { components } from "@/types/api.generated"

/**
 * A client review of a draft, over
 * `back/app/api/routes/post_review.py`: the owner's side, logged in. The
 * client's side is `publicReview.ts`.
 */

export type ReviewRequest = components["schemas"]["ReviewRequestResponse"]
export type ReviewStatus = ReviewRequest["status"]
export type ReviewOwnerComment = components["schemas"]["ReviewCommentResponse"]
export type ClientReviewSummary = components["schemas"]["ClientReviewSummary"]

/** The post's latest review request (the live one, else the last revoked), or null when none was asked. */
export async function getReviewRequest(postId: string): Promise<ReviewRequest | null> {
  const res = await apiRequest<components["schemas"]["ReviewRequestStateResponse"]>(
    `/api/posts/${postId}/review-request`,
  )
  return res.request ?? null
}

/** Send the saved draft for approval: a new `/r/` link; the previous one stops answering. */
export async function createReviewRequest(postId: string): Promise<ReviewRequest> {
  return apiRequest<ReviewRequest>(`/api/posts/${postId}/review-request`, { method: "POST" })
}

/** Revoke the post's review link: it answers 404 from now on. */
export async function revokeReviewRequest(postId: string): Promise<void> {
  await apiRequest<void>(`/api/posts/${postId}/review-request`, { method: "DELETE" })
}
