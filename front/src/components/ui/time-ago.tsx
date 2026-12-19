"use client"

import { useContext } from "react"
import { createIntl, IntlContext, type IntlShape } from "react-intl"

import { Tooltip, TooltipTrigger, TooltipContent } from "@/components/ui/tooltip"
import { elapsed, MINUTE_MS } from "@/lib/elapsed"

interface TimeAgoProps {
  date: string
  className?: string
}

/** Outside an IntlProvider (a bare test render) it reads as it always did: English. */
const EN = createIntl({ locale: "en", defaultLocale: "en", messages: {}, onError: () => {} })

/** English keeps the US form whatever the browser; any other language its own. */
function dateLocale(intl: IntlShape): string {
  return isEnglish(intl) ? "en-US" : intl.locale
}

/** The 12-hour clock ("8:45 PM") is English's; the other languages read 20:45. */
function isEnglish(intl: IntlShape): boolean {
  return intl.locale.startsWith("en")
}

function formatLabel(date: Date, intl: IntlShape): string {
  const now = new Date()
  const diff = now.getTime() - date.getTime()
  // The app's one rounding (`elapsed`), so Home's compact ages agree with this.
  const { amount: count, unit } = elapsed(diff)

  // A scheduled time. Without this branch every future timestamp fell through
  // to "now", which is silently wrong for anything that says "next run".
  if (diff <= -MINUTE_MS) {
    if (unit === "minute")
      return intl.formatMessage({ id: "time_ago.in_minutes", defaultMessage: "in {count}m" }, { count })
    if (unit === "hour")
      return intl.formatMessage({ id: "time_ago.in_hours", defaultMessage: "in {count}h" }, { count })
    if (count < 7)
      return intl.formatMessage({ id: "time_ago.in_days", defaultMessage: "in {count}d" }, { count })
    // Further out: the calendar date below.
  } else {
    if (diff < MINUTE_MS) return intl.formatMessage({ id: "time_ago.now", defaultMessage: "now" })
    if (unit === "minute")
      return intl.formatMessage({ id: "time_ago.minutes_ago", defaultMessage: "{count}m ago" }, { count })
    if (unit === "hour")
      return intl.formatMessage({ id: "time_ago.hours_ago", defaultMessage: "{count}h ago" }, { count })
    if (count < 7)
      return intl.formatMessage({ id: "time_ago.days_ago", defaultMessage: "{count}d ago" }, { count })
  }

  if (date.getFullYear() === now.getFullYear()) {
    return date.toLocaleDateString(dateLocale(intl), { month: "short", day: "numeric" })
  }
  return date.toLocaleDateString(dateLocale(intl), { month: "short", day: "numeric", year: "numeric" })
}

/** The same short label as `<TimeAgo>`, as text: for a row that cannot hold a tooltip. */
export function formatTimeAgo(date: string, intl: IntlShape): string {
  return formatLabel(new Date(date), intl)
}

/**
 * A clock time ("8:45 PM", es "20:45"): 12-hour in English only, as the full date
 * below. `intl` null (a bare render outside an IntlProvider) reads English.
 */
export function formatClockTime(date: string, intl: IntlShape | null): string {
  const reader = intl ?? EN
  return new Date(date).toLocaleTimeString(dateLocale(reader), {
    hour: "numeric",
    minute: "2-digit",
    hour12: isEnglish(reader),
  })
}

function formatFullDate(date: Date, intl: IntlShape): string {
  return date.toLocaleString(dateLocale(intl), {
    year: "numeric",
    month: "long",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    hour12: isEnglish(intl),
  })
}

export function TimeAgo({ date, className }: TimeAgoProps) {
  const intl = useContext(IntlContext) ?? EN
  const parsed = new Date(date)

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <time dateTime={date} className={className} suppressHydrationWarning>
          {formatLabel(parsed, intl)}
        </time>
      </TooltipTrigger>
      <TooltipContent>{formatFullDate(parsed, intl)}</TooltipContent>
    </Tooltip>
  )
}
