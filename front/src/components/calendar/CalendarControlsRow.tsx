"use client";
import { useLayoutEffect, useRef, type ReactNode } from "react";

import { useOverflowCollapse } from "@/components/layout/topbar/useOverflowCollapse";
import { useIsMobile } from "@/hooks/useIsMobile";
import { cn } from "@/lib/utils";

/** A part of the row, given the steps on and whether it is a phone's two rows. */
type Part<Step extends string> = (collapse: Record<Step, boolean>, phone: boolean) => ReactNode;

/**
 * The Calendar page's ONE controls row, in both of its modes (the calendar's
 * `CalendarHeader`, the list's `DraftsTopBar`; one header, one
 * look), one model in both: `find` — the mode's own way to
 * find posts (‹ period › and Today; search, date, Remove All) — on the left;
 * on the right the shared `filters` (Status, Tags), then `display` — how to
 * show (Day | Week | Month; Cards | Compact), one slot — then `end`, the
 * Calendar | List toggle. Status, Tags and the toggle never move on a mode
 * switch. Below md (`useIsMobile`) it is two rows, the same in both modes:
 * row 1 the filters, then the display and the toggle at its right; row 2 the
 * mode's `find`, full width (none: no row 2, a phone's Week).
 *
 * The measured line (desktop; a phone's row 1) gives up room only while it
 * overflows (whatever the language or the side panel), one of the caller's
 * `steps` (`phoneSteps` on a phone) at a time, in order — the caller maps each
 * step to what it shrinks; still too wide after every step, it wraps, so every
 * control is in view at 320 px with no sideways scroll and nothing clipped.
 * `end` keeps its place at the right, on the first line's level when it
 * wraps; `below` sits under the row, sticky with it. While the side panel's
 * toggle floats over the card's corner, the row starts clear of it
 * (`--side-panel-inset`). `resetKey` (the list's open view) measures again
 * from no step when it changes. Its height is `--calendar-controls-h` on its
 * parent, the `top` of a row that sticks under it (the Week's day row).
 */
export function CalendarControlsRow<Step extends string>({
  steps,
  phoneSteps = [],
  resetKey,
  mode,
  find,
  filters,
  display,
  end,
  below,
}: {
  steps: readonly Step[];
  phoneSteps?: readonly Step[];
  resetKey?: string;
  /** Which mode the row belongs to (`data-mode`). */
  mode: "calendar" | "list";
  find?: Part<Step>;
  filters: Part<Step>;
  display: Part<Step>;
  end: ReactNode;
  below?: ReactNode;
}) {
  const phone = useIsMobile() ?? false;
  const active = phone ? phoneSteps : steps;
  // One step past the caller's: the line wraps (its last resort, measured like the others).
  const { boxRef, contentRef, level } = useOverflowCollapse(active.length + 1, `${resetKey ?? ""}|${phone}`);
  const collapse = Object.fromEntries(
    [...steps, ...phoneSteps].map((step) => [step, active.indexOf(step) > -1 && active.indexOf(step) < level]),
  ) as Record<Step, boolean>;
  const wrap = level > active.length;
  const headerRef = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const header = headerRef.current;
    const host = header?.parentElement;
    if (!header || !host) return;
    const publish = () => host.style.setProperty("--calendar-controls-h", `${header.getBoundingClientRect().height}px`);
    publish();
    const ro = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(publish);
    ro?.observe(header);
    return () => {
      ro?.disconnect();
      host.style.removeProperty("--calendar-controls-h");
    };
  }, []);
  // A phone's row 1: the filters, then how to show beside the toggle; the line: all three at the right.
  const right = (
    <div className="ml-auto flex items-center gap-2">
      {!phone && filters(collapse, phone)}
      {display(collapse, phone)}
    </div>
  );
  return (
    <header
      ref={headerRef}
      id="calendar-sticky-header"
      data-testid="calendar-sticky-header"
      data-mode={mode}
      data-collapse-level={level}
      className="sticky top-0 z-20 -mx-4 bg-background pr-4 pl-[var(--side-panel-inset,1rem)]"
    >
      <div className="flex items-center gap-2 pt-4 pb-1.5">
        <div ref={boxRef} className="-mx-1 -my-1 min-w-0 flex-1 overflow-hidden px-1 py-1">
          <div
            ref={contentRef}
            data-wrap={wrap || undefined}
            className={cn(
              "flex min-w-full items-center gap-2 whitespace-nowrap *:shrink-0",
              wrap ? "flex-wrap" : "w-max",
            )}
          >
            {phone ? filters(collapse, phone) : find?.(collapse, phone)}
            {right}
          </div>
        </div>
        {/* Wrapped, it stays on the first line's level. */}
        <div className={cn("flex shrink-0 items-center", wrap && "self-start")}>{end}</div>
      </div>
      {phone && find && (
        <div data-testid="calendar-controls-find" className="flex min-w-0 items-center gap-2 pb-1.5">
          {find(collapse, phone)}
        </div>
      )}
      {below}
    </header>
  );
}
