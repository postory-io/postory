import { getApiBase } from "@/lib/apiBase"
import type { components } from "@/types/api.generated"

/**
 * The client's side of a draft review at `/r/<token>`, over
 * `back/app/api/routes/public_review.py`: no login, the token is the whole
 * capability. Kept apart from `services/api.ts` on purpose — that module
 * imports the analytics library and touches the auth cookie at import time, and this page
 * is no one's session.
 */

export type PublicReview = components["schemas"]["PublicReview"]
export type PublicReviewAccount = components["schemas"]["ReviewAccount"]
export type PublicReviewComment = components["schemas"]["ReviewComment"]
export type PublicReviewDecision = components["schemas"]["ReviewDecisionBody"]["decision"]

/**
 * Why a client's write did not land, as the page words it: the link is gone
 * (404), too many writes (429), the comment cap (its code), or anything else.
 */
export type PublicReviewFailure = "inactive" | "rate_limited" | "comment_limit" | "failed"

export class PublicReviewError extends Error {
  constructor(readonly reason: PublicReviewFailure, readonly status: number) {
    super(`public review write failed: ${reason} (HTTP ${status})`)
    this.name = "PublicReviewError"
  }
}

/**
 * The client's writes. A plain `fetch` with no credentials, not `apiRequest`:
 * the page is no one's session (a logged-in owner opening their own link must
 * not post as their account), and `apiRequest`'s error reporting and 401
 * handling are the app's.
 */
async function publicWrite(token: string, path: "comments" | "decision", body: unknown): Promise<PublicReview> {
  const res = await fetch(`${getApiBase()}/api/public/review/${encodeURIComponent(token)}/${path}`, {
    method: "POST",
    credentials: "omit",
    cache: "no-store",
    referrerPolicy: "no-referrer",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  })
  if (res.ok) return (await res.json()) as PublicReview
  let code: string | null = null
  try {
    const data = (await res.json()) as { code?: unknown }
    code = typeof data?.code === "string" ? data.code : null
  } catch {
    // An error body that is not JSON (a proxy's page): the status decides.
  }
  const reason: PublicReviewFailure = res.status === 404
    ? "inactive"
    : res.status === 429
      ? "rate_limited"
      : code === "review_comment_limit"
        ? "comment_limit"
        : "failed"
  throw new PublicReviewError(reason, res.status)
}

export function postPublicReviewComment(
  token: string,
  comment: { body: string; author_name?: string | null; account_key?: string | null },
): Promise<PublicReview> {
  return publicWrite(token, "comments", comment)
}

export function postPublicReviewDecision(token: string, decision: PublicReviewDecision): Promise<PublicReview> {
  return publicWrite(token, "decision", { decision })
}
