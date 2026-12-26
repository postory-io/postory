"use client"

import * as React from "react"

import { useToastReserve } from "@/components/chat/useToastReserve"

/** The ticked files' actions, at the bottom of the screen while the page scrolls: toasts and the failed-posts pill rise above it. */
export function LibrarySelectionBar({ children }: { children: React.ReactNode }) {
  const ref = React.useRef<HTMLDivElement>(null)
  useToastReserve(ref)
  return (
    <div ref={ref} data-testid="library-selection-bar"
      className="sticky bottom-0 z-30 -mx-4 -mb-6 flex items-center gap-2 border-t border-line2 bg-background px-4 pt-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] sm:flex-wrap md:-ml-[var(--side-panel-inset,1rem)] md:pl-[var(--side-panel-inset,1rem)]">
      {children}
    </div>
  )
}
