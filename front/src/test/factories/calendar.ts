/**
 * Calendar factories (FE domain shape).
 *
 * The presets are the point: every post state renders a different card, and
 * naming them (`failedPost()`, `draftItem()`) is what keeps a calendar test
 * readable at the top of the file instead of buried in a 25-key literal.
 */
import type { CalendarPostItem } from "@/types/calendar";

import { backendIso, AT_DATE, localDateKey } from "../support/time";
import { uuid } from "../support/ids";

/** The calendar's canonical fixture date — a Wednesday. */
export const CALENDAR_DATE = "2026-07-15";

/* ------------------------------------------------------------------ *
 * Timeline posts
 * ------------------------------------------------------------------ */

export function calendarPostItem(overrides: Partial<CalendarPostItem> = {}): CalendarPostItem {
  return {
    type: "post",
    id: uuid(),
    postId: uuid(),
    date: CALENDAR_DATE,
    startTime: "09:00:00",
    scheduledAt: backendIso(AT_DATE),
    mode: "auto",
    status: "pending",
    contentPreview: "hello world",
    isThread: false,
    failureCode: null,
    mediaReason: null,
    platformPostUrl: null,
    previewMedia: null,
    socialConnectionId: uuid(),
    socialConnectionPlatform: "x",
    socialConnectionUsername: "tester",
    socialConnectionAvatarUrl: null,
    ...overrides,
  };
}

export const reminderPost = (o: Partial<CalendarPostItem> = {}) =>
  calendarPostItem({ mode: "reminder", ...o });

export const failedPost = (failureCode: string | null = "client_error", o: Partial<CalendarPostItem> = {}) =>
  calendarPostItem({ status: "failed", failureCode, ...o });

export const cancelledPost = (o: Partial<CalendarPostItem> = {}) =>
  calendarPostItem({ status: "cancelled", ...o });

/** A delivered row: it went out with a platform id (a hand-marked reminder has none). */
export const publishedPost = (
  platformPostUrl = "https://x.com/tester/status/1234567890",
  o: Partial<CalendarPostItem> = {},
) => calendarPostItem({ status: "published", platformPostUrl, hasPlatformIds: true, ...o });

/**
 * An unscheduled draft card. There is no ScheduledPost row, so the id is
 * `draft:<postId>` and `socialConnectionId` is "" — components branch on both.
 */
export function draftItem(o: Partial<CalendarPostItem> = {}): CalendarPostItem {
  const postId = o.postId ?? uuid();
  return calendarPostItem({
    id: `draft:${postId}`,
    postId,
    postStatus: "draft",
    socialConnectionId: "",
    socialConnectionPlatform: null,
    socialConnectionUsername: null,
    ...o,
  });
}

/** A post in the Archive, as the calendar's Archive filter shows it: no delivery, id `archived:<postId>`. */
export function archivedItem(o: Partial<CalendarPostItem> = {}): CalendarPostItem {
  const postId = o.postId ?? uuid();
  return draftItem({ id: `archived:${postId}`, postId, postStatus: "archived", ...o });
}

/** `YYYY-MM-DD` for a date offset from the canonical calendar date. */
export function calendarDateOffset(days: number): string {
  return localDateKey(new Date(`${CALENDAR_DATE}T12:00:00Z`).getTime() + days * 86_400_000);
}
