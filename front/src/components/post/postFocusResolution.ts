/**
 * What a `?focus=<post id>` deep link should do when the post is not on screen.
 *
 * Alerts, the bell, Telegram and the calendar all link to a tab that was decided
 * when the alert was written. By the time the user clicks, the post may live on
 * another tab, be hidden by the persisted account filter, or sit past the first
 * page — so the page resolves the post by id and acts on the answer.
 */
import { rowShownAt } from "@/lib/calendarTimelineItems"
import type { Post, PostStatus } from "@/types/post"
import type { ScheduledPost } from "@/types/scheduled-post"

export type FocusAction =
  /** Already on screen (or just prepended) — scroll and pulse it. */
  | { kind: "focus" }
  /** The post lives on another tab; go there and keep focusing (`published`: a post that went out). */
  | { kind: "switch-status"; status: PostStatus | "published" }
  /** The account filter is what hides it; drop the filter and refetch. */
  | { kind: "clear-account-filter" }
  /** Right tab, no filter in the way — it is simply past the loaded page. */
  | { kind: "prepend" }
  /**
   * A reply (it answers someone's reply on X). No Drafts tab lists replies —
   * they show under the reply they answer on the account's Data page — so go
   * there. `href` is null when the reply has no account to open.
   */
  | { kind: "account-data"; href: string | null }

const TAB_STATUSES: ReadonlySet<string> = new Set<PostStatus>(["draft", "scheduled", "archived"])

/** The tab a post is actually listed under. Unknown statuses fall back to Drafts. */
export function tabStatusFor(post: Post): PostStatus {
  return TAB_STATUSES.has(post.status) ? post.status : "draft"
}

/**
 * `filterConnectionId` is the persisted posts filter: an id, or null (all).
 * The list filters on the post's PRIMARY account, so that is what decides
 * visibility.
 */
export function isHiddenByAccountFilter(
  post: Post,
  filterConnectionId: string | null,
): boolean {
  if (!filterConnectionId) return false
  return post.socialConnectionId !== filterConnectionId
}

export function resolveFocusAction(input: {
  post: Post
  loadedPostIds: readonly string[]
  /** The open tab; Published lists no posts-table status, so a focus there always switches.
   *  All lists every draft and scheduled post and every post that went out. */
  statusParam: PostStatus | "published" | "all"
  filterConnectionId: string | null
}): FocusAction {
  const { post, loadedPostIds, statusParam, filterConnectionId } = input
  if (post.replyTo) {
    const connectionId = post.socialConnectionId
    return {
      kind: "account-data",
      href: connectionId
        ? `/accounts/${encodeURIComponent(connectionId)}/data?tab=received_replies`
        : null,
    }
  }
  if (loadedPostIds.includes(post.id)) return { kind: "focus" }
  const status = tabStatusFor(post)
  const delivered = (post.deliveredConnectionIds?.length ?? 0) > 0
  // Published lists every post with a delivery that went out, whatever its own status.
  const listed = statusParam === "all"
    ? status !== "archived" || delivered
    : statusParam === "published" ? delivered : status === statusParam
  // A post that went out and settled (archived) is listed under Published, never the Archive.
  if (!listed) return { kind: "switch-status", status: status === "archived" && delivered ? "published" : status }
  if (isHiddenByAccountFilter(post, filterConnectionId)) return { kind: "clear-account-filter" }
  return { kind: "prepend" }
}

/**
 * Guards the page's `focusHandledRef` for one async focus run.
 *
 * The page marks the id handled BEFORE it awaits the post, so a second render
 * does not start a duplicate run. But the effect re-runs whenever `posts`
 * changes — on a fresh load the list lands mid-await — and its cleanup cancels
 * the pending run. The rerun then saw the id already handled and exited, so
 * nothing ever acted on the focus: a reply never redirected, an archived post
 * never switched tab. `release` (in the cleanup) un-marks the id when the run
 * had not settled yet, so the rerun picks it up; `settle` (when the run ends)
 * keeps a finished run's mark.
 */
export function focusRunGuard(handledRef: { current: string | null }, id: string) {
  let settled = false
  return {
    settle: () => { settled = true },
    release: () => {
      if (!settled && handledRef.current === id) handledRef.current = null
    },
  }
}

/** Where a `?focus=` link puts a post in the calendar grid (`useCalendarFocus`). */
export interface CalendarFocusTarget {
  /** When its card sits: a delivery's time, a draft's event date. */
  at: Date
  /** The status filter that shows that card; null: All alone. */
  status: "drafts" | "scheduled" | "published" | "failed" | "archived" | null
  /** The accounts on that card (one card per post and time). */
  connectionIds: string[]
}

const LIVE_ROW = new Set(["pending", "reminded", "publishing"])

/**
 * The card a calendar focus link opens on: a draft at its event date (where
 * the grid draws drafts); a post with deliveries at its next one still to go
 * out, else the latest that went out, else the latest that failed — among the
 * filtered account's own when it has one, so the filter can stay. A post that
 * went out by Publish now alone (no delivery rows) at its last change, when
 * it settled; an archived post never sent, at its event date under the Archive.
 */
export function calendarFocusTarget(
  post: Post,
  rows: readonly ScheduledPost[],
  filterConnectionId: string | null,
): CalendarFocusTarget {
  if (post.status === "draft") {
    return { at: new Date(post.eventDate), status: "drafts", connectionIds: post.socialConnectionId ? [post.socialConnectionId] : [] }
  }
  const own = filterConnectionId ? rows.filter((r) => r.socialConnectionId === filterConnectionId) : []
  const pool = own.length > 0 ? own : rows
  const by = (dir: 1 | -1) => (a: ScheduledPost, b: ScheduledPost) => dir * (Date.parse(rowShownAt(a)) - Date.parse(rowShownAt(b)))
  const row =
    pool.filter((r) => LIVE_ROW.has(r.status)).sort(by(1))[0] ??
    pool.filter((r) => r.status === "published").sort(by(-1))[0] ??
    pool.filter((r) => r.status === "failed").sort(by(-1))[0] ??
    [...pool].sort(by(1))[0]
  if (!row) {
    const delivered = post.deliveredConnectionIds ?? []
    // Archived and never sent: the Archive's card, at its event date.
    if (delivered.length === 0 && post.status === "archived") {
      return { at: new Date(post.eventDate), status: "archived", connectionIds: post.socialConnectionId ? [post.socialConnectionId] : [] }
    }
    return { at: new Date(delivered.length > 0 ? post.updatedAt : post.eventDate), status: delivered.length > 0 ? "published" : null, connectionIds: delivered }
  }
  const at = new Date(rowShownAt(row))
  return {
    at,
    status: LIVE_ROW.has(row.status) ? "scheduled" : row.status === "published" ? "published" : row.status === "failed" ? "failed" : null,
    connectionIds: [...new Set(rows.filter((r) => Date.parse(r.scheduledAt) === Date.parse(row.scheduledAt)).map((r) => r.socialConnectionId))],
  }
}
