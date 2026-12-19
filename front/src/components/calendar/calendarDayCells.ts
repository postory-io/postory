import { shiftDateStr } from "@/lib/calendarDates";
import type { CalendarPostItem } from "@/types/calendar";

export interface CalendarDayCell {
  date: string;
  hour: number;
  isPreviousDay: boolean;
  isNextDay: boolean;
}

/** A selected day is 00–23; Today adds Tomorrow and a prior hour only at midnight. */
export function calendarDayCells(dayKey: string, todayTail: boolean, showPreviousHour = false): CalendarDayCell[] {
  const day = Array.from({ length: 24 }, (_, hour) => ({
    date: dayKey,
    hour,
    isPreviousDay: false,
    isNextDay: false,
  }));
  if (!todayTail) return day;
  return [
    ...(showPreviousHour ? [{ date: shiftDateStr(dayKey, -1), hour: 23, isPreviousDay: true, isNextDay: false }] : []),
    ...day,
    ...Array.from({ length: 24 }, (_, hour) => ({
      date: shiftDateStr(dayKey, 1),
      hour,
      isPreviousDay: false,
      isNextDay: true,
    })),
  ];
}

/** The items Day draws in these cells (its date and hour); what it read for an edge it does not draw is left out. */
export function renderedDayItems(items: CalendarPostItem[], cells: CalendarDayCell[]): CalendarPostItem[] {
  const keys = new Set(cells.map((c) => `${c.date}|${c.hour}`));
  return items.filter((it) => {
    const h = it.startTime ? Number(it.startTime.slice(0, 2)) : NaN;
    return Number.isFinite(h) && keys.has(`${it.date}|${h}`);
  });
}
