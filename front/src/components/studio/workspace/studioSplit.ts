"use client";

import { useEffect, useState, type RefObject } from "react";

/**
 * Where a Studio page (a chat) docks its 480px work column beside
 * the chat rather than in a sheet: from a 1440px window (90rem) while the page's
 * row — the chat and the column, marked `@container/studio` and `data-studio-split`
 * — is at least 72rem (1152px), so the chat keeps ~670px beside the column.
 *
 * At 1440 that is a ~1340px row and a ~860px chat. A pinned Chats rail (264px)
 * leaves a ~1075px row there: the sheet stays, or the chat would be ~595px. From
 * 1536 with the rail pinned the column docks, as it did at 2xl before (
 * was 2xl alone, 96rem). Below it a turn end's sheet is a peek.
 *
 * The same condition in CSS and here: the literal classes below are what Tailwind
 * compiles, so they stay whole strings.
 */
export const STUDIO_SPLIT_MEDIA = "(min-width: 90rem)";
export const STUDIO_SPLIT_MIN_ROW_PX = 72 * 16;

/** On the row: the container both the classes and `studioSplitFits` measure. */
export const STUDIO_SPLIT_ROW = "@container/studio";
/** Shown only when the column docks (`hidden` alongside). */
export const SPLIT_SHOW_BLOCK = "min-[90rem]:@min-[72rem]/studio:block";
export const SPLIT_SHOW_FLEX = "min-[90rem]:@min-[72rem]/studio:flex";
export const SPLIT_SHOW_INLINE_FLEX = "min-[90rem]:@min-[72rem]/studio:inline-flex";
/** Hidden once the column docks (the sheet's way in). */
export const SPLIT_HIDE = "min-[90rem]:@min-[72rem]/studio:hidden";

/** The attribute that marks the row (`data-studio-split`). */
export const STUDIO_SPLIT_ATTR = "data-studio-split";

/**
 * Whether the docked column is on screen: the window from 1440 and the row (the
 * given element, else the page's `[data-studio-split]`) wide enough. A row not laid
 * out (no width: a unit test's DOM) is judged by the window alone.
 */
export function studioSplitFits(row?: Element | null): boolean {
  if (typeof window === "undefined" || !window.matchMedia(STUDIO_SPLIT_MEDIA).matches) return false;
  const el = row ?? document.querySelector(`[${STUDIO_SPLIT_ATTR}]`);
  const width = el?.getBoundingClientRect().width ?? 0;
  return width === 0 || width >= STUDIO_SPLIT_MIN_ROW_PX;
}

/** `studioSplitFits` for the row in `ref`, kept current as the window or the row resizes. */
export function useStudioSplit(ref: RefObject<HTMLElement | null>, ready = true): boolean {
  const [fits, setFits] = useState(false);
  useEffect(() => {
    if (!ready) return;
    const query = window.matchMedia(STUDIO_SPLIT_MEDIA);
    const update = () => setFits(studioSplitFits(ref.current));
    update();
    query.addEventListener("change", update);
    const observer = typeof ResizeObserver !== "undefined" && ref.current ? new ResizeObserver(update) : null;
    if (observer && ref.current) observer.observe(ref.current);
    return () => {
      query.removeEventListener("change", update);
      observer?.disconnect();
    };
  }, [ref, ready]);
  return fits;
}
