/**
 * The chat's stick-to-bottom manager. Two regressions live in here and both are
 * invisible unless the test drives the observers by hand:
 *
 *  1. Content observation is scoped to the MESSAGES wrapper (`contentRef`). The
 *     composer (`composerRef`) is watched for its size alone and moves the view
 *     only while it sits at the bottom: a growing composer then never covers the
 *     last message, and a reader scrolled up is never yanked down by typing.
 *  2. Our OWN programmatic scrolls fire `scroll` events. Without the 150 ms
 *     guard the very scroll that pins us to the bottom is read back as "the
 *     user scrolled away", which is what caused "chat doesn't open at the
 *     bottom".
 *
 * `stickToBottom` is a ref, so it is asserted the way a user experiences it:
 * grow the content and see whether the view follows.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { act, renderHook } from "@/test/render";
import {
  installControllableObservers,
  installFakeRaf,
  makeScrollEl,
  type ControllableObservers,
} from "@/test/fakes/browser";
import { freezeAt } from "@/test/support/time";

import { useScrollManager } from "./useScrollManager";

const SCROLL_HEIGHT = 1000;
const CLIENT_HEIGHT = 400;

let observers: ControllableObservers;
let raf: ReturnType<typeof installFakeRaf>;
let clock: ReturnType<typeof freezeAt>;

beforeEach(() => {
  observers = installControllableObservers();
  // Order matters: vi.useFakeTimers() (inside freezeAt) also replaces
  // requestAnimationFrame, so the drivable rAF has to be installed after it or
  // every rAF-deferred scroll silently never runs.
  clock = freezeAt();
  raf = installFakeRaf();
});

afterEach(() => {
  clock.restore();
});

function setup() {
  const el = makeScrollEl({ scrollHeight: SCROLL_HEIGHT, clientHeight: CLIENT_HEIGHT });
  const content = document.createElement("div");
  const { result, unmount } = renderHook(() => useScrollManager());
  result.current.scrollAreaRef(el as unknown as HTMLDivElement);
  result.current.contentRef(content as unknown as HTMLDivElement);
  return { el, content, hook: result, unmount };
}

/** Content grew — the ResizeObserver path, deferred through rAF. */
function growContent(el: Element) {
  observers.flushResize(el);
  raf.flushRaf();
}

/** A childList mutation carrying `nodes` as added nodes. */
function addNodes(...nodes: Element[]) {
  observers.flushMutations([
    { type: "childList", addedNodes: nodes } as unknown as MutationRecord,
  ]);
  raf.flushRaf();
}

/** The user, at the end of the chat, scrolls up until `dist` px from the bottom. */
function userScrollsUp(
  el: ReturnType<typeof makeScrollEl>,
  hook: { current: ReturnType<typeof useScrollManager> },
  dist: number,
) {
  hook.current.scrollToBottom();
  scrollTo(el, dist);
  hook.current.handleScroll();
}

/** Move the user's viewport so `scrollHeight - scrollTop - clientHeight === dist`. */
function scrollTo(el: { scrollTop: number }, dist: number) {
  el.scrollTop = SCROLL_HEIGHT - CLIENT_HEIGHT - dist;
}

describe("scrollToBottom", () => {
  it("no-ops when the scroll container was never attached (early render / unmounted)", () => {
    const { result } = renderHook(() => useScrollManager());
    expect(() => result.current.scrollToBottom()).not.toThrow();
  });

  it("jumps straight to the bottom by default — no animation on open", () => {
    const { el, hook } = setup();
    hook.current.scrollToBottom();
    expect(el.scrollTop).toBe(SCROLL_HEIGHT);
    expect(el.scrollTo).not.toHaveBeenCalled();
  });

  it("animates when asked, so sending a message glides instead of jumping", () => {
    const { el, hook } = setup();
    hook.current.scrollToBottom(true);
    expect(el.scrollTo).toHaveBeenCalledWith({ top: SCROLL_HEIGHT, behavior: "smooth" });
  });
});

