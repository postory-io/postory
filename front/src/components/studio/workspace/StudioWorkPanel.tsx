"use client";

import { useEffect, useRef, type CSSProperties, type ReactNode } from "react";
import { useIntl } from "react-intl";

import { Sheet, SheetContent, SheetTitle } from "@/components/ui/sheet";
import { bringIntoView } from "@/lib/bringIntoView";
import { cn } from "@/lib/utils";

import { SPLIT_SHOW_BLOCK } from "./studioSplit";
import type { StudioWorkTab } from "./types";
import { useNewPostInView } from "./useNewPostInView";
import { useWorkColumnWidth } from "./useWorkColumnWidth";

/** Tailwind's `sm` (40rem): from here the sheet is a 480px panel beside the chat, below it full-screen. */
const SHEET_PANEL_QUERY = "(min-width: 40rem)";

export interface StudioWorkPanelProps {
  tab: StudioWorkTab;
  onTabChange: (tab: StudioWorkTab) => void;
  postCount: number;
  posts: ReactNode;
  /** The Plan tab's body; a function is told whether its copy is the one on screen
   * (the column and the sheet each mount one: only the visible one loads). */
  plan: ReactNode | ((visible: boolean) => ReactNode);
  /** The Media tab's body (the chat's pictures and clips), told whether its copy is the one on screen. */
  media: (visible: boolean) => ReactNode;
  /** How many files the Media tab holds. */
  mediaCount: number;
  /** Icons at the bar's right end (history, remove others). */
  barActions?: ReactNode;
  /** The docked column's hide button, last in its bar; the sheet has its own X there. */
  columnToggle?: ReactNode;
  /** The column, where it docks (studioSplit: from 1440px with room beside the chat). */
  desktopOpen: boolean;
  /** The sheet where the column does not dock: full-screen on a phone. */
  sheetOpen: boolean;
  /**
   * The sheet opened by itself (a turn end), not asked for: non-modal and, beside
   * the chat, it never takes the focus — the user's typing and Enter stay in the
   * composer, a click on the chat lands there (and closes it); on close the focus
   * goes back to where it was.
   */
  sheetPeek?: boolean;
  onSheetOpenChange: (open: boolean) => void;
  /**
   * A CSS selector inside the panel to scroll into view — a receipt's post or
   * plan item. Changing it scrolls again.
   */
  reveal?: string | null;
  /** The id of the post a finished turn added: the column goes to it, unless the user is in it or has scrolled it (useNewPostInView). */
  newPost?: string | null;
  /** A turn runs. */
  busy?: boolean;
}

/**
 * The Studio's work panel: where the chat's objects live. Three tabs — Posts
 * (the cards), Plan (the accounts' week) and Media (the chat's files) — as a column where it docks
 * (studioSplit), from 480px to as wide as the user drags its left edge
 * (useWorkColumnWidth), and a 480px sheet elsewhere, with the same tabs in both.
 */
