import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { bringIntoView } from "./bringIntoView";

describe("bringIntoView", () => {
  const card = document.createElement("div");
  beforeEach(() => {
    vi.useFakeTimers();
    card.scrollIntoView = vi.fn();
  });
  afterEach(() => vi.useRealTimers());

  it("looks again after what loads around the element moved it", () => {
    bringIntoView(() => card);
    vi.advanceTimersByTime(0);
    expect(card.scrollIntoView).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(5000);
    expect(card.scrollIntoView).toHaveBeenCalledTimes(3);
  });

  it("leaves the page to the user from their first input, and when stopped", () => {
    bringIntoView(() => card);
    vi.advanceTimersByTime(0);
    window.dispatchEvent(new Event("wheel"));
    vi.advanceTimersByTime(5000);
    expect(card.scrollIntoView).toHaveBeenCalledTimes(1);

    bringIntoView(() => card)();
    vi.advanceTimersByTime(5000);
    expect(card.scrollIntoView).toHaveBeenCalledTimes(1);
  });
});
