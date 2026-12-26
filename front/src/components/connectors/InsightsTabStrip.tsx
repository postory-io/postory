"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useIntl } from "react-intl";

import { TabsList, TabsTrigger } from "@/components/ui/tabs";
import { cn } from "@/lib/utils";

import { formatNumber } from "./connectorInsightsFormat";
import { scrolledBy } from "@/lib/direction";

export interface InsightsTabStripItem {
  id: string;
  label: string;
  /** Rendered as a small muted number after the label; omitted, no number. */
  count?: number;
}

/**
 * The Data page's tab bar: always the width of its container, scrolling inside
 * it when the triggers do not fit.
 *
 * Five counted tabs are ~650 px at desktop and far more than a 400 px phone, so
 * the strip scrolls with a hidden scrollbar, fades whichever edge is clipped
 * (the only sign there is more to the side), and brings the active trigger into
 * view on mount and on every change — a `?tab=followers` jump from the drawer
 * lands on a trigger the user can see.
 *
 * The count is a smaller muted number rather than "(228)" in the label weight:
 * it is what lets five tabs fit a desktop column without scrolling at all.
 */
export function InsightsTabStrip({
  tabs,
  active,
}: {
  tabs: InsightsTabStripItem[];
  /** The controlled tab, when there is one — only used to scroll it into view. */
  active?: string;
}) {
  const intl = useIntl();
  const listRef = useRef<HTMLDivElement>(null);
  const [edges, setEdges] = useState({ start: false, end: false });

  const measure = useCallback(() => {
    const el = listRef.current;
    if (!el) return;
    const start = scrolledBy(el) > 1;
    const end = scrolledBy(el) + el.clientWidth < el.scrollWidth - 1;
    setEdges((prev) =>
      prev.start === start && prev.end === end ? prev : { start, end },
    );
  }, []);

  useEffect(() => {
    const el = listRef.current;
    if (!el) return;
    el.addEventListener("scroll", measure, { passive: true });
    const observer =
      typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    observer?.observe(el);
    return () => {
      el.removeEventListener("scroll", measure);
      observer?.disconnect();
    };
  }, [measure]);

  // Labels and counts change the strip's scroll width without resizing it, so
  // the edges are re-measured whenever the text does.
  const signature = tabs.map((tab) => `${tab.label}:${tab.count ?? ""}`).join("|");
  useEffect(() => {
    const el = listRef.current;
    if (!el) return;
    const trigger = el.querySelector<HTMLElement>('[role="tab"][data-state="active"]');
    if (trigger) {
      // Horizontal only. `scrollIntoView` would also scroll the PAGE when the
      // strip is below the fold, which a tab jump must never do.
      const box = el.getBoundingClientRect();
      const tab = trigger.getBoundingClientRect();
      const gutter = 32;
      if (tab.left < box.left) el.scrollLeft += tab.left - box.left - gutter;
      else if (tab.right > box.right) el.scrollLeft += tab.right - box.right + gutter;
    }
    measure();
  }, [active, measure, signature]);

  return (
    <div className="relative mx-5 mt-4">
      <TabsList
        ref={listRef}
        data-testid="insights-tab-strip"
        className="scrollbar-hide w-full justify-start sm:w-full"
      >
        {tabs.map((tab) => (
          <TabsTrigger
            key={tab.id}
            value={tab.id}
            // Phones: tighter triggers, so the three uk tabs fit 390 px without clipping.
            className="flex-none px-2 sm:flex-none sm:px-3"
          >
            {tab.label}
            {tab.count !== undefined && (
              <span
                data-testid={`insights-tab-count-${tab.id}`}
                className="text-xs font-normal tabular-nums text-muted-foreground"
              >
                {formatNumber(tab.count, intl.locale)}
              </span>
            )}
          </TabsTrigger>
        ))}
      </TabsList>
      <span
        aria-hidden
        className={cn(
          "pointer-events-none absolute inset-y-0 left-0 w-8 bg-gradient-to-r from-panel to-transparent transition-opacity rtl:bg-gradient-to-l",
          edges.start ? "opacity-100" : "opacity-0",
        )}
      />
      <span
        aria-hidden
        className={cn(
          "pointer-events-none absolute inset-y-0 right-0 w-8 bg-gradient-to-l from-panel to-transparent transition-opacity rtl:bg-gradient-to-r",
          edges.end ? "opacity-100" : "opacity-0",
        )}
      />
    </div>
  );
}
