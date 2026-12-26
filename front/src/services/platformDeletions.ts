import { apiRequest } from "./api"
import type { CapabilityState } from "@/types/connector"

/**
 * Delete a published post from its platform, edit
 * its text there (`edit_published`, Facebook first), or add a
 * comment under it — the web dialogs' calls, over
 * `back/app/api/routes/platform_deletions.py`. And what of a post going out now
 * still waits, read and stopped.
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
  /** Whether this account may put a comment under the live post; null where the answer did not read it. */
  comment_capability?: CapabilityState | null
  /** Why not, as the server's code (`live_comment.REASONS`, or the capability's state). */
  comment_refusal?: string | null
  /** The longest comment this account may send, in characters as its network counts them. */
  comment_limit?: number | null
  /** While a part or an added comment waits for its time: when it goes out (ISO). */
  next_part_at?: string | null
  /** What waits is a comment added to the live post (it can be stopped), not a thread's own part. */
  comment_waits?: boolean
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

/** A live delivery that takes one more comment now; a thread waiting for its next part too. */
export function isCommentable(d: PlatformDelivery): boolean {
  return d.comment_capability === "available" && d.status !== "deleted"
}

/** Whether "Add a comment…" is offered for a delivery: it takes one now, or once its account is reconnected. */
export function offersComment(d: PlatformDelivery): boolean {
  return isCommentable(d)
    || (d.comment_capability === "needs_reconnect" && (d.status === "published" || d.status === "partly_deleted"))
}

export interface AddCommentResult {
  /** Every delivery's new state. */
  deliveries: PlatformDelivery[]
  /** Each delivery that got the comment, and when it goes out there (ISO). */
  added: { delivery_id: string; goes_out_at: string }[]
  skipped: { delivery_id: string; code?: string; reason: string }[]
}

/** A comment added to the live post and still waiting never goes out there. Every delivery's new state. */
export async function stopCommentOnPlatform(postId: string, deliveryId: string): Promise<PlatformDelivery[]> {
  const res = await apiRequest<PlatformDeletionsResponse>(`/api/posts/${postId}/stop-comment`, {
    method: "POST",
    body: { delivery_ids: [deliveryId] },
  })
  return res.deliveries
}

/** Put a comment under part 1 of the live post on the given deliveries, now or after a wait. Never retried by the client. */
export async function addCommentOnPlatform(
  postId: string, comment: { text: string; delaySeconds: number; deliveryIds: string[] },
): Promise<AddCommentResult> {
  return apiRequest<AddCommentResult>(`/api/posts/${postId}/comment-on-platform`, {
    method: "POST",
    body: { text: comment.text, delay_seconds: comment.delaySeconds, delivery_ids: comment.deliveryIds },
    retryIdempotent: false,
  })
}

/** A delivery of the post that still waits: a stop ends the rest of its thread, or an upload not started. */
export interface WaitingDelivery {
  delivery_id: string
  connection_id: string | null
  network: string
  username: string | null
  display_name: string | null
  what: "part" | "upload" | "comment"
  published_parts: number
  next_part_at: string | null
}

export async function getWaitingDeliveries(postId: string): Promise<WaitingDelivery[]> {
  const res = await apiRequest<{ waiting: WaitingDelivery[] }>(`/api/posts/${postId}/waiting-deliveries`)
  return res.waiting
}

export interface StopWaitingResult {
  stopped: WaitingDelivery[]
  /** Already on their way: they may still go out. */
  sending: WaitingDelivery[]
}

/** What still waits of these deliveries never goes out; what is live stays. */
export async function stopWaiting(postId: string, deliveryIds: string[]): Promise<StopWaitingResult> {
  return apiRequest<StopWaitingResult>(`/api/posts/${postId}/stop-waiting`, {
    method: "POST",
    body: { delivery_ids: deliveryIds },
  })
}
