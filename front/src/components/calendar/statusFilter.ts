import { groupCalendarItems } from "@/lib/calendarGroups";
import { safeLocalStorage } from "@/lib/safeStorage";
import { STORAGE_KEYS } from "@/lib/storageKeys";
import type { CalendarPostItem } from "@/types/calendar";

/**
 * The one status vocabulary of the Calendar and its List (
 * `?status=` in both modes): every post, or only the drafts, what is still to go
 * out, what went out, what failed, or the Archive (archived posts Published
 * cannot show) — Failed, then Archive, last. Cancelled and skipped deliveries
 * show under All alone; All never shows the Archive's posts.
 */
export const STATUS_FILTERS = ["all", "drafts", "scheduled", "published", "failed", "archived"] as const;
export type CalendarStatusFilter = (typeof STATUS_FILTERS)[number];
export type StatusCounts = Record<CalendarStatusFilter, number>;

/** What older builds wrote: the List's `draft`, the Calendar's `posted`. */
const LEGACY: Record<string, CalendarStatusFilter> = { draft: "drafts", posted: "published" };

export function parseStatusFilter(raw: string | null | undefined): CalendarStatusFilter | null {
  if (!raw) return null;
  if ((STATUS_FILTERS as readonly string[]).includes(raw)) return raw as CalendarStatusFilter;
  return LEGACY[raw] ?? null;
}

/**
 * The status last picked in either mode — one memory for both (a pick in the
 * List opens the Calendar on it and back). An older build kept the List's tab
 * under its own key: read once when the shared one is unset, then dropped.
 */
export function readRememberedStatus(): CalendarStatusFilter {
  const legacy = safeLocalStorage.getItem(STORAGE_KEYS.postsListTab);
  if (legacy !== null) safeLocalStorage.removeItem(STORAGE_KEYS.postsListTab);
  const saved = safeLocalStorage.getItem(STORAGE_KEYS.calendarStatusFilter);
  const parsed = parseStatusFilter(saved ?? legacy);
  const value = parsed && isRememberedStatus(parsed) ? parsed : "all";
  // Written back in the shared vocabulary (an old `posted` becomes `published`).
  if (saved !== (value === "all" ? null : value)) rememberStatus(value);
  return value;
}

/**
 * Whether a pick is kept for a later visit with no `?status=`: the Archive is
 * not — a visit never opens on it; the last other pick stays.
 */
export function isRememberedStatus(s: CalendarStatusFilter): boolean {
  return s !== "archived";
}

/** Remember a pick (All: nothing stored; the Archive: the last other pick kept). */
export function rememberStatus(s: CalendarStatusFilter): void {
  if (!isRememberedStatus(s)) return;
  if (s === "all") safeLocalStorage.removeItem(STORAGE_KEYS.calendarStatusFilter);
  else safeLocalStorage.setItem(STORAGE_KEYS.calendarStatusFilter, s);
}

/** The filter a row (one delivery, a draft, an archived post) falls under besides All. */
export function statusClassOf(item: CalendarPostItem): Exclude<CalendarStatusFilter, "all"> | null {
  if (item.postStatus === "archived") return "archived";
  if (item.postStatus) return "drafts";
  switch (item.status) {
    case "pending":
    case "reminded":
    case "publishing":
      return "scheduled";
    case "published":
      return "published";
    case "failed":
      return "failed";
    default:
      return null;
  }
}

/**
 * The rows the filter shows (All: every one but the Archive's, and a draft whose
 * Publish now failed everywhere — its Failed card stands for it until a retry
 * or a Dismiss); a group card then carries only those.
 */
export function filterByStatus(items: CalendarPostItem[], filter: CalendarStatusFilter): CalendarPostItem[] {
  if (filter === "all") return items.filter((it) => statusClassOf(it) !== "archived" && !it.draftFailed);
  return items.filter((it) => statusClassOf(it) === filter);
}

/**
 * How many cards each filter would show, over every row read for the window
 * (drafts included, whatever filter is on, so no count changes with the
 * chip; a post on several accounts at one time is one card).
 */
export function statusCounts(items: CalendarPostItem[]): StatusCounts {
  const counts = {} as StatusCounts;
  for (const f of STATUS_FILTERS) counts[f] = groupCalendarItems(filterByStatus(items, f)).length;
  return counts;
}