describe("handleScroll — the user's intent, read by direction", () => {
  it("keeps following after our own scroll's event, however late it arrives", () => {
    const { el, content, hook } = setup();
    hook.current.scrollToBottom();
    hook.current.handleScroll();

    el.scrollTop = 0;
    growContent(content);
    expect(el.scrollTop).toBe(SCROLL_HEIGHT);
  });

  it("stops following once the user scrolls up", () => {
    const { el, content, hook } = setup();
    userScrollsUp(el, hook, 500);

    const parked = el.scrollTop;
    growContent(content);
    expect(el.scrollTop).toBe(parked);
  });

  it("stops following on even a small scroll up, so a slow trackpad can leave a streaming chat", () => {
    const { el, content, hook } = setup();
    userScrollsUp(el, hook, 20);

    const parked = el.scrollTop;
    growContent(content);
    expect(el.scrollTop).toBe(parked);
  });

  it("lets the user scroll up while the chat streams — no window swallows their scroll", () => {
    const { el, content, hook } = setup();
    hook.current.scrollToBottom();
    // Our pin and the user's scroll up land in the same frame.
    growContent(content);
    scrollTo(el, 300);
    hook.current.handleScroll();

    const parked = el.scrollTop;
    growContent(content);
    expect(el.scrollTop).toBe(parked);
  });

  it("follows again when the user scrolls back within 80px of the end", () => {
    const { el, content, hook } = setup();
    userScrollsUp(el, hook, 500);
    scrollTo(el, 80);
    hook.current.handleScroll();

    growContent(content);
    expect(el.scrollTop).toBe(SCROLL_HEIGHT);
  });

  it("a scroll down that stops short of the end keeps the reader where they are", () => {
    const { el, content, hook } = setup();
    userScrollsUp(el, hook, 500);
    scrollTo(el, 81);
    hook.current.handleScroll();

    const parked = el.scrollTop;
    growContent(content);
    expect(el.scrollTop).toBe(parked);
  });

  it("a clamp from shrinking content is not the user scrolling up", () => {
    const { el, content, hook } = setup();
    hook.current.scrollToBottom();
    el.scrollHeight = 700;
    el.scrollTop = 300;
    hook.current.handleScroll();

    el.scrollHeight = SCROLL_HEIGHT;
    growContent(content);
    expect(el.scrollTop).toBe(SCROLL_HEIGHT);
  });

  it("a clamp from a taller viewport is not the user scrolling up", () => {
    const { el, content, hook } = setup();
    hook.current.scrollToBottom();
    el.clientHeight = 600;
    el.scrollTop = 400;
    hook.current.handleScroll();

    growContent(content);
    expect(el.scrollTop).toBe(SCROLL_HEIGHT);
  });

  it("no-ops when the scroll container was never attached", () => {
    const { result } = renderHook(() => useScrollManager());
    expect(() => result.current.handleScroll()).not.toThrow();
  });
});

describe("the jump-to-latest button", () => {
  it("shows while not following, with a dot once something was added below", () => {
    const { el, content, hook } = setup();
    expect(hook.current.following).toBe(true);

    act(() => userScrollsUp(el, hook, 500));
    expect(hook.current.following).toBe(false);
    expect(hook.current.newBelow).toBe(false);

    act(() => observers.flushResize(content, { height: 100 }));
    act(() => observers.flushResize(content, { height: 300 }));
    expect(hook.current.newBelow).toBe(true);
  });

  it("a shrinking transcript is no news below", () => {
    const { el, content, hook } = setup();
    act(() => userScrollsUp(el, hook, 500));
    act(() => observers.flushResize(content, { height: 300 }));
    act(() => observers.flushResize(content, { height: 100 }));
    expect(hook.current.newBelow).toBe(false);
  });

  it("glides to the end and follows again", () => {
    const { el, content, hook } = setup();
    act(() => userScrollsUp(el, hook, 500));
    act(() => observers.flushResize(content, { height: 100 }));
    act(() => observers.flushResize(content, { height: 300 }));

    act(() => hook.current.jumpToBottom());
    expect(el.scrollTo).toHaveBeenCalledWith({ top: SCROLL_HEIGHT, behavior: "smooth" });
    expect(hook.current.following).toBe(true);
    expect(hook.current.newBelow).toBe(false);

    el.scrollTop = 0;
    growContent(content);
    expect(el.scrollTop).toBe(SCROLL_HEIGHT);
  });
});

describe("scroll area observation", () => {
  it("keeps the end in view when the viewport shrinks while following", () => {
    const { el } = setup();
    el.scrollTop = 0;
    growContent(el as unknown as Element);
    expect(el.scrollTop).toBe(SCROLL_HEIGHT);
  });

  it("leaves a scrolled-up reader alone when the viewport changes", () => {
    const { el, hook } = setup();
    userScrollsUp(el, hook, 500);
    const parked = el.scrollTop;
    growContent(el as unknown as Element);
    expect(el.scrollTop).toBe(parked);
  });
});

describe("composer observation", () => {
  it("follows the bottom when the composer grows while the user is parked there", () => {
    const { el, hook } = setup();
    const composer = document.createElement("div");
    hook.current.composerRef(composer);
    el.scrollTop = 0;
    growContent(composer);
    expect(el.scrollTop).toBe(SCROLL_HEIGHT);
  });

  it("leaves a scrolled-up reader alone when the composer grows", async () => {
    const { el, hook } = setup();
    const composer = document.createElement("div");
    hook.current.composerRef(composer);
    userScrollsUp(el, hook, 500);

    const parked = el.scrollTop;
    growContent(composer);
    expect(el.scrollTop).toBe(parked);
  });
});

