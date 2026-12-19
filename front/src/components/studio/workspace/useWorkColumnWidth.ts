"use client";

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
  type RefObject,
} from "react";

import { safeLocalStorage } from "@/lib/safeStorage";
import { lineKey, towardEnd } from "@/lib/direction";

/**
 * The chat's docked work column (Posts / Plan) is as wide as the user drags it,
 * as ChatGPT's and Claude's side panels are: never narrower than
 * its 480px, never wider than 40% of the page card (the Chats rail, the chat and
 * the column together). The width they pick is kept for their next chat.
 */
export const WORK_COLUMN_MIN_PX = 480;
export const WORK_COLUMN_MAX_SHARE = 0.4;
export const WORK_COLUMN_WIDTH_KEY = "postory.chat.work_column_width";
/** One arrow key press on the handle. */
const KEY_STEP_PX = 16;

/** The card the 40% is of; the chat's row where the shell has none (a test's DOM). */
const CARD_SELECTOR = '[data-testid="app-card"]';
const ROW_SELECTOR = "[data-studio-split]";

/** The widest the column may be in a card this wide; an unmeasured card (0) caps nothing. */
export function workColumnMax(cardWidth: number): number {
  return cardWidth > 0 ? Math.max(WORK_COLUMN_MIN_PX, Math.floor(cardWidth * WORK_COLUMN_MAX_SHARE)) : Infinity;
}

/** `want` held between 480px and 40% of the card. */
export function clampWorkColumnWidth(want: number, cardWidth: number): number {
  const width = Number.isFinite(want) ? Math.round(want) : WORK_COLUMN_MIN_PX;
  return Math.min(Math.max(width, WORK_COLUMN_MIN_PX), workColumnMax(cardWidth));
}

/** The stored width, or the minimum where there is none or it is not a width. */
export function readWorkColumnWidth(): number {
  const raw = safeLocalStorage.getItem(WORK_COLUMN_WIDTH_KEY);
  const value = raw === null ? NaN : Number(raw);
  return Number.isFinite(value) && value >= WORK_COLUMN_MIN_PX ? Math.round(value) : WORK_COLUMN_MIN_PX;
}

function storeWorkColumnWidth(width: number) {
  if (width <= WORK_COLUMN_MIN_PX) safeLocalStorage.removeItem(WORK_COLUMN_WIDTH_KEY);
  else safeLocalStorage.setItem(WORK_COLUMN_WIDTH_KEY, String(width));
}

/**
 * The column's width and its handle. `want` is what the user picked; the width
 * shown is it held to the card as it is now, so a narrower window shrinks the
 * column without losing the pick, and a wider one gives it back.
 */
export function useWorkColumnWidth(columnRef: RefObject<HTMLElement | null>) {
  // The stored pick, as useSidePanelState reads its pin: the column renders only on
  // the client, after the chat has loaded.
  const [want, setWant] = useState(readWorkColumnWidth);
  const [cardWidth, setCardWidth] = useState(0);
  const [dragging, setDragging] = useState(false);
  // One pointer drags; a press that never moves picks nothing (a stored pick held to a
  // narrow card stays the user's, never overwritten by the width it shows).
  const drag = useRef<{ pointerId: number; startX: number; startWidth: number; width: number; moved: boolean } | null>(null);

  // Before the first paint: the card the pick is held to, kept current.
  useLayoutEffect(() => {
    const card = columnRef.current?.closest(CARD_SELECTOR) ?? columnRef.current?.closest(ROW_SELECTOR);
    if (!card) return;
    const measure = () => setCardWidth(card.getBoundingClientRect().width);
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(card);
    return () => observer.disconnect();
  }, [columnRef]);

  const width = clampWorkColumnWidth(want, cardWidth);
  // An unmeasured card caps nothing; the handle then names the width it has.
  const max = cardWidth > 0 ? workColumnMax(cardWidth) : width;

  const pick = useCallback((next: number) => {
    const held = clampWorkColumnWidth(next, cardWidth);
    setWant(held);
    storeWorkColumnWidth(held);
  }, [cardWidth]);

  const endDrag = useCallback((event: PointerEvent<HTMLElement>) => {
    const current = drag.current;
    if (!current || event.pointerId !== current.pointerId) return;
    drag.current = null;
    setDragging(false);
    document.body.style.removeProperty("cursor");
    document.body.style.removeProperty("user-select");
    if (current.moved) storeWorkColumnWidth(current.width);
  }, []);

  // A column closed or left mid-drag gives the page its cursor and selection back.
  useEffect(() => () => {
    if (!drag.current) return;
    document.body.style.removeProperty("cursor");
    document.body.style.removeProperty("user-select");
  }, []);

  const handleProps = {
    onPointerDown: (event: PointerEvent<HTMLElement>) => {
      if (event.button !== 0 || drag.current) return;
      event.preventDefault();
      event.currentTarget.setPointerCapture?.(event.pointerId);
      drag.current = { pointerId: event.pointerId, startX: event.clientX, startWidth: width, width, moved: false };
      setDragging(true);
      // The whole page shows the resize cursor and selects no text while it drags.
      document.body.style.cursor = "col-resize";
      document.body.style.userSelect = "none";
    },
    onPointerMove: (event: PointerEvent<HTMLElement>) => {
      const current = drag.current;
      if (!current || event.pointerId !== current.pointerId || event.clientX === current.startX && !current.moved) return;
      current.moved = true;
      // The column is the row's right end: dragging its left edge left widens it.
      current.width = clampWorkColumnWidth(current.startWidth + towardEnd(current.startX - event.clientX), cardWidth);
      setWant(current.width);
    },
    onPointerUp: endDrag,
    onPointerCancel: endDrag,
    onLostPointerCapture: endDrag,
    onDoubleClick: () => pick(WORK_COLUMN_MIN_PX),
    onKeyDown: (event: KeyboardEvent<HTMLElement>) => {
      const next =
        lineKey(event.key) === "ArrowLeft" ? width + KEY_STEP_PX
        : lineKey(event.key) === "ArrowRight" ? width - KEY_STEP_PX
        : event.key === "Home" ? WORK_COLUMN_MIN_PX
        : event.key === "End" ? workColumnMax(cardWidth)
        : null;
      if (next === null) return;
      event.preventDefault();
      pick(Number.isFinite(next) ? next : width);
    },
  };

  return { width, min: WORK_COLUMN_MIN_PX, max, dragging, handleProps };
}
