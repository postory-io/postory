"use client";

import Link from "next/link";
import { ArrowUpRight, ChevronDown, ChevronLeft, ChevronRight } from "lucide-react";
import { useIntl } from "react-intl";

import { CalendarDatePicker } from "@/components/calendar/CalendarDatePicker";
import { getPeriodInfo } from "@/components/calendar/calendarPeriodNavigation";
import { ROW_BOX_CLASS } from "@/components/calendar/controlsRow";
import { timeZoneAbbreviation } from "@/components/calendar/timeFormat";
import { ViewSwitcher } from "@/components/calendar/ViewSwitcher";
import { PlatformAvatar } from "@/components/ui/platform-avatar";
import { Hint } from "@/components/ui/tooltip";
import { dateToStr } from "@/lib/calendarDates";
import { cn } from "@/lib/utils";

import { ThisChatIcon } from "./PlanEntries";
import { daysOf } from "./planItems";
import { accountHandle, type PlanViewMode, type StudioAccountRef } from "./types";

const NAV_BUTTON_CLASS = cn(
  "tap-target flex h-full w-8 pointer-coarse:w-10 items-center justify-center text-foreground-tertiary transition-colors hover:bg-foreground/[0.05] hover:text-foreground",
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
);

export interface PlanControlsProps {
  view: PlanViewMode;
  onViewChange: (view: PlanViewMode) => void;
  weekStart: string;
  day: string;
  /** ‹ and ›: the shown period's neighbour. */
  onShift: (direction: -1 | 1) => void;
  /** A picked date. */
  onGoTo: (day: Date) => void;
  accounts: StudioAccountRef[];
  /** The channels shown; empty: all. */
  channels: readonly string[];
  onChannelsChange: (channels: string[]) => void;
  /** A post of this chat is on screen: its mark is named. */
  thisChat: boolean;
}

/**
 * The Plan's controls, the Calendar page's own (`CalendarHeader`) in the panel's
 * width: ‹ period ›, Day | Week; under them the channel filter (two channels
 * and more), the time zone and the way to the Calendar. In place in every state.
 */
export function PlanControls({ view, onViewChange, weekStart, day, onShift, onGoTo, accounts, channels, onChannelsChange, thisChat }: PlanControlsProps) {
  const intl = useIntl();
  const { formatMessage } = intl;
  const date = new Date(day);
  const days = daysOf(weekStart);
  const period = getPeriodInfo(view, date, intl);
  // A reply's range may start on any day ("Thu – Wed"): the week's title reads the days shown.
  const label = view === "day" ? period.label : intl.formatDateTimeRange(days[0], days[6], { month: "short", day: "numeric" });
  const zone = timeZoneAbbreviation(date);
  const toggle = (id: string) => {
    const next = channels.includes(id) ? channels.filter((other) => other !== id) : [...channels, id];
    onChannelsChange(next.length === accounts.length ? [] : next);
  };

  return (
    <div className="flex flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <div className={ROW_BOX_CLASS} data-testid="studio-plan-period">
          <button type="button" aria-label={period.prevAria} onClick={() => onShift(-1)} className={cn(NAV_BUTTON_CLASS, "rounded-l-lg")}>
            <ChevronLeft className="size-4" strokeWidth={1.75} aria-hidden />
          </button>
          <CalendarDatePicker value={date} onChange={onGoTo}>
            <button
              type="button"
              data-testid="studio-plan-pick"
              aria-haspopup="dialog"
              aria-label={formatMessage({ id: "calendar.date_picker.open", defaultMessage: "{period}: go to date" }, { period: label })}
              className="tap-target flex h-full items-center px-1.5 text-[13px] font-medium tabular-nums text-foreground transition-colors hover:bg-foreground/[0.05] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
              suppressHydrationWarning
            >
              {label}
              <ChevronDown aria-hidden className="ml-1 size-3.5 text-faint" />
            </button>
          </CalendarDatePicker>
          <button type="button" aria-label={period.nextAria} onClick={() => onShift(1)} className={cn(NAV_BUTTON_CLASS, "rounded-r-lg")}>
            <ChevronRight className="size-4" strokeWidth={1.75} aria-hidden />
          </button>
        </div>
        {/* The panel's ground is the muted fill itself: the open view takes the card's. */}
        <div className="ml-auto flex [&_button[aria-pressed=true]]:bg-card [&_button[aria-pressed=true]]:shadow-xs">
          <ViewSwitcher view={view} onViewChange={(next) => { if (next !== "month") onViewChange(next); }} views={["day", "week"]} />
        </div>
      </div>

      <div className="flex min-h-8 flex-wrap items-center gap-x-3 gap-y-1 text-xs text-faint">
        {accounts.length > 1 && (
          <div
            role="group"
            aria-label={formatMessage({ id: "studio.plan.filter", defaultMessage: "Channels shown" })}
            className="-ml-0.5 flex flex-wrap items-center gap-1"
            data-testid="studio-plan-filter"
          >
            {accounts.map((account) => {
              const picked = channels.includes(account.id);
              const handle = accountHandle(account);
              return (
                <Hint key={account.id} content={handle}>
                  <button
                    type="button"
                    aria-pressed={picked}
                    aria-label={handle}
                    onClick={() => toggle(account.id)}
                    className={cn(
                      "grid size-8 place-items-center rounded-full border transition pointer-coarse:size-11",
                      "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
                      picked ? "border-spot-text bg-spot-text/[0.07]" : "border-transparent hover:bg-foreground/[0.05]",
                      channels.length > 0 && !picked && "opacity-45 hover:opacity-100",
                    )}
                  >
                    <PlatformAvatar
                      platform={account.platform}
                      avatarUrl={account.platform_avatar_url}
                      username={account.platform_username}
                      displayName={account.platform_display_name}
                      size={22}
                    />
                  </button>
                </Hint>
              );
            })}
          </div>
        )}
        {zone && (
          <Hint content={zone.zone}>
            <span data-testid="studio-plan-zone" className="shrink-0">
              <span className="max-sm:hidden">
                {formatMessage({ id: "studio.plan.zone", defaultMessage: "Times in {zone}" }, { zone: zone.short })}
              </span>
              <span className="sm:hidden">{zone.short}</span>
            </span>
          </Hint>
        )}
        {thisChat && (
          <span className="flex shrink-0 items-center gap-1.5">
            <ThisChatIcon />
            {formatMessage({ id: "studio.plan.this_chat", defaultMessage: "This chat" })}
          </span>
        )}
        <Link
          href={`/calendar?view=${view}&date=${dateToStr(date)}`}
          className="tap-target ml-auto flex shrink-0 items-center gap-0.5 rounded-sm text-foreground-tertiary transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
        >
          {formatMessage({ id: "studio.plan.open_in_calendar", defaultMessage: "Open in Calendar" })}
          <ArrowUpRight className="size-3.5" aria-hidden />
        </Link>
      </div>
    </div>
  );
}
