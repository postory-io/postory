"use client";

import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties, type RefObject } from "react";

/** The floating composer's widest; it sits centred over the page's column. */
const FLOAT_MAX_PX = 720;
const FLOAT_SIDE_PX = 16;
/** Its gap to the window's bottom while it floats: StartPage's `bottom-4`. */
const FLOAT_BOTTOM_PX = 16;

export interface FloatingComposer {
  /** The hero's slot has scrolled up past the screen: the composer floats at the bottom. */
  floating: boolean;
  /** The slot's style: while the composer floats it keeps the room it had, so nothing jumps. */
  slotStyle: CSSProperties | undefined;
  /** The composer's own style while it floats: fixed, centred over the page's column. */
  hostStyle: CSSProperties | undefined;
  /** While it floats, the px from the window's bottom to its top edge (what a floating button stands above); else null. */
  topFromBottom: number | null;
  /** While it floats, the px from the window's right edge to its right edge (what tells a bottom-right button whether it is in the way); else null. */
  rightFromRight: number | null;
}

/**
 * One composer, two places: in the hero while its slot is on screen, and
 * fixed at the bottom centre once the slot has scrolled up out of view. The
 * same element moves (only its position changes), so its text, focus and
 * attachments go with it. The slot keeps its height while the composer floats.
 */
export function useFloatingComposer(
  slotRef: RefObject<HTMLElement | null>,
  hostRef: RefObject<HTMLElement | null>,
  pageRef: RefObject<HTMLElement | null>,
): FloatingComposer {
  const [floating, setFloating] = useState(false);
  const [column, setColumn] = useState<{ left: number; width: number; viewport: number } | null>(null);
  const inFlowHeight = useRef(0);
  const [slotHeight, setSlotHeight] = useState(0);

  useEffect(() => {
    const slot = slotRef.current;
    if (!slot || typeof IntersectionObserver === "undefined") return;
    const observer = new IntersectionObserver((entries) => {
      const entry = entries[entries.length - 1];
      if (!entry) return;
      // Out of view above (scrolled past), not below a short screen.
      setFloating(!entry.isIntersecting && entry.boundingClientRect.top < window.innerHeight / 2);
    });
    observer.observe(slot);
    return () => observer.disconnect();
  }, [slotRef]);

  // The composer's height in the hero, kept for the slot while it floats.
  useLayoutEffect(() => {
    const host = hostRef.current;
    if (!host || floating) return;
    const measure = () => {
      inFlowHeight.current = host.offsetHeight;
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(host);
    return () => observer.disconnect();
  }, [hostRef, floating]);

  useLayoutEffect(() => {
    if (floating) setSlotHeight(inFlowHeight.current);
  }, [floating]);

  // Its height while it floats (compact, growing as the user types).
  const [floatHeight, setFloatHeight] = useState(0);
  useLayoutEffect(() => {
    const host = hostRef.current;
    if (!host || !floating) return;
    const measure = () => setFloatHeight(host.offsetHeight);
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(host);
    return () => observer.disconnect();
  }, [hostRef, floating]);

  // Where the page's column is, to centre the floating composer over it (the rail and chat panel take the left).
  useEffect(() => {
    const page = pageRef.current;
    if (!page || !floating) return;
    const measure = () => {
      const rect = page.getBoundingClientRect();
      setColumn({ left: rect.left, width: rect.width, viewport: document.documentElement.clientWidth });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(page);
    window.addEventListener("resize", measure);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [pageRef, floating]);

  if (!floating || !column) return { floating: false, slotStyle: undefined, hostStyle: undefined, topFromBottom: null, rightFromRight: null };
  const width = Math.min(column.width - FLOAT_SIDE_PX * 2, FLOAT_MAX_PX);
  const left = column.left + (column.width - width) / 2;
  return {
    floating: true,
    slotStyle: { height: slotHeight },
    hostStyle: { left, width },
    topFromBottom: FLOAT_BOTTOM_PX + floatHeight,
    rightFromRight: column.viewport - (left + width),
  };
}
