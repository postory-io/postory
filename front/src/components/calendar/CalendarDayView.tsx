"use client";
import React, { useCallback, useMemo } from "react";
import { format } from "date-fns";
import { useIntl } from "react-intl";
import { cn } from "@/lib/utils";
import { parseDateStr } from "@/lib/calendarDates";
import { calendarDayCells } from "./calendarDayCells";
import { formatHour } from "./timeFormat";
import { CALENDAR_SLOT_INTERACTIVE } from "./cardChrome";
import { CalendarPostCard } from "./cards/CalendarPostCard";
import { NowLine } from "./cards/NowLine";
import { CellAddButtons } from "./CellAddButtons";
import { DropSlot } from "./move/DropSlot";
import { useClientNow } from "@/hooks/useClientNow";
import { isHourSlotPast } from "@/components/post/scheduleTime";
import type { CalendarPostItem } from "@/types/calendar";
import type { PostFeedPatch } from "@/lib/calendarPostPatch";
import { useRoster } from "./heldConnections";
import { FreeSlotRow } from "./FreeSlotRow";
import { mergeFreeSlots, useFreeSlots, type FreeSlot } from "./queueSlots";
import type { AddPostSlot } from "./addPostSlot";

interface Props {
  currentDate: Date;
  items: CalendarPostItem[];
  onItemClick: (item: CalendarPostItem) => void;
  /** Add a post at the cell's date + hour ("HH:00"); a free slot passes its instant and accounts. */
  onAddPostAt?: (date: string, time: string | null, slot?: AddPostSlot) => void;
  /** Wires the cards' inline actions (Publish now, Cancel, Retry, …). */
  onChanged?: (patch?: PostFeedPatch) => void;
  /** Duplicate's opener for the new draft. */
  onDuplicate?: (newPostId: string) => void;
  /** Only the standalone current Day shows all of Tomorrow. */
  todayTail?: boolean;
  showPreviousHour?: boolean;
  /** The accounts whose free posting slots Day draws (the account filter's, live ones only). */
  slotConnectionIds?: readonly string[];
  /** Changes whenever the calendar's deliveries do (any filter): the free slots are read again. */
  slotsVersion?: string;
}

function hourOf(hms: string | null): number | null {
  if (!hms) return null;
  const h = Number(hms.split(":")[0]);
  return Number.isFinite(h) ? h : null;
}

