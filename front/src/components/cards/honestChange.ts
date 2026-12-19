/**
 * Fewer posts than this in the window and a change is noise, not a trend: two
 * posts read "Views −76%, Engagements −81%".
 */
export const MIN_POSTS_FOR_CHANGE = 3;

/**
 * The change pill a figure may show: none when either period is empty, or when
 * the window holds fewer than `MIN_POSTS_FOR_CHANGE` posts. A 0 now reads
 * "−100%" when it is almost always no posts in the window or metrics not yet
 * read, never a real collapse. The backend already sends
 * null for a 0 baseline; this also guards the current side.
 */
export function honestChange(current: number, change: number | null, posts: number): number | null {
  if (change == null || !Number.isFinite(change) || current === 0) return null;
  if (posts < MIN_POSTS_FOR_CHANGE) return null;
  return change;
}
