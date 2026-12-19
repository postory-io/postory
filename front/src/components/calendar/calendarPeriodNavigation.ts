import {
  addDays,
  addMonths,
  addWeeks,
  endOfWeek,
  isSameDay,
  isSameMonth,
  isSameWeek,
  startOfWeek,
} from "date-fns";
import type { IntlShape } from "react-intl";

import type { CalendarView } from "./viewTypes";

/** The views the period navigation steps through: every calendar view. */
export type PickerView = CalendarView;

export function shiftCalendarPeriod(date: Date, view: PickerView, direction: number): Date {
  if (view === "day") return addDays(date, direction);
  if (view === "week") return addWeeks(date, direction);
  return addMonths(date, direction);
}

/** The controls row's ‹ period › group, in the app locale. */
export type PeriodInfo = {
  /** The actual range: "Wed, Nov 18" · "Nov 16 – 22, 2026" · "November 2026". */
  label: string;
  /** Its narrow form, for a row out of room: "Wed, Nov 18" · "Nov 16 – 22" · "Nov 2026". */
  shortLabel: string;
  /** The period holds today: the Today button has nowhere to go. */
  isCurrent: boolean;
  prevAria: string;
  nextAria: string;
};

/** The period a Day, Week or Month view shows around `date`, and whether it holds `today`. */
export function getPeriodInfo(view: PickerView, date: Date, intl: IntlShape, today: Date = new Date()): PeriodInfo {
  const shortLabel = shortPeriodLabel(intl, view, date);
  if (view === "week") {
    const s = startOfWeek(date, { weekStartsOn: 1 });
    const e = endOfWeek(date, { weekStartsOn: 1 });
    return {
      label: intl.formatDateTimeRange(s, e, { month: "short", day: "numeric", year: "numeric" }),
      shortLabel,
      isCurrent: isSameWeek(date, today, { weekStartsOn: 1 }),
      prevAria: intl.formatMessage({ id: "calendar.period.previous_week", defaultMessage: "Previous week" }),
      nextAria: intl.formatMessage({ id: "calendar.period.next_week", defaultMessage: "Next week" }),
    };
  }
  if (view === "month") {
    return {
      label: intl.formatDate(date, { month: "long", year: "numeric" }),
      shortLabel,
      isCurrent: isSameMonth(date, today),
      prevAria: intl.formatMessage({ id: "calendar.period.previous_month", defaultMessage: "Previous month" }),
      nextAria: intl.formatMessage({ id: "calendar.period.next_month", defaultMessage: "Next month" }),
    };
  }
  return {
    label: shortLabel,
    shortLabel,
    isCurrent: isSameDay(date, today),
    prevAria: intl.formatMessage({ id: "calendar.period.previous_day", defaultMessage: "Previous day" }),
    nextAria: intl.formatMessage({ id: "calendar.period.next_day", defaultMessage: "Next day" }),
  };
}

/** The period's narrow form, locale-formatted: "Fri, Sep 25" · "Sep 22 – 28" · "Sep 2026". */
export function shortPeriodLabel(intl: IntlShape, view: PickerView, d: Date): string {
  if (view === "day") return intl.formatDate(d, { weekday: "short", month: "short", day: "numeric" });
  if (view === "week") {
    const from = startOfWeek(d, { weekStartsOn: 1 });
    const to = endOfWeek(d, { weekStartsOn: 1 });
    return intl.formatDateTimeRange(from, to, { month: "short", day: "numeric" });
  }
  // Month and year only, cut after the last month/year part so a trailing literal does not crowd a 390 px row.
  const parts = intl.formatDateToParts(d, { month: "short", year: "numeric" });
  const last = parts.findLastIndex((p) => p.type === "month" || p.type === "year");
  return parts
    .slice(0, last + 1)
    .map((p) => p.value)
    .join("");
}
