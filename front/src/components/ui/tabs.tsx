"use client"

import * as React from "react"
import * as TabsPrimitive from "@radix-ui/react-tabs"
import { cva, type VariantProps } from "class-variance-authority"

import { cn } from "@/lib/utils"

function Tabs({
  className,
  orientation = "horizontal",
  ...props
}: React.ComponentProps<typeof TabsPrimitive.Root>) {
  return (
    <TabsPrimitive.Root
      data-slot="tabs"
      data-orientation={orientation}
      orientation={orientation}
      className={cn(
        "group/tabs flex gap-2 data-[orientation=horizontal]:flex-col",
        className
      )}
      {...props}
    />
  )
}

const tabsListVariants = cva(
  "group/tabs-list inline-flex w-full sm:w-fit items-center justify-center text-foreground-tertiary group-data-[orientation=vertical]/tabs:h-fit group-data-[orientation=vertical]/tabs:flex-col overflow-x-auto",
  {
    variants: {
      variant: {
        default: "rounded-full bg-mass/70 p-1 gap-0.5 group-data-[orientation=horizontal]/tabs:h-10 group-data-[orientation=horizontal]/tabs:pointer-coarse:h-11",
        line: "gap-1 bg-transparent border-b border-line2",
        // overflow-y-hidden: a 28px trigger in the 32px list overflows its 26px content box by a pixel, and
        // overflow-x-auto would turn that into a vertical scrollbar; it still fits the padding box, so nothing clips.
        outline: "rounded-full border border-line2 bg-transparent p-0.5 gap-0.5 overflow-y-hidden group-data-[orientation=horizontal]/tabs:h-8 group-data-[orientation=horizontal]/tabs:pointer-coarse:h-10",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  }
)

function TabsList({
  className,
  variant = "default",
  ...props
}: React.ComponentProps<typeof TabsPrimitive.List> &
  VariantProps<typeof tabsListVariants>) {
  return (
    <TabsPrimitive.List
      data-slot="tabs-list"
      data-variant={variant}
      className={cn(tabsListVariants({ variant }), className)}
      {...props}
    />
  )
}

function TabsTrigger({
  className,
  ...props
}: React.ComponentProps<typeof TabsPrimitive.Trigger>) {
  return (
    <TabsPrimitive.Trigger
      data-slot="tabs-trigger"
      className={cn(
        // Base styles
        "relative inline-flex flex-1 sm:flex-initial items-center justify-center gap-1.5 px-4 py-1.5 text-sm font-medium whitespace-nowrap transition-all duration-200 cursor-pointer",
        // Under a finger a tab is as tall as its strip
        "group-data-[variant=default]/tabs-list:pointer-coarse:self-stretch group-data-[variant=outline]/tabs-list:pointer-coarse:self-stretch",
        // Focus styles
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2",
        // Disabled styles
        "disabled:pointer-events-none disabled:opacity-50",
        // Default pill variant styles - unselected
        "group-data-[variant=default]/tabs-list:rounded-full group-data-[variant=default]/tabs-list:text-foreground-tertiary group-data-[variant=default]/tabs-list:hover:text-foreground",
        // Default pill variant styles - selected
        "group-data-[variant=default]/tabs-list:data-[state=active]:bg-card group-data-[variant=default]/tabs-list:data-[state=active]:text-foreground group-data-[variant=default]/tabs-list:data-[state=active]:shadow-card",
        // Line variant styles - unselected
        "group-data-[variant=line]/tabs-list:text-foreground-tertiary group-data-[variant=line]/tabs-list:hover:text-foreground group-data-[variant=line]/tabs-list:rounded-md",
        // Outline variant styles - unselected (matches the calendar controls row)
        "group-data-[variant=outline]/tabs-list:rounded-full group-data-[variant=outline]/tabs-list:text-foreground-tertiary group-data-[variant=outline]/tabs-list:hover:text-foreground group-data-[variant=outline]/tabs-list:hover:bg-muted/50",
        // Outline variant styles - selected
        "group-data-[variant=outline]/tabs-list:data-[state=active]:bg-muted group-data-[variant=outline]/tabs-list:data-[state=active]:text-foreground group-data-[variant=outline]/tabs-list:data-[state=active]:hover:bg-muted",
        // Line variant styles - selected (underline)
        "group-data-[variant=line]/tabs-list:after:absolute group-data-[variant=line]/tabs-list:after:bottom-0 group-data-[variant=line]/tabs-list:after:left-0 group-data-[variant=line]/tabs-list:after:right-0 group-data-[variant=line]/tabs-list:after:h-0.5 group-data-[variant=line]/tabs-list:after:bg-spot-text group-data-[variant=line]/tabs-list:after:scale-x-0 group-data-[variant=line]/tabs-list:after:transition-transform group-data-[variant=line]/tabs-list:data-[state=active]:after:scale-x-100 group-data-[variant=line]/tabs-list:data-[state=active]:text-foreground",
        // Vertical orientation
        "group-data-[orientation=vertical]/tabs:w-full group-data-[orientation=vertical]/tabs:justify-start",
        // Icon support
        "[&_svg]:pointer-events-none [&_svg]:shrink-0 [&_svg:not([class*='size-'])]:size-4",
        className
      )}
      {...props}
    />
  )
}

function TabsContent({
  className,
  ...props
}: React.ComponentProps<typeof TabsPrimitive.Content>) {
  return (
    <TabsPrimitive.Content
      data-slot="tabs-content"
      className={cn("flex-1 outline-none mt-2", className)}
      {...props}
    />
  )
}

export { Tabs, TabsList, TabsTrigger, TabsContent, tabsListVariants }
