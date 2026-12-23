"use client";

import { useId, type ReactNode } from "react";
import { PanelLeft } from "lucide-react";

import { SecondaryRail } from "@/components/layout/SecondaryRail";
import { Button } from "@/components/ui/button";
import { Sheet, SheetContent, SheetHeader, SheetTitle } from "@/components/ui/sheet";
import { cn } from "@/lib/utils";

import { SidePanelHead, type SidePanelToggleLabels } from "./SidePanelHead";
import type { SidePanelState } from "./useSidePanelState";

/** The panel's width once expanded (a peek or a pin), and its column's once pinned. */
const PANEL_WIDTH = "w-[264px]";

/** Where the body renders: the panel beside the page (md+), or the phone's Sheet. */
export type SidePanelPlace = "panel" | "sheet";

interface SidePanelProps {
  /** `useSidePanelState(<its own storage key>)`, held by the page: it reads `closePeek`, `lock`, `pinnedOpen`. */
  state: SidePanelState;
  /** "Chats", "Channels", "Folders": the head's label, the aside's name and the Sheet's title. */
  title: string;
  toggleLabels: SidePanelToggleLabels;
  /** `chat-panel` → `chat-panel`, `chat-panel-column`, `chat-panel-toggle`. */
  testId: string;
  /** The panel's list, in the panel (expanded only) and in the Sheet. */
  renderBody: (place: SidePanelPlace) => ReactNode;
  /** The panel's own action at its head's end, and in the Sheet's head (Media's New folder). */
  headEnd?: ReactNode;
  /** What the page is narrowed to, on the collapsed toggle (`SidePanelHead`). */
  marker?: ReactNode;
  /** No panel and no column (a read-only preview of a session). */
  hidden?: boolean;
  /** The page's wrapper, which carries `--side-panel-inset`: `contents` unless the page needs a box. */
  pageClassName?: string;
  children: ReactNode;
}

/**
 * The one side panel of the app's pages (one and the same structure across
 * the pages) — Chats on
 * the agent's routes, Channels on Calendar and Analytics, Folders on Media.
 * From md it is the page card's left column, under the card's bar, portaled
 * into the shell's `SecondaryRail` slot: the card's ground and a right rule,
 * no card of its own. Collapsed it is one PanelLeft button over the page's
 * top-left corner, reserving no room; a mouse resting on it slides the whole
 * panel out over the page, a click pins it open and the page makes room from
 * lg (`useSidePanelState`). Below md the panel is a Sheet opened from the
 * bar (`SidePanelButton`).
 *
 * While the toggle floats over the page (collapsed, or a peek), the page's
 * first row starts clear of it by `--side-panel-inset` (the toggle's 7px
 * inset, its 40px, 9px): a row reads it as its left padding, its default the
 * page's own edge.
 */
export function SidePanel({
  state, title, toggleLabels, testId, renderBody, headEnd, marker, hidden = false, pageClassName = "contents", children,
}: SidePanelProps) {
  const bodyId = useId();
  const { pinned, pinnedOpen, peek, expanded, ref: cardRef, toggleRef, onToggleClick, toggleAction, sheetOpen, setSheetOpen } = state;
  return (
    <>
      {!hidden && (
        <SecondaryRail>
          {/* The column in the card's body row: no width at all collapsed (the
              toggle floats over the page's top-left corner), the panel's once
              pinned (from lg). The panel itself lies over it, so a peek slides
              out over the page without moving it. */}
          <div
            data-testid={`${testId}-column`}
            className={cn(
              "relative h-full w-0 shrink-0 transition-[width] duration-200 ease-out motion-reduce:transition-none",
              pinned && "lg:w-[264px]",
            )}
          >
            {/* Only the panel takes the pointer, so hover is the panel's alone. */}
            <aside
              aria-label={title}
              data-testid={testId}
              data-state={peek ? "peek" : pinnedOpen ? "pinned" : "collapsed"}
              className="pointer-events-none absolute inset-y-0 left-0 z-40"
            >
              <div
                ref={cardRef}
                className={cn(
                  "pointer-events-auto relative flex flex-col overflow-hidden text-foreground",
                  "transition-[width,height,box-shadow] duration-200 ease-out motion-reduce:transition-none",
                  // Collapsed: the bare toggle alone, over the page; expanded: no card of
                  // its own either — the page card's ground and a rule on its right.
                  expanded ? cn("h-full border-r border-line2 bg-background", PANEL_WIDTH) : "size-14",
                  peek && "shadow-[12px_0_32px_-16px_rgba(0,0,0,0.28)]",
                )}
              >
                <SidePanelHead
                  title={title}
                  toggleLabels={toggleLabels}
                  toggleRef={toggleRef}
                  onToggleClick={onToggleClick}
                  toggleAction={toggleAction}
                  expanded={expanded}
                  bodyId={bodyId}
                  testId={testId}
                  end={headEnd}
                  marker={marker}
                />
                {expanded && (
                  // Its own width from the first frame, so rows never reflow while the panel unfolds.
                  <div
                    id={bodyId}
                    className="flex min-h-0 w-[263px] flex-1 flex-col animate-in fade-in-0 duration-200 motion-reduce:animate-none"
                  >
                    {renderBody("panel")}
                  </div>
                )}
              </div>
            </aside>
          </div>
        </SecondaryRail>
      )}

      <div className={cn(pageClassName, !hidden && !pinnedOpen && "md:[--side-panel-inset:56px]")}>
        {children}
      </div>

      <Sheet open={!hidden && sheetOpen} onOpenChange={setSheetOpen}>
        <SheetContent side="left" className="flex w-[min(88vw,320px)] flex-col gap-0 p-0">
          {/* With an action, the head is one row; pr-12 keeps it clear of the Sheet's close button. */}
          <SheetHeader className={cn("border-b border-border px-4 py-3 text-left", headEnd != null && "flex-row items-center gap-2 pr-12")}>
            <SheetTitle className={cn(headEnd != null && "min-w-0 flex-1 truncate")}>{title}</SheetTitle>
            {headEnd}
          </SheetHeader>
          {/* The list's 9px inset plus this lines its rows up with the Sheet's 16px title. */}
          <div className="flex min-h-0 flex-1 flex-col px-[7px] pt-1">
            {renderBody("sheet")}
          </div>
        </SheetContent>
      </Sheet>
    </>
  );
}

/**
 * Opens a side panel's Sheet on phones, from the shell bar's start (the
 * page's `AppTopBar start`, shown below md only). `iconBelowSm`: its icon
 * alone below sm (its name stays the label). `marker` beside the icon: what
 * the page is narrowed to (an account's avatar), said in `name`.
 */
export function SidePanelButton({
  label, name = label, onClick, className, iconBelowSm, marker,
}: { label: string; name?: string; onClick: () => void; className?: string; iconBelowSm?: boolean; marker?: ReactNode }) {
  return (
    <Button
      variant="ghost"
      size="sm"
      className={cn(iconBelowSm && "max-sm:has-[>svg]:px-2", className)}
      onClick={onClick}
      aria-label={iconBelowSm || name !== label ? name : undefined}
    >
      <PanelLeft className="size-4" strokeWidth={1.5} />
      {marker != null && <span aria-hidden className="flex">{marker}</span>}
      <span className={cn(iconBelowSm && "max-sm:sr-only")}>{label}</span>
    </Button>
  );
}
