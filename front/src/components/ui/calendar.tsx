"use client"

import * as React from "react"
import { ChevronLeft, ChevronRight } from "lucide-react"
import { DayPicker } from "react-day-picker"

import { cn } from "@/lib/utils"
import { buttonVariants } from "@/components/ui/button"

export type CalendarProps = React.ComponentProps<typeof DayPicker>

/**
 * shadcn-style calendar wrapping react-day-picker v10. Fully className-driven
 * (no base stylesheet import) using the project's design tokens. Pass-through
 * props let it run in any selection mode — used here in `mode="range"`.
 */
function Calendar({
  className,
  classNames,
  showOutsideDays = true,
  ...props
}: CalendarProps) {
  return (
    <DayPicker
      showOutsideDays={showOutsideDays}
      className={cn("p-2", className)}
      classNames={{
        months: "relative flex flex-col gap-4",
        month: "flex flex-col gap-3",
        month_caption: "flex h-8 items-center justify-center px-8",
        caption_label: "text-sm font-semibold text-foreground",
        nav: "absolute inset-x-0 top-0 flex h-8 items-center justify-between",
        button_previous: cn(
          buttonVariants({ variant: "ghost", size: "icon-sm" }),
          "tap-target text-muted-foreground hover:text-foreground"
        ),
        button_next: cn(
          buttonVariants({ variant: "ghost", size: "icon-sm" }),
          "tap-target text-muted-foreground hover:text-foreground"
        ),
        month_grid: "w-full border-collapse",
        weekdays: "flex",
        weekday: "w-9 pointer-coarse:w-10 text-xs font-medium text-faint",
        week: "mt-1 flex w-full",
        day: "relative size-9 pointer-coarse:size-10 p-0 text-center text-sm focus-within:relative focus-within:z-20",
        day_button: cn(
          buttonVariants({ variant: "ghost", size: "icon-sm" }),
          "size-9 pointer-coarse:size-10 rounded-lg text-sm font-normal tabular-nums aria-selected:opacity-100"
        ),
        // rdp v10 adds these classNames to the day cell. Endpoints get an accent
        // button; the muted band lives on the cell so the range reads as one bar.
        range_start:
          "bg-muted [&>button]:bg-accent [&>button]:text-accent-foreground [&>button]:hover:bg-accent [&>button]:hover:text-accent-foreground",
        range_end:
          "bg-muted [&>button]:bg-accent [&>button]:text-accent-foreground [&>button]:hover:bg-accent [&>button]:hover:text-accent-foreground",
        range_middle:
          "bg-muted [&>button]:bg-transparent [&>button]:text-foreground [&>button]:rounded-lg [&>button]:hover:bg-muted",
        selected:
          "[&>button]:bg-accent [&>button]:text-accent-foreground [&>button]:hover:bg-accent [&>button]:hover:text-accent-foreground",
        // Today's own colour only while it is not the pick: lime on the lime fill read as nothing (dark).
        today: "[&>button]:font-semibold [&:not([data-selected=true])>button]:text-spot-text [&>button]:ring-1 [&>button]:ring-spot-text/50",
        outside: "[&>button]:text-muted-foreground/40",
        disabled: "[&>button]:text-muted-foreground/30 [&>button]:opacity-50",
        hidden: "invisible",
        ...classNames,
      }}
      components={{
        Chevron: ({ orientation, className: chevronClassName }) =>
          orientation === "left" ? (
            <ChevronLeft className={cn("size-4", chevronClassName)} />
          ) : (
            <ChevronRight className={cn("size-4", chevronClassName)} />
          ),
      }}
      {...props}
    />
  )
}
Calendar.displayName = "Calendar"

export { Calendar }
