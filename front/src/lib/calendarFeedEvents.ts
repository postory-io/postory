"use client";
import { useEffect } from "react";

import { scheduledPostToTimelineItem } from "@/lib/calendarTimelineItems";
import type { ClientReviewSummary } from "@/services/postReview";
import type { CalendarPostItem } from "@/types/calendar";
import type { ScheduledPost } from "@/types/scheduled-post";

/**
 * "These schedule rows now exist" — broadcast the moment the server confirms
 * them, so whichever calendar feed is on screen can show the card immediately.
 *
 * Every feed reloads by re-fetching its whole loaded window (the List feed's
 * grows to the 6-month horizon on its own, because its infinite scroll keeps
 * walking while the sentinel is visible). That round-trip is what a freshly
 * scheduled post used to wait on — long enough to read as "it didn't save, let
 * me reload". The refetch still runs and stays authoritative; this only fills
 * the gap.
 *
 * A window event rather than props: the composer that creates these rows is
 * shared with the posts list and sits four layers above the feeds.
 *
 * Feeds MUST drop items outside their own window — otherwise a post scheduled
 * past the loaded range flashes in and is dropped by the next refetch.
 */
export const CALENDAR_POSTS_ADDED = "calendar:posts-added";

export function announceScheduledPosts(rows: ScheduledPost[]): void {
  if (typeof window === "undefined" || rows.length === 0) return;
  const items = rows
    // Only rows that can appear on a timeline as themselves; a row that is
    // already finished came from a different flow and is not ours to inject.
    .filter((row) => row.status === "pending" || row.status === "reminded")
    .map(scheduledPostToTimelineItem);
  if (items.length === 0) return;
  window.dispatchEvent(new CustomEvent(CALENDAR_POSTS_ADDED, { detail: items }));
}

/** Subscribe to the broadcast. `onItems` must filter by the feed's own window. */
export function useCalendarPostsAdded(
  onItems: (items: CalendarPostItem[]) => void,
): void {
  useEffect(() => {
    const handler = (event: Event) => {
      const items = (event as CustomEvent<CalendarPostItem[]>).detail;
      if (Array.isArray(items) && items.length > 0) onItems(items);
    };
    window.addEventListener(CALENDAR_POSTS_ADDED, handler);
    return () => window.removeEventListener(CALENDAR_POSTS_ADDED, handler);
  }, [onItems]);
}

/**
 * "This post's client review changed" — the review control
 * (a card's menu, the composer) made, revoked or re-read the request, so every
 * card of the post repaints its badge and menu row at once: a post on several
 * accounts has one review for all its cards.
 */
export const CLIENT_REVIEW_CHANGED = "calendar:client-review-changed";

export type ClientReviewChange = { postId: string; review: ClientReviewSummary | null };

export function announceClientReview(postId: string, review: ClientReviewSummary | null): void {
  if (typeof window === "undefined" || !postId) return;
  window.dispatchEvent(new CustomEvent<ClientReviewChange>(CLIENT_REVIEW_CHANGED, { detail: { postId, review } }));
}

export function useClientReviewChanged(onChange: (change: ClientReviewChange) => void): void {
  useEffect(() => {
    const handler = (event: Event) => {
      const change = (event as CustomEvent<ClientReviewChange>).detail;
      if (change?.postId) onChange(change);
    };
    window.addEventListener(CLIENT_REVIEW_CHANGED, handler);
    return () => window.removeEventListener(CLIENT_REVIEW_CHANGED, handler);
  }, [onChange]);
}
