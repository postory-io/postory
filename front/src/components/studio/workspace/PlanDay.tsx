"use client";

import { useIntl } from "react-intl";

import { dateSubLabel, dateToStr } from "@/components/calendar/upcomingHelpers";
import { PostDateSection, postsDateLabel } from "@/components/post/PostsByDateList";
import { cn } from "@/lib/utils";

import { PlanEntryList, type PlanEntryActions } from "./PlanEntries";
import { dayKey, daysOf, type PlanEntry } from "./planItems";
import type { StudioAccountRef } from "./types";

/**
 * The Plan's seven-day strip (a phone's Calendar week has the same): the day on
 * screen outlined, today in the accent, a dot where posts are (free slots do not count).
 */
export function PlanDayStrip({ weekStart, byDay, now, day, onOpenDay }: {
  weekStart: string;
  /** None while the week loads: the days without their dots. */
  byDay: ReadonlyMap<string, PlanEntry[]> | null;
  now: string;
  day: string;
  onOpenDay: (day: Date) => void;
}) {
  const intl = useIntl();
  const selectedKey = dayKey(new Date(day));
  const todayKey = dayKey(new Date(now));
  return (
    <div className="grid grid-cols-7 gap-1" data-testid="studio-plan-strip">
      {daysOf(weekStart).map((date) => {
        const key = dayKey(date);
        const selected = key === selectedKey;
        const isToday = key === todayKey;
        const posts = (byDay?.get(key) ?? []).filter((entry) => entry.type === "post").length;
        const name = intl.formatDate(date, { weekday: "long", month: "long", day: "numeric" });
        return (
          <button
            key={key}
            type="button"
            aria-pressed={selected}
            aria-current={isToday ? "date" : undefined}
            aria-label={byDay
              ? intl.formatMessage(
                  { id: "studio.plan.strip_day", defaultMessage: "{day}: {count, plural, =0 {no posts} one {# post} other {# posts}}" },
                  { day: name, count: posts },
                )
              : name}
            onClick={selected ? undefined : () => onOpenDay(date)}
            className={cn(
              "flex h-15 min-w-0 flex-col items-center gap-0.5 rounded-lg border pt-1 transition-colors",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
              selected ? "border-spot-text bg-spot-text/[0.07]" : "border-transparent hover:bg-foreground/[0.05]",
            )}
          >
            <span aria-hidden className={cn("text-[11px] font-medium", selected ? "text-spot-text" : "text-faint")} suppressHydrationWarning>
              {intl.formatDate(date, { weekday: "short" })}
            </span>
            <span
              aria-hidden
              className={cn("grid size-6 place-items-center rounded-md text-[13px] tabular-nums text-ink", isToday && "font-semibold text-spot-text")}
              suppressHydrationWarning
            >
              {date.getDate()}
            </span>
            {posts > 0 && <span aria-hidden className="size-1 rounded-full bg-foreground/50" data-testid="studio-plan-strip-dot" />}
          </button>
        );
      })}
    </div>
  );
}

/** The Plan tab's Day: one day of the Week's list. */
export function PlanDay({ day, past, entries, accounts, ownIds, channels, highlightedId, ...actions }: PlanEntryActions & {
  day: string;
  /** A day before today: nothing can be planned on it. */
  past: boolean;
  entries: PlanEntry[];
  accounts: StudioAccountRef[];
  ownIds: ReadonlySet<string>;
  channels: readonly string[];
  highlightedId?: string | null;
}) {
  const intl = useIntl();
  const date = dateToStr(new Date(day));
  return (
    <div className="pt-4" data-testid="studio-plan-day">
      <PostDateSection
        label={postsDateLabel(date, intl)}
        sub={dateSubLabel(date, intl)}
        count={entries.filter((entry) => entry.type === "post").length || undefined}
      >
        <PlanEntryList
          entries={entries} accounts={accounts} ownIds={ownIds} channels={channels} highlightedId={highlightedId}
          empty={past
            ? intl.formatMessage({ id: "studio.plan.past_day_empty", defaultMessage: "No posts" })
            : intl.formatMessage({ id: "studio.plan.day_empty", defaultMessage: "Nothing planned" })}
          {...actions}
        />
      </PostDateSection>
    </div>
  );
}
