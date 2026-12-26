"use client"

import { useState } from "react"
import { CalendarSearch, ChevronDown, X } from "lucide-react"
import { format, parseISO, subDays } from "date-fns"
import type { DateRange } from "react-day-picker"
import { useDayPickerLocale } from "@/lib/useDayPickerLocale"
import { useIntl } from "react-intl"
import { Calendar } from "@/components/ui/calendar"
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover"
import {
  Drawer,
  DrawerContent,
  DrawerHeader,
  DrawerTitle,
} from "@/components/ui/drawer"
import { ROW_BOX_CLASS } from "@/components/calendar/controlsRow"
import { useIsMobile } from "@/hooks/useIsMobile"
import { cn } from "@/lib/utils"
import { Hint } from "@/components/ui/tooltip"

interface PostsDateFilterProps {
  /** Applied start day as `yyyy-MM-dd`, or null when no filter is active. */
  from: string | null
  /** Applied end day as `yyyy-MM-dd`, or null. */
  to: string | null
  /** Commit a new range (both null clears the filter). */
  onChange: (from: string | null, to: string | null) => void
  /** A row out of room: the trigger shows its icon alone (and the clear, while applied), the
   *  range in its name and tooltip. */
  compact?: boolean
}

/**
 * Filter posts by creation date — presets (All time / Today / Yesterday) plus a
 * custom range calendar. Renders as a Popover on desktop and a Drawer on mobile.
 *
 * The selection lives in local `pending` state so the calendar highlights
 * instantly, and the (heavy) filter is only pushed to the parent — triggering
 * the grid refetch/re-render — once the popover CLOSES, deferred just past the
 * close animation so it never stutters the close.
 */
