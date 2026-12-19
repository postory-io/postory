/**
 * The composer's auto-grow must never move the surrounding scroll position.
 *
 * Measuring a textarea's content height in JS requires collapsing it first
 * (`height = "auto"`), and that collapse shrinks every scrollable ancestor's
 * content height. The browser clamps their `scrollTop` to the new maximum and
 * does NOT restore it when the height comes back — so typing with the caret
 * mid-document yanked the Create Post modal to the top on every keystroke.
 * Measured in Chrome before the fix: ancestor scrollTop 400 -> 0.
 *
 * jsdom has no layout engine, so `scrollHeight`/`clientHeight` are stubbed. What
 * is asserted here is the *contract* that keeps the layout bug away: never
 * collapse when the browser can size the field itself, and always restore the
 * ancestors when we do have to collapse.
 */
import { afterEach, describe, expect, test, vi } from "vitest";

import { autoSizeTextarea } from "./autoSizeTextarea";

/** Stub a layout-derived, normally read-only property. */
function stubLayout(el: Element, values: { scrollHeight?: number; clientHeight?: number }) {
  for (const [key, value] of Object.entries(values)) {
    Object.defineProperty(el, key, { value, configurable: true });
  }
}

function buildScroller() {
  const scroller = document.createElement("div");
  const textarea = document.createElement("textarea");
  scroller.appendChild(textarea);
  document.body.appendChild(scroller);
  // A scrollable ancestor: content taller than the visible box.
  stubLayout(scroller, { scrollHeight: 2000, clientHeight: 300 });
  stubLayout(textarea, { scrollHeight: 1800 });
  scroller.scrollTop = 400;
  return { scroller, textarea };
}

afterEach(() => {
  document.body.innerHTML = "";
  vi.restoreAllMocks();
});

describe("autoSizeTextarea", () => {
  test("does not touch the height when the browser supports field-sizing", () => {
    vi.spyOn(CSS, "supports").mockReturnValue(true);
    const { textarea, scroller } = buildScroller();

    autoSizeTextarea(textarea);

    // Setting any inline height here would override the CSS that is already
    // doing the job — and would reintroduce the collapse on the next call.
    expect(textarea.style.height).toBe("");
    expect(scroller.scrollTop).toBe(400);
  });

  test("restores the ancestor scroll position after the fallback collapse", () => {
    vi.spyOn(CSS, "supports").mockReturnValue(false);
    const { textarea, scroller } = buildScroller();
    // Reproduce the browser's clamp: any read of the collapsed layout drops the
    // ancestor's scrollTop to its new maximum.
    Object.defineProperty(textarea, "scrollHeight", {
      configurable: true,
      get() {
        scroller.scrollTop = 0;
        return 1800;
      },
    });

    autoSizeTextarea(textarea);

    expect(textarea.style.height).toBe("1800px");
    expect(scroller.scrollTop).toBe(400);
  });

  test("forces capped JS sizing in field-sizing browsers and preserves inner/ancestor scroll", () => {
    vi.spyOn(CSS, "supports").mockReturnValue(true);
    const { textarea, scroller } = buildScroller();
    textarea.scrollTop = 250;
    textarea.value = "x".repeat(2000);
    textarea.setSelectionRange(700, 700);
    Object.defineProperty(textarea, "scrollHeight", {
      configurable: true,
      get() {
        scroller.scrollTop = 0;
        textarea.scrollTop = 0;
        return 1800;
      },
    });

    autoSizeTextarea(textarea, { maxHeight: 500 });

    expect(textarea.style.height).toBe("500px");
    expect(textarea.style.overflowY).toBe("auto");
    expect(scroller.scrollTop).toBe(400);
    expect(textarea.scrollTop).toBe(250);
    expect(textarea.selectionStart).toBe(700);
    expect(textarea.selectionEnd).toBe(700);
  });

  test("shrinks a capped field and hides overflow once content fits", () => {
    vi.spyOn(CSS, "supports").mockReturnValue(true);
    const { textarea } = buildScroller();
    textarea.style.height = "500px";
    textarea.style.overflowY = "auto";
    stubLayout(textarea, { scrollHeight: 180 });

    autoSizeTextarea(textarea, { maxHeight: 500 });

    expect(textarea.style.height).toBe("180px");
    expect(textarea.style.overflowY).toBe("hidden");
  });

  test("is a no-op on a null ref", () => {
    expect(() => autoSizeTextarea(null)).not.toThrow();
  });
});
