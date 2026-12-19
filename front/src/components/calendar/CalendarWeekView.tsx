"use client";
import React, { useCallback, useEffect, useMemo, useRef } from "react";
import {
  addDays,
  eachDayOfInterval,
  endOfWeek,
  format,
  isSameDay,
  isToday,
  startOfWeek,
} from "date-fns";
import { ChevronLeft, ChevronRight, CircleAlert } from "lucide-react";
import { useIntl } from "react-intl";
import { TodayButton } from "./TodayButton";
import { useIsMobile } from "@/hooks/useIsMobile";
import { formatHour } from "./timeFormat";
import { CalendarDayView } from "./CalendarDayView";
import { CalendarDatePicker } from "./CalendarDatePicker";
import type { AddPostSlot } from "./addPostSlot";
import { cn } from "@/lib/utils";
import { CALENDAR_SLOT_INTERACTIVE } from "./cardChrome";
import { CalendarPostCard } from "./cards/CalendarPostCard";
import { NowLine } from "./cards/NowLine";
import { MorePostsPopover } from "./cards/MorePostsPopover";
import { byTimeOfDay } from "@/lib/calendarGroups";
import type { PostFeedPatch } from "@/lib/calendarPostPatch";
import { CellAddButtons } from "./CellAddButtons";
import { DropSlot } from "./move/DropSlot";
import { useCalendarMoveApi } from "./move/moveStore";
import { useClientNow } from "@/hooks/useClientNow";
import { isHourSlotPast } from "@/components/post/scheduleTime";
import type { CalendarPostItem } from "@/types/calendar";
import { towardEnd } from "@/lib/direction";

interface Props {
  currentDate: Date;
  items: CalendarPostItem[];
  onItemClick: (item: CalendarPostItem) => void;
  /** Add a post at a cell. `time` is "HH:00"; a phone's day passes a free slot's instant and accounts. */
  onAddPostAt?: (date: string, time: string | null, slot?: AddPostSlot) => void;
  /** A phone displays one day of the week at a time. */
  onCurrentDateChange: (d: Date) => void;
  /** The menu's refresh after a change; a phone's day also wires inline actions. */
  onChanged?: (patch?: PostFeedPatch) => void;
  onDuplicate?: (newPostId: string) => void;
  /** A phone's day draws these accounts' free posting slots, as Day does. */
  slotConnectionIds?: readonly string[];
  /** Changes whenever the calendar's deliveries do: the free slots are read again. */
  slotsVersion?: string;
}

/** An hour shows this many full cards; past it they turn into compact rows. */
const FULL_CARDS = 2;
/** Compact rows an hour shows before "+N more". */
const HOUR_ROWS = 3;
/** The day row and the hours share one column geometry, so they stay aligned. */
const WEEK_COLUMNS = "50px repeat(7, minmax(112px, 1fr))";

function hourOf(hms: string | null): number | null {
  if (!hms) return null;
  const h = Number(hms.split(":")[0]);
  return Number.isFinite(h) ? h : null;
}

