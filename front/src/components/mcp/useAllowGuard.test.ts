import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ALLOW_GUARD_MS, useAllowGuard } from "./useAllowGuard";

describe("useAllowGuard", () => {
  let now = 0;
  beforeEach(() => {
    now = 10_000;
    vi.spyOn(performance, "now").mockImplementation(() => now);
  });
  afterEach(() => vi.restoreAllMocks());

  it("refuses while Allow is not shown and right after it appears", () => {
    const { result, rerender } = renderHook(({ shown }) => useAllowGuard(shown), { initialProps: { shown: false } });
    now += 60_000;
    expect(result.current()).toBe(false);
    rerender({ shown: true });
    now += ALLOW_GUARD_MS - 1;
    expect(result.current()).toBe(false);
    now += 1;
    expect(result.current()).toBe(true);
  });

  it.each([
    ["the window comes forward", () => window.dispatchEvent(new Event("focus"))],
    ["the tab becomes visible", () => document.dispatchEvent(new Event("visibilitychange"))],
    ["the page is restored from history", () => window.dispatchEvent(new Event("pageshow"))],
  ])("starts over when %s, so the second click of a double-click is refused", (_, comeForward) => {
    const { result } = renderHook(() => useAllowGuard(true));
    now += 60_000;
    expect(result.current()).toBe(true);
    act(() => {
      comeForward();
    });
    now += 150;
    expect(result.current()).toBe(false);
    now += ALLOW_GUARD_MS;
    expect(result.current()).toBe(true);
  });
});
