"use client"

import { ReviewInactive } from "./ReviewInactive"

/** An unknown, revoked or expired review link: one calm page, no hint which. */
export default function ClientReviewNotFound() {
  return <ReviewInactive />
}
