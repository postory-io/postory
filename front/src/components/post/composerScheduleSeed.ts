import { format } from "date-fns"
import type { IntlShape } from "react-intl"
import { type AccountSchedule } from "@/components/post/accountSchedule"
import { defaultScheduleSlot, nextValidSlot } from "@/components/post/scheduleTime"

export function getDefaultSchedule(): AccountSchedule {
  // Default a fresh schedule to one hour out — comfortably in the future and a
  // saner starting point than right-now.
  const next = defaultScheduleSlot()
  return { date: format(next, "yyyy-MM-dd"), time: format(next, "HH:mm") }
}

export function isoToSchedule(iso: string): AccountSchedule {
  const d = new Date(iso)
  return { date: format(d, "yyyy-MM-dd"), time: format(d, "HH:mm") }
}

// The "date of event" picker reuses the AccountSchedule {date, time} shape but,
// unlike scheduling, allows past times — an event can have already happened.
export function nowSchedule(): AccountSchedule {
  const now = new Date()
  return { date: format(now, "yyyy-MM-dd"), time: format(now, "HH:mm") }
}

export function formatEventLabel(s: AccountSchedule, intl?: IntlShape): string {
  const d = new Date(`${s.date}T${s.time}:00`)
  if (isNaN(d.getTime())) return `${s.date} ${s.time}`
  if (!intl) return format(d, "MMM d, yyyy 'at' HH:mm")
  return intl.formatMessage(
    { id: "composer.event_label", defaultMessage: "{date} at {time}" },
    {
      date: intl.formatDate(d, { month: "short", day: "numeric", year: "numeric" }),
      time: format(d, "HH:mm"),
    },
  )
}

// Seed a schedule row from a slot-click's predefined time. Clicking "+ post" on
// the current hour seeds HH:00, which is already in the past — bump those up to
// the next valid slot so the row is schedulable instead of a disabled dead-end.
export function seedSchedule(iso: string): AccountSchedule {
  const d = new Date(iso)
  return isoToSchedule(d <= new Date() ? nextValidSlot().toISOString() : iso)
}
