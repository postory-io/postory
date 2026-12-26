// front/src/app/[lang]/(protected)/calendar/_lib/CalendarHeader.tsx
"use client";
import type { ReactNode } from "react";
import { useIsMobile } from "@/hooks/useIsMobile";
import { ChevronDown, ChevronLeft, ChevronRight } from "lucide-react";
import { useIntl } from "react-intl";

import { ROW_BOX_CLASS } from "@/components/calendar/controlsRow";
import { getPeriodInfo, shiftCalendarPeriod } from "@/components/calendar/calendarPeriodNavigation";
import { CalendarStatusFilter as StatusFilter } from "@/components/calendar/CalendarStatusFilter";
import { CalendarControlsRow } from "@/components/calendar/CalendarControlsRow";
import { TodayButton } from "@/components/calendar/TodayButton";
import { CalendarDatePicker } from "@/components/calendar/CalendarDatePicker";
import type { CalendarStatusFilter, StatusCounts } from "@/components/calendar/statusFilter";
import { timeZoneAbbreviation } from "@/components/calendar/timeFormat";
import { ViewSwitcher } from "@/components/calendar/ViewSwitcher";
import { LabelFilter } from "@/components/calendar/LabelFilter";
import type { CalendarView } from "@/components/calendar/viewTypes";
import { useClientNow } from "@/hooks/useClientNow";

import { cn } from "@/lib/utils";
import { Hint } from "@/components/ui/tooltip";

interface CalendarHeaderProps {
  view: CalendarView;
  onViewChange: (v: CalendarView) => void;
  /** The day the view is on; the ‹ › buttons and Today move it. */
  currentDate: Date;
  onCurrentDateChange: (d: Date) => void;
  statusFilter: CalendarStatusFilter;
  onStatusFilterChange: (s: CalendarStatusFilter) => void;
  /** Each filter's count over the window on screen; null while it is read. */
  statusCounts: StatusCounts | null;
  /** The page's Calendar | List toggle, the row's end control. */
  modeToggle: ReactNode;
  /** A line under the row, sticky with it (the filter-empty line). */
  below?: ReactNode;
}

/** The switch's views, in their order. */
const VIEWS: CalendarView[] = ["day", "week", "month"];

/**
 * What the line gives up while it overflows, first to last; then it wraps.
 * `range`: the period's narrow label ("Nov 16 – 22") without its time zone;
 * `filter`: Tags to its icon; `view`: Day | Week | Month becomes one
 * dropdown, `viewIcon` its icon alone. A phone's row 1 has the dropdown from
 * the start: Tags, then its icon. (The status filter is a dropdown at every
 * width)
 */
const ROW_COLLAPSE_ORDER = ["range", "filter", "view", "viewIcon"] as const;
const PHONE_COLLAPSE_ORDER = ["filter", "viewIcon"] as const;

const NAV_BUTTON_CLASS = cn(
  "tap-target flex h-full w-8 shrink-0 items-center justify-center pointer-coarse:w-10 text-foreground-tertiary transition-colors hover:bg-muted/50 hover:text-foreground",
  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
);

/**
 * The calendar's controls row, the sticky row
 * under the shell's bar, on the page's one model (`CalendarControlsRow`):
 * on the left the ‹ period › group showing the actual range
 * ("Nov 16 – 22, 2026", "November 2026", "Wed, Nov 18") in the browser's time
 * zone ("CET"), the zone every time on the grid is in, then Today — the
 * period holding today in the open view, muted while already there; on the
 * right the status dropdown (All · Drafts · Scheduled · Published · Failed ·
 * Archive, with counts) and Tags, then Day | Week | Month, then Calendar |
 * List — where the list has its own. A phone: row 1 the filters, the view
 * dropdown and the toggle; row 2 the period, stretched, and Today. A phone's
 * Week has its own ‹ day › stepper with Today beside it (`CalendarWeekView`),
 * so no row 2. The account filter is the Channels side panel; a new post is
 * the floating "+" and the cells' own buttons.
 */
