"use client";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useIntl } from "react-intl";
import {
  eachDayOfInterval,
  endOfMonth,
  endOfWeek,
  format,
  isSameMonth,
  isToday,
  startOfMonth,
  startOfWeek,
} from "date-fns";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { cn } from "@/lib/utils";
import { byTimeOfDay } from "@/lib/calendarGroups";
import { CalendarPostCard } from "./cards/CalendarPostCard";
import { MorePostsPopover } from "./cards/MorePostsPopover";
import { CellAddButtons } from "./CellAddButtons";
import { DropSlot } from "./move/DropSlot";
import { useClientNow } from "@/hooks/useClientNow";
import { useIsMobile } from "@/hooks/useIsMobile";
import { CalendarMonthCompactGrid } from "./CalendarMonthCompactGrid";
import { isDayPast } from "@/components/post/scheduleTime";
import type { CalendarPostItem } from "@/types/calendar";
import type { PostFeedPatch } from "@/lib/calendarPostPatch";
import { scrolledBy, towardEnd } from "@/lib/direction";


/**
 * Which ends of a horizontal scroller still hide content. A narrow main (768 px
 * with the sidebar open) leaves the 7 x 110 px month grid wider than its box,
 * and an overlay scrollbar shows nothing: the fades and arrows say so.
 */
function useHorizontalOverflow(enabled: boolean) {
  const ref = useRef<HTMLDivElement>(null);
  const [edges, setEdges] = useState({ left: false, right: false });
  const update = useCallback(() => {
    const el = ref.current;
    if (!el) return;
    const left = scrolledBy(el) > 1;
    const right = scrolledBy(el) + el.clientWidth < el.scrollWidth - 1;
    setEdges((prev) => (prev.left === left && prev.right === right ? prev : { left, right }));
  }, []);
  useEffect(() => {
    const el = ref.current;
    if (!enabled || !el) return;
    update();
    el.addEventListener("scroll", update, { passive: true });
    const ro = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(update);
    ro?.observe(el);
    if (el.firstElementChild) ro?.observe(el.firstElementChild);
    return () => {
      el.removeEventListener("scroll", update);
      ro?.disconnect();
    };
  }, [update, enabled]);
  const scrollBy = useCallback((direction: 1 | -1) => {
    const el = ref.current;
    if (!el) return;
    // About two day columns a step.
    el.scrollBy({ left: towardEnd(direction * Math.max(el.scrollWidth / 7, 110) * 2), behavior: "smooth" });
  }, []);
  return { ref, edges, scrollBy };
}

interface Props {
  currentDate: Date;
  items: CalendarPostItem[];
  onItemClick: (item: CalendarPostItem) => void;
  /** Add a post on a day cell (time is null — month has no hour granularity). */
  onAddPostAt?: (date: string, time: string | null) => void;
  /** Below md the month is the compact grid, and a tapped day opens here. */
  onOpenDay?: (day: Date) => void;
  /** A day's "+N more" popover: "Open day" shows it in Day view. */
  onOpenDayView?: (day: Date) => void;
  /** The menu's refresh after a change (Duplicate, tags, delete). */
  onChanged?: (patch?: PostFeedPatch) => void;
  onDuplicate?: (newPostId: string) => void;
}

/** A day cell shows this many cards; the rest open in a popover. */
const DAY_LIMIT = 4;