export function StudioWorkPanel({
  tab,
  onTabChange,
  postCount,
  posts,
  plan,
  media,
  mediaCount,
  barActions,
  columnToggle,
  desktopOpen,
  sheetOpen,
  sheetPeek = false,
  onSheetOpenChange,
  reveal,
  newPost = null,
  busy = false,
}: StudioWorkPanelProps) {
  const { formatMessage } = useIntl();
  const title = formatMessage({ id: "studio.work.panel_title", defaultMessage: "Work panel" });
  // Where the focus was when a peek opened (the composer, as a rule).
  const peekFocus = useRef<HTMLElement | null>(null);
  const columnRef = useRef<HTMLDivElement>(null);
  const column = useWorkColumnWidth(columnRef);

  return (
    <>
      <div
        ref={columnRef}
        // Closed, the column is off screen: out of focus and the accessibility tree.
        inert={!desktopOpen}
        style={{ "--studio-work-w": `${column.width}px` } as CSSProperties}
        className={cn(
          "relative hidden h-full shrink-0 overflow-hidden transition-[width] ease-in-out",
          SPLIT_SHOW_BLOCK,
          desktopOpen ? "w-[var(--studio-work-w)] duration-500" : "w-0 duration-300",
          // A drag follows the pointer, never eases after it.
          column.dragging && "transition-none",
        )}
      >
        {/* The column's left edge, its rule: drag to widen or narrow it (keys too), a double click back to 480. */}
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label={formatMessage({ id: "studio.work.resize_panel", defaultMessage: "Resize panel" })}
          aria-valuemin={column.min}
          aria-valuemax={column.max}
          aria-valuenow={column.width}
          tabIndex={0}
          data-testid="studio-work-resize"
          data-dragging={column.dragging || undefined}
          className="group absolute inset-y-0 left-0 z-10 w-2 cursor-col-resize touch-none outline-none"
          {...column.handleProps}
        >
          <span
            aria-hidden
            className={cn(
              "absolute inset-y-0 left-0 w-0.5 bg-transparent transition-colors",
              "group-hover:bg-faint2/50 group-focus-visible:bg-faint2/50 group-data-[dragging]:bg-faint2/50",
            )}
          />
        </div>
        <div
          className={cn(
            // visibility flips only after the slide-out (it transitions discretely), at once on open.
            "h-full w-[var(--studio-work-w)] transition-[translate,visibility] ease-in-out",
            desktopOpen ? "visible translate-x-0 duration-500" : "invisible translate-x-full duration-300 rtl:-translate-x-full",
          )}
        >
          <aside aria-label={title} className="flex h-full flex-col border-l border-line2 bg-panel">
            <PanelBody tab={tab} onTabChange={onTabChange} postCount={postCount} posts={posts} plan={typeof plan === "function" ? plan(desktopOpen) : plan} media={media(desktopOpen)} mediaCount={mediaCount} barActions={<>{barActions}{columnToggle}</>} reveal={desktopOpen ? reveal : null} newPost={newPost} busy={busy} idPrefix="studio-work-col" />
          </aside>
        </div>
      </div>

      <Sheet open={sheetOpen} onOpenChange={onSheetOpenChange} modal={!sheetPeek}>
        <SheetContent
          side="right"
          className="flex w-full flex-col gap-0 bg-panel p-0 sm:max-w-[480px]"
          onOpenAutoFocus={sheetPeek ? (event) => {
            peekFocus.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
            // A phone's sheet is full-screen: the composer is under it, so the focus (and
            // the keyboard) goes to the sheet rather than on typing blind; its close gives it back.
            if (window.matchMedia(SHEET_PANEL_QUERY).matches) event.preventDefault();
          } : undefined}
          // A peek keeps the focus where the user types, so focus moving out never closes it:
          // the connect prompt's close hands the focus back and shut the sheet it had deferred
          // (its test was red without it). A click outside still does.
          onFocusOutside={sheetPeek ? (event) => event.preventDefault() : undefined}
          onCloseAutoFocus={sheetPeek ? (event) => {
            event.preventDefault();
            const back = peekFocus.current;
            peekFocus.current = null;
            // Closed from inside (its X, Escape): back where the user was; a click
            // on the chat already put the focus where it landed.
            const lost = !document.activeElement || document.activeElement === document.body;
            if (lost && back?.isConnected) back.focus();
          } : undefined}
        >
          <SheetTitle className="sr-only">{title}</SheetTitle>
          <PanelBody
            tab={tab}
            onTabChange={onTabChange}
            postCount={postCount}
            posts={posts}
            plan={typeof plan === "function" ? plan(sheetOpen) : plan}
            media={media(sheetOpen)}
            mediaCount={mediaCount}
            barActions={barActions}
            reveal={sheetOpen ? reveal : null}
            idPrefix="studio-work-sheet"
            clearClose
          />
        </SheetContent>
      </Sheet>
    </>
  );
}

