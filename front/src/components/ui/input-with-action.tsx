"use client"

import * as React from "react"
import { ArrowRight } from "lucide-react"

import { cn } from "@/lib/utils"
import { Button } from "@/components/ui/button"
import { useUiMessage } from "@/components/ui/use-ui-message"

interface InputWithActionProps
  extends Omit<React.ComponentProps<"input">, "onSubmit"> {
  onSubmit?: (value: string) => void
  buttonIcon?: React.ReactNode
}

function InputWithAction({
  className,
  onSubmit,
  buttonIcon,
  disabled,
  ...props
}: InputWithActionProps) {
  const t = useUiMessage()
  const inputRef = React.useRef<HTMLInputElement>(null)

  const handleSubmit = () => {
    if (inputRef.current && onSubmit) {
      onSubmit(inputRef.current.value)
    }
  }

  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "Enter" && !disabled) {
      e.preventDefault()
      handleSubmit()
    }
  }

  return (
    <div className="relative w-full">
      <input
        ref={inputRef}
        type="text"
        data-slot="input-with-action"
        disabled={disabled}
        onKeyDown={handleKeyDown}
        className={cn(
          // Base styles - Claude design system
          "flex h-12 w-full min-w-0 rounded-xl border border-input bg-card px-4 pr-14 py-3 text-base text-foreground transition-all outline-none",
          // Placeholder styling
          "placeholder:text-muted-foreground",
          // Selection styling
          "selection:bg-accent selection:text-accent-foreground",
          // Focus state - clay accent ring
          "focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px]",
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
      <Button
        type="button"
        variant="accent"
        size="icon"
        disabled={disabled}
        onClick={handleSubmit}
        className="absolute right-2 top-1/2 -translate-y-1/2 size-8"
        aria-label={t({ id: "common.submit", defaultMessage: "Submit" })}
      >
        {buttonIcon || <ArrowRight className="size-4" />}
      </Button>
    </div>
  )
}

export { InputWithAction }
export type { InputWithActionProps }
