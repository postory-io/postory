"use client"

import { Calendar1, CalendarDays, CalendarRange, ChevronDown, LayoutGrid } from "lucide-react"
import { useIntl, type IntlShape } from "react-intl"
import { cn } from "@/lib/utils"
import { DISPLAY_SLOT_CLASS, ROW_BOX_CLASS, rowSegmentClass } from "./controlsRow"
import type { CalendarView } from "./viewTypes"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"

const VIEW_OPTIONS: { value: CalendarView; icon: typeof CalendarDays }[] = [
  { value: "day", icon: Calendar1 },
  { value: "week", icon: CalendarRange },
  { value: "month", icon: CalendarDays },
]

/** A view's name in the app locale. */
function viewLabel(intl: IntlShape, view: CalendarView): string {
  switch (view) {
    case "week":
      return intl.formatMessage({ id: "calendar.view_switcher.week", defaultMessage: "Week" })
    case "month":
      return intl.formatMessage({ id: "calendar.view_switcher.month", defaultMessage: "Month" })
    default:
      return intl.formatMessage({ id: "calendar.view_switcher.day", defaultMessage: "Day" })
  }
}

type ViewOptionOverrides = Partial<Record<CalendarView, { label?: string; icon?: typeof CalendarDays }>>

/**
 * Resolve the ordered, override-applied list of view options. When `views` is
 * provided, its order is honored (not the fixed VIEW_OPTIONS order).
 */
function resolveViewOptions(intl: IntlShape, views?: CalendarView[], optionOverrides?: ViewOptionOverrides) {
  const baseOptions = views
    ? views
        .map((v) => VIEW_OPTIONS.find((o) => o.value === v))
        .filter((o): o is (typeof VIEW_OPTIONS)[number] => Boolean(o))
    : VIEW_OPTIONS
  return baseOptions.map((o) => {
    const override = optionOverrides?.[o.value]
    return {
      ...o,
      label: override?.label ?? viewLabel(intl, o.value),
      icon: override?.icon ?? o.icon,
    }
  })
}

interface ViewSwitcherProps {
  view: CalendarView
  onViewChange: (view: CalendarView) => void
  views?: CalendarView[]
  optionOverrides?: ViewOptionOverrides
  optionBadges?: Partial<Record<CalendarView, number>>
  /** 'tabs' (default) shows the segmented control. 'dropdown' renders a single trigger + menu
   *  for a row out of room (the calendar's row on a phone). */
  variant?: 'tabs' | 'dropdown'
  /** Dropdown only: the trigger shows its icon and chevron alone (a bar too narrow for the
   *  label, which it shows otherwise, with no icon); the label stays its accessible name. */
  iconOnly?: boolean
  /** Tabs only: the Calendar page line's display slot (`DISPLAY_SLOT_CLASS`), the segments sharing it. */
  slot?: boolean
}

export function ViewSwitcher({
  view,
  onViewChange,
  views,
  optionOverrides,
  optionBadges,
  variant = 'tabs',
  iconOnly = false,
  slot = false,
}: ViewSwitcherProps) {
  const intl = useIntl()
  const options = resolveViewOptions(intl, views, optionOverrides)
  // A view the switcher does not offer (a deep-linked day) is an explicit absent state: a neutral
  // "Views" trigger and no item marked active — never options[0] posing as it.
  const current = options.find((o) => o.value === view) ?? {
    label: intl.formatMessage({ id: "calendar.view_switcher.views", defaultMessage: "Views" }),
    icon: LayoutGrid,
  }

  if (variant === 'dropdown') {
    const CurrentIcon = current.icon
    return (
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            data-testid="calendar-view-switcher"
            aria-label={iconOnly ? current.label : undefined}
            className={cn(
              ROW_BOX_CLASS,
              "tap-target min-w-0 text-foreground transition-colors hover:bg-muted/50",
              iconOnly ? "gap-1 px-2" : "gap-1.5 px-2.5",
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
            )}
          >
            {/* Its word alone; its icon only once the word does not fit. */}
            {iconOnly ? <CurrentIcon className="size-3.5" /> : <span className="truncate">{current.label}</span>}
            <ChevronDown className="size-3 opacity-60" />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="w-36">
          {options.map((option) => {
            const Icon = option.icon
            const isActive = view === option.value
            const badge = optionBadges?.[option.value]
            return (
              <DropdownMenuItem
                key={option.value}
                onClick={() => onViewChange(option.value)}
                aria-current={isActive ? "true" : undefined}
                className={cn(isActive && "bg-muted")}
              >
                <Icon className="size-3.5 mr-2 shrink-0" />
                <span className="truncate">{option.label}</span>
                {badge !== undefined && badge > 0 && (
                  <span
                    className={cn(
                      "ml-auto inline-flex h-4 min-w-4 items-center justify-center px-1 text-[11px]",
                      "bg-muted-foreground/20 text-muted-foreground"
                    )}
                  >
                    {badge}
                  </span>
                )}
              </DropdownMenuItem>
            )
          })}
        </DropdownMenuContent>
      </DropdownMenu>
    )
  }

  // Default: a segmented control, Day | Week | Month — words alone, the open one filled.
  return (
    <div
      role="group"
      aria-label={intl.formatMessage({ id: "calendar.view_switcher.views", defaultMessage: "Views" })}
      data-testid="calendar-view-switcher"
      className={cn(ROW_BOX_CLASS, "gap-0.5 p-0.5", slot && DISPLAY_SLOT_CLASS)}
    >
      {options.map((option) => {
        const isActive = view === option.value
        const badge = optionBadges?.[option.value]
        return (
          <button
            key={option.value}
            type="button"
            aria-pressed={isActive}
            onClick={isActive ? undefined : () => onViewChange(option.value)}
            className={cn(rowSegmentClass(isActive), slot && "flex-1 px-0")}
          >
            {option.label}
            {badge !== undefined && badge > 0 && (
              <span className="inline-flex h-4 min-w-4 items-center justify-center bg-muted-foreground/20 px-1 text-[11px] text-muted-foreground">
                {badge}
              </span>
            )}
          </button>
        )
      })}
    </div>
  )
}
