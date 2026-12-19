// front/src/components/calendar/useCellTapReveal.ts
"use client";
import { useEffect, useSyncExternalStore, type RefObject } from "react";

/**
 * Touch has no hover, so a calendar cell's "+ Post / + Task" buttons
 * (CellAddButtons) would never show on a phone. A tap on a cell's empty area
 * makes it the one active cell on the page; its buttons show until another cell
 * is tapped, a press lands outside it, or the page scrolls it far away.
 *
 * Only touch and pen taps count (`pointerType`), so a desktop mouse click on an
 * empty cell does exactly what it did before, and hover stays the desktop path.
 */

let activeEl: HTMLElement | null = null;
let activatedAt = Number.NEGATIVE_INFINITY;
const listeners = new Set<() => void>();

function setActive(el: HTMLElement | null) {
  if (activeEl === el) return;
  activeEl = el;
  listeners.forEach((l) => l());
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

/**
 * The tap that reveals the buttons is followed by the browser's click, which
 * lands on a button that just became visible under the finger. A click this
 * soon after the reveal is that same tap, not a press of the button.
 */
const GHOST_CLICK_MS = 400;

export function isRevealTapClick(): boolean {
  return performance.now() - activatedAt < GHOST_CLICK_MS;
}

/** Clear the active cell (e.g. after one of its buttons was used). */
export function clearActiveCell() {
  setActive(null);
}

/** A finger that moves more than this is a scroll or swipe, not a tap. */
const TAP_SLOP_PX = 10;
/** Scrolling the active cell this far from where it was tapped clears it. */
const SCROLL_CLEAR_PX = 80;
/** A tap on one of these inside the cell (a card, a button) is its own action. */
const OWN_ACTION = "button, a, input, select, textarea, label, [role='button']";

/**
 * Whether the element in `ref` (the buttons' container, a direct child of the
 * cell) belongs to the active cell. Listens on the container's parent: the cell.
 */
export function useCellTapReveal(ref: RefObject<HTMLElement | null>): boolean {
  const isActive = useSyncExternalStore(
    subscribe,
    () => activeEl !== null && activeEl === ref.current,
    () => false
  );

  useEffect(() => {
    const el = ref.current;
    const cell = el?.parentElement;
    if (!el || !cell) return;
    let start: { x: number; y: number; id: number } | null = null;
    const onDown = (e: PointerEvent) => {
      start =
        e.pointerType === "touch" || e.pointerType === "pen"
          ? { x: e.clientX, y: e.clientY, id: e.pointerId }
          : null;
    };
    const onUp = (e: PointerEvent) => {
      const s = start;
      start = null;
      if (!s || e.pointerId !== s.id) return;
      if (Math.hypot(e.clientX - s.x, e.clientY - s.y) > TAP_SLOP_PX) return;
      const own = (e.target as Element | null)?.closest?.(OWN_ACTION);
      if (own && cell.contains(own)) return;
      if (activeEl === el) return;
      activatedAt = performance.now();
      setActive(el);
    };
    const onCancel = () => {
      start = null;
    };
    cell.addEventListener("pointerdown", onDown);
    cell.addEventListener("pointerup", onUp);
    cell.addEventListener("pointercancel", onCancel);
    return () => {
      cell.removeEventListener("pointerdown", onDown);
      cell.removeEventListener("pointerup", onUp);
      cell.removeEventListener("pointercancel", onCancel);
      if (activeEl === el) setActive(null);
    };
  }, [ref]);

  useEffect(() => {
    if (!isActive) return;
    const cell = ref.current?.parentElement;
    if (!cell) return;
    const top0 = cell.getBoundingClientRect().top;
    const onPressAnywhere = (e: PointerEvent) => {
      if (!cell.contains(e.target as Node)) setActive(null);
    };
    const onScroll = () => {
      if (Math.abs(cell.getBoundingClientRect().top - top0) > SCROLL_CLEAR_PX) {
        setActive(null);
      }
    };
    document.addEventListener("pointerdown", onPressAnywhere, true);
    window.addEventListener("scroll", onScroll, { capture: true, passive: true });
    return () => {
      document.removeEventListener("pointerdown", onPressAnywhere, true);
      window.removeEventListener("scroll", onScroll, { capture: true });
    };
  }, [isActive, ref]);

  return isActive;
}
