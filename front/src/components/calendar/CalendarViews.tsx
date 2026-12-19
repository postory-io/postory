// front/src/components/calendar/CalendarViews.tsx
"use client";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import {
  addDays,
  endOfMonth,
  endOfWeek,
  format,
  startOfMonth,
  startOfWeek,
} from "date-fns";
import { useIntl } from "react-intl";
import { RotateCw } from "lucide-react";
import type { CalendarView } from "@/components/calendar/viewTypes";
import { CalendarDayView } from "./CalendarDayView";
import { CalendarWeekView } from "./CalendarWeekView";
import { CalendarMonthView } from "./CalendarMonthView";
import { CalendarLoading } from "./CalendarLoading";
import { useClientNow } from "@/hooks/useClientNow";
import { useIsMobile } from "@/hooks/useIsMobile";
import { cn } from "@/lib/utils";
import { openingHour, scrollMainToHour, useTodayTimelinePosition } from "./useTodayTimelinePosition";
import { filterByLabels, getTimelineRange } from "@/services/calendarTimeline";
import { useCalendarCards, labelsOpt } from "./calendarCardsContext";
import { byTimeOfDay, groupCalendarItems } from "@/lib/calendarGroups";
import { applyClientReview, applyPostPatch, type PostFeedPatch } from "@/lib/calendarPostPatch";
import { useCalendarPostsAdded, useClientReviewChanged, type ClientReviewChange } from "@/lib/calendarFeedEvents";
import { CalendarMoveProvider } from "./move/CalendarMoveProvider";
import { useCalendarMove } from "./move/useCalendarMove";
import { useLiveRefresh } from "./liveRefresh";
import { calendarDayCells, renderedDayItems } from "./calendarDayCells";
import { useRoster } from "./heldConnections";
import {
  filterByStatus,
  statusCounts,
  type CalendarStatusFilter,
  type StatusCounts,
} from "./statusFilter";
import type { CalendarPostItem } from "@/types/calendar";
import type { AddPostSlot } from "./addPostSlot";

interface Props {
  scope: "all" | string;
  reloadKey?: number;
  view: CalendarView;
  onViewChange: (v: CalendarView) => void;
  /** Cell "+ post" — open the page-level composer seeded with the slot date/time. */
  onAddPostAt: (date: string, time: string | null, slot?: AddPostSlot) => void;
  /** Click an existing post card — open the page-level edit modal. */
  onEditPost: (item: CalendarPostItem) => void;
  currentDate: Date;
  onCurrentDateChange: (d: Date) => void;
  /** The status filter, owned by the page and surfaced in <CalendarHeader>. */
  statusFilter: CalendarStatusFilter;
  /** Each filter's count over the period on screen; null while it is read. */
  onStatusCounts?: (counts: StatusCounts | null) => void;
  /** The host's own reads (accounts, the banners above the grid) still pending:
   *  the loader stays until they land, so nothing mounts above a painted grid. */
  holdLoading?: boolean;
  /** What sits above the grid (the page's banners), drawn at the section's top
   *  and told whether the first view has painted: content that mounts there
   *  first with the grid moves nothing. */
  aboveGrid?: (gridShown: boolean) => ReactNode;
}

function windowForView(
  date: Date,
  view: CalendarView,
  todayTail: boolean,
): { startISO: string; endISO: string } {
  if (view === "day") {
    const iso = format(date, "yyyy-MM-dd");
    return {
      startISO: todayTail ? format(addDays(date, -1), "yyyy-MM-dd") : iso,
      endISO: todayTail ? format(addDays(date, 1), "yyyy-MM-dd") : iso,
    };
  }
  if (view === "month") {
    // Fetch the rendered grid (enclosing weeks), not just the calendar month —
    // the month view renders a six-week grid (startOfWeek(monthStart) …
    // endOfWeek(monthEnd)), so a bare month window leaves the leading/trailing
    // overflow cells empty (F8).
    const s = startOfWeek(startOfMonth(date), { weekStartsOn: 1 });
    const e = endOfWeek(endOfMonth(date), { weekStartsOn: 1 });
    return {
      startISO: format(s, "yyyy-MM-dd"),
      endISO: format(e, "yyyy-MM-dd"),
    };
  }
  const s = startOfWeek(date, { weekStartsOn: 1 });
  const e = endOfWeek(date, { weekStartsOn: 1 });
  return {
    startISO: format(s, "yyyy-MM-dd"),
    endISO: format(e, "yyyy-MM-dd"),
  };
}