function PanelBody({
  tab,
  onTabChange,
  postCount,
  posts,
  plan,
  media,
  mediaCount,
  barActions,
  reveal,
  newPost = null,
  busy = false,
  idPrefix,
  clearClose = false,
}: Pick<StudioWorkPanelProps, "tab" | "onTabChange" | "postCount" | "posts" | "mediaCount" | "barActions" | "reveal" | "newPost" | "busy"> & {
  plan: ReactNode;
  media: ReactNode;
  /** Tab ids differ between the column and the sheet, which can both be mounted. */
  idPrefix: string;
  /** In the sheet: keep clear of its close button. */
  clearClose?: boolean;
}) {
  const { formatMessage } = useIntl();
  const scrollRef = useRef<HTMLDivElement>(null);
  const { handlers, release } = useNewPostInView(scrollRef, { newPost, busy, tab });

  useEffect(() => {
    if (!reveal) return;
    // After the sheet's slide-in or the tab switch has laid the target out.
    let stop: (() => void) | undefined;
    const timer = window.setTimeout(() => {
      release();
      stop = bringIntoView(() => scrollRef.current?.querySelector(reveal));
    }, 320);
    return () => {
      window.clearTimeout(timer);
      stop?.();
    };
  }, [reveal, tab, release]);

  // The tabs scroll sideways where the actions leave them no room (a phone, a longer language):
  // the one opened comes into view, the list alone moved — never the sheet, which may be sliding in.
  const tabsRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const list = tabsRef.current;
    const active = list?.querySelector("[aria-selected=true]");
    if (!list || !active) return;
    const box = list.getBoundingClientRect();
    const at = active.getBoundingClientRect();
    if (at.left < box.left) list.scrollLeft += at.left - box.left;
    else if (at.right > box.right) list.scrollLeft += at.right - box.right;
  }, [tab]);

  const tabs: Array<{ id: StudioWorkTab; label: string; count?: number }> = [
    { id: "posts", label: formatMessage({ id: "studio.work.tab_posts", defaultMessage: "Posts" }), count: postCount },
    { id: "plan", label: formatMessage({ id: "studio.work.tab_plan", defaultMessage: "Plan" }) },
    { id: "media", label: formatMessage({ id: "studio.work.tab_media", defaultMessage: "Media" }), count: mediaCount },
  ];

  return (
    <>
      {/* 52px with its rule — the chat header beside it is too, so the two
          bottom rules run as one line. The active tab's underline is an inset
          shadow, inside the bar. */}
      <div className={cn("flex h-13 shrink-0 items-stretch border-b border-line2 pl-2", clearClose ? "pr-12" : "pr-4")}>
        <div ref={tabsRef} role="tablist" aria-label={formatMessage({ id: "studio.work.panel_title", defaultMessage: "Work panel" })} className="flex min-w-0 items-stretch overflow-x-auto scrollbar-hide">
          {tabs.map((item) => {
            const active = item.id === tab;
            return (
              <button
                key={item.id}
                type="button"
                role="tab"
                id={`${idPrefix}-tab-${item.id}`}
                aria-selected={active}
                aria-controls={`${idPrefix}-panel-${item.id}`}
                onClick={() => onTabChange(item.id)}
                className={cn(
                  "flex shrink-0 items-center gap-2 whitespace-nowrap px-3 text-xs transition-colors focus-visible:-outline-offset-2",
                  active ? "text-ink shadow-[inset_0_-2px_0_var(--spot-text)]" : "text-faint hover:text-ink",
                )}
              >
                {item.label}
                {item.count !== undefined && item.count > 0 && (
                  <span className="tabular-nums tracking-[0.08em] text-faint">{String(item.count).padStart(2, "0")}</span>
                )}
              </button>
            );
          })}
        </div>
        <div className="ml-auto flex shrink-0 items-center gap-1">{barActions}</div>
      </div>
      <div
        ref={scrollRef}
        role="tabpanel"
        id={`${idPrefix}-panel-${tab}`}
        aria-labelledby={`${idPrefix}-tab-${tab}`}
        className="min-h-0 flex-1 overflow-y-auto px-4 py-4"
        {...handlers}
      >
        {tab === "posts" ? posts : tab === "media" ? media : plan}
      </div>
    </>
  );
}