export function CalendarDayView({
  currentDate,
  items,
  onItemClick,
  onAddPostAt,
  onChanged,
  onDuplicate,
  todayTail = false,
  showPreviousHour = false,
  slotConnectionIds = NO_IDS,
  slotsVersion = "",
}: Props) {
  const intl = useIntl();
  const roster = useRoster();
  const canAdd = !!onAddPostAt;
  const now = useClientNow();
  const dayKey = format(currentDate, "yyyy-MM-dd");
  const cells = useMemo(() => calendarDayCells(dayKey, todayTail, showPreviousHour), [dayKey, todayTail, showPreviousHour]);
  const visibleDates = useMemo(() => new Set(cells.map((cell) => cell.date)), [cells]);
  // The days drawn, as instants: the server judges their free slots.
  const { slotsFrom, slotsTo } = useMemo(() => {
    const dates = [...visibleDates].sort();
    const first = parseDateStr(dates[0] ?? dayKey);
    const last = parseDateStr(dates.at(-1) ?? dayKey);
    last.setDate(last.getDate() + 1);
    return { slotsFrom: first.toISOString(), slotsTo: last.toISOString() };
  }, [visibleDates, dayKey]);
  const freeByAccount = useFreeSlots(slotConnectionIds, slotsFrom, slotsTo, slotsVersion);
  const timed = items.filter((it) => visibleDates.has(it.date));
  // The accounts' free posting slots on the days drawn, by cell.
  const slotsByCell = useMemo(() => {
    const map = new Map<string, FreeSlot[]>();
    if (!now) return map;
    for (const slot of mergeFreeSlots(freeByAccount, now)) {
      const key = `${format(slot.at, "yyyy-MM-dd")}|${slot.at.getHours()}`;
      map.set(key, [...(map.get(key) ?? []), slot]);
    }
    return map;
  }, [freeByAccount, now]);

  const timedByCell = useMemo(() => {
    const map = new Map<string, CalendarPostItem[]>();
    for (const it of timed) {
      const h = hourOf(it.startTime);
      if (h === null) continue;
      const key = `${it.date}|${h}`;
      const arr = map.get(key) ?? [];
      arr.push(it);
      map.set(key, arr);
    }
    return map;
  }, [timed]);

  const handleItemClick = useCallback(
    (item: CalendarPostItem) => onItemClick(item),
    [onItemClick]
  );

  const isToday = !!now && format(now, "yyyy-MM-dd") === dayKey;
  const tomorrowLabel = intl.formatMessage({ id: "calendar.period.tomorrow", defaultMessage: "Tomorrow" });

  return (
    <div className="space-y-4">
      <div className="overflow-x-auto border-t border-r border-line2">
        <div
          className="grid sm:min-w-[400px]"
          style={{ gridTemplateColumns: "50px minmax(0, 1fr)" }}
        >
          {cells.map(({ hour, date, isNextDay }, index) => {
            const cellKey = `${date}|${hour}`;
            const arr = timedByCell.get(cellKey) ?? [];
            const slotTime = `${String(hour).padStart(2, "0")}:00`;
            const slotStart = parseDateStr(date);
            slotStart.setHours(hour, 0, 0, 0);
            const slotPast = !!now && isHourSlotPast(slotStart, now);
            const canAddHere = canAdd && !slotPast;
            const freeSlots = canAddHere ? slotsByCell.get(cellKey) ?? [] : [];
            // A free slot is a row too: the add button sits below it, never over its click.
            const hasRows = arr.length > 0 || freeSlots.length > 0;
            const firstTomorrow = isNextDay && !cells[index - 1]?.isNextDay;
            return (
              <React.Fragment key={cellKey}>
                {firstTomorrow && (
                  <div className="col-span-2 flex items-center gap-2 pt-4 pb-1 text-[11px] text-faint">
                    <span>{tomorrowLabel} · {intl.formatDate(parseDateStr(date), { weekday: "short", month: "short", day: "numeric" })}</span>
                    <span className="h-px flex-1 bg-line2" />
                  </div>
                )}
                <div
                  data-timeline-hour={cellKey}
                  className="border-b border-line2 bg-panel px-1 font-mono text-[10.5px] tabular-nums text-faint text-right pr-2 min-h-[70px] flex items-start justify-end pt-2"
                >
                  {formatHour(hour, intl.locale)}
                </div>
                <DropSlot
                  date={date}
                  hour={hour}
                  past={slotPast}
                  className={cn(
                    "group/slot relative border-b border-l border-line2 bg-background min-h-[70px] p-2",
                    canAddHere && CALENDAR_SLOT_INTERACTIVE,
                    canAddHere && hasRows && "pb-10",
                    slotPast && "calendar-past",
                    slotPast && arr.length === 0 && "cursor-not-allowed",
                  )}
                >
                  <NowLine hour={hour} active={isToday && date === dayKey} />
                  {/* An hour's cards side by side, top-aligned: ~340px each, at most three
                      (two at medium widths, one on a phone); the hour grows to fit. */}
                  <div data-testid="calendar-day-cards" className={DAY_CARD_GRID}>
                    {arr.map((it) => (
                      <CalendarPostCard
                        key={`post-${it.id}`}
                        item={it}
                        layout="rich"
                        onClick={handleItemClick}
                        onChanged={onChanged}
                        onDuplicate={onDuplicate}
                      />
                    ))}
                  </div>
                  {canAddHere &&
                    freeSlots.map((slot) => (
                      <FreeSlotRow
                        key={slot.at.getTime()}
                        at={slot.at}
                        accounts={slot.connectionIds
                          .map((id) => roster.find((c) => c.id === id))
                          .filter((c): c is NonNullable<typeof c> => !!c)}
                        className="mt-1.5"
                        onPick={() =>
                          onAddPostAt?.(date, format(slot.at, "HH:mm"), {
                            at: slot.at.toISOString(),
                            connectionIds: slot.connectionIds,
                          })
                        }
                      />
                    ))}
                  {canAddHere && (
                    <CellAddButtons
                      size="regular"
                      hasItems={hasRows}
                      slot={{ date, hour, now }}
                      onAddPost={(time = slotTime) => onAddPostAt?.(date, time)}
                    />
                  )}
                </DropSlot>
              </React.Fragment>
            );
          })}
        </div>
      </div>
    </div>
  );
}

const NO_IDS: readonly string[] = [];

/**
 * An hour's card grid. A column is at least 21.25rem (~340px), and at least a
 * third of the row, so there are never more than three; under 21.25rem (a
 * phone) one fills the row.
 */
export const DAY_CARD_GRID =
  "grid items-start gap-1.5 [grid-template-columns:repeat(auto-fill,minmax(min(100%,max(21.25rem,calc((100%_-_0.75rem)/3))),1fr))]";
