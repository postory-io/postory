// front/src/app/[lang]/(protected)/calendar/_lib/types.ts
import type { CalendarView } from "@/components/calendar/viewTypes";

/** The calendar's grid views plus "posts": the page's list mode (Drafts · Scheduled · Published). */
export type CalendarPageView = CalendarView | "posts";

/** The page's two modes: the calendar grid views, or the posts list. */
export type CalendarPageMode = "calendar" | "list";

// URL slug "list" maps to internal view "posts" (the list mode). Everything
// else is identical, but for the retired Today agenda: an old `?view=today`
// link opens the Day view (on today's date, the page's start).
export const URL_TO_VIEW: Record<string, CalendarPageView> = {
  today: "day",
  month: "month",
  week: "week",
  day: "day",
  list: "posts",
};

export const VIEW_TO_URL: Record<CalendarPageView, string> = {
  month: "month",
  week: "week",
  day: "day",
  posts: "list",
};

export function scopeOf(filterConnectionId: string | null): "all" | string {
  return filterConnectionId ?? "all";
}

export function readableError(e: unknown): string {
  if (e instanceof Error) return e.message;
  if (typeof e === "string") return e;
  return "Something went wrong";
}
