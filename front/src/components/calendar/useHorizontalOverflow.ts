"use client";
import { useCallback, useEffect, useRef, useState } from "react";

import { scrolledBy, towardEnd } from "@/lib/direction";

/**
 * Which ends of a horizontal scroller still hide content. A narrow main (768 px
 * with the sidebar open) leaves the 7 x 110 px month grid wider than its box,
 * and an overlay scrollbar shows nothing: the fades and arrows say so.
 */
export function useHorizontalOverflow(enabled: boolean) {
  const ref = useRef<HTMLDivElement>(null);
  const [edges, setEdges] = useState({ left: false, right: false });
  const update = useCallback(() => {
    const el = ref.current;
    if (!el) return;
    const left = scrolledBy(el) > 1;
    const right = scrolledBy(el) + el.clientWidth < el.scrollWidth - 1;
    setEdges((prev) => (prev.left === left && prev.right === right ? prev : { left, right }));
  }, []);
  useEffect(() => {
    const el = ref.current;
    if (!enabled || !el) return;
    update();
    el.addEventListener("scroll", update, { passive: true });
    const ro = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(update);
    ro?.observe(el);
    if (el.firstElementChild) ro?.observe(el.firstElementChild);
    return () => {
      el.removeEventListener("scroll", update);
      ro?.disconnect();
    };
  }, [update, enabled]);
  const scrollBy = useCallback((direction: 1 | -1) => {
    const el = ref.current;
    if (!el) return;
    // About two day columns a step.
    el.scrollBy({ left: towardEnd(direction * Math.max(el.scrollWidth / 7, 110) * 2), behavior: "smooth" });
  }, []);
  return { ref, edges, scrollBy };
}
