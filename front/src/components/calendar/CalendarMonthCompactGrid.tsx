"use client";

import { format, isSameMonth, isToday } from "date-fns";
import { useIntl } from "react-intl";

import { isDayPast } from "@/components/post/scheduleTime";
import { useClientNow } from "@/hooks/useClientNow";
import { cn } from "@/lib/utils";
import type { CalendarPostItem } from "@/types/calendar";

interface Props {
  /** Any day inside the displayed month. */
  currentDate: Date;
  /** The six-week grid's days, Monday first (CalendarMonthView's `days`). */
  days: Date[];
  byDate: Map<string, CalendarPostItem[]>;
  /** A tapped day: the caller opens it (the phone's week = that day's stepper). */
  onOpenDay: (day: Date) => void;
}

function needsAttention(it: CalendarPostItem): boolean {
  return it.status === "failed";
}

/**
 * The month on a phone: all seven columns fit (no sideways scroll), each cell
 * the date plus a dot and a count — red when a post in it failed. The cards, drag-to-reschedule and per-cell add stay on the wider
 * grid; a tap opens the day instead.
 */
export function CalendarMonthCompactGrid({ currentDate, days, byDate, onOpenDay }: Props) {
  const intl = useIntl();
  const now = useClientNow();
  return (
    <div className="flex flex-col">
      <div className="grid grid-cols-7 border-b border-border" aria-hidden>
        {days.slice(0, 7).map((d) => (
          <div key={d.getDay()} className="py-1.5 text-center text-[11px] font-medium text-muted-foreground">
            {intl.formatDate(d, { weekday: "narrow" })}
          </div>
        ))}
      </div>
      <div data-testid="calendar-month-grid" className="grid grid-cols-7">
        {days.map((day) => {
          const key = format(day, "yyyy-MM-dd");
          const dayItems = byDate.get(key) ?? [];
          const count = dayItems.length;
          const attention = dayItems.some(needsAttention);
          const today = isToday(day);
          const past = !!now && isDayPast(day, now);
          return (
            <button
              key={key}
              type="button"
              data-testid="calendar-slot"
              data-date={key}
              data-past={past}
              onClick={() => onOpenDay(day)}
              aria-label={intl.formatMessage(
                {
                  id: "calendar.month.compact_cell_aria",
                  defaultMessage: "{date}: {count, plural, =0 {nothing planned} one {# item} other {# items}}",
                },
                { date: intl.formatDate(day, { weekday: "long", month: "long", day: "numeric" }), count },
              )}
              className={cn(
                "flex h-14 min-w-0 flex-col items-center justify-start gap-1 border-b border-r border-border pt-1.5 transition-colors hover:bg-muted/40",
                !isSameMonth(day, currentDate) && "opacity-40",
                past && "calendar-past",
              )}
            >
              <span
                className={cn(
                  "grid size-6 place-items-center font-mono text-[11px] tabular-nums",
                  today && "bg-accent text-accent-foreground",
                )}
              >
                {format(day, "d")}
              </span>
              {count > 0 && (
                <span className="inline-flex items-center gap-0.5 text-[10px] font-medium tabular-nums text-foreground-tertiary">
                  <span
                    className={cn("size-1.5 rounded-full", attention ? "bg-destructive" : "bg-foreground/50")}
                    aria-hidden
                  />
                  {count}
                </span>
              )}
            </button>
          );
        })}
      </div>
    </div>
  );
}
