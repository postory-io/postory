/**
 * Pure calendar date helpers — no React, no component imports.
 *
 * They live here rather than in `components/calendar/upcomingHelpers` because
 * the calendar hooks (`useCalendarHistoryFeed`) need them
 * and a hook reaching into a component folder for a pure function is the wrong
 * direction. `upcomingHelpers` re-exports every name below, so the existing
 * component call sites are unchanged.
 */

/** Local "YYYY-MM-DD" for a Date (no UTC drift). */
export function dateToStr(d: Date): string {
  const yyyy = d.getFullYear();
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  return `${yyyy}-${mm}-${dd}`;
}

export function todayDateStr(): string {
  return dateToStr(new Date());
}

export function parseDateStr(s: string): Date {
  const [y, m, d] = s.split("-").map(Number);
  return new Date(y, m - 1, d);
}

export function shiftDateStr(s: string, days: number): string {
  const d = parseDateStr(s);
  d.setDate(d.getDate() + days);
  return dateToStr(d);
}
