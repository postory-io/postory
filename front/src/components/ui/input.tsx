import * as React from "react"

import { cn } from "@/lib/utils"

function Input({ className, type, ...props }: React.ComponentProps<"input">) {
  return (
    <input
      type={type}
      data-slot="input"
      className={cn(
        // Base styles - Claude design system
        "flex h-10 w-full min-w-0 rounded-lg border border-input bg-card px-4 py-2 text-base text-foreground transition-all outline-none",
        // Placeholder styling
        "placeholder:text-muted-foreground",
        // File input styling
        "file:border-0 file:bg-transparent file:text-sm file:font-medium file:text-foreground",
        // Selection styling
        "selection:bg-accent selection:text-accent-foreground",
        // Focus state - the clay rule (consistent with Textarea and Select)
        "focus-visible:border-spot-text focus-visible:ring-[3px] focus-visible:ring-spot-text/15",
        // Invalid state
        "aria-invalid:ring-destructive/20 aria-invalid:border-destructive",
        // Disabled state
        "disabled:cursor-not-allowed disabled:opacity-50 disabled:bg-muted",
        // Responsive text size
        "md:text-sm",
        className
      )}
      {...props}
    />
  )
}

export { Input }