export function CalendarWeekView({
  currentDate,
  items,
  onItemClick,
  onAddPostAt,
  onCurrentDateChange,
  onChanged,
  onDuplicate,
  slotConnectionIds,
  slotsVersion,
}: Props) {
  const intl = useIntl();
  const isMobile = useIsMobile();
  const canAdd = !!onAddPostAt;
  const now = useClientNow();
  const touchStart = useRef<{ x: number; y: number } | null>(null);
  // A hold that picked a card up owns the gesture: its release is a drop, never a day swipe.
  const moveApi = useCalendarMoveApi();
  const dragClaimed = useRef(false);
  useEffect(() => {
    if (!moveApi) return;
    return moveApi.store.subscribe(() => {
      if (moveApi.store.get().mode !== null) dragClaimed.current = true;
    });
  }, [moveApi]);
  const weekStart = startOfWeek(currentDate, { weekStartsOn: 1 });
  const weekEnd = endOfWeek(currentDate, { weekStartsOn: 1 });
  const days = eachDayOfInterval({ start: weekStart, end: weekEnd });
  const includesToday = !!now && days.some((day) => isSameDay(day, now));

  const stepDay = (delta: number) => onCurrentDateChange(addDays(currentDate, delta));
  // A phone's week strip: each day's count (and a failure's red), from the week's items on hand.
  const perDay = useMemo(() => {
    const map = new Map<string, { count: number; failed: boolean }>();
    for (const it of items) {
      const day = map.get(it.date) ?? { count: 0, failed: false };
      day.count += 1;
      day.failed ||= it.status === "failed";
      map.set(it.date, day);
    }
    return map;
  }, [items]);

  const timedByDayHour = useMemo(() => {
    const map = new Map<string, CalendarPostItem[]>();
    for (const it of items) {
      const h = hourOf(it.startTime);
      if (h === null) continue;
      const key = `${it.date}|${h}`;
      const arr = map.get(key) ?? [];
      arr.push(it);
      map.set(key, arr);
    }
    for (const arr of map.values()) arr.sort(byTimeOfDay);
    return map;
  }, [items]);

  // Every column is one local calendar day, in chronological order.
  const hours = Array.from({ length: 24 }, (_, hour) => hour);

  const handleItemClick = useCallback(
    (item: CalendarPostItem) => onItemClick(item),
    [onItemClick]
  );

  // A grid wider than its box scrolls its hours sideways; the sticky day row,
  // outside that scroller, takes the same offset.
  const dayRowRef = useRef<HTMLDivElement>(null);
  const hoursRef = useRef<HTMLDivElement>(null);
  const followHours = useCallback(() => {
    if (dayRowRef.current && hoursRef.current) dayRowRef.current.scrollLeft = hoursRef.current.scrollLeft;
  }, []);

  if (isMobile) {
    return (
      <div
        data-testid="calendar-week-mobile"
        className="flex flex-col gap-2"
        onTouchStart={(e) => {
          const t = e.touches[0];
          touchStart.current = { x: t.clientX, y: t.clientY };
          dragClaimed.current = moveApi?.store.get().mode != null;
        }}
        onTouchEnd={(e) => {
          if (!touchStart.current) return;
          const t = e.changedTouches[0];
          const dx = towardEnd(t.clientX - touchStart.current.x);
          const dy = t.clientY - touchStart.current.y;
          touchStart.current = null;
          if (dragClaimed.current || moveApi?.justDropped()) return;
          if (Math.abs(dx) < 60 || Math.abs(dy) > 50) return;
          stepDay(dx < 0 ? 1 : -1);
        }}
      >
        {/* The day's name stays in view under the controls row while its hours scroll. */}
        <div
          data-calendar-day-row
          className="sticky top-[var(--calendar-controls-h,0px)] z-[25] -mx-4 flex flex-wrap items-center gap-x-1 gap-y-2 bg-background px-4 py-1"
        >
          <button
            type="button"
            onClick={() => stepDay(-1)}
            aria-label={intl.formatMessage({ id: "calendar.period.previous_day", defaultMessage: "Previous day" })}
            className="size-11 md:size-8 grid place-items-center rounded-lg border border-line2 hover:border-spot-text hover:text-spot-text"
          >
            <ChevronLeft className="size-4" />
          </button>
          {/* The day's label is the jump to a date. */}
          <CalendarDatePicker value={currentDate} onChange={onCurrentDateChange}>
            <button
              type="button"
              data-testid="calendar-week-mobile-pick"
              aria-haspopup="dialog"
              aria-label={intl.formatMessage(
                { id: "calendar.date_picker.open", defaultMessage: "{period}: go to date" },
                { period: intl.formatDate(currentDate, { weekday: "long", month: "long", day: "numeric" }) },
              )}
              className="min-h-11 min-w-16 rounded-lg px-2 text-center transition-colors hover:bg-muted/50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <div className="text-[11px] text-faint">
                {intl.formatDate(currentDate, { weekday: "short" })}
              </div>
              <div
                data-testid="calendar-week-mobile-day"
                data-date={format(currentDate, "yyyy-MM-dd")}
                className="font-display text-lg font-black tracking-[-0.03em] tabular-nums"
              >
                {intl.formatDate(currentDate, { month: "short", day: "numeric" })}
              </div>
            </button>
          </CalendarDatePicker>
          <button
            type="button"
            onClick={() => stepDay(1)}
            aria-label={intl.formatMessage({ id: "calendar.period.next_day", defaultMessage: "Next day" })}
            className="size-11 md:size-8 grid place-items-center rounded-lg border border-line2 hover:border-spot-text hover:text-spot-text"
          >
            <ChevronRight className="size-4" />
          </button>
          {/* Today beside the day it moves (the controls row has no row 2 in a phone's Week). */}
          <TodayButton
            className="ml-auto h-11"
            disabled={!!now && isSameDay(currentDate, now)}
            onClick={() => onCurrentDateChange(new Date())}
          />
          {/* The week at a glance: a tap opens that day, the open one marked. */}
          <div data-testid="calendar-week-strip" className="grid w-full grid-cols-7 gap-1">
            {days.map((day) => {
              const key = format(day, "yyyy-MM-dd");
              const { count, failed } = perDay.get(key) ?? { count: 0, failed: false };
              const selected = isSameDay(day, currentDate);
              return (
                <button
                  key={key}
                  type="button"
                  data-testid="calendar-week-strip-day"
                  data-date={key}
                  aria-pressed={selected}
                  onClick={() => onCurrentDateChange(day)}
                  aria-label={
                    failed
                      ? intl.formatMessage(
                          {
                            id: "calendar.week.strip_failed_aria",
                            defaultMessage: "{date}: {count, plural, one {# item} other {# items}}, a post failed",
                          },
                          { date: intl.formatDate(day, { weekday: "long", month: "long", day: "numeric" }), count },
                        )
                      : intl.formatMessage(
                          {
                            id: "calendar.month.compact_cell_aria",
                            defaultMessage: "{date}: {count, plural, =0 {nothing planned} one {# item} other {# items}}",
                          },
                          { date: intl.formatDate(day, { weekday: "long", month: "long", day: "numeric" }), count },
                        )
                  }
                  className={cn(
                    "flex h-14 min-w-0 flex-col items-center justify-start gap-0.5 rounded-lg border pt-1 transition-colors",
                    selected ? "border-spot-text bg-spot-text/[0.07]" : "border-transparent hover:bg-muted/40",
                  )}
                >
                  <span aria-hidden className={cn("text-[11px] font-medium", selected ? "text-spot-text" : "text-muted-foreground")}>
                    {intl.formatDate(day, { weekday: "narrow" })}
                  </span>
                  <span
                    aria-hidden
                    className={cn(
                      "grid size-6 place-items-center rounded-md font-mono text-[12px] tabular-nums",
                      isToday(day) && "bg-accent text-accent-foreground",
                    )}
                  >
                    {format(day, "d")}
                  </span>
                  {count > 0 && (
                    <span aria-hidden className="inline-flex items-center gap-0.5 text-[10px] font-medium leading-none tabular-nums text-foreground-tertiary">
                      {/* A failure is its own mark, not a dot of another colour. */}
                      {failed ? (
                        <CircleAlert data-testid="calendar-week-strip-failed" className="size-2.5 text-destructive" strokeWidth={3} />
                      ) : (
                        <span className="size-1.5 rounded-full bg-foreground/50" />
                      )}
                      {count}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        </div>
        <p className="text-[11px] text-faint text-center">
          {intl.formatMessage({ id: "calendar.week.swipe_hint", defaultMessage: "Swipe ← → to change day" })}
        </p>
        <CalendarDayView
          currentDate={currentDate}
          items={items}
          onItemClick={onItemClick}
          onAddPostAt={onAddPostAt}
          onChanged={onChanged}
          onDuplicate={onDuplicate}
          slotConnectionIds={slotConnectionIds}
          slotsVersion={slotsVersion}
        />
      </div>
    );
  }

  return (
    // `overflow-clip`, never a scroller: the day row sticks to <main>, the page's
    // scroller; only the hours scroll sideways, and the day row follows them.
    // z-[25]: over the slots' drag overlays (z-20) and the now line passing under it.
    <div className="overflow-clip rounded-xl border border-line2 bg-background">
      <div
        ref={dayRowRef}
        data-calendar-day-row
        data-testid="calendar-week-days"
        className="sticky top-[var(--calendar-controls-h,0px)] z-[25] grid overflow-hidden"
        style={{ gridTemplateColumns: WEEK_COLUMNS }}
      >
        <div className="bg-panel border-b border-line2" />
        {days.map((day) => {
          const today = isToday(day);
          return (
            <div
              key={day.toISOString()}
              className={cn(
                "bg-panel border-b border-l border-line2 px-2 py-2 text-center",
                today && "shadow-[inset_0_2px_0_0_var(--spot-text)]"
              )}
            >
              <div className={cn("text-[11px]", today ? "text-spot-text" : "text-faint")}>
                {intl.formatDate(day, { weekday: "short" })}
              </div>
              <div
                className={cn(
                  "font-display text-lg font-black leading-none tracking-[-0.03em] tabular-nums mt-1",
                  today ? "text-spot-text" : "text-ink"
                )}
              >
                {format(day, "d")}
              </div>
            </div>
          );
        })}
      </div>
      <div ref={hoursRef} onScroll={followHours} className="overflow-x-auto">
        <div data-testid="calendar-week-grid" className="grid" style={{ gridTemplateColumns: WEEK_COLUMNS }}>
          {hours.map((hour) => (
            <React.Fragment key={`hour-${hour}`}>
              <div className="bg-panel border-b border-line2 px-1 py-1 font-mono text-[10.5px] tabular-nums text-faint text-right pr-2 min-h-[80px] flex items-start justify-end pt-1">
                {formatHour(hour, intl.locale)}
              </div>
              {days.map((day) => {
                const dateKey = format(day, "yyyy-MM-dd");
                const slotKey = `${dateKey}|${hour}`;
                const arr = timedByDayHour.get(slotKey) ?? [];
                const slotTime = `${String(hour).padStart(2, "0")}:00`;
                const slotStart = new Date(day);
                slotStart.setHours(hour, 0, 0, 0);
                const slotPast = !!now && isHourSlotPast(slotStart, now);
                const canAddSlot = canAdd && !slotPast;
                return (
                  <DropSlot
                    key={`${slotKey}-slot`}
                    date={dateKey}
                    hour={hour}
                    past={slotPast}
                    className={cn(
                      "group/slot relative border-b border-l border-line2 min-h-[80px] p-1",
                      canAddSlot && CALENDAR_SLOT_INTERACTIVE,
                      canAddSlot && arr.length > 0 && "pb-8",
                      slotPast && "calendar-past",
                      slotPast && arr.length === 0 && "cursor-not-allowed",
                    )}
                  >
                    <NowLine hour={hour} active={includesToday} showMarker={isSameDay(day, weekStart)} />
                    <div className="flex min-w-0 flex-col gap-1">
                      {(arr.length > HOUR_ROWS ? arr.slice(0, HOUR_ROWS) : arr).map((it) => (
                        <CalendarPostCard
                          key={`post-${it.id}`}
                          item={it}
                          layout={arr.length > FULL_CARDS ? "row" : "card"}
                          onClick={handleItemClick}
                          onChanged={onChanged}
                          onDuplicate={onDuplicate}
                        />
                      ))}
                      {arr.length > HOUR_ROWS && (
                        <MorePostsPopover
                          items={arr}
                          hidden={arr.length - HOUR_ROWS}
                          title={`${intl.formatDate(day, { weekday: "short", month: "short", day: "numeric" })} · ${formatHour(hour, intl.locale)}`}
                          onItemClick={handleItemClick}
                          onChanged={onChanged}
                          onDuplicate={onDuplicate}
                        />
                      )}
                    </div>
                    {canAddSlot && (
                      <CellAddButtons
                        hasItems={arr.length > 0}
                        slot={{ date: dateKey, hour, now }}
                        onAddPost={(time = slotTime) => onAddPostAt?.(dateKey, time)}
                      />
                    )}
                  </DropSlot>
                );
              })}
            </React.Fragment>
          ))}
        </div>
      </div>
    </div>
  );
}
