/**
 * Sideways arithmetic for code that measures or moves by hand, right in both directions
 * (Arabic and Hebrew pages are `dir="rtl"`). The stylesheets need none of it: they are
 * start/end already (scripts/css-logical.mjs).
 */
export const isRtl = () => typeof document !== "undefined" && document.documentElement.dir === "rtl"

/** A step toward the line's end as pixels on the screen's axis: `scrollBy({ left: towardEnd(200) })`. */
export const towardEnd = (px: number): number => (isRtl() ? -px : px)

/** How far a row is scrolled from its start: a right-to-left row counts below zero. */
export const scrolledBy = (el: Element): number => Math.abs(el.scrollLeft)

/** ArrowLeft/ArrowRight as "back"/"forward" along the line: swapped when it reads from the right. */
export const lineKey = (key: string): string =>
  !isRtl() ? key : key === "ArrowLeft" ? "ArrowRight" : key === "ArrowRight" ? "ArrowLeft" : key
