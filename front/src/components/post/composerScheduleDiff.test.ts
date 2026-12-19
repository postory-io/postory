/**
 * The plan diff is the last thing between a user's edit and a delivery being
 * re-armed, deleted or refused. Each test here is one of the ways it used to be
 * wrong, stated as the user-visible consequence.
 */
import { describe, expect, test } from "vitest"

import {
  cancelledScheduledPost,
  failedScheduledPost,
  makeScheduledPost,
  publishedScheduledPost,
  publishingScheduledPost,
  remindedScheduledPost,
} from "@/test/factories"
import { backendIso } from "@/test/support/time"
import type { ScheduledPost, ScheduledPostMode } from "@/types/scheduled-post"

import {
  blocksBulkModeChange,
  buildDeliveryPlanDiff,
  isModeEditable,
  isModeWrite,
  isScheduleWrite,
  isSettledDelivery,
  sameScheduleInstant,
  scheduleToIso,
} from "./composerScheduleDiff"

const A = "conn-a"
const B = "conn-b"

/** Local wall-clock pair, plus the ISO the composer would send for it. */
function slot(date: string, time: string) {
  return { schedule: { date, time }, iso: new Date(`${date}T${time}:00`).toISOString() }
}

const NOON = slot("2026-09-01", "12:00")
const LATER = slot("2026-09-01", "18:30")

function rowAt(iso: string, overrides: Partial<ScheduledPost> = {}): ScheduledPost {
  return makeScheduledPost({ socialConnectionId: A, scheduledAt: iso, ...overrides })
}

function diff(
  rows: Record<string, ScheduledPost>,
  selected: string[],
  schedules: Record<string, { date: string; time: string }>,
  mode: ScheduledPostMode | ((id: string) => ScheduledPostMode) = "auto",
) {
  return buildDeliveryPlanDiff({
    selectedIds: selected,
    schedules,
    existingRows: rows,
    modeFor: typeof mode === "function" ? mode : () => mode,
  })
}

describe("sameScheduleInstant", () => {
  test("the backend's wire format and the composer's are the same moment", () => {
    // This is the whole bug: FastAPI sends no milliseconds, `toISOString()` adds
    // ".000Z", and a string compare therefore called every hydrated row edited.
    expect(backendIso(new Date(NOON.iso))).not.toBe(NOON.iso)
    expect(sameScheduleInstant(backendIso(new Date(NOON.iso)), NOON.iso)).toBe(true)
    expect(sameScheduleInstant("2026-09-01T10:00:00+00:00", "2026-09-01T10:00:00.000Z")).toBe(true)
  })

  test("microsecond precision from a stored row is still the same minute", () => {
    expect(sameScheduleInstant("2026-09-01T10:00:00.123456Z", "2026-09-01T10:00:00.000Z")).toBe(true)
  })

  test("a different minute is a different instant", () => {
    expect(sameScheduleInstant("2026-09-01T10:00:00Z", "2026-09-01T10:01:00Z")).toBe(false)
  })

  test("nothing is equal to a missing or unparseable value", () => {
    expect(sameScheduleInstant(null, null)).toBe(false)
    expect(sameScheduleInstant("nonsense", "nonsense")).toBe(false)
  })
})

describe("scheduleToIso", () => {
  test("an incomplete pair yields null instead of throwing on an Invalid Date", () => {
    expect(scheduleToIso({ date: "2026-09-01", time: "" })).toBeNull()
    expect(scheduleToIso({ date: "", time: "12:00" })).toBeNull()
    expect(scheduleToIso(undefined)).toBeNull()
  })
})

describe("isScheduleWrite", () => {
  test("no existing row means the save creates one", () => {
    expect(isScheduleWrite(undefined, NOON.iso)).toBe(true)
  })

  test("an untouched row is not a write, whatever format it arrived in", () => {
    expect(isScheduleWrite({ scheduledAt: backendIso(new Date(NOON.iso)) }, NOON.iso)).toBe(false)
  })

  test("a re-timed row is a write", () => {
    expect(isScheduleWrite({ scheduledAt: backendIso(new Date(NOON.iso)) }, LATER.iso)).toBe(true)
  })

  test("an incomplete time is never a write", () => {
    expect(isScheduleWrite(undefined, null)).toBe(false)
  })
})

