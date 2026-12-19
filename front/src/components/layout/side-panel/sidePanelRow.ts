import { cn } from "@/lib/utils";

/**
 * A row of a side panel's list (Channels, Folders), the chat rows' look: a
 * 10px-rounded row on the panel's ground, a faint ground under the pointer,
 * the selected one inverted (as the open chat).
 */
export function sidePanelRowClass(active: boolean): string {
  return cn(
    "flex w-full min-w-0 items-center gap-2.5 rounded-[10px] px-2 text-left text-sm font-medium transition-colors",
    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
    active ? "bg-foreground text-background" : "text-foreground hover:bg-foreground/[0.06]",
  );
}

/** The scrolling list under a side panel's head, at the chat list's 9px inset (its rows' rings are inset, so nothing clips). */
export const SIDE_PANEL_LIST_CLASS = "flex min-h-0 flex-1 flex-col overflow-y-auto overflow-x-hidden px-[9px] pb-3 pt-3";
