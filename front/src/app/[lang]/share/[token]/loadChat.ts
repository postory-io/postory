import { cache } from "react"
import { getServerApiBase } from "@/lib/apiBase"
import { serverApiFetch } from "@/lib/serverApiFetch"
import { visitorIpHeaders } from "@/lib/visitorIp"
import type { SharedChat } from "@/services/chatShareLinks"

// One "gone" status renders the not-found page (unknown, private again, deleted: one 404);
// anything else throws so the visitor gets a retriable error and `onRequestError` reports it.
// `cache`: the metadata and the page read the chat once.
export const loadChat = cache(async (token: string): Promise<SharedChat | null> => {
  const res = await serverApiFetch(
    `${getServerApiBase()}/api/public/chat/${encodeURIComponent(token)}`,
    // The visitor's IP, so the API's per-IP read limit is theirs, not the front container's.
    { cache: "no-store", headers: await visitorIpHeaders() },
  )
  if (res.status === 404 || res.status === 422) return null
  if (!res.ok) throw new Error(`shared chat fetch failed: HTTP ${res.status}`)
  return await res.json()
})
