/**
 * The fixed week the agent-task cards draw (`AgentTaskCard`): dates only, so
 * every day and time is the locale's own format.
 */

/** Monday of that week; local noon so no zone shifts the day. */
const WEEK_START = new Date(2026, 10, 23, 12, 0, 0);

/** The seven days of that week, Monday first. */
export const WEEK_DAYS: readonly Date[] = Array.from({ length: 7 }, (_, i) => {
  const d = new Date(WEEK_START);
  d.setDate(WEEK_START.getDate() + i);
  return d;
});

/** The day's three slots: morning, midday and evening (hour of day). */
export const SLOT_HOURS = [9, 13, 18] as const;

/** A slot on that week: day 0..6 (Mon..Sun), row 0..2 (SLOT_HOURS). */
export interface WeekSlot {
  day: number;
  row: number;
}

/** That slot as a Date. */
export function slotDate({ day, row }: WeekSlot): Date {
  const d = new Date(WEEK_DAYS[day]);
  d.setHours(SLOT_HOURS[row], 0, 0, 0);
  return d;
}
