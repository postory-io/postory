import { endOfDay, parseISO, startOfDay } from "date-fns";
import { apiRequest } from "@/services/api";
import { listScheduledPosts } from "@/services/scheduled-posts";
import { listPosts } from "@/services/posts";
import {
  archivedPostToTimelineItem,
  directFailureToTimelineItem,
  directPublicationToTimelineItem,
  draftPostToTimelineItem,
  scheduledPostToTimelineItem,
  shownScheduledPostToTimelineItem,
  type DirectPublication,
} from "@/lib/calendarTimelineItems";
import type { Post } from "@/types/post";
import type { ScheduledPost } from "@/types/scheduled-post";
import type { CalendarPostItem } from "@/types/calendar";

// Re-exported so the mappers keep their historical import path.
export { draftPostToTimelineItem, scheduledPostToTimelineItem };

/**
 * A window of local days as the UTC instants the API filters by: the first
 * day's local midnight to the last day's last local moment (a Warsaw Monday
 * 00:30 in winter is Sunday 23:30Z, and a bare "T00:00:00" read as UTC
 * missed it).
 */
export function windowInstants(startDate: string, endDate: string): { dateFrom: string; dateTo: string } {
  return {
    dateFrom: startOfDay(parseISO(startDate)).toISOString(),
    dateTo: endOfDay(parseISO(endDate)).toISOString(),
  };
}

/**
 * A window's cards. `truncated`: a read stopped at its page cap with more
 * left on the server — the calendar says so rather than drop them unseen.
 */
export type TimelineItems = CalendarPostItem[] & { truncated?: boolean };

/**
 * Fetch the posts for a date range and return one merged array.
 * `scope` is the account filter ("all" | connectionId | null).
 *
 * Scheduled rows, the "Publish now" deliveries that went out in the window
 * (they have no scheduled row) and, with `opts.includeDrafts`, unscheduled
 * drafts anchored to their event date; with `opts.includeArchived`, the
 * Archive's posts (`GET /api/posts?status=archived`: those Published cannot
 * show, so a post that went out is never doubled) at theirs.
 */
export async function getTimelineRange(
  startDate: string,
  endDate: string,
  scope: string | "all" | null,
  opts?: { includeDrafts?: boolean; includeArchived?: boolean; labelIds?: string[] },
): Promise<TimelineItems> {
  const connId = scope && scope !== "all" ? scope : undefined;
  const { dateFrom, dateTo } = windowInstants(startDate, endDate);
  const [scheduled, direct, drafts, archived, directFailed] = await Promise.all([
    listAllScheduled(connId, dateFrom, dateTo, opts?.labelIds),
    fetchDirectPublications(connId, dateFrom, dateTo, opts?.labelIds),
    fetchDraftPosts(connId, dateFrom, dateTo, opts?.includeDrafts ?? false, opts?.labelIds),
    fetchArchivedPosts(connId, dateFrom, dateTo, opts?.includeArchived ?? false, opts?.labelIds),
    fetchDirectFailures(connId, dateFrom, dateTo, opts?.labelIds),
  ]);

  // Cancelled posts stay on the timeline (shown muted + struck through) until the
  // user removes them — only the card's status styling marks them cancelled.
  const posts: CalendarPostItem[] = scheduled.rows.map(shownScheduledPostToTimelineItem);

  // A Publish now still going out is its post's card: the post is a draft until a copy is out.
  const going = new Set(direct.items.filter((item) => item.status === "publishing").map((item) => item.postId));
  const items: TimelineItems = [...posts, ...direct.items, ...drafts.filter((item) => !going.has(item.postId)), ...archived, ...directFailed];
  if (scheduled.truncated || direct.truncated || drafts.truncated || archived.truncated || directFailed.truncated) {
    items.truncated = true;
  }
  return items;
}

// The scheduled-posts list reads at most 500 rows a call: the window follows
// `total` page by page, so a row past the 500th is neither missing from the
// grid nor from its counts. The cap stops a runaway loop.
const SCHEDULED_PAGE = 500;
const MAX_SCHEDULED_PAGES = 20;

async function listAllScheduled(
  connectionId: string | undefined,
  dateFrom: string,
  dateTo: string,
  labelIds?: string[],
): Promise<{ rows: ScheduledPost[]; truncated: boolean }> {
  const out: ScheduledPost[] = [];
  let total = 0;
  for (let page = 0; page < MAX_SCHEDULED_PAGES; page++) {
    const res = await listScheduledPosts({
      dateFrom,
      dateTo,
      connectionId,
      limit: SCHEDULED_PAGE,
      offset: page * SCHEDULED_PAGE,
      // The toolbar's label filter (any of them).
      labelIds,
    });
    out.push(...res.scheduledPosts);
    total = res.total;
    if (res.scheduledPosts.length < SCHEDULED_PAGE || out.length >= res.total) return { rows: out, truncated: false };
  }
  return { rows: out, truncated: out.length < total };
}

const DIRECT_PAGE = 100;
const MAX_DIRECT_PAGES = 10;

interface PublicationsPage {
  publications: { delivered_at: string; direct?: DirectPublication | null }[];
  next_cursor?: string | null;
}

