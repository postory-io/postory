import { apiRequest } from "./api"
import type { CapabilityState } from "@/types/connector"

/**
 * Delete a published post from its platform, or edit
 * its text there (`edit_published`, Facebook first) — the web
 * dialogs' calls, over `back/app/api/routes/platform_deletions.py`. Web only:
 * MCP and the public API offer no such operation.
 */

/** Why the last attempt on a delivery stopped (`networks/deletion.FAILURE_CODES`). */
export type PlatformDeleteFailure = "auth" | "rate_limited" | "forbidden" | "not_deleted" | "platform_error"

/** One account's published copy of the post, and how far its deletion got. */
export interface PlatformDelivery {
  delivery_kind: "scheduled" | "direct"
  delivery_id: string
  connection_id: string | null
  platform: string
  username: string | null
  display_name?: string | null
  capability: CapabilityState
  status: "published" | "partly_deleted" | "deleted" | "in_flight"
  parts_total: number
  parts_deleted: number
  failure_code: PlatformDeleteFailure | null
  /** Whether this account may edit the live post's text; null where the answer did not read it. */
  edit_capability?: CapabilityState | null
  /** Part 1's text as it went out; null where not read. */
  text?: string | null
}

interface PlatformDeletionsResponse {
  deliveries: PlatformDelivery[]
}

/** A delivery the user may delete now. */
export function isDeletable(d: PlatformDelivery): boolean {
  return d.capability === "available" && (d.status === "published" || d.status === "partly_deleted")
}

export async function getPlatformDeletions(postId: string): Promise<PlatformDelivery[]> {
  const res = await apiRequest<PlatformDeletionsResponse>(`/api/posts/${postId}/platform-deletions`)
  return res.deliveries
}

/** Irreversible: never retried by the client (a retry is the user's click). Deletes
 *  exactly the ticked deliveries — one account can hold two copies of a post. */
export async function deleteFromPlatform(postId: string, deliveryIds: string[]): Promise<PlatformDelivery[]> {
  const res = await apiRequest<PlatformDeletionsResponse>(`/api/posts/${postId}/delete-from-platform`, {
    method: "POST",
    body: { delivery_ids: deliveryIds },
    retryIdempotent: false,
  })
  return res.deliveries
}

/** A delivery whose live text the user may edit now. */
export function isEditable(d: PlatformDelivery): boolean {
  return d.edit_capability === "available" && (d.status === "published" || d.status === "partly_deleted")
}

/** Replace part 1's text on the platform; Postory's copy follows. Never retried by the client. */
export async function editOnPlatform(postId: string, deliveryId: string, text: string): Promise<PlatformDelivery> {
  return apiRequest<PlatformDelivery>(`/api/posts/${postId}/edit-on-platform`, {
    method: "POST",
    body: { delivery_id: deliveryId, text },
    retryIdempotent: false,
  })
}
