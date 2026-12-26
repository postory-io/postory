import { act, renderHook } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { useRedirectStall } from "@/hooks/useRedirectStall";
import { isNavigatingAwayNow, markFullPageNavigation } from "@/services/apiRetry";

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

/** Drive `document.visibilityState`, which is a read-only getter. */
function setVisibility(state: DocumentVisibilityState) {
  vi.spyOn(document, "visibilityState", "get").mockReturnValue(state);
}

describe("useRedirectStall", () => {
  it("fires once the deadline passes", () => {
    vi.useFakeTimers();
    const onStalled = vi.fn();
    renderHook(() => useRedirectStall(true, 90_000, onStalled));

    act(() => void vi.advanceTimersByTime(89_999));
    expect(onStalled).not.toHaveBeenCalled();

    act(() => void vi.advanceTimersByTime(1));
    expect(onStalled).toHaveBeenCalledTimes(1);
    expect(onStalled.mock.calls[0][0]).toMatchObject({ reason: "timeout" });
    expect(onStalled.mock.calls[0][0].elapsedMs).toBeGreaterThanOrEqual(90_000);
  });

  /**
   * The floor exists because both callers shipped a deadline that fired over
   * people who were still reading the provider's consent screen. Whatever a
   * caller asks for, nothing is "stalled" in the first half-minute.
   */
  it("never calls a handoff stalled inside the first 30s, whatever the caller asked for", () => {
    vi.useFakeTimers();
    const onStalled = vi.fn();
    renderHook(() => useRedirectStall(true, 10_000, onStalled));

    act(() => void vi.advanceTimersByTime(29_999));
    expect(onStalled).not.toHaveBeenCalled();

    act(() => void vi.advanceTimersByTime(1));
    expect(onStalled).toHaveBeenCalledTimes(1);
  });

  it("a launch that never left lets this page's requests fail again", () => {
    vi.useFakeTimers();
    renderHook(() => useRedirectStall(true, 30_000, vi.fn()));
    markFullPageNavigation();

    act(() => void vi.advanceTimersByTime(30_000));

    expect(isNavigatingAwayNow()).toBe(false);
  });

  it("stays disarmed while not armed", () => {
    vi.useFakeTimers();
    const onStalled = vi.fn();
    renderHook(() => useRedirectStall(false, 90_000, onStalled));

    act(() => void vi.advanceTimersByTime(180_000));
    expect(onStalled).not.toHaveBeenCalled();
  });

  // The whole reason this hook exists instead of a bare setTimeout: the tab that
  // hands off to the provider is backgrounded, and a backgrounded mobile tab is
  // throttled hard enough to run no timers at all. Waking up has to be its own
  // signal, checked against the wall clock.
  it("fires on wake when the tab was frozen through the deadline", () => {
    vi.useFakeTimers();
    const startedAt = Date.now();
    const onStalled = vi.fn();
    setVisibility("hidden");
    renderHook(() => useRedirectStall(true, 90_000, onStalled));

    // Time passed, but the frozen tab ran no timers.
    vi.setSystemTime(startedAt + 120_000);
    expect(onStalled).not.toHaveBeenCalled();

    setVisibility("visible");
    act(() => document.dispatchEvent(new Event("visibilitychange")));

    expect(onStalled).toHaveBeenCalledTimes(1);
    expect(onStalled.mock.calls[0][0]).toMatchObject({ reason: "timeout" });
  });

  /**
   * Coming back here with nothing to show is a far better signal than a clock
   * running out — the user IS looking at us, and there is nothing to look at.
   */
  it("fires early, with its own reason, when the user returns after the return deadline", () => {
    vi.useFakeTimers();
    const startedAt = Date.now();
    const onStalled = vi.fn();
    renderHook(() => useRedirectStall(true, 90_000, onStalled, 20_000));

    vi.setSystemTime(startedAt + 25_000);
    act(() => window.dispatchEvent(new Event("focus")));

    expect(onStalled).toHaveBeenCalledTimes(1);
    expect(onStalled.mock.calls[0][0]).toMatchObject({
      reason: "returned_without_result",
    });
  });

  it("ignores a return inside the first 20s — a tab switch is not a giving-up", () => {
    vi.useFakeTimers();
    const startedAt = Date.now();
    const onStalled = vi.fn();
    renderHook(() => useRedirectStall(true, 90_000, onStalled, 20_000));

    vi.setSystemTime(startedAt + 19_999);
    act(() => window.dispatchEvent(new Event("focus")));

    expect(onStalled).not.toHaveBeenCalled();
  });

  it("does not fire on a wake that is still inside the deadline", () => {
    vi.useFakeTimers();
    const startedAt = Date.now();
    const onStalled = vi.fn();
    setVisibility("hidden");
    renderHook(() => useRedirectStall(true, 90_000, onStalled));

    vi.setSystemTime(startedAt + 3_000);
    setVisibility("visible");
    act(() => document.dispatchEvent(new Event("visibilitychange")));

    expect(onStalled).not.toHaveBeenCalled();
  });

  /**
   * Back from the provider: the launch left (`pagehide`), the bfcache froze the
   * timer, and the restore's `visibilitychange` runs before the `pageshow`
   * reset disarms. That wake is a return, never "the page never left".
   */
  it("a wake after pagehide past the return deadline is a return, not a timeout", () => {
    vi.useFakeTimers();
    const startedAt = Date.now();
    const onStalled = vi.fn();
    renderHook(() => useRedirectStall(true, 90_000, onStalled, 20_000));

    act(() => window.dispatchEvent(new Event("pagehide")));
    setVisibility("hidden");
    vi.setSystemTime(startedAt + 120_000);
    setVisibility("visible");
    act(() => document.dispatchEvent(new Event("visibilitychange")));

    expect(onStalled).toHaveBeenCalledTimes(1);
    expect(onStalled.mock.calls[0][0]).toMatchObject({
      reason: "returned_without_result",
      left: true,
    });
  });

  it("a wake after pagehide inside 20s fires nothing, and the timer is off", () => {
    vi.useFakeTimers();
    const startedAt = Date.now();
    const onStalled = vi.fn();
    renderHook(() => useRedirectStall(true, 90_000, onStalled, 20_000));

    act(() => window.dispatchEvent(new Event("pagehide")));
    vi.setSystemTime(startedAt + 19_999);
    setVisibility("visible");
    act(() => document.dispatchEvent(new Event("visibilitychange")));
    expect(onStalled).not.toHaveBeenCalled();

    act(() => void vi.advanceTimersByTime(120_000));
    expect(onStalled).not.toHaveBeenCalled();
  });

  it("fires at most once, and not after unmount", () => {
    vi.useFakeTimers();
    const onStalled = vi.fn();
    const { unmount } = renderHook(() => useRedirectStall(true, 90_000, onStalled));

    act(() => void vi.advanceTimersByTime(90_000));
    expect(onStalled).toHaveBeenCalledTimes(1);

    setVisibility("visible");
    act(() => document.dispatchEvent(new Event("visibilitychange")));
    expect(onStalled).toHaveBeenCalledTimes(1);

    unmount();
    act(() => window.dispatchEvent(new Event("focus")));
    expect(onStalled).toHaveBeenCalledTimes(1);
  });
});
