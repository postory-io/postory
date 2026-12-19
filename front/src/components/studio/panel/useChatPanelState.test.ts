import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  CLOSE_DELAY_MS,
  OLD_COLLAPSED_KEY,
  OPEN_DELAY_MS,
  PINNED_KEY,
  useChatPanelState,
} from "./useChatPanelState";
import { useSidePanelState } from "@/components/layout/side-panel/useSidePanelState";

let panel: HTMLDivElement;
let inside: HTMLButtonElement;
let outside: HTMLButtonElement;
const realMatchMedia = window.matchMedia;

/** `wide` = the lg breakpoint, where a pin takes room. */
function setWide(wide: boolean) {
  window.matchMedia = ((query: string) => ({
    matches: wide, media: query, onchange: null,
    addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {}, dispatchEvent: () => false,
  })) as never;
}

function mount() {
  const hook = renderHook(() => useChatPanelState());
  act(() => hook.result.current.ref(panel));
  return hook;
}

const pointer = (type: string, el: Element, pointerType = "mouse") =>
  act(() => {
    el.dispatchEvent(new PointerEvent(type, { bubbles: type === "pointerdown", pointerType }));
  });
const wait = (ms: number) => act(() => vi.advanceTimersByTime(ms));

beforeEach(() => {
  vi.useFakeTimers();
  setWide(true);
  panel = document.createElement("div");
  inside = document.createElement("button");
  panel.appendChild(inside);
  outside = document.createElement("button");
  document.body.append(panel, outside);
});

afterEach(() => {
  vi.useRealTimers();
  window.matchMedia = realMatchMedia;
  panel.remove();
  outside.remove();
});

describe("hover", () => {
  it("is collapsed by default and peeks only after the mouse rests 120 ms", () => {
    const { result } = mount();
    expect(result.current.expanded).toBe(false);
    pointer("pointerenter", panel);
    wait(OPEN_DELAY_MS - 1);
    expect(result.current.peek).toBe(false);
    wait(1);
    expect(result.current.peek).toBe(true);
    expect(result.current.toggleAction).toBe("pin");
  });

  it("closes 280 ms after the mouse leaves, and coming back cancels it", () => {
    const { result } = mount();
    pointer("pointerenter", panel);
    wait(OPEN_DELAY_MS);
    pointer("pointerleave", panel);
    wait(CLOSE_DELAY_MS - 1);
    pointer("pointerenter", panel);
    wait(CLOSE_DELAY_MS);
    expect(result.current.peek).toBe(true);
    pointer("pointerleave", panel);
    wait(CLOSE_DELAY_MS);
    expect(result.current.peek).toBe(false);
  });

  it("a pass that leaves before 120 ms never opens", () => {
    const { result } = mount();
    pointer("pointerenter", panel);
    wait(OPEN_DELAY_MS - 20);
    pointer("pointerleave", panel);
    wait(OPEN_DELAY_MS);
    expect(result.current.peek).toBe(false);
  });

  it("ignores touch and pen hover", () => {
    const { result } = mount();
    pointer("pointerenter", panel, "touch");
    pointer("pointerenter", panel, "pen");
    wait(OPEN_DELAY_MS * 2);
    expect(result.current.peek).toBe(false);
  });
});

describe("locks", () => {
  it("holds the peek while any layer is open and closes once the last drops with the mouse outside", () => {
    const { result } = mount();
    pointer("pointerenter", panel);
    wait(OPEN_DELAY_MS);
    act(() => {
      result.current.lock("layer");
      result.current.lock("layer");
    });
    pointer("pointerleave", panel);
    wait(CLOSE_DELAY_MS * 3);
    act(() => result.current.unlock("layer"));
    wait(CLOSE_DELAY_MS * 3);
    expect(result.current.peek).toBe(true);
    act(() => result.current.unlock("layer"));
    wait(CLOSE_DELAY_MS);
    expect(result.current.peek).toBe(false);
  });

  it("stays open when the last lock drops with the mouse still inside", () => {
    const { result } = mount();
    pointer("pointerenter", panel);
    wait(OPEN_DELAY_MS);
    act(() => result.current.lock("layer"));
    act(() => result.current.unlock("layer"));
    wait(CLOSE_DELAY_MS * 3);
    expect(result.current.peek).toBe(true);
  });

  it("a layer blocks a click outside from closing; a soft hold (the search) does not", () => {
    const { result } = mount();
    pointer("pointerenter", panel);
    wait(OPEN_DELAY_MS);
    act(() => result.current.lock("layer"));
    pointer("pointerdown", outside);
    expect(result.current.peek).toBe(true);
    act(() => result.current.unlock("layer"));
    act(() => result.current.lock("soft"));
    pointer("pointerleave", panel);
    wait(CLOSE_DELAY_MS * 2);
    expect(result.current.peek).toBe(true);
    pointer("pointerdown", outside);
    expect(result.current.peek).toBe(false);
  });
});

