import type { ClientReviewSummary } from "@/services/postReview";
import type { CalendarPostPatch, CalendarPostItem } from "@/types/calendar";

/**
 * What an inline post action changed, plus the one thing a per-row patch cannot
 * express: an action that took the WHOLE post off the scheduled feed.
 *
 * "Move to Drafts" runs post-wide (`POST /posts/{id}/unschedule` drops every
 * non-published row), so patching only the clicked card left the sibling
 * accounts' cards on screen until the refetch landed — the user watched a card
 * they never touched disappear seconds later, on another day.
 */
export type PostFeedPatch = CalendarPostPatch & {
  /** Post id — set when the action removed every row of this post. */
  postId?: string;
};

/**
 * Apply an inline post action's outcome to a timeline list, so the card repaints
 * the moment the request succeeds instead of when the feed's refetch lands.
 *
 * Every calendar feed re-fetches its whole loaded window after a mutation (and
 * the List feed's infinite scroll is often walking the same endpoints at the
 * same time), so that round-trip can take seconds — long enough for a cancel to
 * look like it did nothing. The patch is optimistic; the refetch stays
 * authoritative.
 *
 * Returns the same array reference when nothing matched, so a no-op patch can't
 * trigger a re-render.
 */
export function applyPostPatch<T extends CalendarPostItem>(
  items: T[],
  patch: PostFeedPatch | undefined,
): T[] {
  if (!patch) return items;
  const isTarget = (it: T) => it.type === "post" && it.id === patch.id;
  if (!items.some(isTarget)) return items;
  if (patch.removed) {
    // A post-wide removal takes the sibling accounts' cards with it; the
    // clicked row alone would leave deliveries on screen that no longer exist.
    const postId = patch.postId;
    return items.filter((it) =>
      postId ? !(it.type === "post" && it.postId === postId) : !isTarget(it),
    );
  }
  if (!patch.status) return items;
  return items.map((it) =>
    isTarget(it) ? ({ ...it, status: patch.status } as T) : it,
  );
}

/**
 * Put a post's new client review on every item of that post —
 * its draft card and each account's scheduled row. The same array back when no
 * item is the post's.
 */
export function applyClientReview<T extends CalendarPostItem>(
  items: T[],
  postId: string,
  review: ClientReviewSummary | null,
): T[] {
  if (!items.some((it) => it.postId === postId)) return items;
  return items.map((it) => {
    if (it.postId !== postId) return it;
    const next = { ...it };
    if (review) next.clientReview = review;
    else delete next.clientReview;
    return next;
  });
}