describe("status predicates", () => {
  test("published and publishing rows are off-limits to the plan", () => {
    expect(isSettledDelivery("published")).toBe(true)
    expect(isSettledDelivery("publishing")).toBe(true)
    expect(isSettledDelivery("failed")).toBe(false)
    expect(isSettledDelivery("cancelled")).toBe(false)
  })

  test("only pending and failed rows can have their mode rewritten", () => {
    expect(isModeEditable("pending")).toBe(true)
    expect(isModeEditable("failed")).toBe(true)
    expect(isModeEditable("published")).toBe(false)
    expect(isModeEditable("reminded")).toBe(false)
  })

  test("a row being re-armed always carries its mode, editable status or not", () => {
    // A released row revives as `pending` and the backend keeps its OLD mode
    // unless the entry names one: without this the user picks "Remind to post",
    // the row comes back on auto and Postory publishes (and charges) for it.
    const cancelled = cancelledScheduledPost({ mode: "auto" })
    expect(isModeWrite(cancelled, "reminder", false)).toBe(false)
    expect(isModeWrite(cancelled, "reminder", true)).toBe(true)
    expect(isModeWrite(cancelled, "auto", true)).toBe(false)
    expect(isModeWrite(makeScheduledPost({ status: "skipped", mode: "auto" }), "reminder", true)).toBe(true)
    expect(isModeWrite(makeScheduledPost({ status: "pending", mode: "auto" }), "reminder", false)).toBe(true)
  })

  test("terminal rows never veto a bulk mode switch — only live ones do", () => {
    for (const row of [
      publishedScheduledPost(),
      cancelledScheduledPost(),
      makeScheduledPost({ status: "skipped" }),
      failedScheduledPost(),
      makeScheduledPost({ status: "pending" }),
    ]) {
      expect(blocksBulkModeChange(row, "reminder")).toBe(false)
    }
    expect(blocksBulkModeChange(publishingScheduledPost(), "reminder")).toBe(true)
    expect(blocksBulkModeChange(remindedScheduledPost(), "auto")).toBe(true)
  })
})

