"use client";
import { useCallback, useEffect, useRef } from "react";

/** A refocused tab refetches once the focus has settled (a tab switch fires focus and visibilitychange). */
export const FOCUS_REFRESH_DEBOUNCE_MS = 1000;
/** While something in view is going out, the window refetches this often. */
export const LIVE_REFRESH_MS = 60_000;
/** A pending row this close to its time is about to go out. */
const DUE_AHEAD_MS = 2 * 60_000;
/** A pending row this far past its time is still being picked up; older is overdue, not live. */
const DUE_BEHIND_MS = 5 * 60_000;

/** What is read of a row: a calendar item, or a Studio Plan's delivery. */
type LiveRow = { status: string; scheduledAt: string; postStatus?: string | null };

/** Whether a row's status is about to change on its own: posting now, or due within two minutes. */
export function isLiveItem(item: LiveRow, nowMs: number): boolean {
  if (item.postStatus) return false;
  if (item.status === "publishing") return true;
  if (item.status !== "pending") return false;
  const at = Date.parse(item.scheduledAt);
  return !Number.isNaN(at) && at - nowMs <= DUE_AHEAD_MS && nowMs - at <= DUE_BEHIND_MS;
}

/**
 * Keeps the calendar's statuses moving without a reload: `refresh` once
 * the window regains focus (debounced), and every minute while a row in
 * `items` is live. `refresh` itself decides whether now is a time to
 * refetch (never during a drag or a move's write).
 */
export function useLiveRefresh(items: readonly LiveRow[], refresh: () => void): void {
  const itemsRef = useRef(items);
  useEffect(() => {
    itemsRef.current = items;
  }, [items]);
  const refreshRef = useRef(refresh);
  useEffect(() => {
    refreshRef.current = refresh;
  }, [refresh]);
  const fire = useCallback(() => refreshRef.current(), []);

  useEffect(() => {
    let timer: number | undefined;
    const onFocus = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(fire, FOCUS_REFRESH_DEBOUNCE_MS);
    };
    const onVisible = () => {
      if (document.visibilityState === "visible") onFocus();
    };
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearTimeout(timer);
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [fire]);

  useEffect(() => {
    const id = window.setInterval(() => {
      if (document.visibilityState === "hidden") return;
      const now = Date.now();
      if (itemsRef.current.some((it) => isLiveItem(it, now))) fire();
    }, LIVE_REFRESH_MS);
    return () => window.clearInterval(id);
  }, [fire]);
}
