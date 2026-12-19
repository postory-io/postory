/**
 * The calendar's statuses move without a reload: one refetch when the window
 * regains focus (debounced: a tab switch fires focus and visibilitychange),
 * and one a minute while a row in view is going out — never for a hidden tab
 * or a calendar where nothing is about to change.
 */
import { renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { calendarPostItem, draftItem } from "@/test/factories/calendar";

import { FOCUS_REFRESH_DEBOUNCE_MS, LIVE_REFRESH_MS, isLiveItem, useLiveRefresh } from "./liveRefresh";

const NOW = Date.parse("2027-01-13T09:00:00.000Z");
const at = (offsetMs: number) => new Date(NOW + offsetMs).toISOString();

describe("isLiveItem", () => {
  it("is live while publishing, or pending from two minutes ahead to five behind", () => {
    expect(isLiveItem(calendarPostItem({ status: "publishing", scheduledAt: at(3_600_000) }), NOW)).toBe(true);
    expect(isLiveItem(calendarPostItem({ status: "pending", scheduledAt: at(60_000) }), NOW)).toBe(true);
    expect(isLiveItem(calendarPostItem({ status: "pending", scheduledAt: at(-4 * 60_000) }), NOW)).toBe(true);
    expect(isLiveItem(calendarPostItem({ status: "pending", scheduledAt: at(3 * 60_000) }), NOW)).toBe(false);
    expect(isLiveItem(calendarPostItem({ status: "pending", scheduledAt: at(-10 * 60_000) }), NOW)).toBe(false);
    expect(isLiveItem(calendarPostItem({ status: "published", scheduledAt: at(0) }), NOW)).toBe(false);
    expect(isLiveItem(draftItem({ scheduledAt: at(0) }), NOW)).toBe(false);
  });
});

describe("useLiveRefresh", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(NOW);
  });
  afterEach(() => {
    vi.useRealTimers();
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "visible" });
  });

  it("refetches once, a debounce after the window regains focus", () => {
    const refresh = vi.fn();
    renderHook(() => useLiveRefresh([], refresh));
    window.dispatchEvent(new Event("focus"));
    document.dispatchEvent(new Event("visibilitychange"));
    vi.advanceTimersByTime(FOCUS_REFRESH_DEBOUNCE_MS - 1);
    expect(refresh).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("polls every minute while a row in view is going out", () => {
    const refresh = vi.fn();
    const live = calendarPostItem({ status: "publishing", scheduledAt: at(0) });
    renderHook(() => useLiveRefresh([live], refresh));
    vi.advanceTimersByTime(LIVE_REFRESH_MS - 1);
    expect(refresh).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(refresh).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(LIVE_REFRESH_MS);
    expect(refresh).toHaveBeenCalledTimes(2);
  });

  it("starts polling when a row comes due, and stops once it went out", () => {
    const refresh = vi.fn();
    const soon = calendarPostItem({ id: "a", status: "pending", scheduledAt: at(10 * 60_000) });
    const { rerender } = renderHook(({ items }) => useLiveRefresh(items, refresh), { initialProps: { items: [soon] } });
    vi.advanceTimersByTime(LIVE_REFRESH_MS * 7);
    expect(refresh).not.toHaveBeenCalled();
    // Nine minutes from its time it is within two: the next tick polls.
    vi.advanceTimersByTime(LIVE_REFRESH_MS);
    expect(refresh).toHaveBeenCalledTimes(1);
    rerender({ items: [{ ...soon, status: "published" }] });
    vi.advanceTimersByTime(LIVE_REFRESH_MS * 3);
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it("never polls a hidden tab", () => {
    const refresh = vi.fn();
    Object.defineProperty(document, "visibilityState", { configurable: true, value: "hidden" });
    renderHook(() => useLiveRefresh([calendarPostItem({ status: "publishing" })], refresh));
    vi.advanceTimersByTime(LIVE_REFRESH_MS * 2);
    expect(refresh).not.toHaveBeenCalled();
  });

  it("stops on unmount", () => {
    const refresh = vi.fn();
    const { unmount } = renderHook(() => useLiveRefresh([calendarPostItem({ status: "publishing" })], refresh));
    window.dispatchEvent(new Event("focus"));
    unmount();
    vi.advanceTimersByTime(LIVE_REFRESH_MS * 2);
    expect(refresh).not.toHaveBeenCalled();
  });
});