/** The window's "Publish now" deliveries (Published cards, and Publishing while one goes out), following the feed's cursor. */
async function fetchDirectPublications(
  connectionId: string | undefined,
  dateFrom: string,
  dateTo: string,
  labelIds?: string[],
): Promise<{ items: CalendarPostItem[]; truncated: boolean }> {
  const out: CalendarPostItem[] = [];
  let cursor: string | null | undefined;
  for (let page = 0; page < MAX_DIRECT_PAGES; page++) {
    const q = new URLSearchParams({ kind: "direct", publishing: "true", date_from: dateFrom, date_to: dateTo, limit: String(DIRECT_PAGE) });
    if (connectionId) q.set("social_connection_id", connectionId);
    if (cursor) q.set("cursor", cursor);
    const res = await apiRequest<PublicationsPage>(`/api/v1/calendar/history/publications?${q}`);
    for (const p of res.publications) if (p.direct) out.push(directPublicationToTimelineItem(p.direct));
    cursor = res.next_cursor;
    if (!cursor) break;
  }
  return { items: filterByLabels(out, labelIds), truncated: !!cursor };
}

/**
 * The window's failed "Publish now" deliveries still waiting on the user:
 * they have no scheduled row, so the posts list's Failed page (dated and
 * filtered by the failed attempt) gives their posts, each failure a Failed card.
 */
async function fetchDirectFailures(
  connectionId: string | undefined,
  dateFrom: string,
  dateTo: string,
  labelIds?: string[],
): Promise<TimelineItems> {
  const from = Date.parse(dateFrom);
  const to = Date.parse(dateTo);
  const out: TimelineItems = [];
  let cursor: string | undefined = undefined;
  for (let i = 0; i < MAX_POST_PAGES; i++) {
    const res = await listPosts("scheduled", POSTS_PAGE, cursor, connectionId, undefined, dateFrom, dateTo, labelIds, "failed");
    for (const post of res.posts) {
      for (const d of post.failedDeliveries ?? []) {
        const at = Date.parse(d.failedAt);
        if (connectionId && d.socialConnectionId !== connectionId) continue;
        if (at < from || at > to) continue;
        out.push(directFailureToTimelineItem(post, d));
      }
    }
    if (!res.hasMore || !res.nextCursor) return out;
    cursor = res.nextCursor;
  }
  out.truncated = true;
  return out;
}

// The posts endpoint caps `limit` at 100 (unlike scheduled-posts at 500), so we
// page through with a cursor rather than over-asking — a single limit>100 call
// 422s. The safety cap stops a runaway loop; 10 pages (1000 posts) per status in
// one window is far more than any real calendar range.
const POSTS_PAGE = 100;
const MAX_POST_PAGES = 10;

/** Fetch every post of a status within an event-date window, following cursors. */
async function listAllPosts(
  status: "draft" | "archived",
  connectionId: string | undefined,
  dateFrom: string,
  dateTo: string,
): Promise<{ posts: Post[]; truncated: boolean }> {
  const out: Post[] = [];
  let cursor: string | undefined = undefined;
  for (let i = 0; i < MAX_POST_PAGES; i++) {
    const res = await listPosts(
      status,
      POSTS_PAGE,
      cursor,
      connectionId,
      undefined,
      dateFrom,
      dateTo,
    );
    out.push(...res.posts);
    if (!res.hasMore || !res.nextCursor) return { posts: out, truncated: false };
    cursor = res.nextCursor;
  }
  return { posts: out, truncated: true };
}

/**
 * Fetch unscheduled posts for an event-date window only when the calendar's
 * status filter can show drafts (All, Drafts). Keeping the guard here prevents
 * every calendar surface from issuing a hidden draft request when it cannot.
 */
export async function fetchDraftPosts(
  connectionId: string | undefined,
  dateFrom: string,
  dateTo: string,
  includeDrafts: boolean,
  labelIds?: string[],
): Promise<TimelineItems> {
  if (!includeDrafts) return [];
  const drafts = await listAllPosts("draft", connectionId, dateFrom, dateTo);
  const items: TimelineItems = filterByLabels(drafts.posts.map(draftPostToTimelineItem), labelIds);
  if (drafts.truncated) items.truncated = true;
  return items;
}

/** The Archive's posts of an event-date window (`opts.includeArchived`), as cards that read Archived. */
export async function fetchArchivedPosts(
  connectionId: string | undefined,
  dateFrom: string,
  dateTo: string,
  includeArchived: boolean,
  labelIds?: string[],
): Promise<TimelineItems> {
  if (!includeArchived) return [];
  const archived = await listAllPosts("archived", connectionId, dateFrom, dateTo);
  const items: TimelineItems = filterByLabels(archived.posts.map(archivedPostToTimelineItem), labelIds);
  if (archived.truncated) items.truncated = true;
  return items;
}

/**
 * Keep the cards carrying any of `labelIds` (none chosen keeps every card).
 * The posts list has no label query, so drafts are filtered here; a draft
 * whose labels the client does not read counts as carrying none.
 */
export function filterByLabels(items: CalendarPostItem[], labelIds?: string[]): CalendarPostItem[] {
  if (!labelIds?.length) return items;
  const wanted = new Set(labelIds);
  return items.filter((it) => (it.labels ?? []).some((l) => wanted.has(l.id)));
}
