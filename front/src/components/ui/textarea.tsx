import * as React from "react"

import { cn } from "@/lib/utils"

function Textarea({ className, ...props }: React.ComponentProps<"textarea">) {
  return (
    <textarea
      data-slot="textarea"
      className={cn(
        // Base styles - Claude design system (consistent with Input)
        "flex min-h-24 w-full min-w-0 rounded-lg border border-input bg-card px-4 py-3 text-base text-foreground transition-all outline-none",
        // Placeholder styling
        "placeholder:text-muted-foreground",
        // Selection styling
        "selection:bg-accent selection:text-accent-foreground",
        // Focus state - the clay rule (consistent with Input)
        "focus-visible:border-spot-text focus-visible:ring-[3px] focus-visible:ring-spot-text/15",
        // Invalid state
        "aria-invalid:ring-destructive/20 aria-invalid:border-destructive",
        // Disabled state
        "disabled:cursor-not-allowed disabled:opacity-50 disabled:bg-muted",
        // Resize behavior
        "resize-y",
        // Responsive text size
        "md:text-sm",
        className
      )}
      {...props}
    />
  )
}

export { Textarea }
