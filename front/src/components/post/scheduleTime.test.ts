/**
 * These four helpers decide which instant the composer offers the user and which
 * slots it greys out. Every one of them operates in LOCAL wall-clock time, so the
 * fixtures are built with the local-time `Date` constructor and asserted with
 * local getters — that keeps the file honest in any process timezone rather than
 * silently encoding UTC.
 *
 * The load-bearing property is `nextValidSlot(now) > now` STRICTLY: the backend
 * rejects `scheduled_at <= now`, so a helper that can return `now` turns the
 * composer's own default into a 400.
 */
import { afterEach, describe, expect, test } from "vitest"

import { describeInTz, freezeAt, type FreezeHandle } from "@/test/support/time"

import {
  defaultScheduleSlot,
  isDayPast,
  isHourSlotPast,
  nextValidSlot,
} from "./scheduleTime"

let clock: FreezeHandle | null = null

/** Local wall-clock date — never UTC, because every helper here uses local getters. */
function local(
  year: number,
  month: number,
  day: number,
  hour = 0,
  minute = 0,
  second = 0,
  ms = 0,
): Date {
  return new Date(year, month - 1, day, hour, minute, second, ms)
}

function parts(d: Date) {
  return {
    year: d.getFullYear(),
    month: d.getMonth() + 1,
    day: d.getDate(),
    hour: d.getHours(),
    minute: d.getMinutes(),
    second: d.getSeconds(),
    ms: d.getMilliseconds(),
  }
}

afterEach(() => {
  clock?.restore()
  clock = null
})

describe("nextValidSlot", () => {
  test("rounds a mid-slot instant up to the next 5-minute step, dropping seconds", () => {
    const now = local(2026, 7, 15, 10, 32, 41, 500)

    expect(parts(nextValidSlot(now))).toEqual({
      year: 2026,
      month: 7,
      day: 15,
      hour: 10,
      minute: 35,
      second: 0,
      ms: 0,
    })
  })

  test("an instant already sitting on a step still advances — the result is never equal to now", () => {
    // The backend rejects scheduled_at <= now, so "round up" must mean strictly up.
    const now = local(2026, 7, 15, 10, 30, 0, 0)
    const slot = nextValidSlot(now)

    expect(slot.getTime()).toBeGreaterThan(now.getTime())
    expect(parts(slot)).toMatchObject({ hour: 10, minute: 35, second: 0, ms: 0 })
  })

  test("rolls into the next hour instead of producing minute 60", () => {
    const slot = nextValidSlot(local(2026, 7, 15, 10, 59, 10))

    expect(parts(slot)).toMatchObject({ hour: 11, minute: 0, second: 0 })
  })

  test("rolls across midnight, month and year on New Year's Eve", () => {
    const slot = nextValidSlot(local(2026, 12, 31, 23, 58, 0))

    expect(parts(slot)).toEqual({
      year: 2027,
      month: 1,
      day: 1,
      hour: 0,
      minute: 0,
      second: 0,
      ms: 0,
    })
  })

  test("with no argument it reads the current clock, so a frozen test clock drives it", () => {
    clock = freezeAt(local(2026, 7, 15, 10, 32, 41, 500))

    expect(parts(nextValidSlot())).toMatchObject({ hour: 10, minute: 35, second: 0, ms: 0 })
  })

  test("every minute of an hour lands strictly ahead and on a 5-minute boundary", () => {
    for (let minute = 0; minute < 60; minute++) {
      const now = local(2026, 7, 15, 10, minute, 33)
      const slot = nextValidSlot(now)

      expect(slot.getTime()).toBeGreaterThan(now.getTime())
      expect(slot.getMinutes() % 5).toBe(0)
    }
  })
})

describe("defaultScheduleSlot", () => {
  test("seeds one hour out on the same minute, with seconds and ms dropped", () => {
    expect(parts(defaultScheduleSlot(local(2026, 7, 15, 10, 32, 41, 500)))).toEqual({
      year: 2026,
      month: 7,
      day: 15,
      hour: 11,
      minute: 32,
      second: 0,
      ms: 0,
    })
  })

  test("crosses midnight into the next calendar day", () => {
    expect(parts(defaultScheduleSlot(local(2026, 7, 15, 23, 40)))).toMatchObject({
      day: 16,
      hour: 0,
      minute: 40,
    })
  })

  test("stays strictly in the future for every hour of the day", () => {
    for (let hour = 0; hour < 24; hour++) {
      const now = local(2026, 7, 15, hour, 40, 20)
      expect(defaultScheduleSlot(now).getTime()).toBeGreaterThan(now.getTime())
    }
  })
})

/**
 * Run with: TZ=Europe/Kyiv npx vitest run src/components/post/scheduleTime.test.ts
 * Skipped elsewhere rather than asserting a UTC result under a Kyiv heading.
 */
describeInTz("Europe/Kyiv")("defaultScheduleSlot across a DST spring-forward", () => {
  test("still returns an instant strictly after now when the wall clock skips an hour", () => {
    // 2026-03-29 is Kyiv's spring-forward Sunday: 03:00 local jumps to 04:00, so
    // 02:30 + 1h names a wall-clock time that does not exist. The contract is the
    // instant ordering, not the hour digit.
    const now = local(2026, 3, 29, 2, 30, 15)

    expect(defaultScheduleSlot(now).getTime()).toBeGreaterThan(now.getTime())
  })
})

describe("isHourSlotPast", () => {
  test("a slot that started 59 minutes ago is still bookable", () => {
    const now = local(2026, 7, 15, 10, 30)
    expect(isHourSlotPast(local(2026, 7, 15, 9, 31), now)).toBe(false)
  })

  test("a slot that started exactly 60 minutes ago has fully elapsed", () => {
    // The comparison is `<=`; an off-by-one to `<` would offer a slot whose whole
    // hour is gone.
    const now = local(2026, 7, 15, 10, 30)
    expect(isHourSlotPast(local(2026, 7, 15, 9, 30), now)).toBe(true)
  })

  test("a future slot is never past", () => {
    const now = local(2026, 7, 15, 10, 30)
    expect(isHourSlotPast(local(2026, 7, 15, 11, 0), now)).toBe(false)
  })
})

describe("isDayPast", () => {
  test("yesterday is past even at 23:59", () => {
    expect(isDayPast(local(2026, 7, 14, 23, 59), local(2026, 7, 15, 10, 30))).toBe(true)
  })

  test("midnight today is not past — the whole current day stays selectable", () => {
    expect(isDayPast(local(2026, 7, 15, 0, 0), local(2026, 7, 15, 10, 30))).toBe(false)
  })

  test("tomorrow is not past", () => {
    expect(isDayPast(local(2026, 7, 16, 0, 0), local(2026, 7, 15, 10, 30))).toBe(false)
  })
})
