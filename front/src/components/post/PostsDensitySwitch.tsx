"use client"

import { ChevronDown, LayoutGrid, Rows3, type LucideIcon } from "lucide-react"
import { useIntl } from "react-intl"

import { DISPLAY_SLOT_CLASS, ROW_BOX_CLASS, rowSegmentClass } from "@/components/calendar/controlsRow"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { cn } from "@/lib/utils"
import type { PostsDensity } from "./usePostsDensity"

const OPTIONS: { value: PostsDensity; icon: LucideIcon; id: string; defaultMessage: string }[] = [
  { value: "cards", icon: LayoutGrid, id: "posts.density.cards", defaultMessage: "Cards" },
  { value: "compact", icon: Rows3, id: "posts.density.compact", defaultMessage: "Compact" },
]

/**
 * The posts list's Cards | Compact switch, in the Calendar page row's look
 * (`controlsRow`), in the slot Day | Week | Month takes in the calendar and in
 * its form: on the line the words, the open one filled, at the
 * slot's one width (`DISPLAY_SLOT_CLASS`); on a phone the calendar view's
 * dropdown ("Cards ▾"), its icon alone only while the row is tight. Cards are
 * the big editable cards; Compact one line per post, to scan everything day by
 * day.
 */
export function PostsDensitySwitch({ value, onChange, variant = "tabs", iconOnly = false }: {
  value: PostsDensity
  onChange: (v: PostsDensity) => void
  variant?: "tabs" | "dropdown"
  /** Dropdown only: the trigger's icon alone; its label stays the accessible name. */
  iconOnly?: boolean
}) {
  const intl = useIntl()
  const options = OPTIONS.map((o) => ({ ...o, label: intl.formatMessage({ id: o.id, defaultMessage: o.defaultMessage }) }))
  const name = intl.formatMessage({ id: "posts.density.label", defaultMessage: "Post size" })
  if (variant === "dropdown") {
    const current = options.find((o) => o.value === value) ?? options[0]
    const Icon = current.icon
    return (
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            data-testid="posts-density-switch"
            aria-label={`${name}: ${current.label}`}
            className={cn(
              ROW_BOX_CLASS,
              "tap-target min-w-0 text-foreground transition-colors hover:bg-muted/50",
              iconOnly ? "gap-1 px-2" : "gap-1.5 px-2.5",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            )}
          >
            {iconOnly ? <Icon className="size-3.5" aria-hidden /> : <span className="truncate">{current.label}</span>}
            <ChevronDown className="size-3 opacity-60" aria-hidden />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="end" className="w-36">
          {options.map((o) => (
            <DropdownMenuItem
              key={o.value}
              onClick={() => onChange(o.value)}
              aria-current={o.value === value ? "true" : undefined}
              className={cn(o.value === value && "bg-muted")}
            >
              <o.icon className="mr-2 size-3.5 shrink-0" aria-hidden />
              <span className="truncate">{o.label}</span>
            </DropdownMenuItem>
          ))}
        </DropdownMenuContent>
      </DropdownMenu>
    )
  }
  return (
    <div
      role="group"
      aria-label={name}
      data-testid="posts-density-switch"
      className={cn(ROW_BOX_CLASS, "gap-0.5 p-0.5", DISPLAY_SLOT_CLASS)}
    >
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          aria-pressed={o.value === value}
          onClick={o.value === value ? undefined : () => onChange(o.value)}
          className={cn(rowSegmentClass(o.value === value), "flex-1 px-0")}
        >
          {o.label}
        </button>
      ))}
    </div>
  )
}
