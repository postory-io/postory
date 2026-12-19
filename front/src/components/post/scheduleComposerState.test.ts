import { describe, expect, test } from "vitest"

import type { ScheduledPost, ScheduledPostMode, ScheduledPostStatus } from "@/types/scheduled-post"

import { hydrateScheduleRows } from "./scheduleComposerState"

function schedule({
  id,
  connectionId = "accountA",
  scheduledAt = "2026-07-22T10:00:00.000Z",
  status = "pending",
  mode = "auto",
}: {
  id: string
  connectionId?: string
  scheduledAt?: string
  status?: ScheduledPostStatus
  mode?: ScheduledPostMode
}) {
  // Only the fields hydrateScheduleRows reads; the cast keeps the runtime shape
  // identical to the pre-migration .mjs fixture.
  return {
    id,
    socialConnectionId: connectionId,
    scheduledAt,
    status,
    mode,
  } as ScheduledPost
}

describe("hydrateScheduleRows", () => {
  test("no rows hydrate to an empty composer", () => {
    const result = hydrateScheduleRows([])

    expect(result).toEqual({
      rowsByConnection: {},
      conflictingActiveRows: [],
      hasMixedModes: false,
    })
  })

  test("an unranked status never displaces the active delivery for its account", () => {
    // A status the composer does not rank yet (e.g. a newer API value). It must
    // sort last instead of poisoning the comparator, and it is not active.
    const unranked = schedule({ id: "unranked", status: "queued" as ScheduledPostStatus })
    const pending = schedule({ id: "pending", status: "pending" })

    const result = hydrateScheduleRows([unranked, pending])

    expect(result).toEqual({
      rowsByConnection: { accountA: pending },
      conflictingActiveRows: [],
      hasMixedModes: false,
    })
  })

  test("active delivery wins over historical rows for the same account", () => {
    const published = schedule({ id: "published", status: "published" })
    const pending = schedule({ id: "pending", status: "pending" })

    const result = hydrateScheduleRows([published, pending])

    expect(result.rowsByConnection.accountA.id).toBe("pending")
    expect(result.conflictingActiveRows).toEqual([])
    expect(result.hasMixedModes).toBe(false)
  })

  test("duplicate active deliveries are surfaced instead of overwritten", () => {
    const pending = schedule({ id: "pending", status: "pending" })
    const reminder = schedule({
      id: "reminded",
      status: "reminded",
      mode: "reminder",
      scheduledAt: "2026-07-22T11:00:00.000Z",
    })

    const result = hydrateScheduleRows([reminder, pending])

    expect(result.rowsByConnection.accountA.id).toBe("pending")
    expect(result.conflictingActiveRows.map((row) => row.id)).toEqual(["reminded"])
  })

  test("publishing delivery is the representative when another active row exists", () => {
    const pending = schedule({ id: "pending", status: "pending" })
    const publishing = schedule({ id: "publishing", status: "publishing" })

    const result = hydrateScheduleRows([pending, publishing])

    expect(result.rowsByConnection.accountA.id).toBe("publishing")
    expect(result.conflictingActiveRows.map((row) => row.id)).toEqual(["pending"])
  })

  test("mixed active account modes are preserved and reported", () => {
    const automatic = schedule({ id: "auto", connectionId: "accountA", mode: "auto" })
    const reminder = schedule({
      id: "reminder",
      connectionId: "accountB",
      mode: "reminder",
    })

    const result = hydrateScheduleRows([automatic, reminder])

    expect(result.rowsByConnection.accountA.mode).toBe("auto")
    expect(result.rowsByConnection.accountB.mode).toBe("reminder")
    expect(result.hasMixedModes).toBe(true)
  })

  test("historical modes do not make an active delivery plan look mixed", () => {
    const automatic = schedule({ id: "auto", connectionId: "accountA", mode: "auto" })
    const oldReminder = schedule({
      id: "old-reminder",
      connectionId: "accountB",
      status: "published",
      mode: "reminder",
    })

    const result = hydrateScheduleRows([automatic, oldReminder])

    expect(result.hasMixedModes).toBe(false)
  })

  test("hydration does not reorder the API response array", () => {
    const later = schedule({ id: "later", scheduledAt: "2026-07-22T12:00:00.000Z" })
    const earlier = schedule({ id: "earlier", scheduledAt: "2026-07-22T10:00:00.000Z" })
    const rows = [later, earlier]

    hydrateScheduleRows(rows)

    expect(rows.map((row) => row.id)).toEqual(["later", "earlier"])
  })
})
