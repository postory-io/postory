import * as React from "react"
import { Slot } from "@radix-ui/react-slot"
import { cva, type VariantProps } from "class-variance-authority"

import { ACCENT_BUTTON_CLASS, UPGRADE_BUTTON_CLASS } from "./visual-recipes"

import { cn } from "@/lib/utils"

const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 whitespace-nowrap text-sm font-medium transition-all disabled:pointer-events-none disabled:opacity-50 [&_svg]:pointer-events-none [&_svg:not([class*='size-'])]:size-4 shrink-0 [&_svg]:shrink-0 outline-none focus-visible:ring-ring/50 focus-visible:ring-[3px] aria-invalid:ring-destructive/20 dark:aria-invalid:ring-destructive/40 aria-invalid:border-destructive cursor-pointer",
  {
    variants: {
      variant: {
        default:
          "bg-primary text-primary-foreground rounded-lg shadow-xs hover:bg-primary/90 active:bg-primary/80",
        // The same red as `danger` (dark mode too): a destructive button reads one way everywhere.
        destructive:
          "bg-danger text-danger-foreground rounded-lg hover:bg-danger/90 focus-visible:ring-danger/20 dark:focus-visible:ring-danger/40",
        danger:
          "bg-danger text-danger-foreground rounded-lg hover:bg-danger/90 focus-visible:ring-danger/20 dark:focus-visible:ring-danger/40",
        outline:
          "border border-input bg-card text-foreground rounded-lg shadow-xs hover:bg-muted active:bg-background-tertiary",
        secondary:
          "bg-secondary text-secondary-foreground rounded-lg hover:bg-secondary/80 active:bg-secondary/70",
        ghost:
          "text-foreground hover:bg-muted active:bg-background-tertiary rounded-lg",
        link: "text-foreground underline-offset-4 hover:underline",
        accent: ACCENT_BUTTON_CLASS,
        upgrade: UPGRADE_BUTTON_CLASS,
        interactive:
          "bg-interactive text-interactive-foreground rounded-lg hover:bg-interactive/90 active:bg-interactive/80",
        pill:
          "border border-border bg-muted text-foreground rounded-full hover:bg-secondary active:bg-background-tertiary",
      },
      size: {
        default: "h-10 px-5 py-2 has-[>svg]:px-4",
        xs: "h-6 gap-1 rounded-md px-2.5 text-xs has-[>svg]:px-2 [&_svg:not([class*='size-'])]:size-3",
        sm: "h-8 gap-1.5 px-3.5 text-[13px] has-[>svg]:px-3",
        lg: "h-12 px-7 text-[15px] has-[>svg]:px-6",
        icon: "size-10 rounded-lg",
        "icon-xs": "size-6 rounded-lg [&_svg:not([class*='size-'])]:size-3",
        "icon-sm": "size-8 rounded-lg",
        "icon-lg": "size-12 rounded-lg",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  }
)

function Button({
  className,
  variant = "default",
  size = "default",
  asChild = false,
  ...props
}: React.ComponentProps<"button"> &
  VariantProps<typeof buttonVariants> & {
    asChild?: boolean
  }) {
  const Comp = asChild ? Slot : "button"

  return (
    <Comp
      data-slot="button"
      data-variant={variant}
      data-size={size}
      className={cn(buttonVariants({ variant, size, className }))}
      {...props}
    />
  )
}

export { Button, buttonVariants }