export function CalendarHeader({
  view,
  onViewChange,
  currentDate,
  onCurrentDateChange,
  statusFilter,
  onStatusFilterChange,
  statusCounts,
  modeToggle,
  below,
}: CalendarHeaderProps) {
  const intl = useIntl();
  // The clock is the client's (null on the server render): "is today in this period" waits for it.
  const clock = useClientNow();
  const period = getPeriodInfo(view, currentDate, intl, clock ?? currentDate);
  const isMobile = useIsMobile();
  const zone = timeZoneAbbreviation(currentDate);
  const find = (collapse: Record<RowStep, boolean>, phone: boolean) => (
    <>
      <div className={cn(ROW_BOX_CLASS, phone && "min-w-0 flex-1")} data-testid="calendar-period">
        <button
          type="button"
          aria-label={period.prevAria}
          onClick={() => onCurrentDateChange(shiftCalendarPeriod(currentDate, view, -1))}
          className={cn(NAV_BUTTON_CLASS, "rounded-l-lg")}
        >
          <ChevronLeft className="size-4" strokeWidth={1.75} aria-hidden />
        </button>
        {/* The title is the jump to a date: a month to pick a day from. */}
        <h2
          data-testid="calendar-period-label"
          className={cn("flex h-full text-[13px] font-medium tabular-nums text-foreground", phone && "min-w-0 flex-1")}
        >
          <CalendarDatePicker value={currentDate} onChange={onCurrentDateChange}>
            <button
              type="button"
              data-testid="calendar-period-pick"
              aria-haspopup="dialog"
              aria-label={intl.formatMessage(
                { id: "calendar.date_picker.open", defaultMessage: "{period}: go to date" },
                { period: period.label },
              )}
              className={cn(
                "relative flex h-full items-center px-1.5 pointer-coarse:after:absolute pointer-coarse:after:inset-x-0 pointer-coarse:after:-inset-y-[5px] transition-colors hover:bg-muted/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
                phone && "min-w-0 flex-1 justify-center",
              )}
            >
              <span className="truncate">{collapse.range ? period.shortLabel : period.label}</span>
              {!collapse.range && zone && (
                <Hint content={zone.zone}>
                  <span data-testid="calendar-period-zone" className="ml-1.5 font-normal text-faint">
                    {zone.short}
                  </span>
                </Hint>
              )}
              <ChevronDown aria-hidden className="ml-1 size-3.5 shrink-0 text-faint" />
            </button>
          </CalendarDatePicker>
        </h2>
        <button
          type="button"
          aria-label={period.nextAria}
          onClick={() => onCurrentDateChange(shiftCalendarPeriod(currentDate, view, 1))}
          className={cn(NAV_BUTTON_CLASS, "rounded-r-lg")}
        >
          <ChevronRight className="size-4" strokeWidth={1.75} aria-hidden />
        </button>
      </div>
      <TodayButton disabled={clock !== null && period.isCurrent} onClick={() => onCurrentDateChange(new Date())} />
    </>
  );
  return (
    <CalendarControlsRow
      steps={ROW_COLLAPSE_ORDER}
      phoneSteps={PHONE_COLLAPSE_ORDER}
      mode="calendar"
      end={modeToggle}
      below={below}
      // A phone's Week steps by day in the view itself, its Today beside it.
      find={isMobile && view === "week" ? undefined : find}
      filters={(collapse) => (
        <>
          <StatusFilter value={statusFilter} onChange={onStatusFilterChange} counts={statusCounts} />
          {/* Tags (post labels): any-of, `?labels=`; icon-only when the row is tight. */}
          <LabelFilter compact={collapse.filter} />
        </>
      )}
      display={(collapse, phone) => (
        <ViewSwitcher
          view={view}
          onViewChange={onViewChange}
          views={VIEWS}
          variant={phone || collapse.view ? "dropdown" : "tabs"}
          iconOnly={collapse.viewIcon}
          slot
        />
      )}
    />
  );
}

type RowStep = (typeof ROW_COLLAPSE_ORDER)[number] | (typeof PHONE_COLLAPSE_ORDER)[number];
