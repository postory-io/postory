"use client";

import type { ReactNode } from "react";
import { PanelLeft } from "lucide-react";

import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { cn } from "@/lib/utils";

import type { ToggleAction } from "./useSidePanelState";

/**
 * claude.ai's sidebar button: the bare icon at rest; a faint rounded ground
 * only under the pointer or keyboard focus. The size of the chat's "Hide posts"
 * button across the page: a 40px target, a 20px icon.
 */
const PANEL_TOGGLE_CLASS = cn(
  "flex size-10 shrink-0 items-center justify-center rounded-lg text-dim transition-colors",
  "hover:bg-foreground/[0.06] hover:text-foreground",
  "focus-visible:bg-foreground/[0.06] focus-visible:text-foreground focus-visible:outline-none",
  "focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
);

/** Shown only while the panel is expanded; it fades in as the card widens. */
const labelClass = (expanded: boolean) =>
  cn("truncate whitespace-nowrap transition-opacity duration-150", expanded ? "opacity-100" : "opacity-0");

/** What the toggle's label and tooltip say for each action ("Expand chats", "Keep chats open", "Collapse chats"). */
export type SidePanelToggleLabels = Record<ToggleAction, string>;

interface SidePanelHeadProps {
  title: string;
  toggleLabels: SidePanelToggleLabels;
  toggleRef: React.Ref<HTMLButtonElement>;
  onToggleClick: () => void;
  toggleAction: ToggleAction;
  expanded: boolean;
  bodyId: string;
  testId: string;
  /** The panel's own action at the head's end (Media's New folder), once expanded. */
  end?: ReactNode;
  /** A small mark on the collapsed toggle: what the page is narrowed to (the account's avatar). */
  marker?: ReactNode;
}

/**
 * The panel's head, the same element in every state so nothing under the
 * pointer moves while the card unfolds: the one toggle (open → keep open →
 * collapse) and, once expanded, the title beside it ("Chats", "Channels",
 * "Folders") and the panel's own action at the end. Collapsed, the toggle is
 * all the panel shows.
 */
export function SidePanelHead({
  title, toggleLabels, toggleRef, onToggleClick, toggleAction, expanded, bodyId, testId, end, marker,
}: SidePanelHeadProps) {
  const toggleLabel = toggleLabels[toggleAction];
  return (
    <div className="flex shrink-0 items-center gap-2 px-[7px] pt-[6px]">
      {/* One icon in every state, as claude.ai's: the label and tooltip say what a click does. */}
      <Tooltip>
        <TooltipTrigger asChild>
          <button
            ref={toggleRef}
            type="button"
            onClick={onToggleClick}
            aria-label={toggleLabel}
            aria-expanded={expanded}
            aria-controls={bodyId}
            data-testid={`${testId}-toggle`}
            // On a tablet the page scrolls under it: its own ground, or the icon reads through a card's text.
            className={cn("relative", PANEL_TOGGLE_CLASS, !expanded && "pointer-coarse:bg-background")}
          >
            <PanelLeft className="size-5" strokeWidth={1.5} />
            {!expanded && marker != null && <span aria-hidden className="absolute bottom-0.5 right-0.5 flex">{marker}</span>}
          </button>
        </TooltipTrigger>
        {/* To the right, over the decorative title, never over the list below. */}
        <TooltipContent side="right">{toggleLabel}</TooltipContent>
      </Tooltip>
      <span aria-hidden className={cn("min-w-0 flex-1 text-[13px] text-ink", labelClass(expanded))}>
        {title}
      </span>
      {expanded && end != null && <div className="flex shrink-0 items-center">{end}</div>}
    </div>
  );
}