export function CalendarViews({
  scope,
  reloadKey,
  view,
  onViewChange,
  onAddPostAt,
  onEditPost,
  currentDate,
  onCurrentDateChange,
  statusFilter,
  onStatusCounts,
  holdLoading = false,
  aboveGrid,
}: Props) {
  const intl = useIntl();
  const setCurrentDate = onCurrentDateChange;
  const clock = useClientNow();
  const isMobile = useIsMobile();
  const dayKey = format(currentDate, "yyyy-MM-dd");
  const isCurrentDay = view === "day" && dayKey === format(clock ?? new Date(), "yyyy-MM-dd");
  const showPreviousHour = isCurrentDay && clock?.getHours() === 0;
  const [items, setItems] = useState<CalendarPostItem[]>([]);
  const [feedLoading, setLoading] = useState(true);
  // A read the user asked for (a tag picked, a reload) while the grid shows the
  // last answer: the grid dims until it lands (no spinner).
  const [refetching, setRefetching] = useState(false);
  // The window's read failed: say so with a retry, never an empty calendar
  // that reads as "nothing planned".
  const [loadError, setLoadError] = useState(false);
  // The window holds more than the reads page through: said, never dropped unseen.
  const [truncated, setTruncated] = useState(false);
  const loading = holdLoading || feedLoading;
  // Once the first view has painted it stays so: a later window's loader keeps
  // what sits above it.
  const [gridShown, setGridShown] = useState(false);
  if (!loading && !gridShown) setGridShown(true);
  const [localReload, setLocalReload] = useState(0);
  const { labelIds, openPostById } = useCalendarCards();
  const hasLoadedRef = useRef(false);
  const loadedPositionScope = useRef<string | null>(null);
  const { sectionRef } = useTodayTimelinePosition(dayKey, isCurrentDay, loading, clock?.getHours() ?? null, scope);
  const win = useMemo(() => windowForView(currentDate, view, isCurrentDay), [currentDate, view, isCurrentDay]);
  const { startISO, endISO } = win;
  const winKey = `${startISO}|${endISO}`;

  useEffect(() => {
    hasLoadedRef.current = false;
  }, [winKey, scope]);

  // A refresh in the background (focus, a post going out): what is on screen
  // stays until the answer lands, and an answer that changed nothing changes
  // nothing; a failed one keeps the grid rather than an error.
  const silentRef = useRef(false);
  // Each read and each write takes the next number: a read paints only while
  // it is the latest, so an answer read before a move's write never puts the
  // card back.
  const readGen = useRef(0);
  const invalidateReads = useCallback(() => {
    readGen.current += 1;
  }, []);

  useEffect(() => {
    let cancelled = false;
    const silent = silentRef.current;
    silentRef.current = false;
    const gen = ++readGen.current;
    if (!hasLoadedRef.current) setLoading(true);
    else if (!silent) setRefetching(true);
    getTimelineRange(startISO, endISO, scope === "all" ? null : scope, {
      // Always, whatever the filter: every chip counts the whole window, and
      // a chip is a filter over what was read, never a new request.
      includeDrafts: true,
      includeArchived: true,
      labelIds: labelsOpt(labelIds),
    })
      .then((r) => {
        if (!cancelled && gen === readGen.current) {
          loadedPositionScope.current = `${startISO}|${endISO}|${scope}`;
          setItems((curr) => (silent && sameItems(curr, r) ? curr : r));
          setTruncated(!!r.truncated);
          setLoadError(false);
          hasLoadedRef.current = true;
        }
      })
      .catch(() => {
        if (!cancelled && !silent && gen === readGen.current) {
          setItems([]);
          setLoadError(true);
        }
      })
      .finally(() => {
        if (!cancelled) {
          setLoading(false);
          setRefetching(false);
        }
      });
    return () => {
      cancelled = true;
    };
  }, [startISO, endISO, scope, reloadKey, localReload, labelIds]);

  const reloadTimeline = useCallback(() => setLocalReload((k) => k + 1), []);

  // Never under a held card or a move's write: an answer read before the
  // write landed would put the moved card back.
  const busyRef = useRef({ moving: false, writes: 0 });
  const onMovingChange = useCallback((moving: boolean) => {
    busyRef.current.moving = moving;
  }, []);
  const refreshInBackground = useCallback(() => {
    if (!hasLoadedRef.current || busyRef.current.moving || busyRef.current.writes > 0) return;
    silentRef.current = true;
    setLocalReload((k) => k + 1);
  }, []);
  useLiveRefresh(items, refreshInBackground);

  // The grids show one card per post and time: the same post at the same
  // instant on several accounts is one card carrying its rows — of the
  // statuses the filter shows.
  const cardItems = useMemo(
    () => groupCalendarItems(filterByStatus(items, statusFilter)).sort(byTimeOfDay),
    [items, statusFilter],
  );

  // The current Week opens one hour above now, as Today does. Other periods
  // open above their earliest post, else 8 AM; a phone's Week shows one day.
  // Once per entry, never on a refresh or clock tick.
  const positionedPeriod = useRef<string | null>(null);
  const periodKey = view === "week" ? `week|${isMobile ? dayKey : winKey}` : view === "day" && !isCurrentDay ? `day|${dayKey}` : null;
  useLayoutEffect(() => {
    if (!periodKey) {
      positionedPeriod.current = null;
      return;
    }
    if (loading || !clock || loadedPositionScope.current !== `${startISO}|${endISO}|${scope}` ||
      (view === "week" && isMobile === undefined) || positionedPeriod.current === periodKey) return;
    const singleDay = view === "day" || isMobile;
    const todayKey = format(clock, "yyyy-MM-dd");
    const includesToday = singleDay ? dayKey === todayKey : startISO <= todayKey && todayKey <= endISO;
    const shown = singleDay ? cardItems.filter((it) => it.date === dayKey) : cardItems;
    const hour = includesToday ? Math.max(0, clock.getHours() - 1) : openingHour(shown.map((it) => it.startTime));
    // Counts can add the empty-filter notice to the sticky header after this
    // layout. Position with its settled height on the next frame.
    const frame = requestAnimationFrame(() => {
      if (scrollMainToHour(sectionRef.current, hour)) positionedPeriod.current = periodKey;
    });
    return () => cancelAnimationFrame(frame);
  }, [periodKey, loading, cardItems, view, dayKey, sectionRef, clock, isMobile, startISO, endISO, scope]);

  // Each filter's count over the cells on screen: Today's Day counts the
  // Tomorrow it draws below (and the hour before midnight), never a row read
  // for an edge that no cell shows.
  const counts = useMemo(
    () =>
      statusCounts(
        view === "day"
          ? renderedDayItems(items, calendarDayCells(dayKey, isCurrentDay, showPreviousHour))
          : items.filter((it) => it.date >= win.startISO && it.date <= win.endISO),
      ),
    [items, view, dayKey, isCurrentDay, showPreviousHour, win],
  );
  const countsShown = loading || loadError ? null : counts;
  useEffect(() => {
    onStatusCounts?.(countsShown);
  }, [countsShown, onStatusCounts]);

  // A card's inline action (Day) repaints its row at once, then the window
  // refetches behind it.
  const onCardChanged = useCallback(
    (patch?: PostFeedPatch) => {
      invalidateReads();
      if (patch) setItems((curr) => applyPostPatch(curr, patch));
      reloadTimeline();
    },
    [reloadTimeline, invalidateReads],
  );

  // A post scheduled from the composer paints into the grid the moment the
  // server confirms it — the reload key refetches this window right behind it,
  // and until that lands the cell would otherwise look untouched. Rows outside
  // the displayed window (or the account filter) belong to another view.
  const absorbAdded = useCallback(
    (added: CalendarPostItem[]) => {
      const connectionId = scope === "all" ? null : scope;
      const fresh = filterByLabels(added, labelIds).filter(
        (it) =>
          it.date >= win.startISO &&
          it.date <= win.endISO &&
          (!connectionId || it.socialConnectionId === connectionId),
      );
      if (fresh.length === 0) return;
      setItems((curr) => [
        ...curr.filter(
          (it) => !fresh.some((f) => f.id === it.id),
        ),
        ...fresh,
      ]);
    },
    [win, scope, labelIds],
  );
  useCalendarPostsAdded(absorbAdded);

  // A review made, revoked or re-read in a card's menu or the composer shows
  // on every card of that post at once; the background read follows.
  const absorbReview = useCallback(
    ({ postId, review }: ClientReviewChange) => {
      setItems((curr) => applyClientReview(curr, postId, review));
      refreshInBackground();
    },
    [refreshInBackground],
  );
  useClientReviewChanged(absorbReview);

  const handleItemClick = onEditPost;

  // Day's free posting slots: the filtered account's, else every account that can post now.
  const roster = useRoster();
  const slotConnectionIds = useMemo(
    () =>
      scope === "all"
        ? roster.filter((c) => !c.suspended && !c.is_plan_paused).map((c) => c.id)
        : [scope],
    [scope, roster],
  );

  // Every delivery the window holds, whatever the filters show: when one
  // moves, lands or goes, Day reads its free slots again.
  const slotsVersion = useMemo(
    () => items.map((it) => `${it.id}@${it.scheduledAt}:${it.status}`).sort().join("|"),
    [items],
  );

  // A drag, the arrow keys or "Reschedule…" move a card: it jumps at once,
  // a refusal puts it back, and Undo stands for six seconds.
  const { move: moveWrite, saving } = useCalendarMove({
    items,
    setItems,
    reloadTimeline,
    invalidateReads,
    onReview: onEditPost,
  });
  const movePost = useCallback(
    async (item: CalendarPostItem, at: Date) => {
      busyRef.current.writes += 1;
      try {
        return await moveWrite(item, at);
      } finally {
        busyRef.current.writes -= 1;
      }
    },
    [moveWrite],
  );

  return (
    <section
      ref={sectionRef}
      data-calendar-grid
      aria-busy={refetching || undefined}
      className={cn(
        "flex flex-col gap-2 transition-opacity duration-200",
        (view === "month" || loading) && "flex-1 min-h-0",
        refetching && "opacity-60",
      )}
    >
      {aboveGrid?.(gridShown)}
      {loading ? (
        <CalendarLoading />
      ) : loadError ? (
        <div
          role="alert"
          data-testid="calendar-load-error"
          className="flex flex-col items-center gap-3 rounded-xl border border-line2 bg-panel px-4 py-10 text-center"
        >
          <p className="text-sm font-medium text-foreground">
            {intl.formatMessage({ id: "calendar.load_error.title", defaultMessage: "Couldn't load your calendar" })}
          </p>
          <button
            type="button"
            onClick={() => {
              setLoadError(false);
              hasLoadedRef.current = false;
              reloadTimeline();
            }}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-line2 bg-background px-3 text-sm hover:border-spot-text hover:text-spot-text"
          >
            <RotateCw className="size-3.5" aria-hidden />
            {intl.formatMessage({ id: "calendar.load_error.retry", defaultMessage: "Retry" })}
          </button>
        </div>
      ) : (
        <CalendarMoveProvider byDay={view === "month"} move={movePost} saving={saving} onMovingChange={onMovingChange}>
          {truncated && (
            <p
              role="status"
              data-testid="calendar-truncated"
              className="rounded-lg border border-wait bg-wait/10 px-3 py-2 text-sm text-foreground"
            >
              {intl.formatMessage({
                id: "calendar.truncated",
                defaultMessage: "Too many posts to show — narrow the range or filter by channel",
              })}
            </p>
          )}
          {view === "day" && (
            <CalendarDayView
              currentDate={currentDate}
              items={cardItems}
              onItemClick={handleItemClick}
              onChanged={onCardChanged}
              onDuplicate={openPostById}
              onAddPostAt={onAddPostAt}
              todayTail={isCurrentDay}
              showPreviousHour={showPreviousHour}
              slotConnectionIds={slotConnectionIds}
              slotsVersion={slotsVersion}
            />
          )}
          {view === "week" && (
            <CalendarWeekView
              currentDate={currentDate}
              items={cardItems}
              onItemClick={handleItemClick}
              onChanged={onCardChanged}
              onDuplicate={openPostById}
              onAddPostAt={onAddPostAt}
              onCurrentDateChange={setCurrentDate}
              // A phone's week is one day at a time: it draws that day's free slots, as Day does.
              slotConnectionIds={slotConnectionIds}
              slotsVersion={slotsVersion}
            />
          )}
          {view === "month" && (
            <CalendarMonthView
              currentDate={currentDate}
              items={cardItems}
              onItemClick={handleItemClick}
              onChanged={onCardChanged}
              onDuplicate={openPostById}
              onAddPostAt={onAddPostAt}
              // A phone's month cell opens its day: the week's day stepper on it.
              onOpenDay={(d) => {
                setCurrentDate(d);
                onViewChange("week");
              }}
              // A day's "+N" popover leads to that day in Day view.
              onOpenDayView={(d) => {
                setCurrentDate(d);
                onViewChange("day");
              }}
            />
          )}
        </CalendarMoveProvider>
      )}
    </section>
  );
}

/** Two reads of a window that would paint the same grid. */
function sameItems(a: CalendarPostItem[], b: CalendarPostItem[]): boolean {
  if (a.length !== b.length) return false;
  return JSON.stringify(a) === JSON.stringify(b);
}
