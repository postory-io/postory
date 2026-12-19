/**
 * Reading a scheduled row for what it will ACTUALLY send.
 *
 * A row an AI app scheduled is frozen: the copy that call validated (
 * was: the copy approved in a preview) is what the publisher sends,
 * deliberately ignoring the live draft (`back/app/tasks/publisher/parts.py`).
 * The draft stays editable, so `postContent` / `postParts`
 * and the frozen copy can differ, and any surface that claims to show "what goes
 * out" has to ask here rather than read the draft fields directly.
 *
 * Every web-created row has no snapshot, so every helper falls back to the draft
 * and behaves exactly as the call site did before.
 */
import type { PostMedia } from "@/types/post";
import type { ScheduledPost } from "@/types/scheduled-post";

/** The row sends an approved snapshot, not the current draft. */
export function isApprovedFrozen(row: Pick<ScheduledPost, "approvedDelivery">): boolean {
  return row.approvedDelivery != null;
}

/**
 * Statuses in which an approved send is still ahead: queued, nudged, or failed
 * (a retry sends it; a failed row with parts live sends the approved rest).
 * Outside them — cancelled, skipped, published, publishing — the row says what
 * happened through its status chip, and "Scheduled by…", the note and "Will
 * send" would describe a send that is no longer coming.
 */
const APPROVED_SEND_AHEAD_STATUSES: ReadonlySet<string> = new Set([
  "pending",
  "reminded",
  "failed",
]);

/**
 * Whether an AI app or API key scheduled the frozen row, so "Scheduled by…"
 * applies. A TikTok row the user confirmed in Postory (`created_via` "web",
 * `posts_tiktok.confirm`) is frozen on that confirmation too, but no agent
 * scheduled it.
 */
export function approvedByAgent(approved: { source?: string | null } | null | undefined): boolean {
  return approved != null && approved.source !== "web";
}

/** Whether a frozen row's approved block (notice, marker) still applies. */
export function approvedSendAhead(status: string | null | undefined): boolean {
  return status != null && APPROVED_SEND_AHEAD_STATUSES.has(status);
}

/** The ordered copy that will be sent — the approved snapshot, else the draft. */
export function deliveryParts(
  row: Pick<ScheduledPost, "approvedDelivery" | "postParts">,
): string[] {
  const approved = row.approvedDelivery;
  if (approved && approved.parts.length > 0) return approved.parts.map((p) => p.content);
  return row.postParts ?? [];
}

/**
 * Each part's attachments a frozen row will send, in the approved order (a
 * TikTok confirmation's reordered photos too): the server reads them by id, so
 * one since removed from the draft still shows; the draft's pool only for an
 * older answer without them. Null when the row is not frozen: the draft's
 * media are what goes out.
 */
export function approvedMedia(
  row: Pick<ScheduledPost, "approvedDelivery" | "postMedia" | "postSegments">,
): PostMedia[][] | null {
  const approved = row.approvedDelivery;
  if (!approved || approved.parts.length === 0) return null;
  const pool = new Map([...row.postMedia, ...row.postSegments.flatMap((seg) => seg.media)].map((m) => [m.id, m]));
  return approved.parts.map((part) => {
    const frozen = new Map((part.media ?? []).map((m) => [m.id, m]));
    return part.mediaIds.map((id) => frozen.get(id) ?? pool.get(id)).filter((m): m is PostMedia => !!m);
  });
}

/**
 * A post list card's attachments when the one account it delivers to has a
 * frozen live row: that row's approved part-1 attachments in the approved order
 * (a TikTok confirmation's reordered photos). Null otherwise — the draft's media
 * are what goes out. `liveRows`: the post's rows that can still deliver.
 */
export function frozenCardMedia(
  liveRows: ReadonlyArray<Pick<ScheduledPost, "socialConnectionId" | "approvedDelivery" | "postMedia" | "postSegments">>,
  connectionId: string | null,
): PostMedia[] | null {
  if (!connectionId) return null;
  const row = liveRows.find((r) => r.socialConnectionId === connectionId && isApprovedFrozen(r));
  return row ? (approvedMedia(row)?.[0] ?? null) : null;
}

/** Part 1 of what will be sent, for a one-line preview. */
export function deliveryContent(
  row: Pick<ScheduledPost, "approvedDelivery" | "postContent" | "postParts">,
): string | null {
  const approved = row.approvedDelivery;
  if (approved) return approved.content ?? approved.parts[0]?.content ?? null;
  return row.postContent ?? null;
}

/** How many parts will be sent. */
export function deliveryPartCount(
  row: Pick<ScheduledPost, "approvedDelivery" | "postParts">,
): number {
  return deliveryParts(row).length;
}

/** A thread by what will be sent, not by what the draft currently is. */
export function deliveryIsThread(
  row: Pick<ScheduledPost, "approvedDelivery" | "isThread" | "postParts">,
): boolean {
  const approved = row.approvedDelivery;
  if (approved) return approved.isThread || approved.parts.length > 1;
  return row.isThread;
}
