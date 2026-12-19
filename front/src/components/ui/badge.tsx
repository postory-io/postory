import * as React from "react"
import { Slot } from "@radix-ui/react-slot"
import { cva, type VariantProps } from "class-variance-authority"

import { cn } from "@/lib/utils"

// A rounded sentence-case pill. `run` / `wait` / `block` are the status
// variants: a tinted rule and text in the status colour.
const badgeVariants = cva(
  "inline-flex items-center justify-center rounded-full border border-transparent px-2.5 py-0.5 text-xs font-medium leading-[1.5] w-fit whitespace-nowrap shrink-0 [&>svg]:size-3 gap-1 [&>svg]:pointer-events-none focus-visible:border-ring focus-visible:ring-ring/50 focus-visible:ring-[3px] transition-[color,box-shadow] overflow-hidden",
  {
    variants: {
      variant: {
        default:
          "bg-panel text-dim border-line2",
        secondary:
          "bg-mass text-foreground-secondary border-transparent",
        accent:
          "bg-accent text-accent-foreground border-accent [a&]:hover:bg-brand",
        destructive:
          "bg-destructive text-white border-destructive [a&]:hover:bg-destructive/90",
        outline:
          "bg-transparent border-line2 text-foreground [a&]:hover:bg-spot-text/5 [a&]:hover:text-spot-text",
        ghost:
          "bg-transparent text-dim [a&]:hover:text-spot-text",
        run:
          "bg-run/10 border-run/40 text-[color-mix(in_srgb,var(--run)_78%,var(--ink))]",
        wait:
          "bg-wait/10 border-wait/40 text-[color-mix(in_srgb,var(--wait)_70%,var(--ink))]",
        block:
          "bg-block/10 border-block/40 text-[color-mix(in_srgb,var(--block)_82%,var(--ink))]",
      },
      size: {
        default: "px-2.5 py-0.5 text-xs",
        sm: "px-2 py-px text-[11px]",
        lg: "px-3 py-1 text-[13px]",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  }
)

function Badge({
  className,
  variant = "default",
  size,
  asChild = false,
  ...props
}: React.ComponentProps<"span"> &
  VariantProps<typeof badgeVariants> & { asChild?: boolean }) {
  const Comp = asChild ? Slot : "span"

  return (
    <Comp
      data-slot="badge"
      data-variant={variant}
      className={cn(badgeVariants({ variant, size }), className)}
      {...props}
    />
  )
}

export { Badge, badgeVariants }