export function CalendarMonthView({
  currentDate,
  items,
  onItemClick,
  onAddPostAt,
  onOpenDay,
  onOpenDayView,
  onChanged,
  onDuplicate,
}: Props) {
  const intl = useIntl();
  const isMobile = useIsMobile();
  const canAdd = !!onAddPostAt;
  const now = useClientNow();

  const monthStart = startOfMonth(currentDate);
  const monthEnd = endOfMonth(currentDate);
  const calStart = startOfWeek(monthStart, { weekStartsOn: 1 });
  const calEnd = endOfWeek(monthEnd, { weekStartsOn: 1 });
  const days = eachDayOfInterval({ start: calStart, end: calEnd });

  const byDate = useMemo(() => {
    const map = new Map<string, CalendarPostItem[]>();
    for (const it of items) {
      const arr = map.get(it.date) ?? [];
      arr.push(it);
      map.set(it.date, arr);
    }
    for (const arr of map.values()) arr.sort(byTimeOfDay);
    return map;
  }, [items]);

  // Equal-width 7-column grid from md; a phone gets the compact grid below.
  const colTemplate = "repeat(7, minmax(110px, 1fr))";

  const weekCount = days.length / 7;

  const { ref: scrollerRef, edges, scrollBy } = useHorizontalOverflow(!(isMobile && onOpenDay));

  const handleItemClick = useCallback(
    (item: CalendarPostItem) => onItemClick(item),
    [onItemClick]
  );

  if (isMobile && onOpenDay) {
    return <CalendarMonthCompactGrid currentDate={currentDate} days={days} byDate={byDate} onOpenDay={onOpenDay} />;
  }

  const edgeButton =
    "absolute top-1 z-20 flex size-7 items-center justify-center rounded-lg border border-line2 bg-background text-muted-foreground hover:border-spot-text hover:text-spot-text cursor-pointer";

  return (
    <div className="relative flex-1 min-h-0 flex flex-col">
      <div ref={scrollerRef} data-testid="calendar-month-scroller" className="overflow-x-auto flex-1 flex flex-col min-h-0 border-l border-t border-line2">
        <div
          className="grid border-b border-line2 bg-panel"
          style={{ gridTemplateColumns: colTemplate }}
        >
          {days.slice(0, 7).map((d) => (
            <div
              key={d.getDay()}
              className="px-2 py-2 text-[11px] text-faint text-center border-r border-line2"
            >
              {intl.formatDate(d, { weekday: "short" })}
            </div>
          ))}
        </div>
        <div
          data-testid="calendar-month-grid"
          className="grid flex-1 min-h-0"
          style={{
            gridTemplateColumns: colTemplate,
            gridTemplateRows: `repeat(${weekCount}, minmax(max-content, 1fr))`,
          }}
        >
          {days.map((day) => {
            const inMonth = isSameMonth(day, currentDate);
            const today = isToday(day);
            const key = format(day, "yyyy-MM-dd");
            const dayItems = byDate.get(key) ?? [];
            const visible = dayItems.slice(0, DAY_LIMIT);
            const hidden = dayItems.length - visible.length;
            const dayPast = !!now && isDayPast(day, now);
            const canAddDay = canAdd && !dayPast;
            return (
              <DropSlot
                key={key}
                date={key}
                hour={null}
                past={dayPast}
                className={cn(
                  // Clipped sideways but no scroll container: a busy day grows its week
                  // row instead of hiding its cards.
                  "group/slot relative border-b border-r border-line2 bg-background min-h-[110px] p-1 flex flex-col overflow-clip",
                  !inMonth && "opacity-40",
                  canAddDay && "hover:bg-spot-text/[0.04] transition-colors",
                  canAddDay && dayItems.length > 0 && "pb-8",
                  dayPast && "calendar-past",
                  dayPast && dayItems.length === 0 && "cursor-not-allowed",
                )}
              >
                <div
                  className={cn(
                    "min-w-6 h-6 px-1 flex items-center justify-center self-start font-mono text-[11px] tabular-nums text-dim mb-1",
                    today && "bg-accent text-accent-foreground"
                  )}
                >
                  {format(day, "d")}
                </div>
                <div className="flex min-w-0 flex-col gap-0.5">
                  {visible.map((it) => (
                    <CalendarPostCard
                      key={`post-${it.id}`}
                      item={it}
                      layout="row"
                      oneLine
                      onClick={handleItemClick}
                      onChanged={onChanged}
                      onDuplicate={onDuplicate}
                    />
                  ))}
                  {hidden > 0 && (
                    <MorePostsPopover
                      items={dayItems}
                      hidden={hidden}
                      title={intl.formatDate(day, { weekday: "long", month: "long", day: "numeric" })}
                      onItemClick={handleItemClick}
                      onChanged={onChanged}
                      onDuplicate={onDuplicate}
                      onOpenDay={onOpenDayView ? () => onOpenDayView(day) : undefined}
                    />
                  )}
                </div>
                {canAddDay && (
                  <CellAddButtons
                    hasItems={dayItems.length > 0}
                    onAddPost={() => onAddPostAt?.(key, null)}
                  />
                )}
              </DropSlot>
            );
          })}
        </div>
      </div>
      {/* Decorative: the scroller itself scrolls by trackpad, wheel and keys. */}
      {edges.left && (
        <>
          <button type="button" aria-hidden tabIndex={-1} data-testid="calendar-month-scroll-left" onClick={() => scrollBy(-1)} className={cn(edgeButton, "left-1")}>
            <ChevronLeft className="size-4" />
          </button>
        </>
      )}
      {edges.right && (
        <>
          <button type="button" aria-hidden tabIndex={-1} data-testid="calendar-month-scroll-right" onClick={() => scrollBy(1)} className={cn(edgeButton, "right-1")}>
            <ChevronRight className="size-4" />
          </button>
        </>
      )}
    </div>
  );
}
