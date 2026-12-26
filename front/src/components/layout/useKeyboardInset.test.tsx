/** The app's shell while iOS holds its keyboard over the page. */
import { useRef } from "react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { render, screen } from "@testing-library/react";

import { useKeyboardInset } from "./useKeyboardInset";

const viewport = Object.assign(new EventTarget(), { height: 0, scale: 1 });

function Shell() {
  const ref = useRef<HTMLDivElement>(null);
  useKeyboardInset(ref);
  return (
    <>
      <div ref={ref} data-testid="shell">
        <textarea aria-label="message" />
      </div>
      <input aria-label="in a dialog" />
    </>
  );
}

function resizeTo(height: number, scale = 1) {
  Object.assign(viewport, { height, scale });
  viewport.dispatchEvent(new Event("resize"));
  return screen.getByTestId("shell").style.getPropertyValue("--app-h");
}

beforeEach(() => {
  vi.stubGlobal("visualViewport", viewport);
  vi.stubGlobal("matchMedia", () => ({ matches: true }));
  vi.stubGlobal("scrollTo", vi.fn());
  Element.prototype.scrollIntoView = vi.fn();
  render(<Shell />);
});
afterEach(() => vi.unstubAllGlobals());

it("is as tall as what the keyboard leaves in sight, and whole again once it closes", () => {
  screen.getByLabelText("message").focus();
  expect(resizeTo(window.innerHeight - 300)).toBe(`${window.innerHeight - 300}px`);
  expect(resizeTo(window.innerHeight)).toBe("");
});

it("stays whole for a dialog's field, a browser bar and a pinch zoom", () => {
  screen.getByLabelText("in a dialog").focus();
  expect(resizeTo(window.innerHeight - 300)).toBe("");
  screen.getByLabelText("message").focus();
  expect(resizeTo(window.innerHeight - 50)).toBe("");
  expect(resizeTo(window.innerHeight - 300, 2)).toBe("");
});
