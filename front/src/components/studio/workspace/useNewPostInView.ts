"use client";

import { useCallback, useEffect, useMemo, useRef, type PointerEvent, type RefObject } from "react";

import type { StudioWorkTab } from "./types";

/** The room left over the post: the panel's own top padding. */
const GAP_PX = 16;
/** When the panel looks for the post after the turn's end, each look past the scroll before it. */
const LOOKS_MS = [320, 1400, 2500];

/**
 * Brings the post a finished turn added into view in the work panel's scroller, when it is not in view already.
 *
 * Never under the user: not while the pointer or the focus is in the panel, nor once they have scrolled it — until
 * the panel is moved for them (`release`, another tab) or a turn starts with it back at its top.
 */
export function useNewPostInView(
  scrollRef: RefObject<HTMLDivElement | null>,
  { newPost, busy, tab }: { newPost: string | null; busy: boolean; tab: StudioWorkTab },
) {
  const scrolled = useRef(false);
  const release = useCallback(() => { scrolled.current = false; }, []);

  useEffect(release, [tab, release]);
  useEffect(() => {
    if (busy && scrollRef.current?.scrollTop === 0) release();
  }, [busy, scrollRef, release]);

  useEffect(() => {
    if (!newPost) return;
    const go = () => {
      const panel = scrollRef.current;
      const card = panel?.querySelector(`[data-session-post-id="${CSS.escape(newPost)}"]`);
      if (!panel || !card || scrolled.current || panel.matches(":hover") || panel.contains(document.activeElement)) return;
      const view = panel.getBoundingClientRect();
      const at = card.getBoundingClientRect();
      // Whole in view, or a longer one from its start.
      if (at.top >= view.top && (at.bottom <= view.bottom || at.top <= view.top + GAP_PX + 1)) return;
      panel.scrollTo({ top: panel.scrollTop + at.top - view.top - GAP_PX, behavior: "smooth" });
    };
    // After the column's slide-in, and again: the cards' Queue rows land after the turn's end and move the card on.
    const timers = LOOKS_MS.map((ms) => window.setTimeout(go, ms));
    return () => timers.forEach((timer) => window.clearTimeout(timer));
  }, [newPost, scrollRef]);

  /** What the user scrolls by: a wheel, a touch, a key, the scrollbar itself — never a script's scroll. */
  const handlers = useMemo(() => {
    const hold = () => { scrolled.current = true; };
    return {
      onWheel: hold,
      onTouchMove: hold,
      onKeyDown: hold,
      onPointerDown: (event: PointerEvent) => { if (event.target === event.currentTarget) hold(); },
    };
  }, []);

  return { handlers, release };
}
