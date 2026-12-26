"use client";

import { useState, type ReactElement } from "react";
import { useIntl } from "react-intl";
import { buttonVariants } from "@/components/ui/button";
import { Calendar } from "@/components/ui/calendar";
import { Drawer, DrawerContent, DrawerHeader, DrawerTitle } from "@/components/ui/drawer";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { useIsMobile } from "@/hooks/useIsMobile";
import { cn } from "@/lib/utils";

const COARSE_NAV = cn(buttonVariants({ variant: "ghost", size: "icon-sm" }), "pointer-coarse:size-11 text-muted-foreground hover:text-foreground");
/** The popover's month: the default 36px days, 44px under a finger (a tablet). */
const POPOVER_MONTH = {
  month_caption: "flex h-8 pointer-coarse:h-11 items-center justify-center px-8 pointer-coarse:px-11",
  nav: "absolute inset-x-0 top-0 flex h-8 pointer-coarse:h-11 items-center justify-between",
  button_previous: COARSE_NAV,
  button_next: COARSE_NAV,
  weekday: "w-9 pointer-coarse:w-11 text-xs font-medium text-faint",
  day: "relative size-9 pointer-coarse:size-11 p-0 text-center text-sm focus-within:relative focus-within:z-20",
  day_button: cn(buttonVariants({ variant: "ghost", size: "icon-sm" }), "size-9 pointer-coarse:size-11 rounded-lg text-sm font-normal tabular-nums aria-selected:opacity-100"),
};
const NAV = cn(buttonVariants({ variant: "ghost", size: "icon" }), "size-11 text-muted-foreground hover:text-foreground");
/** A phone's month: 44px days and arrows, a finger's target (the drawer has the room). */
const TOUCH_MONTH = {
  month_caption: "flex h-11 items-center justify-center px-11",
  nav: "absolute inset-x-0 top-0 flex h-11 items-center justify-between",
  button_previous: NAV,
  button_next: NAV,
  weekday: "w-11 text-xs font-medium text-faint",
  day: "relative size-11 p-0 text-center text-sm focus-within:relative focus-within:z-20",
  day_button: cn(buttonVariants({ variant: "ghost", size: "icon" }), "size-11 rounded-lg text-sm font-normal tabular-nums aria-selected:opacity-100"),
};

/**
 * The calendar's jump to a date: its trigger — the
 * period's title, a phone's day label — opens a month to pick a day from, as
 * the list's date filter does (`PostsDateFilter`: a popover, a drawer on a
 * phone); a pick moves the view to that day and closes it. The trigger is the
 * caller's own button, so it keeps its place and look in its row.
 */
export function CalendarDatePicker({
  value,
  onChange,
  children,
}: {
  /** The day the view is on: the month opens on it, marked. */
  value: Date;
  onChange: (d: Date) => void;
  /** A button: the trigger. */
  children: ReactElement;
}) {
  const intl = useIntl();
  const isMobile = useIsMobile();
  const [open, setOpen] = useState(false);
  const pick = (d: Date | undefined) => {
    if (!d) return;
    onChange(d);
    setOpen(false);
  };
  const month = (
    <Calendar
      mode="single"
      selected={value}
      onSelect={pick}
      defaultMonth={value}
      weekStartsOn={1}
      classNames={isMobile ? TOUCH_MONTH : POPOVER_MONTH}
      // Picking the day already on screen closes the picker too.
      required
    />
  );
  if (isMobile) {
    return (
      <>
        <span className="contents" onClickCapture={() => setOpen(true)}>
          {children}
        </span>
        <Drawer open={open} onOpenChange={setOpen}>
          <DrawerContent className="pb-8" data-testid="calendar-date-picker">
            <DrawerHeader>
              <DrawerTitle>{intl.formatMessage({ id: "calendar.date_picker.title", defaultMessage: "Go to date" })}</DrawerTitle>
            </DrawerHeader>
            <div className="flex justify-center px-4">{month}</div>
          </DrawerContent>
        </Drawer>
      </>
    );
  }
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>{children}</PopoverTrigger>
      <PopoverContent align="start" className="max-h-(--radix-popover-content-available-height) w-auto overflow-y-auto p-2" data-testid="calendar-date-picker">
        {month}
      </PopoverContent>
    </Popover>
  );
}
