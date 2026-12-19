import { cache } from "react"
import { getServerApiBase } from "@/lib/apiBase"
import { serverApiFetch } from "@/lib/serverApiFetch"
import { visitorIpHeaders } from "@/lib/visitorIp"
import type { PublicReview } from "@/services/publicReview"

// Unknown, revoked and expired are one 404 from the API: the not-found page
// says the link is no longer active. Anything else throws, so the visitor gets
// a retriable error and `onRequestError` reports it (the token scrubbed).
export const loadReview = cache(async (token: string): Promise<PublicReview | null> => {
  const res = await serverApiFetch(
    `${getServerApiBase()}/api/public/review/${encodeURIComponent(token)}`,
    // The visitor's IP, so the API's per-IP read limit is theirs, not the front container's.
    { cache: "no-store", headers: await visitorIpHeaders() },
  )
  if (res.status === 404 || res.status === 422) return null
  if (!res.ok) throw new Error(`client review fetch failed: HTTP ${res.status}`)
  return await res.json()
})
