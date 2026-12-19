/**
 * Day labels for the posts lists (by date, Scheduled) and the calendar.
 *
 * The pure date helpers below live in `@/lib/calendarDates` — the calendar
 * hooks import them from there — and are re-exported here so every existing
 * component call site keeps working unchanged.
 */
import type { IntlShape } from "react-intl";

import { parseDateStr, shiftDateStr, todayDateStr } from "@/lib/calendarDates";

export {
  dateToStr,
  parseDateStr,
  shiftDateStr,
  todayDateStr,
} from "@/lib/calendarDates";

/** The year, only for a day outside the current one, so "Mon, Oct 13" of last year is told apart. */
function yearIfOther(s: string): { year?: "numeric" } {
  return s.slice(0, 4) === todayDateStr().slice(0, 4) ? {} : { year: "numeric" };
}

/** "Today" / "Tomorrow" / "Yesterday", else a short weekday-month-day label (with the year outside this one), in the app locale. */
export function dateLabel(s: string, intl: IntlShape): string {
  const today = todayDateStr();
  if (s === today) return intl.formatMessage({ id: "calendar.period.today", defaultMessage: "Today" });
  if (s === shiftDateStr(today, 1)) {
    return intl.formatMessage({ id: "calendar.period.tomorrow", defaultMessage: "Tomorrow" });
  }
  if (s === shiftDateStr(today, -1)) {
    return intl.formatMessage({ id: "calendar.period.yesterday", defaultMessage: "Yesterday" });
  }
  return intl.formatDate(parseDateStr(s), { weekday: "short", month: "short", day: "numeric", ...yearIfOther(s) });
}

/** "Wednesday, July 22" in the app locale ("Monday, October 13, 2025" outside this year). */
export function dateSubLabel(s: string, intl: IntlShape): string {
  return intl.formatDate(parseDateStr(s), { weekday: "long", month: "long", day: "numeric", ...yearIfOther(s) });
}
