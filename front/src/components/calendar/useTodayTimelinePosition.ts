"use client";

import { useCallback, useLayoutEffect, useRef } from "react";
import { dateToStr } from "./upcomingHelpers";

/**
 * The first visible pixel below the calendar's sticky rows, in `<main>` (the
 * page's scroller at every width): the controls row, and the Week's day row
 * that sticks under it (`data-calendar-day-row`).
 */
function visibleTop(main: HTMLElement | null): number {
  const header = document.getElementById("calendar-sticky-header");
  const dayRow = document.querySelector<HTMLElement>("[data-calendar-day-row]");
  return (main?.getBoundingClientRect().top ?? 0) + (header?.offsetHeight ?? 0) + (dayRow?.offsetHeight ?? 0) + 8;
}

/** With nothing planned, a period opens at the working day's start. */
export const OPENING_HOUR_EMPTY = 8;

/**
 * The hour a Week, or a Day that is not today, opens at: one above the
 * period's earliest post (`HH:MM:SS` start times), else 8 AM.
 */
export function openingHour(startTimes: readonly (string | null | undefined)[]): number {
  const hours = startTimes.map((t) => parseInt((t ?? "").slice(0, 2), 10)).filter((h) => Number.isFinite(h));
  return hours.length ? Math.max(0, Math.min(...hours) - 1) : OPENING_HOUR_EMPTY;
}

/** Scrolls `<main>` so the grid's first slot of `hour` (or the next one shown) sits under the controls row. */
export function scrollMainToHour(section: HTMLElement | null, hour: number): boolean {
  if (!section) return false;
  let slot: HTMLElement | null = null;
  for (let h = hour; h < 24 && !slot; h++) {
    slot = section.querySelector<HTMLElement>(`[data-testid="calendar-slot"][data-hour="${h}"]`);
  }
  const main = document.getElementById("main-content");
  if (!slot || !main) return false;
  const delta = slot.getBoundingClientRect().top - visibleTop(main);
  main.scrollTo({ top: Math.max(0, main.scrollTop + delta), behavior: "auto" });
  return true;
}

/** Positions Today once per entry; feed changes and clock ticks do not reposition it. */
export function useTodayTimelinePosition(
  activeDate: string,
  isToday: boolean,
  loading: boolean,
  clientHour: number | null,
  feedIdentity: string | null,
) {
  const sectionRef = useRef<HTMLElement>(null);
  const positionedDate = useRef<string | null>(null);
  const previousIsToday = useRef(isToday);
  const previousFeedIdentity = useRef(feedIdentity);
  const awaitingFeedLoad = useRef(false);
  const sawFeedLoading = useRef(false);

  const scrollToCurrentHour = useCallback(() => {
    const section = sectionRef.current;
    if (!section) return false;
    // A local Date supplies the preceding date at 00:xx, including DST days.
    const preceding = new Date();
    preceding.setHours(preceding.getHours() - 1);
    const hour = preceding.getHours();
    const date = dateToStr(preceding);
    const row = section.querySelector<HTMLElement>(`[data-timeline-hour="${date}|${hour}"]`);
    const main = document.getElementById("main-content");
    if (!row) return false;
    const delta = row.getBoundingClientRect().top - visibleTop(main);
    main?.scrollTo({ top: Math.max(0, main.scrollTop + delta), behavior: "auto" });
    return true;
  }, []);

  useLayoutEffect(() => {
    if (isToday && !previousIsToday.current) {
      // The day's posts reload in a passive effect. Wait through that
      // loading cycle before positioning.
      awaitingFeedLoad.current = true;
      sawFeedLoading.current = loading;
      positionedDate.current = null;
    }
    previousIsToday.current = isToday;
    if (previousFeedIdentity.current !== feedIdentity) {
      previousFeedIdentity.current = feedIdentity;
      awaitingFeedLoad.current = true;
      sawFeedLoading.current = loading;
    }
    if (!isToday) {
      positionedDate.current = null;
      awaitingFeedLoad.current = false;
      sawFeedLoading.current = false;
      return;
    }
    // The feed starts the new request in a passive effect. Its prior rows
    // still exist on the first identity-change render; wait for true -> false.
    if (awaitingFeedLoad.current) {
      if (loading) {
        sawFeedLoading.current = true;
        return;
      }
      if (!sawFeedLoading.current) return;
      awaitingFeedLoad.current = false;
      sawFeedLoading.current = false;
      positionedDate.current = null;
    }
    if (loading || clientHour === null || positionedDate.current === activeDate) return;
    // The status counts can add the empty-filter notice to the sticky header
    // after this layout, as in Week: include its settled height.
    const frame = requestAnimationFrame(() => {
      if (scrollToCurrentHour()) positionedDate.current = activeDate;
    });
    return () => cancelAnimationFrame(frame);
  }, [activeDate, isToday, loading, clientHour, feedIdentity, scrollToCurrentHour]);

  return { sectionRef };
}
