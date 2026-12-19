import type { PointerEvent, RefObject } from "react";

/**
 * The page sits in a card a few pixels off the window's right edge, and its scrollbar with it.
 * A mouse thrown to the very edge, where every other site keeps the scrollbar, pressed on
 * nothing (first trial user, 2026-12-17: five times). A press there now works the page's own
 * scrollbar: a drag from the thumb's height moves it, a press above or below it turns a page.
 */
export function useEdgeScroll(scroller: RefObject<HTMLElement | null>) {
  return (event: PointerEvent<HTMLElement>) => {
    const el = scroller.current;
    // A dialog's press comes here too, through React's tree: it is not on the shell.
    if (!el || !event.currentTarget.contains(event.target as Node) || event.pointerType !== "mouse" || event.button !== 0) return;
    const box = el.getBoundingClientRect();
    if (event.clientX < box.right || event.clientY < box.top || event.clientY > box.bottom) return;
    const ratio = el.scrollHeight / el.clientHeight;
    if (ratio <= 1 || getComputedStyle(el).overflowY === "hidden") return;
    event.preventDefault(); // no text selection while it is dragged

    const thumbTop = box.top + el.scrollTop / ratio;
    const pageBy = event.clientY < thumbTop ? -1 : event.clientY > thumbTop + el.clientHeight / ratio ? 1 : 0;
    if (pageBy) {
      el.scrollBy({ top: pageBy * el.clientHeight * 0.9 });
      return;
    }
    const from = { y: event.clientY, top: el.scrollTop };
    const drag = (move: globalThis.PointerEvent) => {
      el.scrollTop = from.top + (move.clientY - from.y) * ratio;
    };
    const held = new AbortController();
    const { signal } = held;
    window.addEventListener("pointermove", drag, { signal });
    window.addEventListener("pointerup", () => held.abort(), { signal });
    window.addEventListener("pointercancel", () => held.abort(), { signal });
  };
}
