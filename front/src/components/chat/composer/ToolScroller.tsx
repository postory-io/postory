"use client";

import * as React from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { useIntl } from "react-intl";

import { cn } from "@/lib/utils";
import { isRtl, scrolledBy, towardEnd } from "@/lib/direction";

/** The room an edge's arrow and fade take: a tool brought into view stands clear of it. */
const EDGE = 60;

const still = () => typeof window.matchMedia === "function" && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

/**
 * The composer's tools on one line: what does not fit scrolls
 * sideways — wheel, trackpad, swipe, or the small arrow that stands at an edge with more behind
 * it (the tools fade out under it; a touch screen has the fade and the swipe alone). A tool
 * reached by Tab, or clicked while half hidden, comes wholly into view first. Nothing shows
 * while everything fits. Before it scrolls, the row sheds its pills' chevrons (as the account
 * pill does on a phone): the words stay, the arrows go; it scrolls only what still does not fit.
 */
export function ToolScroller({ children, className }: { children: React.ReactNode; className?: string }) {
  const intl = useIntl();
  const scrollerRef = React.useRef<HTMLDivElement>(null);
  const contentRef = React.useRef<HTMLDivElement>(null);
  // Along the line: `left` is its start, the right-hand side of a right-to-left page.
  const [more, setMore] = React.useState({ left: false, right: false });
  // Tight: the chevrons are shed. `natural` is the row's width with them, so it comes back
  // only once that fits again (no flicker at the edge).
  const [tight, setTight] = React.useState(false);
  const natural = React.useRef(0);

  React.useEffect(() => {
    const scroller = scrollerRef.current;
    const content = contentRef.current;
    if (!scroller || !content) return;
    const measure = () => {
      // Hidden (a Suspense above it, a closed panel): its widths are 0 and say nothing.
      if (scroller.clientWidth === 0) return;
      const tightNow = content.dataset.tight !== undefined;
      if (!tightNow && scroller.scrollWidth > scroller.clientWidth + 1) {
        natural.current = scroller.scrollWidth;
        setTight(true);
      } else if (tightNow && scroller.clientWidth >= natural.current) {
        setTight(false);
      }
      const room = scroller.scrollWidth - scroller.clientWidth;
      const left = scrolledBy(scroller) > 1;
      const right = scrolledBy(scroller) < room - 1;
      setMore((was) => (was.left === left && was.right === right ? was : { left, right }));
    };
    // A wheel that only turns up and down scrolls the row too, until its end; past it the page scrolls.
    const onWheel = (event: WheelEvent) => {
      if (event.ctrlKey || Math.abs(event.deltaX) >= Math.abs(event.deltaY)) return;
      const room = scroller.scrollWidth - scroller.clientWidth;
      const next = Math.min(Math.max(scrolledBy(scroller) + event.deltaY, 0), room);
      if (Math.abs(next - scrolledBy(scroller)) < 1) return;
      event.preventDefault();
      scroller.scrollLeft = towardEnd(next);
    };
    measure();
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(measure);
    observer?.observe(scroller);
    observer?.observe(content);
    scroller.addEventListener("scroll", measure, { passive: true });
    scroller.addEventListener("wheel", onWheel, { passive: false });
    return () => {
      observer?.disconnect();
      scroller.removeEventListener("scroll", measure);
      scroller.removeEventListener("wheel", onWheel);
    };
  }, []);

  const scrollBy = (left: number, instant = false) =>
    scrollerRef.current?.scrollBy?.({ left, behavior: instant || still() ? "instant" : "smooth" });
  const step = (way: 1 | -1) => scrollBy(towardEnd(way * (scrollerRef.current?.clientWidth ?? 0) * 0.7));

  /** Brings a tool clear of both edges' arrows and fades. */
  const reveal = (target: EventTarget, instant: boolean) => {
    const scroller = scrollerRef.current;
    const tool = target instanceof Element ? target.closest("button, a") : null;
    if (!scroller || !tool || !scroller.contains(tool)) return;
    const box = scroller.getBoundingClientRect();
    const own = tool.getBoundingClientRect();
    const [before, after] = isRtl()
      ? [box.right - own.right, own.left - box.left]
      : [own.left - box.left, box.right - own.right];
    if (more.left && before < EDGE) scrollBy(towardEnd(before - EDGE), instant);
    else if (more.right && after < EDGE) scrollBy(towardEnd(EDGE - after), instant);
  };

  const fade = more.left || more.right
    ? `linear-gradient(to ${isRtl() ? "left" : "right"}, transparent ${more.left ? "30px" : "0"}, black ${more.left ? `${EDGE}px` : "0"}, black calc(100% - ${more.right ? EDGE : 0}px), transparent calc(100% - ${more.right ? 30 : 0}px))`
    : undefined;

  return (
    <div className={cn("relative min-w-0 flex-1", className)} data-testid="composer-tools" data-more-left={more.left || undefined} data-more-right={more.right || undefined}>
      <div
        ref={scrollerRef}
        // The focus ring's room is inside the scroller, which would cut it.
        className="-mx-1 -my-1 overflow-x-auto overflow-y-hidden overscroll-x-contain px-1 py-1 [scrollbar-width:none] [&::-webkit-scrollbar]:hidden"
        style={{ maskImage: fade, WebkitMaskImage: fade }}
        onFocus={(event) => { if (event.target.matches(":focus-visible")) reveal(event.target, false); }}
        // In a portal under this tree too: `reveal` acts on a tool of the row alone.
        onClickCapture={(event) => reveal(event.target, true)}
      >
        <div
          ref={contentRef}
          data-tight={tight || undefined}
          className="flex w-max min-w-full items-center gap-1 sm:gap-1.5 data-tight:[&_button>svg.lucide-chevron-down]:hidden data-tight:[&_[data-shed]]:hidden"
        >
          {children}
        </div>
      </div>
      {more.left && (
        <Arrow className="left-0" onClick={() => step(-1)} label={intl.formatMessage({ id: "chat.tools.previous", defaultMessage: "Show previous tools" })}>
          <ChevronLeft className="size-4" aria-hidden />
        </Arrow>
      )}
      {more.right && (
        <Arrow className="right-0" onClick={() => step(1)} label={intl.formatMessage({ id: "chat.tools.more", defaultMessage: "Show more tools" })}>
          <ChevronRight className="size-4" aria-hidden />
        </Arrow>
      )}
    </div>
  );
}

/** Never a Tab stop: Tab itself walks the tools. It takes no focus, so going away at the row's end loses none. */
function Arrow({ label, onClick, className, children }: { label: string; onClick: () => void; className: string; children: React.ReactNode }) {
  return (
    <button
      type="button"
      tabIndex={-1}
      aria-label={label}
      onMouseDown={(event) => event.preventDefault()}
      onClick={onClick}
      className={cn(
        "tap-target absolute inset-y-0 flex w-7 cursor-pointer items-center justify-center rounded-[10px] bg-glass-chip-hover text-ink transition-colors hover:bg-glass-line",
        className,
      )}
    >
      {children}
    </button>
  );
}