export function PostsDateFilter({ from, to, onChange, compact = false }: PostsDateFilterProps) {
  const intl = useIntl()
  const calendarLocale = useDayPickerLocale()
  const isMobile = useIsMobile()
  const [open, setOpen] = useState(false)
  const [pendingFrom, setPendingFrom] = useState<string | null>(from)
  const [pendingTo, setPendingTo] = useState<string | null>(to)

  // Re-sync the pending selection when the applied filter changes externally
  // (e.g. "Clear filters" from the empty state). Adjusts state during render
  // instead of in an effect — mirrors PostsSearchInput's prevValue pattern.
  const [prevApplied, setPrevApplied] = useState(`${from ?? ""}|${to ?? ""}`)
  const appliedKey = `${from ?? ""}|${to ?? ""}`
  if (appliedKey !== prevApplied) {
    setPrevApplied(appliedKey)
    setPendingFrom(from)
    setPendingTo(to)
  }

  const today = format(new Date(), "yyyy-MM-dd")
  const yesterday = format(subDays(new Date(), 1), "yyyy-MM-dd")

  // Let the close animation finish before the heavy refetch/re-render runs.
  const applyDelay = isMobile ? 320 : 180

  const hasFilter = Boolean(from)
  const isSingleDay = Boolean(from) && (from === to || !to)
  const pendingSingleDay = Boolean(pendingFrom) && (pendingFrom === pendingTo || !pendingTo)
  const activePreset =
    !pendingFrom && !pendingTo
      ? "all"
      : pendingSingleDay && pendingFrom === today
        ? "today"
        : pendingSingleDay && pendingFrom === yesterday
          ? "yesterday"
          : null

  const todayLabel = intl.formatMessage({ id: "posts.date_filter.today", defaultMessage: "Today" })
  const yesterdayLabel = intl.formatMessage({ id: "posts.date_filter.yesterday", defaultMessage: "Yesterday" })
  const filterLabel = intl.formatMessage({ id: "posts.date_filter.label", defaultMessage: "Filter by date" })
  const dateLabel = intl.formatMessage({ id: "posts.date_filter.trigger", defaultMessage: "Date" })
  const clearLabel = intl.formatMessage({ id: "posts.date_filter.clear", defaultMessage: "Clear date filter" })
  // Short day label in the app locale ("Oct 29" in en, "29 oct" in es).
  const shortDay = (day: string) => intl.formatDate(parseISO(day), { month: "short", day: "numeric" })

  const triggerLabel = (() => {
    if (!from) return null
    if (isSingleDay) {
      if (from === today) return todayLabel
      if (from === yesterday) return yesterdayLabel
      return shortDay(from)
    }
    return `${shortDay(from)} – ${shortDay(to as string)}`
  })()

  const selected: DateRange | undefined = pendingFrom
    ? { from: parseISO(pendingFrom), to: pendingTo ? parseISO(pendingTo) : undefined }
    : undefined

  // Push the pending selection to the parent only if it actually changed, and
  // only after the close animation so the grid work doesn't stutter the close.
  const applyAfterClose = (nextFrom: string | null, nextTo: string | null) => {
    if (nextFrom !== from || nextTo !== to) {
      window.setTimeout(() => onChange(nextFrom, nextTo), applyDelay)
    }
  }

  const handleRange = (range: DateRange | undefined) => {
    const nextFrom = range?.from ? format(range.from, "yyyy-MM-dd") : null
    const nextTo = range?.to ? format(range.to, "yyyy-MM-dd") : null
    setPendingFrom(nextFrom)
    setPendingTo(nextTo)
    // With resetOnSelect the first click sets the start ({from, to: undefined})
    // and keeps the popover open. The SECOND click completes the range and
    // applies — including clicking the SAME day twice, which filters that single
    // day (from === to).
    if (nextFrom && nextTo) {
      setOpen(false)
      applyAfterClose(nextFrom, nextTo)
    }
  }

  const setPreset = (preset: "all" | "today" | "yesterday") => {
    const nextFrom = preset === "all" ? null : preset === "today" ? today : yesterday
    const nextTo = nextFrom
    setPendingFrom(nextFrom)
    setPendingTo(nextTo)
    setOpen(false)
    applyAfterClose(nextFrom, nextTo)
  }

  // Apply the pending selection whenever the popover/drawer is dismissed
  // (outside click / Escape / swipe), so a single picked day still takes effect.
  const handleOpenChange = (next: boolean) => {
    setOpen(next)
    // Dismissing after picking only a start (no end yet) filters that single day
    // — coerce the missing end to the start so it isn't read as "that day onward".
    if (!next) applyAfterClose(pendingFrom, pendingTo ?? pendingFrom)
  }

  const content = (
    <div className="flex flex-col">
      <div className="flex flex-col">
        {(
          [
            ["all", intl.formatMessage({ id: "posts.date_filter.all_time", defaultMessage: "All time" })],
            ["today", todayLabel],
            ["yesterday", yesterdayLabel],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            onClick={() => setPreset(key)}
            className={cn(
              "flex items-center rounded-md px-3 py-2 text-left text-sm transition-colors hover:bg-muted pointer-coarse:min-h-11",
              activePreset === key && "bg-muted font-medium"
            )}
          >
            {label}
          </button>
        ))}
      </div>
      <div className="my-1 h-px bg-border" />
      <Calendar
        mode="range"
        selected={selected}
        onSelect={handleRange}
        defaultMonth={selected?.from ?? new Date()}
        numberOfMonths={1}
        weekStartsOn={1}
        // Month caption, weekday names and nav labels follow the app locale
        // (react-day-picker defaults to en-US).
        locale={calendarLocale}
        // Each fresh click starts a new range ({from, to: undefined}) instead of
        // mutating an already-complete range. Without this, reopening with an
        // applied range made a single click snap into a new complete range and
        // auto-apply after ONE click — see handleRange for the two-click flow.
        resetOnSelect
      />
    </div>
  )

  // The clear affordance lives INSIDE the filter pill — a span (not a nested
  // <button>, since the pill itself is the popover/drawer trigger) that stops the
  // click from opening the picker and clears the filter in one tap.
  const clearIcon = (
    <span
      role="button"
      tabIndex={0}
      aria-label={clearLabel}
      onPointerDown={(e) => e.stopPropagation()}
      onClick={(e) => {
        e.preventDefault()
        e.stopPropagation()
        onChange(null, null)
      }}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault()
          e.stopPropagation()
          onChange(null, null)
        }
      }}
      className="-mr-1 ml-0.5 inline-flex items-center justify-center rounded-sm p-0.5 text-muted-foreground transition-colors hover:bg-foreground/10 hover:text-foreground"
    >
      <X className="size-3.5" />
    </span>
  )

  const appliedLabel = compact && triggerLabel ? `${filterLabel}: ${triggerLabel}` : filterLabel
  // Out of room the pill is its icon alone: the hint says what it filters by.
  const hint = compact ? appliedLabel : null
  // The Calendar page row's look (`controlsRow`, as its Tags filter): a bordered 36px box, "Date ▾",
  // the applied range in its place (and a clear), the icon alone when the row is out of room.
  const triggerClass = cn(
    ROW_BOX_CLASS,
    "tap-target gap-1.5 px-2.5 transition-colors hover:bg-muted/50 hover:text-foreground",
    "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
    hasFilter ? "bg-muted text-foreground" : "text-foreground-tertiary",
  )
  const triggerBody = (
    <>
      <CalendarSearch className={cn("size-3.5", hasFilter && "text-spot-text")} aria-hidden />
      {!compact && <span>{triggerLabel ?? dateLabel}</span>}
      {hasFilter ? clearIcon : !compact && <ChevronDown className="size-3 opacity-60" aria-hidden />}
    </>
  )
  const triggerButton = (
    <button type="button" data-testid="posts-date-filter" className={triggerClass} aria-label={appliedLabel}>
      {triggerBody}
    </button>
  )

  if (isMobile) {
    return (
      <div className="flex items-center">
        <Hint content={hint}>
          <button
            type="button"
            data-testid="posts-date-filter"
            onClick={() => setOpen(true)}
            className={triggerClass}
            aria-label={appliedLabel}
          >
            {triggerBody}
          </button>
        </Hint>
        <Drawer open={open} onOpenChange={handleOpenChange}>
          <DrawerContent className="pb-8">
            <DrawerHeader>
              <DrawerTitle>{filterLabel}</DrawerTitle>
            </DrawerHeader>
            <div className="flex justify-center px-4 pt-2">{content}</div>
          </DrawerContent>
        </Drawer>
      </div>
    )
  }

  return (
    <Popover open={open} onOpenChange={handleOpenChange}>
      <Hint content={hint}>
        <PopoverTrigger asChild>{triggerButton}</PopoverTrigger>
      </Hint>
      <PopoverContent align="end" className="max-h-(--radix-popover-content-available-height) w-auto overflow-y-auto p-2">
        {content}
      </PopoverContent>
    </Popover>
  )
}
