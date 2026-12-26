import * as React from "react";
import { act, render } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { TOAST_RESERVE, useToastReserve } from "./useToastReserve";

let observed: Element[] = [];
let resized: () => void = () => {};

beforeEach(() => {
  observed = [];
  vi.stubGlobal("ResizeObserver", class {
    constructor(callback: () => void) { resized = callback; }
    observe(el: Element) { observed.push(el); }
    disconnect() {}
  });
});
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const reserve = () => document.documentElement.style.getPropertyValue(TOAST_RESERVE);
let tops: Record<string, number> = {};
function place(next: Record<string, number>) {
  tops = next;
  vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    const top = tops[this.id] ?? 0;
    return { top, bottom: top + 60, height: 60 } as DOMRect;
  });
}

function Bar() {
  const ref = React.useRef<HTMLDivElement>(null);
  useToastReserve(ref);
  return <div id="bar" ref={ref} />;
}

it("reserves the bar's height at the bottom, from its marked wrapper's top, and nothing once it is gone", () => {
  const bottom = window.innerHeight;
  place({ bar: bottom - 60, whole: bottom - 90 });
  const { unmount } = render(<div id="whole" data-toast-reserve=""><Bar /></div>);
  expect(reserve()).toBe("90px");
  unmount();
  expect(reserve()).toBe("");
});

it("measures again when what the bar stands under grows and pushes it to the bottom", () => {
  const bottom = window.innerHeight;
  place({ bar: 100 });
  render(<div id="grid"><Bar /></div>);
  expect(reserve()).toBe("0px");
  expect(observed.map((el) => el.id)).toEqual(["bar", "grid"]);
  place({ bar: bottom - 60 });
  act(() => resized());
  expect(reserve()).toBe("60px");
});