describe("content observation", () => {
  it("follows the bottom as content grows while the user is parked there", () => {
    const { el, content } = setup();
    el.scrollTop = 0;
    growContent(content);
    expect(el.scrollTop).toBe(SCROLL_HEIGHT);
  });

  it("leaves a scrolled-up reader alone when late images/videos grow the transcript", async () => {
    const { el, content, hook } = setup();
    userScrollsUp(el, hook, 500);

    const parked = el.scrollTop;
    growContent(content);
    growContent(content);
    expect(el.scrollTop).toBe(parked);
  });

  it("re-sticks and scrolls when the user's own message lands, even after scrolling up", async () => {
    const { el, content, hook } = setup();
    userScrollsUp(el, hook, 500);

    const pending = document.createElement("div");
    pending.setAttribute("data-message-id", "pending-user");
    addNodes(pending);
    expect(el.scrollTop).toBe(SCROLL_HEIGHT);

    // And it re-sticks: the assistant's streaming reply keeps following the
    // bottom instead of stopping at the message the user just sent.
    el.scrollTop = 0;
    growContent(content);
    expect(el.scrollTop).toBe(SCROLL_HEIGHT);
  });

  it("also matches when the pending message is nested inside the added node", async () => {
    const { el, hook } = setup();
    userScrollsUp(el, hook, 500);

    const wrapper = document.createElement("div");
    const pending = document.createElement("div");
    pending.setAttribute("data-message-id", "pending-user");
    wrapper.appendChild(pending);
    addNodes(wrapper);

    expect(el.scrollTop).toBe(SCROLL_HEIGHT);
  });

  it("follows a photo or video the user starts at the end of the chat, after a small scroll up", () => {
    const { el, content, hook } = setup();
    userScrollsUp(el, hook, 150);

    const making = document.createElement("div");
    making.setAttribute("data-chat-follow", "");
    addNodes(making);
    expect(el.scrollTop).toBe(SCROLL_HEIGHT);

    // And it keeps following, so the finished result comes into view too.
    el.scrollTop = 0;
    growContent(content);
    expect(el.scrollTop).toBe(SCROLL_HEIGHT);
  });

  it("leaves the reader at a card far up the chat whose Generate they pressed", () => {
    const { el, hook } = setup();
    userScrollsUp(el, hook, 500);
    Object.assign(el, { getBoundingClientRect: () => ({ top: 0 }) });

    const making = document.createElement("div");
    making.setAttribute("data-chat-follow", "");
    // Its bottom sits 100 px into the content: 900 px above the end, more than a screen (400).
    making.getBoundingClientRect = () => ({ bottom: 100 - el.scrollTop }) as DOMRect;
    const parked = el.scrollTop;
    addNodes(making);
    expect(el.scrollTop).toBe(parked);
  });

  it("does not hijack the view for unrelated DOM churn while scrolled up", async () => {
    const { el, hook } = setup();
    userScrollsUp(el, hook, 500);

    const parked = el.scrollTop;
    addNodes(document.createElement("div"));
    expect(el.scrollTop).toBe(parked);
  });

  it("ignores text nodes, which have no matches()/querySelector()", async () => {
    const { el, hook } = setup();
    userScrollsUp(el, hook, 500);

    const parked = el.scrollTop;
    expect(() =>
      addNodes(document.createTextNode("streamed token") as unknown as Element),
    ).not.toThrow();
    expect(el.scrollTop).toBe(parked);
  });
});

describe("observer lifecycle", () => {
  it("drops the previous wrapper's observers when the messages list remounts", () => {
    const moDisconnect = vi.spyOn(globalThis.MutationObserver.prototype, "disconnect");
    const roDisconnect = vi.spyOn(globalThis.ResizeObserver.prototype, "disconnect");
    const { el, content, hook } = setup();

    const next = document.createElement("div");
    hook.current.contentRef(next as unknown as HTMLDivElement);

    expect(moDisconnect).toHaveBeenCalledTimes(1);
    expect(roDisconnect).toHaveBeenCalledTimes(1);

    // The stale wrapper is genuinely unobserved: growing it does nothing.
    el.scrollTop = 0;
    growContent(content);
    expect(el.scrollTop).toBe(0);

    growContent(next);
    expect(el.scrollTop).toBe(SCROLL_HEIGHT);
  });

  it("disconnects when the wrapper ref is cleared", () => {
    const moDisconnect = vi.spyOn(globalThis.MutationObserver.prototype, "disconnect");
    const roDisconnect = vi.spyOn(globalThis.ResizeObserver.prototype, "disconnect");
    const { hook } = setup();

    hook.current.contentRef(null);

    expect(moDisconnect).toHaveBeenCalledTimes(1);
    expect(roDisconnect).toHaveBeenCalledTimes(1);
  });

  it("disconnects on unmount so a closed chat keeps no observers alive", () => {
    const moDisconnect = vi.spyOn(globalThis.MutationObserver.prototype, "disconnect");
    const roDisconnect = vi.spyOn(globalThis.ResizeObserver.prototype, "disconnect");
    const { unmount } = setup();

    unmount();

    expect(moDisconnect).toHaveBeenCalledTimes(1);
    // The transcript's observer and the scroll area's own.
    expect(roDisconnect).toHaveBeenCalledTimes(2);
  });
});
