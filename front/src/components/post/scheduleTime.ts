import { addHours, isBefore, startOfDay } from "date-fns"

/** Minutes to round up to when seeding a "next valid" schedule time. */
const SLOT_STEP_MINUTES = 5

/**
 * `now` rounded UP to the next {@link SLOT_STEP_MINUTES}-minute increment,
 * guaranteeing a result strictly greater than the current instant. Used as the
 * default seed when the user picks the current (partly-past) slot so the value
 * clears the backend's `scheduled_at must be in the future` check.
 */
export function nextValidSlot(now: Date = new Date()): Date {
  const next = new Date(now)
  next.setSeconds(0, 0)
  const remainder = next.getMinutes() % SLOT_STEP_MINUTES
  // Always advance at least one step so we never land exactly on `now`.
  next.setMinutes(next.getMinutes() + (SLOT_STEP_MINUTES - remainder))
  return next
}

/**
 * Default seed for a freshly-opened scheduler: exactly one hour from now (same
 * minute, seconds dropped). A sensible "schedule it an hour out" starting point
 * instead of right-now.
 */
export function defaultScheduleSlot(now: Date = new Date()): Date {
  const d = new Date(now)
  d.setHours(d.getHours() + 1)
  d.setSeconds(0, 0)
  return d
}

/** True when the one-hour slot starting at `slotStart` has fully elapsed. */
export function isHourSlotPast(slotStart: Date, now: Date = new Date()): boolean {
  return addHours(slotStart, 1) <= now
}

/** True when `day` falls entirely before today (calendar day, local time). */
export function isDayPast(day: Date, now: Date = new Date()): boolean {
  return isBefore(startOfDay(day), startOfDay(now))
}