describe("keyboard", () => {
  it("opens when focus enters, closes on Escape and returns focus to the toggle", () => {
    const { result } = mount();
    const toggle = document.createElement("button");
    panel.appendChild(toggle);
    result.current.toggleRef.current = toggle;
    act(() => inside.focus());
    expect(result.current.peek).toBe(true);
    act(() => {
      inside.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    });
    expect(result.current.peek).toBe(false);
    expect(document.activeElement).toBe(toggle);
    // Focus moving inside the panel is not an entry: it stays closed.
    expect(result.current.peek).toBe(false);
  });

  it("closes after focus leaves, unless into a layer", () => {
    const { result } = mount();
    act(() => inside.focus());
    act(() => result.current.lock("layer"));
    act(() => outside.focus());
    wait(CLOSE_DELAY_MS * 2);
    expect(result.current.peek).toBe(true);
    act(() => result.current.unlock("layer"));
    wait(CLOSE_DELAY_MS);
    expect(result.current.peek).toBe(false);
  });

  it("a press that focuses something is not a keyboard entry", () => {
    const { result } = mount();
    pointer("pointerdown", inside, "touch");
    act(() => inside.focus());
    expect(result.current.peek).toBe(false);
  });
});

describe("toggle", () => {
  it("a click pins, remembered in localStorage; the next click unpins", () => {
    const { result, unmount } = mount();
    pointer("pointerdown", inside);
    act(() => result.current.onToggleClick());
    expect(result.current.pinnedOpen).toBe(true);
    expect(result.current.peek).toBe(false);
    expect(localStorage.getItem(PINNED_KEY)).toBe("1");
    unmount();

    const again = mount();
    expect(again.result.current.pinnedOpen).toBe(true);
    expect(again.result.current.toggleAction).toBe("collapse");
    act(() => again.result.current.onToggleClick());
    expect(again.result.current.pinned).toBe(false);
    expect(localStorage.getItem(PINNED_KEY)).toBeNull();
  });

  it("a tap opens the peek first; a tap outside closes it; a tap on the open toggle pins", () => {
    const { result } = mount();
    pointer("pointerdown", inside, "touch");
    act(() => result.current.onToggleClick());
    expect(result.current.peek).toBe(true);
    expect(result.current.pinned).toBe(false);
    pointer("pointerdown", outside, "touch");
    expect(result.current.peek).toBe(false);
    pointer("pointerdown", inside, "touch");
    act(() => result.current.onToggleClick());
    pointer("pointerdown", inside, "touch");
    act(() => result.current.onToggleClick());
    expect(result.current.pinnedOpen).toBe(true);
  });

  it("below lg a stored pin shows collapsed and the toggle only peeks", () => {
    localStorage.setItem(PINNED_KEY, "1");
    setWide(false);
    const { result } = mount();
    expect(result.current.pinned).toBe(true);
    expect(result.current.expanded).toBe(false);
    pointer("pointerdown", inside);
    act(() => result.current.onToggleClick());
    expect(result.current.peek).toBe(true);
    expect(result.current.toggleAction).toBe("collapse");
    pointer("pointerdown", inside);
    act(() => result.current.onToggleClick());
    expect(result.current.peek).toBe(false);
    expect(result.current.pinned).toBe(true);
  });

  it("drops the old rail's collapse flag on first read", () => {
    localStorage.setItem(OLD_COLLAPSED_KEY, "true");
    const { result } = mount();
    expect(localStorage.getItem(OLD_COLLAPSED_KEY)).toBeNull();
    expect(result.current.pinned).toBe(false);
  });
});

describe("a page panel pinned by default (Calendar, Analytics, Media)", () => {
  const KEY = "postory-test-panel-pinned";
  const mountPage = () => {
    const hook = renderHook(() => useSidePanelState(KEY, { defaultPinned: true }));
    act(() => hook.result.current.ref(panel));
    return hook;
  };
  afterEach(() => localStorage.removeItem(KEY));

  it("opens pinned with nothing stored, and the chats panel's key stays apart", () => {
    const { result } = mountPage();
    expect(result.current.pinnedOpen).toBe(true);
    expect(result.current.toggleAction).toBe("collapse");
    expect(localStorage.getItem(PINNED_KEY)).toBeNull();
  });

  it("remembers a collapse as \"0\" — absence is its pinned default — and a re-pin as \"1\"", () => {
    const { result, unmount } = mountPage();
    pointer("pointerdown", inside);
    act(() => result.current.onToggleClick());
    expect(result.current.pinned).toBe(false);
    expect(localStorage.getItem(KEY)).toBe("0");
    unmount();

    const again = mountPage();
    expect(again.result.current.pinned).toBe(false);
    expect(again.result.current.expanded).toBe(false);
    pointer("pointerdown", inside);
    act(() => again.result.current.onToggleClick());
    expect(again.result.current.pinnedOpen).toBe(true);
    expect(localStorage.getItem(KEY)).toBe("1");
  });
});
