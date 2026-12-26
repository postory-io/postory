/**
 * The Calendar page's controls row: every
 * control 36px, rounded-lg, on a line2 rule. A bordered box — the ‹ period ›
 * group, Today, the Tags filter, a segmented switch — takes `ROW_BOX_CLASS`;
 * a segment inside one `ROW_SEGMENT_CLASS`.
 */
export const ROW_BOX_CLASS = "inline-flex h-9 shrink-0 items-center rounded-lg border border-line2 text-xs font-medium";

/** One segment of a bordered switch (Day | Week | Month, the list's tabs, Calendar | List): the open one filled. */
export function rowSegmentClass(active: boolean): string {
  return [
    "tap-target inline-flex h-full items-center justify-center gap-1 rounded-md px-3 text-xs font-medium transition-colors",
    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
    active ? "bg-muted text-foreground" : "text-foreground-tertiary hover:bg-muted/50 hover:text-foreground",
  ].join(" ");
}

/** The line's "how to show" switch (Day | Week | Month; Cards | Compact): one width in both modes,
 *  its segments sharing it, so Status and Tags keep their place on a mode switch. */
export const DISPLAY_SLOT_CLASS = "w-44";
