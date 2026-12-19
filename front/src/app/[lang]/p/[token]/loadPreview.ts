import { cache } from "react"
import { getServerApiBase } from "@/lib/apiBase"
import { serverApiFetch } from "@/lib/serverApiFetch"
import { visitorIpHeaders } from "@/lib/visitorIp"
import type { SharedPostPreview } from "@/services/postShareLinks"

// One "gone" status renders the not-found page (unknown or revoked: one 404);
// anything else throws so the visitor gets a retriable error and
// `onRequestError` reports the failure.
export const loadPreview = cache(async (token: string): Promise<SharedPostPreview | null> => {
  const res = await serverApiFetch(
    `${getServerApiBase()}/api/public/share/${encodeURIComponent(token)}`,
    // The visitor's IP, so the API's per-IP read limit is theirs, not the front container's.
    { cache: "no-store", headers: await visitorIpHeaders() },
  )
  if (res.status === 404 || res.status === 422) return null
  if (!res.ok) throw new Error(`shared post preview fetch failed: HTTP ${res.status}`)
  return await res.json()
})
