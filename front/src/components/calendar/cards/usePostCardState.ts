"use client";
import { useClientNow } from "@/hooks/useClientNow";
import { draftTargetIds } from "@/lib/calendarTimelineItems";
import { hasAccountVariants, rowsOf } from "@/lib/calendarGroups";
import { useHeldReason, useLiveConnectionIds } from "../heldConnections";
import type { CalendarPostItem } from "@/types/calendar";

/**
 * A reminder post is "overdue" when it's a manual (reminder-mode) post that is
 * still pending and its scheduled time has already passed — the user needs to
 * act on it. `now` is null before the client clock resolves (treated as
 * not-yet-overdue to avoid a hydration mismatch).
 */
export function isOverdue(item: CalendarPostItem, now: Date | null): boolean {
  if (!now) return false;
  return (
    item.mode === "reminder" &&
    item.status === "pending" &&
    new Date(item.scheduledAt).getTime() < now.getTime()
  );
}

/** What a post card shows, derived once from its item (or group) and the account roster. */
export function usePostCardState(item: CalendarPostItem) {
  // Ticks so a pending reminder flips to "overdue" at its time without a reload.
  const now = useClientNow();
  const rows = rowsOf(item);
  // An account whose plan is paused, or that is suspended over the plan's
  // account cap, publishes nothing until that is fixed — so its row is not
  // "overdue", it is held, and saying "overdue" blamed the user for waiting.
  const heldReason = useHeldReason(item.socialConnectionId || null);
  const isHeld =
    !item.postStatus &&
    !!heldReason &&
    (item.status === "pending" || item.status === "reminded");
  const overdue = rows.some((r) => isOverdue(r, now)) && !isHeld;
  // An unscheduled draft (shown while the status filter shows drafts): neutral, dashed, no
  // schedule affordances (it has no ScheduledPost row to act on).
  const isDraft = item.postStatus === "draft";
  // A post in the Archive (the Archive filter alone): no delivery either, and
  // never a draft — it reads Archived and only restores or deletes.
  const archived = item.postStatus === "archived";
  const unscheduled = isDraft || archived;
  // A draft can target several accounts while carrying one as its primary.
  // Only accounts still on the roster count: a draft keeps the per-account
  // settings key of an account disconnected long ago.
  const targetIds = useLiveConnectionIds(unscheduled ? draftTargetIds(item) : []);
  const extraTargets = unscheduled ? Math.max(0, targetIds.length - 1) : 0;
  const published = !unscheduled && item.status === "published";
  // Cancelled and skipped both read as muted, struck-through terminal states.
  const muted = !unscheduled && (item.status === "cancelled" || item.status === "skipped");
  const group = rows.length > 1;
  const media = item.media ?? (item.previewMedia ? [item.previewMedia] : []);
  return {
    rows,
    group,
    heldReason,
    isHeld,
    overdue,
    isDraft,
    archived,
    /** No delivery on the card (a draft, an archived post): no row to act on. */
    unscheduled,
    extraTargets,
    published,
    muted,
    media,
    variants: group && hasAccountVariants(item),
    // A post deleted from its platform has no live link to view.
    viewUrl: published && !item.platformDeleted && !group ? item.platformPostUrl : null,
  };
}

export type PostCardState = ReturnType<typeof usePostCardState>;
