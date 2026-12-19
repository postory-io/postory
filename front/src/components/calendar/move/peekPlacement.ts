/**
 * Where a card's peek (and its quick reschedule) opens, so it is never cut
 * off by the window or the panels beside the calendar: on the side of the
 * card with the most usable room for it — beside it, below or above (right,
 * then left, then below, then above on a tie) — anchored at the card's start.
 * A side narrower than the peek's least width or lower than its least height
 * is no room (a peek on a wide Day card's left ran under the Channels panel
 * and off the window); a tall multi-account Day card with room beside it
 * opens there, not squeezed above or below. A card that leaves no side room
 * (it fills the view, a phone's tall card) has the panel laid over it, from
 * its visible top.
 *
 * Pure: the card's and the calendar viewport's rects in, Radix's side, align
 * and offset out; Radix's own collision handling then keeps it inside the
 * same boundary (`collisionBoundary`), and the panel's height is held to
 * what is left there, scrolling.
 */
export interface Box {
  left: number;
  right: number;
  top: number;
  bottom: number;
}

export interface PeekPlacement {
  side: "right" | "left" | "bottom" | "top";
  align: "start" | "center";
  /**
   * Over the card: no side has room, so the panel opens from the card's
   * visible top (a negative side offset) with Radix's flip and shift off — they
   * would push it back off the card into the space that is not there.
   */
  overlay?: { sideOffset: number };
}

/** The peek's narrowest (its `min-w-[22rem]`), with the gap beside the card. */
export const PEEK_MIN_WIDTH = 352 + 12;
/** The least height a panel is worth opening into (its head and actions), with the gap. */
export const PEEK_MIN_HEIGHT = 200 + 12;
/** The peek's widest and tallest (`34rem`): room past it is no use to it. */
const PEEK_MAX = 544 + 12;
/** Below this viewport width (a phone) the peek opens under the card, centred. */
export const PHONE_MAX_WIDTH = 768;

/** How far into a card an overlaid panel starts, so the card's own top still shows. */
const PEEK_PADDING_INSIDE = 8;

const SIDES = ["right", "left", "bottom", "top"] as const;

export function peekPlacement(card: Box, boundary: Box, viewportWidth: number): PeekPlacement {
  const phone = viewportWidth < PHONE_MAX_WIDTH;
  const across = boundary.right - boundary.left;
  const down = boundary.bottom - boundary.top;
  // Each side's room: [width, height] the panel could take there.
  const room: Record<PeekPlacement["side"], [number, number]> = {
    right: [boundary.right - card.right, down],
    left: [card.left - boundary.left, down],
    bottom: [across, boundary.bottom - card.bottom],
    top: [across, card.top - boundary.top],
  };
  let best: PeekPlacement["side"] | null = null;
  let bestArea = 0;
  for (const side of SIDES) {
    // A phone has no room beside a card: under or over it, centred.
    if (phone && (side === "right" || side === "left")) continue;
    const [w, h] = room[side];
    // On a phone the panel is as wide as the screen allows (min(22rem, …)).
    if (!phone && w < PEEK_MIN_WIDTH) continue;
    if (h < PEEK_MIN_HEIGHT) continue;
    const area = Math.min(w, PEEK_MAX) * Math.min(h, PEEK_MAX);
    if (area > bestArea) {
      best = side;
      bestArea = area;
    }
  }
  const align = phone ? "center" : "start";
  if (best) return { side: best, align };
  // No side has room: over the card, from its visible top.
  const from = Math.max(card.top, boundary.top) + PEEK_PADDING_INSIDE;
  return { side: "bottom", align, overlay: { sideOffset: Math.round(from - card.bottom) } };
}

/**
 * What the peek must stay inside: the calendar's scroll viewport (right of
 * the app's panels) and the grid itself (right of the Channels list), as the
 * elements Radix clips to.
 */
export function calendarBoundary(from: Element | null): Element[] {
  if (typeof document === "undefined") return [];
  const els = [document.getElementById("main-content"), from?.closest("[data-calendar-grid]") ?? null];
  return els.filter((el): el is HTMLElement => !!el);
}

/** The visible part of these boundaries and the window, as one box. */
export function visibleBox(els: readonly Element[]): Box {
  let box: Box = { left: 0, right: window.innerWidth, top: 0, bottom: window.innerHeight };
  for (const el of els) {
    const r = el.getBoundingClientRect();
    box = {
      left: Math.max(box.left, r.left),
      right: Math.min(box.right, r.right),
      top: Math.max(box.top, r.top),
      bottom: Math.min(box.bottom, r.bottom),
    };
  }
  return box;
}

/** The space every side of the peek keeps from what it must stay inside. */
export const PEEK_PADDING = 12;

export interface PeekFrame {
  /** Radix's `collisionBoundary`. */
  boundary: Element[];
  /** Radix's `collisionPadding`: the top one also clears the sticky toolbar. */
  padding: { top: number; right: number; bottom: number; left: number };
  /** Where the peek may be, for peekPlacement. */
  box: Box;
}

/**
 * The frame a card's peek opens in: the calendar's viewport and grid, below
 * the sticky toolbar and the Week's day row under it (a peek above a card
 * stops under them, never over them).
 */
export function peekFrame(from: Element): PeekFrame {
  const boundary = calendarBoundary(from);
  const clip = visibleBox(boundary);
  const sticky = [document.getElementById("calendar-sticky-header"), document.querySelector("[data-calendar-day-row]")];
  const top = sticky.reduce((at, el) => (el ? Math.max(at, el.getBoundingClientRect().bottom) : at), clip.top);
  return {
    boundary,
    padding: { top: PEEK_PADDING + (top - clip.top), right: PEEK_PADDING, bottom: PEEK_PADDING, left: PEEK_PADDING },
    box: { ...clip, top },
  };
}

export function boxOf(el: Element): Box {
  const r = el.getBoundingClientRect();
  return { left: r.left, right: r.right, top: r.top, bottom: r.bottom };
}
