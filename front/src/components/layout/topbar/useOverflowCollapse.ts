"use client";

import { useEffect, useLayoutEffect, useRef, useState } from "react";

/**
 * Collapse a bar row step by step only while it actually overflows.
 *
 * `boxRef` goes on the row's scroll box (`min-w-0`, `overflow-x-auto`), `contentRef` on its
 * `w-max` content; both are callback refs, as a top bar's nodes mount later, in a portal. The
 * returned `level` (0…`maxLevel`) is how many collapse steps are on; the caller maps each step
 * to a label it hides, in its own order. On any outside change of the box's width (viewport,
 * sidebar, the end buttons, the shared items) or of the content (data loaded, locale, view) it
 * starts again at 0 and steps up in layout effects — before paint — until the content fits or
 * every step is on. `overflowing` is true only when all steps are on and the content still
 * does not fit: the row then scrolls, the last resort.
 *
 * Its own steps resize the box and the content too; the sizes it settled on are remembered, so
 * those notifications are ignored rather than starting the loop again. A step a CSS transition
 * animates (a tab's `transition-all` on its padding or letter-spacing) is finished before each
 * measure: measured mid-way, the row would settle on its start sizes and then see the animation
 * as an outside change, restarting at 0 for ever (/calendar list at 390 flipped its tab
 * labels every ~50 ms).
 *
 * The row is a function of what it shows and its width, never of how it got there: a `min-w-full`
 * content keeps the box's width while it fits, so a content that shrinks (another tab, the locale
 * or a font arriving after a first wider layout) would leave the wider content's steps on — so
 * the content's children are watched too, and `resetKey` (the open tab) starts again at 0 on the
 * render it changes, before paint (uk 360 Scheduled kept Drafts' steps when clicked
 * to, and a direct load kept a transient wider layout's).
 */
export function useOverflowCollapse(maxLevel: number, resetKey?: unknown) {
  const [box, boxRef] = useState<HTMLElement | null>(null);
  const [content, contentRef] = useState<HTMLElement | null>(null);
  const settled = useRef("");
  const [level, setLevel] = useState(0);
  const [pass, setPass] = useState(0);
  const [overflowing, setOverflowing] = useState(false);
  const [measuredKey, setMeasuredKey] = useState(resetKey);
  if (!Object.is(measuredKey, resetKey)) {
    // Adjusting state while rendering: the new content is first laid out at level 0.
    setMeasuredKey(resetKey);
    setLevel(0);
    setPass((p) => p + 1);
  }

  useLayoutEffect(() => {
    if (!box || !content) return;
    finishLayoutTransitions(content);
    const over = box.scrollWidth > box.clientWidth + 1;
    if (over && level < maxLevel) {
      // Measure-then-step is what a layout effect is for: it settles before paint.
      // eslint-disable-next-line react-hooks/set-state-in-effect
      setLevel(level + 1);
      return;
    }
    settled.current = sizesOf(box, content);
    setOverflowing(over);
  }, [box, content, level, pass, maxLevel]);

  useEffect(() => {
    if (!box || !content || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => {
      if (sizesOf(box, content) === settled.current) return;
      setLevel(0);
      setPass((p) => p + 1);
    });
    const observeAll = () => [box, content, ...content.children].forEach((el) => observer.observe(el));
    observeAll();
    // A child mounted later (a filter shown with its data) is watched too.
    const children = new MutationObserver(observeAll);
    children.observe(content, { childList: true });
    return () => {
      observer.disconnect();
      children.disconnect();
    };
  }, [box, content]);

  return { boxRef, contentRef, level, overflowing };
}

/** Paint-only properties: their transitions move nothing, so they keep animating. */
const PAINT_ONLY = /color|opacity|shadow|transform|translate|scale|rotate|filter|fill|stroke/;

/** Jump every running transition of a size or spacing in the content to its end, so a measure
 *  reads the sizes the row is heading for (`getAnimations` flushes the style first, so a
 *  transition the step just started is among them). */
function finishLayoutTransitions(content: HTMLElement) {
  if (typeof content.getAnimations !== "function" || typeof CSSTransition === "undefined") return;
  for (const animation of content.getAnimations({ subtree: true })) {
    if (animation instanceof CSSTransition && !PAINT_ONLY.test(animation.transitionProperty)) animation.finish();
  }
}

/** The box's room, the content's width and each child's — a child's own width shows a shrink
 *  the `min-w-full` content hides. */
function sizesOf(box: HTMLElement, content: HTMLElement): string {
  const children = Array.from(content.children, (el) => (el as HTMLElement).offsetWidth ?? 0);
  return `${box.clientWidth}:${content.offsetWidth}:${children.join(",")}`;
}
