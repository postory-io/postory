import { act, fireEvent, render, screen } from "@testing-library/react";
import { useRef } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import type { StudioWorkTab } from "./types";
import { useNewPostInView } from "./useNewPostInView";

/** The panel shows 0–800; the new post stands at `top` in it. */
let top = 1200;
const scrollTo = vi.fn((to: { top: number }) => { top -= to.top; });

function Panel({ newPost = null, busy = false, tab = "posts" }: { newPost?: string | null; busy?: boolean; tab?: StudioWorkTab }) {
  const ref = useRef<HTMLDivElement>(null);
  const { handlers } = useNewPostInView(ref, { newPost, busy, tab });
  return (
    <div ref={ref} data-testid="panel" {...handlers}>
      <div data-session-post-id="p7"><button>In the panel</button></div>
    </div>
  );
}

/** A turn on a chat on screen, `during` it what the user does, and its end with post p7. */
function turn(during: () => void = () => {}, before: () => void = () => {}) {
  const view = render(<Panel />);
  before();
  view.rerender(<Panel busy />);
  during();
  view.rerender(<Panel newPost="p7" />);
  act(() => { vi.advanceTimersByTime(3000); });
  return view;
}

beforeEach(() => {
  vi.useFakeTimers();
  top = 1200;
  scrollTo.mockClear();
  HTMLElement.prototype.scrollTo = scrollTo as never;
  vi.stubGlobal("CSS", { ...globalThis.CSS, escape: (value: string) => value });
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    return (this.dataset.testid === "panel" ? { top: 0, bottom: 800 } : { top, bottom: top + 400 }) as DOMRect;
  });
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("goes to a post the turn added below what is in view", () => {
  turn();
  expect(scrollTo).toHaveBeenCalledExactlyOnceWith({ top: 1184, behavior: "smooth" });
});

it("goes on when the cards above grew under the first scroll", () => {
  scrollTo.mockImplementationOnce(() => { top = 780; });
  turn();
  expect(scrollTo.mock.calls.map(([to]) => to.top)).toEqual([1184, 764]);
});

it("stays when the post is in view already", () => {
  top = 300;
  turn();
  expect(scrollTo).not.toHaveBeenCalled();
});

it("stays while the user is in the panel", () => {
  turn(() => screen.getByRole("button").focus());
  expect(scrollTo).not.toHaveBeenCalled();
});

it.each([
  ["a wheel", () => fireEvent.wheel(screen.getByTestId("panel"))],
  ["a touch", () => fireEvent.touchMove(screen.getByTestId("panel"))],
  ["the scrollbar", () => fireEvent.pointerDown(screen.getByTestId("panel"))],
])("stays once the user scrolled it by %s during the turn", (_by, act_) => {
  turn(() => { act_(); });
  expect(scrollTo).not.toHaveBeenCalled();
});

it("stays where the user left it scrolled before the turn; back at its top, it goes", () => {
  const scrolledTo = (y: number) => () => {
    fireEvent.wheel(screen.getByTestId("panel"));
    screen.getByTestId("panel").scrollTop = y;
  };
  turn(undefined, scrolledTo(500)).unmount();
  expect(scrollTo).not.toHaveBeenCalled();
  turn(undefined, scrolledTo(0));
  expect(scrollTo).toHaveBeenCalledOnce();
});
