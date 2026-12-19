/** Local midnight of the Monday of `date`'s week, ISO. */
export function weekStartOf(date: Date): string {
  const monday = new Date(date.getFullYear(), date.getMonth(), date.getDate());
  monday.setDate(monday.getDate() - ((monday.getDay() + 6) % 7));
  return monday.toISOString();
}

/** Local midnight of `date`'s day, ISO: a calendar view's seven days start there. */
export function dayStartOf(date: Date): string {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate()).toISOString();
}

/** The local midnight that ends the seven days from `weekStart`, ISO (a clock-change week is not 7 × 24 h). */
export function weekEndOf(weekStart: string): string {
  const start = new Date(weekStart);
  return new Date(start.getFullYear(), start.getMonth(), start.getDate() + 7).toISOString();
}

/**
 * The week ‹ or › opens from seven days that start on any day (a reply's "Thu – Wed"):
 * the calendar week next to them, so no day is skipped.
 */
export function weekBeside(weekStart: string, direction: -1 | 1): string {
  const start = new Date(weekStart);
  return weekStartOf(new Date(start.getFullYear(), start.getMonth(), start.getDate() + (direction === 1 ? 7 : -1)));
}
