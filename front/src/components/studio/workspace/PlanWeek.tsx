"use client";

import { useEffect, useRef } from "react";
import { useIntl } from "react-intl";

import { dateSubLabel, dateToStr } from "@/components/calendar/upcomingHelpers";
import { PostDateSection, dayMonthLabel, postsDateLabel } from "@/components/post/PostsByDateList";

import { PlanEntryList, type PlanEntryActions } from "./PlanEntries";
import { dayKey, daysOf, type PlanEntry } from "./planItems";
import type { StudioAccountRef } from "./types";

export interface PlanWeekProps extends PlanEntryActions {
  /** The week's first day (local midnight), ISO. */
  weekStart: string;
  /** Each local day's entries (`planDays`). */
  byDay: ReadonlyMap<string, PlanEntry[]>;
  accounts: StudioAccountRef[];
  ownIds: ReadonlySet<string>;
  channels: readonly string[];
  /** "Today", for the day marker; a fixed value keeps a fixture stable. */
  now: string;
  /** The day the plan is on: the week opens scrolled to it. */
  day: string;
  /** An item opened from a receipt: ringed (the tab scrolls to it). */
  highlightedId?: string | null;
  onOpenDay: (day: Date) => void;
}

/** A day's row, or the run of empty past days folded into one line. */
type WeekRow = { type: "day"; day: Date; entries: PlanEntry[] } | { type: "folded"; from: Date; to: Date };

function weekRows(days: Date[], byDay: ReadonlyMap<string, PlanEntry[]>, todayStart: Date): WeekRow[] {
  const rows: WeekRow[] = [];
  for (const day of days) {
    const entries = byDay.get(dayKey(day)) ?? [];
    const last = rows.at(-1);
    if (entries.length > 0 || day >= todayStart) rows.push({ type: "day", day, entries });
    else if (last?.type === "folded") last.to = day;
    else rows.push({ type: "folded", from: day, to: day });
  }
  return rows;
}

/**
 * The Plan tab's Week: the channels' seven days, as the Calendar list's days —
 * posts, this chat's marked, and free slots. A day's heading opens it in Day.
 */
export function PlanWeek({ weekStart, byDay, accounts, ownIds, channels, now, day, highlightedId, onOpenDay, ...actions }: PlanWeekProps) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const listRef = useRef<HTMLDivElement>(null);

  const today = new Date(now);
  const todayStart = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  const rows = weekRows(daysOf(weekStart), byDay, todayStart);

  // Opens on the day the plan is on (today, as a rule) — unless a receipt's item is the one to show.
  // Only as the week comes on screen (it mounts per week): a reload or a filter never moves the list.
  useEffect(() => {
    const list = listRef.current;
    const box = list?.closest<HTMLElement>("[role=tabpanel]");
    if (!list || !box || (highlightedId && list.querySelector(`[data-plan-item="${CSS.escape(highlightedId)}"]`))) return;
    const row = list.querySelector<HTMLElement>(`[data-plan-day="${dayKey(new Date(day))}"]`);
    box.scrollTop = row ? row.getBoundingClientRect().top - list.firstElementChild!.getBoundingClientRect().top : 0;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div ref={listRef} className="space-y-6 pt-4" data-testid="studio-plan-week">
      {rows.map((row) => {
        if (row.type === "folded") {
          const from = dayMonthLabel(dateToStr(row.from), intl);
          return (
            <PostDateSection
              key={dayKey(row.from)}
              data-testid="studio-plan-folded"
              label={dayKey(row.from) === dayKey(row.to) ? from : `${from} – ${dayMonthLabel(dateToStr(row.to), intl)}`}
              sub={formatMessage({ id: "studio.plan.past_day_empty", defaultMessage: "No posts" })}
            />
          );
        }
        const key = dayKey(row.day);
        const date = dateToStr(row.day);
        return (
          <PostDateSection
            key={key}
            data-plan-day={key}
            label={
              <button
                type="button"
                onClick={() => onOpenDay(row.day)}
                aria-label={formatMessage(
                  { id: "studio.plan.open_day", defaultMessage: "Open {day}" },
                  { day: intl.formatDate(row.day, { weekday: "long", month: "long", day: "numeric" }) },
                )}
                className="tap-target rounded-sm underline-offset-4 hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
              >
                {postsDateLabel(date, intl)}
              </button>
            }
            sub={dateSubLabel(date, intl)}
            count={row.entries.filter((entry) => entry.type === "post").length || undefined}
          >
            <PlanEntryList
              entries={row.entries} accounts={accounts} ownIds={ownIds} channels={channels} highlightedId={highlightedId}
              empty={formatMessage({ id: "studio.plan.day_empty", defaultMessage: "Nothing planned" })}
              {...actions}
            />
          </PostDateSection>
        );
      })}
    </div>
  );
}
