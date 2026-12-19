import type { CalendarPostItem } from "@/types/calendar";
import type { PostFeedPatch } from "@/lib/calendarPostPatch";

export interface PostScheduleActionsProps {
  item: CalendarPostItem;
  /**
   * Called after a successful cancel/remove so the parent refetches. The patch
   * says what changed, so the feed can repaint the row before that refetch
   * lands — without it the card sits unchanged for as long as the re-fetch of
   * the whole loaded window takes, which reads as "I had to reload the page".
   */
  onChanged?: (patch?: PostFeedPatch) => void;
  /** When provided, shows a "Duplicate" control; receives the new draft's id
   *  (e.g. to open it in the editor). Without it, Duplicate is hidden. */
  onDuplicate?: (newPostId: string) => void;
  /** When provided, a failed post shows a "Reschedule" control that opens the
   *  editor (where the user can pick a new time). Without it, it's hidden. */
  onReschedule?: () => void;
  /** Opens the post in the composer. A row approved in an AI app retries
   *  there, where its copy is reviewed; a time-only Retry would release it. */
  onOpen?: () => void;
  /** Every row of the post on this card (a group's lines); absent: the item's own rows. */
  postRows?: CalendarPostItem[];
  /** Publish now's flow (the approval read, its confirm, "Publish now?") began
   *  or ended: the card holds its hover peek shut meanwhile. */
  onPublishFlowChange?: (on: boolean) => void;
  className?: string;
}

export function postScheduleEligibility({ item, onDuplicate, onReschedule }: PostScheduleActionsProps) {
  const isFailed = item.status === "failed";
  // A failed "Publish now" has no schedule row: it is retried as a
  // Publish now, and dismissed in the failures dialog — no cancel, reschedule or remove.
  const direct = item.delivery === "direct";
  // An active reminder = pending OR already-nudged ('reminded'); both still need
  // the user to post-by-hand or skip.
  const isActiveReminder =
    (item.status === "pending" || item.status === "reminded") &&
    item.mode === "reminder";
  // Auto posts can be published now (real platform dispatch); reminder posts are
  // meant to be posted by hand, so they get "Mark as published" instead.
  const canPublish = item.status === "pending" && item.mode === "auto";
  // Reminder mode never auto-publishes — the user posts it themselves, then
  // marks it done here (sets status → published, no platform call).
  const canMarkPublished = isActiveReminder;
  // A failed thread row that already landed a part is the only record of those
  // live parts, so the API refuses to delete it (409) and points at Cancel.
  // Remove would only ever error here, and Cancel was not offered on a failed
  // row at all — leaving the row with no action that can succeed.
  const holdsPublishedParts = isFailed && !direct && (item.publishedPartCount ?? 0) > 0;
  // Auto posts are "cancelled"; active reminders are "skipped" (gave up on it).
  const canCancel =
    (item.status === "pending" && item.mode === "auto") || holdsPublishedParts;
  const canSkip = isActiveReminder;
  // A failed post was a dead-end (only Duplicate). Give it real recovery paths.
  const canRetry = isFailed;
  // Reschedule revives any settled-but-unpublished row (failed/cancelled/skipped)
  // by picking a new time — the BE resets it back to pending.
  const canReschedule =
    !direct &&
    (isFailed ||
      item.status === "cancelled" ||
      item.status === "skipped") &&
    !!onReschedule;
  const canRemove =
    !direct &&
    (item.status === "cancelled" || item.status === "skipped" || isFailed) &&
    !holdsPublishedParts;
  // Duplicate is offered (when wired) on settled rows worth repurposing.
  const canDuplicate =
    !!onDuplicate &&
    (item.status === "published" ||
      item.status === "cancelled" ||
      item.status === "skipped" ||
      isFailed);
  return { canPublish, canMarkPublished, canCancel, canSkip, canRetry, canReschedule, canRemove, canDuplicate, holdsPublishedParts };
}