describe("buildDeliveryPlanDiff", () => {
  test("an untouched plan sends nothing at all", () => {
    const rows = { [A]: rowAt(backendIso(new Date(NOON.iso))) }
    const result = diff(rows, [A], { [A]: NOON.schedule })

    expect(result).toMatchObject({ create: [], update: [], removeIds: [] })
    expect(result.isEmpty).toBe(true)
    expect(result.writeConnectionIds).toEqual([])
  })

  test("a re-timed pending row is one update, and counts as a write", () => {
    const rows = { [A]: rowAt(backendIso(new Date(NOON.iso))) }
    const result = diff(rows, [A], { [A]: LATER.schedule })

    // It carries the read it moves from: a row moved in another tab since is refused.
    expect(result.update).toEqual([{
      scheduledPostId: rows[A].id, scheduledAt: LATER.iso,
      expectScheduledAt: rows[A].scheduledAt, expectStatus: "pending",
    }])
    expect(result.writeConnectionIds).toEqual([A])
  })

  test("a new account is a create carrying the chosen mode", () => {
    const result = diff({}, [B], { [B]: NOON.schedule }, "reminder")

    expect(result.create).toEqual([
      { socialConnectionId: B, scheduledAt: NOON.iso, mode: "reminder" },
    ])
  })

  test("re-timing a PUBLISHED account schedules it again instead of updating history", () => {
    // The API refuses to update or remove a published row; sending one killed
    // the whole save, including another account's new time.
    const rows = {
      [A]: rowAt(backendIso(new Date(NOON.iso)), { status: "published" }),
    }
    const result = diff(rows, [A], { [A]: LATER.schedule })

    expect(result.update).toEqual([])
    expect(result.removeIds).toEqual([])
    expect(result.create).toEqual([
      { socialConnectionId: A, scheduledAt: LATER.iso, mode: "auto" },
    ])
  })

  test("unchecking a published row never removes it — it is history", () => {
    const rows = { [A]: publishedScheduledPost({ socialConnectionId: A }) }
    const result = diff(rows, [], {})

    expect(result.removeIds).toEqual([])
    expect(result.expectRemoved).toEqual([])
    expect(result.keptSettledConnectionIds).toEqual([A])
    expect(result.isEmpty).toBe(true)
  })

  test("a publishing row is never written, even with a different time on screen", () => {
    const rows = {
      [A]: publishingScheduledPost({
        socialConnectionId: A,
        scheduledAt: backendIso(new Date(NOON.iso)),
      }),
    }
    const result = diff(rows, [A], { [A]: LATER.schedule })

    expect(result.isEmpty).toBe(true)
  })

  test("a mode switch on a failed row is sent as an update and re-arms it", () => {
    const rows = {
      [A]: failedScheduledPost("boom", {
        socialConnectionId: A,
        scheduledAt: backendIso(new Date(LATER.iso)),
        mode: "auto",
      }),
    }
    const result = diff(rows, [A], { [A]: LATER.schedule }, "reminder")

    // A mode-only update carries its read too: a row moved or re-armed in another tab since is refused.
    expect(result.update).toEqual([{
      scheduledPostId: rows[A].id, mode: "reminder",
      expectScheduledAt: rows[A].scheduledAt, expectStatus: "failed",
    }])
  })

  test("a mode-only switch on a pending row carries the read it changes", () => {
    const rows = { [A]: rowAt(backendIso(new Date(NOON.iso)), { mode: "auto" }) }
    const result = diff(rows, [A], { [A]: NOON.schedule }, "reminder")

    expect(result.update).toEqual([{
      scheduledPostId: rows[A].id, mode: "reminder",
      expectScheduledAt: rows[A].scheduledAt, expectStatus: "pending",
    }])
  })

  test("a cancelled row keeps its mode until the user re-times it", () => {
    // Sending `mode` alone for a released row would flip its recorded mode for
    // no reason; only a time change revives it, and that is the user's call.
    const rows = {
      [A]: cancelledScheduledPost({
        socialConnectionId: A,
        scheduledAt: backendIso(new Date(LATER.iso)),
        mode: "auto",
      }),
    }
    const result = diff(rows, [A], { [A]: LATER.schedule }, "reminder")

    expect(result.isEmpty).toBe(true)
  })

  test("re-timing a cancelled row revives it with the mode on screen, not its old one", () => {
    // Without the mode, apply_delivery_plan flips the row back to pending and
    // leaves mode='auto': the scheduler publishes it and charges a credit for a
    // delivery the user asked to only be reminded about.
    for (const status of ["cancelled", "skipped"] as const) {
      const rows = {
        [A]: makeScheduledPost({
          socialConnectionId: A,
          status,
          mode: "auto",
          scheduledAt: backendIso(new Date(NOON.iso)),
        }),
      }
      const result = diff(rows, [A], { [A]: LATER.schedule }, "reminder")

      expect(result.update).toEqual([{
        scheduledPostId: rows[A].id, scheduledAt: LATER.iso, mode: "reminder",
        expectScheduledAt: rows[A].scheduledAt, expectStatus: status,
      }])
      expect(result.writeConnectionIds).toEqual([A])
    }
  })

  test("re-timing a reminded row carries the mode too", () => {
    const rows = {
      [A]: remindedScheduledPost({
        socialConnectionId: A,
        mode: "reminder",
        scheduledAt: backendIso(new Date(NOON.iso)),
      }),
    }
    const result = diff(rows, [A], { [A]: LATER.schedule }, "auto")

    expect(result.update).toEqual([{
      scheduledPostId: rows[A].id, scheduledAt: LATER.iso, mode: "auto",
      expectScheduledAt: rows[A].scheduledAt, expectStatus: "reminded",
    }])
  })

  test("an unselected failed row is removed; a healthy row's change still rides along", () => {
    const rows = {
      [A]: failedScheduledPost("boom", { socialConnectionId: A }),
      [B]: makeScheduledPost({
        socialConnectionId: B,
        scheduledAt: backendIso(new Date(NOON.iso)),
      }),
    }
    const result = diff(rows, [B], { [A]: NOON.schedule, [B]: LATER.schedule })

    expect(result.removeIds).toEqual([rows[A].id])
    // The removal carries the read it removes.
    expect(result.expectRemoved).toEqual([{
      scheduledPostId: rows[A].id, expectScheduledAt: rows[A].scheduledAt, expectStatus: "failed",
    }])
    expect(result.update).toEqual([{
      scheduledPostId: rows[B].id, scheduledAt: LATER.iso,
      expectScheduledAt: rows[B].scheduledAt, expectStatus: "pending",
    }])
  })

  test("a row with an incomplete time is left entirely alone", () => {
    const rows = { [A]: rowAt(backendIso(new Date(NOON.iso))) }
    const result = diff(rows, [A], { [A]: { date: "2026-09-01", time: "" } })

    expect(result.isEmpty).toBe(true)
  })

  test("per-account modes are honoured, not the last one seen", () => {
    const result = diff({}, [A, B], { [A]: NOON.schedule, [B]: LATER.schedule }, (id) =>
      id === A ? "auto" : "reminder",
    )

    expect(result.create).toEqual([
      { socialConnectionId: A, scheduledAt: NOON.iso, mode: "auto" },
      { socialConnectionId: B, scheduledAt: LATER.iso, mode: "reminder" },
    ])
  })
})

describe("a superseded row (failed, then posted later on that account )", () => {
  const superseded = () => rowAt(NOON.iso, { id: "old", status: "superseded" })

  test("is history: a new time creates a new delivery and never sends `superseded`", () => {
    const result = diff({ [A]: superseded() }, [A], { [A]: LATER.schedule })
    expect(result.update).toEqual([])
    expect(result.create).toEqual([{ socialConnectionId: A, scheduledAt: LATER.iso, mode: "auto" }])
    expect(JSON.stringify(result)).not.toContain("superseded")
  })

  test("unticking keeps it: nothing removed", () => {
    const result = diff({ [A]: superseded() }, [], {})
    expect(result.removeIds).toEqual([])
    expect(result.expectRemoved).toEqual([])
    expect(result.keptSettledConnectionIds).toEqual([A])
    expect(result.isEmpty).toBe(true)
  })

  test("its own time unchanged writes nothing", () => {
    expect(diff({ [A]: superseded() }, [A], { [A]: NOON.schedule }).isEmpty).toBe(true)
  })
})
