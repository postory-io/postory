import { useCallback } from "react";
import { act, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { installControllableObservers } from "@/test/fakes/browser";

import { useOverflowCollapse } from "./useOverflowCollapse";

/** The row's content width at each collapse level (each step hides one label). */
const WIDE = [700, 620, 560, 500];
/** A narrower tab's content: the same steps, less to hide. */
const NARROW = [600, 540, 480, 440];
let CONTENT_AT_LEVEL = WIDE;
let boxWidth = 0;
/** Set while a step's sizes are animated (`transition-all`): the layout lags at `shown` until
 *  the transition is finished. */
let lag: { shown: number } | null = null;
const levelOf = (el: HTMLElement) => (lag ? lag.shown : Number(el.dataset.level));

/** A CSS transition of the content's padding, to its level's end sizes. */
class FakeCSSTransition {
  transitionProperty = "padding-left";
  constructor(private el: HTMLElement) {}
  finish() {
    if (lag) lag.shown = Number(this.el.dataset.level);
  }
}

/** jsdom lays nothing out: the box's room is `boxWidth`, its content follows the level. */
function sizeBox(el: HTMLElement | null) {
  if (!el) return;
  Object.defineProperty(el, "clientWidth", { configurable: true, get: () => boxWidth });
  Object.defineProperty(el, "scrollWidth", {
    configurable: true,
    get: () => Math.max(boxWidth, CONTENT_AT_LEVEL[levelOf(el)]),
  });
}

function sizeContent(el: HTMLElement | null) {
  if (!el) return;
  Object.defineProperty(el, "offsetWidth", {
    configurable: true,
    // `min-w-full`: never narrower than the box, so a content that shrinks while it fits is unseen.
    get: () => Math.max(boxWidth, CONTENT_AT_LEVEL[levelOf(el)]),
  });
  el.getAnimations = () =>
    (lag && lag.shown !== Number(el.dataset.level) ? [new FakeCSSTransition(el)] : []) as unknown as Animation[];
}

function sizeChild(el: HTMLElement | null) {
  if (!el) return;
  Object.defineProperty(el, "offsetWidth", {
    configurable: true,
    get: () => CONTENT_AT_LEVEL[levelOf(el)],
  });
}

function Row({ tab }: { tab?: string }) {
  const { boxRef, contentRef, level, overflowing } = useOverflowCollapse(CONTENT_AT_LEVEL.length - 1, tab);
  const setBox = useCallback((el: HTMLDivElement | null) => {
    sizeBox(el);
    boxRef(el);
  }, [boxRef]);
  const setContent = useCallback((el: HTMLDivElement | null) => {
    sizeContent(el);
    contentRef(el);
  }, [contentRef]);
  return (
    <div
      data-testid="box"
      data-level={level}
      data-overflowing={overflowing}
      ref={setBox}
    >
      <div
        data-level={level}
        ref={setContent}
      >
        {/* The tabs: their own width, which the `min-w-full` content hides while it fits. */}
        <div data-level={level} ref={sizeChild} />
      </div>
    </div>
  );
}

const box = () => screen.getByTestId("box");

describe("useOverflowCollapse", () => {
  beforeEach(() => {
    CONTENT_AT_LEVEL = WIDE;
  });
  afterEach(() => {
    lag = null;
    vi.unstubAllGlobals();
  });

  it("collapses only as far as the row needs, and gives the labels back when room returns", () => {
    const observers = installControllableObservers();
    boxWidth = 1000;
    render(<Row />);
    // Room for everything: no label is collapsed (en at 1440 kept icons with room to spare).
    expect(box().dataset.level).toBe("0");

    boxWidth = 580;
    act(() => observers.flushResize());
    expect(box().dataset.level).toBe("2");
    expect(box().dataset.overflowing).toBe("false");

    boxWidth = 640;
    act(() => observers.flushResize());
    expect(box().dataset.level).toBe("1");

    boxWidth = 1000;
    act(() => observers.flushResize());
    expect(box().dataset.level).toBe("0");
  });

  it("scrolls only once every step is on and the row still does not fit", () => {
    const observers = installControllableObservers();
    boxWidth = 1000;
    render(<Row />);
    boxWidth = 400;
    act(() => observers.flushResize());
    expect(box().dataset.level).toBe("3");
    expect(box().dataset.overflowing).toBe("true");
  });

  it("ignores the resize its own collapse caused", () => {
    const observers = installControllableObservers();
    boxWidth = 580;
    render(<Row />);
    expect(box().dataset.level).toBe("2");
    // The notification for the sizes it settled on starts nothing again.
    act(() => observers.flushResize());
    expect(box().dataset.level).toBe("2");
  });

  it("measures a new tab from level 0, however it was reached", () => {
    installControllableObservers();
    boxWidth = 580;
    const { rerender } = render(<Row tab="draft" />);
    expect(box().dataset.level).toBe("2");
    // The narrower tab fits at level 1; with the box's width unchanged no resize says so.
    CONTENT_AT_LEVEL = NARROW;
    rerender(<Row tab="scheduled" />);
    expect(box().dataset.level).toBe("1");
    // Back to the wider one: as on a direct load.
    CONTENT_AT_LEVEL = WIDE;
    rerender(<Row tab="draft" />);
    expect(box().dataset.level).toBe("2");
  });

  it("gives steps back when the content shrinks while it fits (a locale or font after a first wider layout)", () => {
    const observers = installControllableObservers();
    boxWidth = 580;
    render(<Row tab="draft" />);
    expect(box().dataset.level).toBe("2");
    // Same tab, same box: only the tabs' own width tells.
    CONTENT_AT_LEVEL = NARROW;
    act(() => observers.flushResize());
    expect(box().dataset.level).toBe("1");
  });

  it("measures where an animated step ends, not where it starts", () => {
    const observers = installControllableObservers();
    vi.stubGlobal("CSSTransition", FakeCSSTransition);
    lag = { shown: 0 };
    boxWidth = 580;
    render(<Row />);
    // Measured mid-transition it would read level 0's sizes at every step and collapse all.
    expect(box().dataset.level).toBe("2");
    // Nothing is left to animate: the notification starts nothing again (it flipped every ~50 ms).
    act(() => observers.flushResize());
    expect(box().dataset.level).toBe("2");
  });
});
