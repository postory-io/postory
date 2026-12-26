import { apiRequest } from "./api"

/**
 * A post repeating on an interval, over
 * `back/app/api/routes/post_repeat.py`: a new post per occurrence, made by the
 * beat from the post's own delivery time. Login session only (the web).
 * Hand-typed until the Phase 1 contract regeneration.
 */

export const REPEAT_INTERVALS = ["1d", "3d", "1w", "2w", "1m"] as const
export type RepeatInterval = (typeof REPEAT_INTERVALS)[number]

/** X refuses a post identical to a recent one of the same account. */
export const X_DUPLICATE_CONTENT = "x_duplicate_content"

export interface RepeatWarning {
  code: typeof X_DUPLICATE_CONTENT
  connection_ids: string[]
}

export interface PostRepeat {
  post_id: string
  interval: RepeatInterval | null
  until: string | null
  /** Null when none is left, and while the series is paused. */
  next_occurrence_at: string | null
  /** Set when this post is one occurrence of a series: the series' original. */
  source_post_id: string | null
  /** The copy left as an unscheduled draft that the series waits on; null: not paused. */
  paused_by_post_id: string | null
  warnings: RepeatWarning[]
}

export interface RepeatChoice {
  interval: RepeatInterval
  /** ISO: the last moment an occurrence may fall; null: no end. */
  until: string | null
}

const STEP_DAYS: Record<Exclude<RepeatInterval, "1m">, number> = { "1d": 1, "3d": 3, "1w": 7, "2w": 14 }

/**
 * A series' first copy: one interval after its earliest delivery (`anchorIso`),
 * as the server counts it (`posts/repeat.py` `next_occurrence`): on the wall
 * clock of the user's saved zone, which is this browser's, so the hour holds
 * over a clock change; a month from the 31st lands on the month's last day.
 * Null for no anchor.
 */
export function firstRepeatCopyAt(anchorIso: string | null | undefined, interval: RepeatInterval): Date | null {
  const next = anchorIso ? new Date(anchorIso) : null
  if (!next || Number.isNaN(next.getTime())) return null
  const day = next.getDate()
  if (interval !== "1m") {
    next.setDate(day + STEP_DAYS[interval])
    return next
  }
  const lastDay = new Date(next.getFullYear(), next.getMonth() + 2, 0).getDate()
  next.setMonth(next.getMonth() + 1, Math.min(day, lastDay))
  return next
}

export function getPostRepeat(postId: string): Promise<PostRepeat> {
  return apiRequest<PostRepeat>(`/api/posts/${postId}/repeat`)
}

/** Repeat a scheduled or published post (409 while it has no delivery time). */
export function setPostRepeat(postId: string, choice: RepeatChoice): Promise<PostRepeat> {
  return apiRequest<PostRepeat>(`/api/posts/${postId}/repeat`, {
    method: "PUT",
    body: { interval: choice.interval, until: choice.until },
  })
}

/** Stop repeating: no new copies; the ones made stay. */
export function clearPostRepeat(postId: string): Promise<PostRepeat> {
  return apiRequest<PostRepeat>(`/api/posts/${postId}/repeat`, { method: "DELETE" })
}
