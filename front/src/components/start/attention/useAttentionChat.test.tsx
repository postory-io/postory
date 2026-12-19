/** An attention row's Reply: its request goes in the Home composer with its channel — never a chat started. */
import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { mockRouter, setPathname } from "@/test/setup";

import { useAttentionChat, useAttentionFillListener } from "./useAttentionChat";

beforeEach(() => {
  window.sessionStorage.clear();
  mockRouter.push.mockClear();
});

describe("attention Reply", () => {
  it("off Home opens Home, which takes the request once on arrival", () => {
    setPathname("/calendar");
    const { result } = renderHook(() => useAttentionChat());
    act(() => result.current("Draft replies to 5 comments", "conn-x"));
    expect(mockRouter.push).toHaveBeenCalledWith("/app");

    const apply = vi.fn();
    renderHook(() => useAttentionFillListener(apply));
    expect(apply).toHaveBeenCalledExactlyOnceWith({ message: "Draft replies to 5 comments", connectionId: "conn-x" });
    expect(window.sessionStorage.length).toBe(0);
  });

  it("on Home fills the composer at once, with no navigation", () => {
    setPathname("/app");
    const apply = vi.fn();
    renderHook(() => useAttentionFillListener(apply));
    expect(apply).not.toHaveBeenCalled();

    const { result } = renderHook(() => useAttentionChat());
    act(() => result.current("Draft replies", "conn-b"));
    expect(mockRouter.push).not.toHaveBeenCalled();
    expect(apply).toHaveBeenCalledExactlyOnceWith({ message: "Draft replies", connectionId: "conn-b" });
  });
});
