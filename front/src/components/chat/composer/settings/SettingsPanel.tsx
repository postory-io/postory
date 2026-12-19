"use client";

import * as React from "react";

import { Drawer, DrawerContent, DrawerHeader, DrawerTitle, DrawerTrigger } from "@/components/ui/drawer";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { useIsMobile } from "@/hooks/useIsMobile";
import { cn } from "@/lib/utils";

import { GLASS_POPOVER } from "../glass";

export interface SettingsPanelProps {
  /** The toolbar pill that opens the panel: one button element. */
  trigger: React.ReactElement;
  /** The panel's name: the bottom sheet's heading, the popover's accessible name. */
  title: string;
  children: React.ReactNode;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  disabled?: boolean;
  align?: "start" | "center" | "end";
  side?: "top" | "bottom";
  /** Extra classes on the desktop popover (e.g. its width). */
  className?: string;
  /** The popover lays its sections out in two or three columns: a SettingsSection `half` takes one. The sheet stays one column. */
  columns?: 1 | 2 | 3;
  /** The pill's hover hint (desktop): over the whole pill, never while the panel is open. */
  tooltip?: string;
  "data-testid"?: string;
}

/**
 * A composer settings panel: labelled sections of segmented
 * tracks. From md up a glass popover (GLASS_POPOVER) opening from its pill, capped
 * to the room on its side and scrolling inside; below md our usual bottom sheet
 * (vaul's Drawer, as ResponsiveDropdown and PostsDateFilter do). Fill it with
 * SettingsSection.
 */
export function SettingsPanel({
  trigger,
  title,
  children,
  open: controlledOpen,
  onOpenChange,
  disabled,
  align = "start",
  side = "top",
  className,
  columns = 1,
  tooltip,
  "data-testid": testId,
}: SettingsPanelProps) {
  const isMobile = useIsMobile();
  const [uncontrolledOpen, setUncontrolledOpen] = React.useState(false);
  const open = controlledOpen ?? uncontrolledOpen;
  // The popover stays inside the chat column: at 760px it covered the Posts panel beside it.
  const [triggerEl, setTriggerEl] = React.useState<HTMLElement | null>(null);
  const column = open ? triggerEl?.closest<HTMLElement>("[data-chat-column]") ?? undefined : undefined;
  const setOpen = (next: boolean) => {
    if (controlledOpen === undefined) setUncontrolledOpen(next);
    onOpenChange?.(next);
  };

  if (isMobile) {
    return (
      <Drawer open={open && !disabled} onOpenChange={setOpen}>
        <DrawerTrigger asChild disabled={disabled}>{trigger}</DrawerTrigger>
        <DrawerContent className="max-h-[85vh]" data-testid={testId} data-variant="sheet">
          <DrawerHeader className="px-4 pb-1 pt-1 text-left">
            <DrawerTitle className="text-lg">{title}</DrawerTitle>
          </DrawerHeader>
          <div className="flex flex-col gap-5 overflow-y-auto overscroll-contain px-4 pb-[max(1.5rem,env(safe-area-inset-bottom))] pt-3">
            {children}
          </div>
        </DrawerContent>
      </Drawer>
    );
  }

  return (
    <Popover open={open && !disabled} onOpenChange={setOpen}>
      {tooltip ? (
        <Tooltip canOpen={() => !open}>
          <TooltipTrigger asChild>
            <PopoverTrigger ref={setTriggerEl} asChild disabled={disabled}>{trigger}</PopoverTrigger>
          </TooltipTrigger>
          <TooltipContent>{tooltip}</TooltipContent>
        </Tooltip>
      ) : (
        <PopoverTrigger ref={setTriggerEl} asChild disabled={disabled}>{trigger}</PopoverTrigger>
      )}
      <PopoverContent
        align={align}
        side={side}
        sideOffset={6}
        collisionPadding={8}
        collisionBoundary={column}
        aria-label={title}
        // Escape in a search field holding words clears it (the field's own handler); the next Escape closes.
        onEscapeKeyDown={(event) => {
          const target = event.target
          if (target instanceof HTMLInputElement && target.type === "search" && target.value) event.preventDefault()
        }}
        data-testid={testId}
        data-variant="popover"
        className={cn(
          GLASS_POPOVER,
          "max-h-[var(--radix-popover-content-available-height)] max-w-[var(--radix-popover-content-available-width)] w-[min(calc(100vw-16px),560px)] gap-x-4 gap-y-3 overflow-y-auto overflow-x-hidden overscroll-contain px-4 py-3.5",
          columns === 1 ? "flex flex-col" : cn("grid grid-flow-row-dense content-start", columns === 2 ? "grid-cols-2" : "grid-cols-3"),
          className,
        )}
      >
        {children}
      </PopoverContent>
    </Popover>
  );
}
